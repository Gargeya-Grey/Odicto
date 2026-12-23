"""Start Odicto again when it has stopped by itself, at most three times in an hour.

The manager leaves one of these running after each start. A quit, a stop and a sign-out remove data/dictation.pid.
A crash leaves it there. The reasons are in docs/engineering-notes.md, "Odicto comes back after a crash".
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

POLL_SECONDS = 3.0
SETTLE_SECONDS = 3.0  # a stop ends the process first and removes the file after it
RETRY_SECONDS = 10.0
MOST_STARTS, WITHIN_SECONDS = 3, 3600.0
EXIT_ANOTHER_OWNER, EXIT_BUSY = 75, 76  # as in manager.py


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
        return True
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() != 87  # every other error means that a process has this number
    try:
        code = ctypes.c_uint32()
        return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
    finally:
        kernel.CloseHandle(handle)


def start(home: Path) -> int:
    """The start of the menu and of the sign-in, without the search for updates."""
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        return subprocess.run([sys.executable, str(home / "launcher.py"), "run", "--no-auto-updates", "--after-crash",
                               "start"], cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, **options).returncode
    except OSError:
        return 1


def close_window() -> None:
    """The manager of 1.15.0 to 1.17.0 opens a black window for this process on Windows, and it also starts the first
    run of a newer release. Nothing here needs a console, and without one the window goes."""
    if os.name == "nt":
        import ctypes

        ctypes.WinDLL("kernel32").FreeConsole()


def _owner(home: Path) -> int | None:
    try:
        return int((home / "data" / "dictation.pid").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None


def watch(home: Path, pid: int) -> None:
    while alive(pid):
        time.sleep(POLL_SECONDS)
    crashed_at = time.time()
    time.sleep(SETTLE_SECONDS)
    notes = home / "data" / "restarted.json"  # Setup reads it, to say on Home what happened
    while (owner := _owner(home)) and not alive(owner):
        try:
            times = json.loads(notes.read_text(encoding="utf-8"))["times"]
        except (OSError, ValueError, KeyError, TypeError):
            times = []
        times = [at for at in times if time.time() - at < WITHIN_SECONDS]
        if len(times) >= MOST_STARTS:
            return
        record = {"times": [*times, time.time()]}
        notes.write_text(json.dumps(record), encoding="utf-8")
        code = start(home)
        if code == 0:
            record.update(pid=_owner(home), crashed_at=crashed_at)
            notes.write_text(json.dumps(record), encoding="utf-8")
        if code == EXIT_BUSY:  # an update that still downloads, for example: that was no start
            notes.write_text(json.dumps({"times": times}), encoding="utf-8")
        if code in (0, EXIT_ANOTHER_OWNER) or time.time() - crashed_at > WITHIN_SECONDS:
            return
        time.sleep(RETRY_SECONDS)


if __name__ == "__main__":
    close_window()
    watch(Path(sys.argv[1]), int(sys.argv[2]))
