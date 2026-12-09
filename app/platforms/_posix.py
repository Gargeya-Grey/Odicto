"""POSIX single-instance + process helpers (macOS and Linux).

The lock is an exclusive ``fcntl.flock`` on ``dictation.lock``. There is no
Windows named mutex on these platforms; the lock file is the single gate. It
is released automatically by the OS when the process exits.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import time
from typing import Optional

from platforms import base

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows does not have fcntl
    fcntl = None

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

_lock_file_obj = None
_hook_lock_fd: Optional[int] = None
_hook_lock_display = None  # Linux: the X connection that owns the hook-lock selection
# Why the last acquire_lock() failed: "busy" (another copy holds a lock) or "error".
_REFUSAL: str = ""


class _VerifiedPid(int):
    """A PID retaining the process object that established its identity."""

    def __new__(cls, pid, process):
        value = super().__new__(cls, pid)
        value.process = process
        return value


def _self_and_parent_pids() -> set:
    pids = {os.getpid()}
    try:
        ppid = os.getppid()
        if ppid and ppid > 0:
            pids.add(ppid)
    except Exception:
        pass
    return pids


def enumerate_odicto_pids(exclude_pid: Optional[int] = None, include_parent: bool = False) -> set:
    """PIDs running this install's ``main.py`` (best-effort via psutil).

    Matches both absolute command lines (``.../Odicto/main.py``) and relative
    launches (``.venv/bin/python main.py``) by falling back to the process's
    working directory, which the start scripts set to the install root.
    """
    found = set()
    # include_parent: a caller that is no owner may find (and stop) an owner that is its parent.
    protected = {os.getpid()} if include_parent else _self_and_parent_pids()
    if exclude_pid is not None:
        protected.add(exclude_pid)
    if psutil is None:
        return found

    try:
        for proc in psutil.process_iter(["pid", "cmdline", "cwd"]):
            try:
                pid = int(proc.info.get("pid") or 0)
                cmdline = proc.info.get("cmdline") or []
                cwd = proc.info.get("cwd")
            except Exception:
                continue
            if pid in protected or pid == 0:
                continue
            if base.is_odicto_command(cmdline, cwd):
                try:
                    proc.create_time()
                    if proc.is_running():
                        found.add(_VerifiedPid(pid, proc))
                except (psutil.Error, OSError):
                    continue
    except Exception:
        pass
    return found


def kill_process_tree(pid: int, spare: Optional[int] = None) -> None:
    """Request termination, propagating any unconfirmed or denied operation.

    ``spare`` is a child process that stays running with everything under it: the branch
    that leads back to the caller when the caller is inside this tree (see
    ``base.branch_to_caller``)."""
    # The parent is a target only as an owner above the caller, and then the caller is spared.
    if pid == os.getpid() or (spare is None and pid in _self_and_parent_pids()):
        return
    if psutil is None:
        raise RuntimeError("Cannot verify process ownership without psutil")
    try:
        proc = pid.process if isinstance(pid, _VerifiedPid) else psutil.Process(pid)
        proc.create_time()
        if not proc.is_running():
            if psutil.pid_exists(pid):
                raise RuntimeError("Process identity changed because its PID was reused")
            return
        children = proc.children(recursive=True)
        if spare is not None:
            spared = {spare}
            try:
                spared |= {child.pid for child in psutil.Process(spare).children(recursive=True)}
            except psutil.NoSuchProcess:
                pass
            children = [child for child in children if child.pid not in spared]
    except psutil.NoSuchProcess:
        return
    for child in children:
        try:
            child.kill()
        except psutil.NoSuchProcess:
            pass
    if not proc.is_running():
        if psutil.pid_exists(pid):
            raise RuntimeError("Process identity changed because its PID was reused")
        return
    try:
        proc.kill()
    except psutil.NoSuchProcess:
        pass


def kill_other_odicto_processes(pid_file: Optional[str] = None) -> list:
    """Stop verified owners, retaining metadata until shutdown is proven."""
    if psutil is None:
        raise RuntimeError("Cannot verify Odicto process ownership without psutil")
    protected = _self_and_parent_pids()
    pids = set()
    include_parent = base.caller_may_stop_parent()
    verified_pids = enumerate_odicto_pids(include_parent=True) if include_parent else enumerate_odicto_pids()
    parent = os.getppid()
    if include_parent and parent in verified_pids:
        # Setup started by an owner that is its direct parent must still stop that owner.
        protected.discard(parent)
    saved_pid_text = None
    old_pid = None
    if pid_file and os.path.exists(pid_file):
        try:
            with open(pid_file) as f:
                saved_pid_text = f.read()
            old_pid = int(saved_pid_text.strip())
        except (OSError, ValueError) as error:
            raise RuntimeError("Could not verify saved Odicto ownership; restart cancelled") from error
    if old_pid is not None and old_pid not in protected and old_pid not in verified_pids:
        try:
            process = psutil.Process(old_pid)
            process.create_time()
            name = process.name().lower()
            if (not name or name.startswith(("python", "pypy"))) and base.is_odicto_command(
                process.cmdline(), process.cwd()
            ):
                pids.add(_VerifiedPid(old_pid, process))
        except psutil.NoSuchProcess:
            pass
        except (psutil.Error, OSError) as error:
            raise RuntimeError(f"Could not verify saved Odicto PID {old_pid}; restart cancelled") from error
    pids |= verified_pids
    pids -= protected
    killed = []
    lineage: list = []
    if pids:
        try:
            lineage = base.caller_lineage()
        except Exception as error:
            raise RuntimeError(f"Could not read this process's ancestry; restart cancelled: {error}") from error
    for pid in sorted(pids):
        print(f"Stopping Odicto process (PID {pid})...")
        try:
            spare = base.branch_to_caller(pid, lineage)
            if spare is None:
                kill_process_tree(pid)
            else:
                kill_process_tree(pid, spare=spare)
            killed.append(pid)
        except Exception as error:
            raise RuntimeError(f"Could not stop Odicto PID {pid}; restart cancelled: {error}") from error
    if killed:
        deadline = time.monotonic() + 8.0
        pending = set(killed)
        while pending:
            try:
                pending = {pid for pid in pending if psutil.pid_exists(pid)}
            except Exception as error:
                raise RuntimeError("Could not verify Odicto shutdown; restart cancelled") from error
            if not pending:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"Odicto processes did not exit: {sorted(pending)}; restart cancelled")
            time.sleep(min(0.1, remaining))

    from contextlib import ExitStack
    from state_lock import StateLease
    with ExitStack() as ownership:
        if _lock_file_obj is None:
            try:
                ownership.enter_context(StateLease(base.lock_file_path()))
            except OSError as error:
                raise RuntimeError("An existing Odicto owner still holds its runtime lock; restart cancelled") from error
        if pid_file and saved_pid_text is not None:
            try:
                with open(pid_file) as handle:
                    if handle.read() != saved_pid_text:
                        raise RuntimeError("Odicto ownership changed during shutdown; restart cancelled")
                os.remove(pid_file)
            except FileNotFoundError:
                pass
    return killed


def _refuse(reason: str) -> bool:
    global _REFUSAL

    _REFUSAL = reason
    return False


def lock_refusal() -> str:
    """Why the last acquire_lock() failed: "busy" (another copy holds a lock), "error" or ""."""
    return _REFUSAL


def _try_acquire_x_selection() -> bool:
    """Linux: own an X selection on the X server that the hooks grab keys on.

    A selection belongs to one X server, whatever DISPLAY spelling, user or SSH forward reached
    it, and the server frees it when the owner's connection closes, also when the process dies.
    The server grab makes "nobody owns it, so take it" one step for every client."""
    global _hook_lock_display

    try:
        from Xlib import X, display as xdisplay

        connection = xdisplay.Display()
    except Exception as e:
        print(f"Warning: keyboard-hook lock unavailable (no X display): {e}")
        return _refuse("error")
    try:
        atom = connection.intern_atom("ODICTO_KEYBOARD_HOOKS_" + base.hook_lock_scope())
        window = connection.screen().root.create_window(-1, -1, 1, 1, 0, X.CopyFromParent)
        connection.grab_server()
        try:
            owner = connection.get_selection_owner(atom)
            free = getattr(owner, "id", owner) == X.NONE
            if free:
                window.set_selection_owner(atom, X.CurrentTime)
        finally:
            connection.ungrab_server()
            connection.sync()
        held = free and getattr(connection.get_selection_owner(atom), "id", None) == window.id
    except Exception as e:
        print(f"Warning: keyboard-hook lock failed: {e}")
        connection.close()
        return _refuse("error")
    if not held:
        connection.close()
        return _refuse("busy")
    _hook_lock_display = connection
    return True


def _try_acquire_hook_lock() -> bool:
    """Take the keyboard-hook lock that every install shares.

    Linux: an X selection (_try_acquire_x_selection). macOS: an flock on a file whose path comes
    from the account database (base.hook_lock_path). A file stands for the session only when
    every copy runs as the desktop user, so a root copy (sudo, su, a helper) is refused.
    """
    global _hook_lock_fd

    if sys.platform.startswith("linux"):
        return _try_acquire_x_selection()

    if os.geteuid() == 0:
        print("Odicto does not run as root on macOS. Start it as your own user.")
        return _refuse("error")
    path = base.hook_lock_path()
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except OSError as e:
        print(f"Warning: keyboard-hook lock unavailable: {e}")
        return _refuse("error")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        os.close(fd)
        return _refuse("busy" if e.errno in (errno.EACCES, errno.EAGAIN) else "error")
    try:
        # A file replaced between open and lock is a different lock: refuse, never guess.
        held, named = os.fstat(fd), os.stat(path)
        replaced = (held.st_dev, held.st_ino) != (named.st_dev, named.st_ino)
    except OSError:
        replaced = True
    if replaced:
        os.close(fd)
        return _refuse("error")
    _hook_lock_fd = fd
    return True


def _release_hook_lock() -> None:
    global _hook_lock_fd, _hook_lock_display

    if _hook_lock_display is not None:
        try:
            _hook_lock_display.close()
        except Exception:
            pass
        _hook_lock_display = None
    if _hook_lock_fd is not None:
        try:
            fcntl.flock(_hook_lock_fd, fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            os.close(_hook_lock_fd)
        except Exception:
            pass
        _hook_lock_fd = None


def acquire_lock(timeout_ms: int = 8000) -> bool:
    """Take the exclusive ``dictation.lock`` byte-lock, then the per-user hook lock."""
    global _REFUSAL

    if fcntl is None:
        return True  # Windows path never reaches here; keep import-safe.
    _REFUSAL = ""
    if not _acquire_install_lock():
        return False
    if not _try_acquire_hook_lock():
        release_lock()
        return False
    return True


def _acquire_install_lock() -> bool:
    global _lock_file_obj

    path = base.lock_file_path()
    try:
        fh = open(path, "a+b")
        fh.seek(0)
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EAGAIN):
                fh.close()
                return _refuse("busy")
            raise
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(f"{os.getpid()}\n".encode("ascii", errors="ignore"))
            fh.flush()
        except Exception:
            pass
        _lock_file_obj = fh
        return True
    except Exception as e:
        print(f"Warning: lock file acquire failed: {e}")
        return _refuse("error")


def release_lock() -> None:
    global _lock_file_obj

    if _lock_file_obj is not None:
        try:
            if fcntl is not None:
                fcntl.flock(_lock_file_obj.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            _lock_file_obj.close()
        except Exception:
            pass
        _lock_file_obj = None
    _release_hook_lock()


def lock_is_held() -> bool:
    return _lock_file_obj is not None and (_hook_lock_fd is not None or _hook_lock_display is not None)


def spawn_detached(args) -> subprocess.Popen:
    """Start a process without a console and in its own process group."""
    return subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def terminate_process_tree(proc) -> None:
    """Terminate a ``subprocess.Popen`` we started, then detach it.

    We do not ``wait()`` here because the Ollama server can outlive the
    request loop; detaching the object avoids holding a zombie handle.
    """
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        owner = psutil.Process(proc.pid)
        owner.create_time()
        kill_process_tree(_VerifiedPid(proc.pid, owner))
    except Exception as e:
        print(f"Warning: Failed to terminate process tree: {e}")


def keep_responsive(resident_mb: int = 0) -> list:
    """Windows-only process settings (see platforms.windows); nothing to do here."""
    return []
