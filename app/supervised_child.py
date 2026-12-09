"""One owner for every child process Setup starts (a transcription worker, a model download).

The rule this module exists to keep: **a child is owned until its exit was seen, and nothing else releases it.**
``SupervisedChild`` holds the ``Popen``. The owner (a job, a download) hands it ``on_exit_observed``, and that
callback is the *only* place the owner gives back its slot, its folder and its model lease. It runs exactly once,
after the process exited and its output was read to the end.

Exit is looked for in two independent ways, so no failure of one can strand a child:

* an observer thread, which waits for the exit and, once a stop was asked for, repeats terminate and kill on a
  timer, whether or not the child's output is still open;
* ``poll()``, which the owner calls synchronously on every status poll, sweep and shutdown. It is the same check,
  so a thread that never started (or died) cannot hide an exit, and a stop is retried there too.

Output is read by a separate pump thread, so a child that keeps its output open (or a grandchild that inherited
it) cannot delay a stop or the exit check. Nothing here logs what a child said.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from typing import Callable, Optional

STOP_WAIT_S = 2.0  # one blocking terminate-then-kill round
STOP_RETRY_S = 1.0  # between attempts to end a child that has not exited
REAP_TRIES = 3
PUMP_JOIN_S = 2.0  # how long the exit waits for the child's output to end


def say(text: str) -> None:
    try:
        sys.stderr.write(text + "\n")
    except (AttributeError, OSError, ValueError):
        pass  # pythonw has no console


def stop_process(proc: subprocess.Popen) -> bool:
    """Ask the process to end, then force it. True only when its exit was seen."""
    if proc.poll() is not None:
        return True
    try:
        proc.terminate()
        proc.wait(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=STOP_WAIT_S)
        except (subprocess.TimeoutExpired, OSError):
            pass
    except OSError:
        pass
    return proc.poll() is not None


def reap_process(proc: subprocess.Popen, tries: int = REAP_TRIES) -> bool:
    """Stop the process, trying again a few times. True only when its exit was seen."""
    for attempt in range(tries):
        if stop_process(proc):
            return True
        if attempt + 1 < tries:
            time.sleep(STOP_RETRY_S)
    return proc.poll() is not None


def close_process(proc: subprocess.Popen, stdout: bool = True) -> None:
    """Close the child's pipes. ``stdout=False`` leaves its output alone (a reader may still be blocked in it)."""
    for stream in ((proc.stdin, proc.stdout) if stdout else (proc.stdin,)):
        try:
            if stream is not None:
                stream.close()
        except (OSError, ValueError):
            pass


class SupervisedChild:
    """The one owner of a ``Popen``. ``on_exit_observed(child)`` runs exactly once, after the exit was seen."""

    def __init__(self, proc: subprocess.Popen, on_exit_observed: Callable[["SupervisedChild"], None],
                 on_line: Optional[Callable[[bytes], None]] = None, name: str = "odicto-child",
                 stop_when_output_ends: bool = False) -> None:
        self.proc = proc
        self._on_exit = on_exit_observed
        self._on_line = on_line
        self._stop_on_eof = stop_when_output_ends  # a worker that closed its output is finished: it is ended if it lingers
        self._name = name
        self._lock = threading.Lock()
        self._observed = False
        self._done = threading.Event()  # set once the callback has returned
        self._stop_wanted = False
        self._stopping = 0  # active blocking stop_process() calls in flight
        self._attempts = 0
        self._last_attempt = 0.0
        self._said = False
        self._pump: Optional[threading.Thread] = None
        self._watcher: Optional[threading.Thread] = None

    # -- threads ----------------------------------------------------------------------------------
    def start(self) -> bool:
        """Start the pump (when there is output to read) and the observer. False if a thread could not start: the
        child is then stopped, because nothing would read its output or see its exit by itself. It stays owned
        until ``poll()`` (or the observer, if that one started) sees it gone."""
        ok = True
        if self._on_line is not None:
            self._pump = threading.Thread(target=self._pump_lines, daemon=True, name=self._name + "-out")
            try:
                self._pump.start()
            except Exception:
                self._pump, ok = None, False
        self._watcher = threading.Thread(target=self._watch, daemon=True, name=self._name + "-watch")
        try:
            self._watcher.start()
        except Exception:
            self._watcher, ok = None, False
        if not ok:
            self.stop(wait=False)
        return ok

    def _pump_lines(self) -> None:
        try:
            for raw in self.proc.stdout:
                try:
                    self._on_line(raw)
                except Exception:
                    pass
        except (OSError, ValueError):
            pass
        if self._stop_on_eof:
            try:
                self.proc.wait(timeout=STOP_WAIT_S)  # the normal case: it exits right after its last line
            except subprocess.TimeoutExpired:
                self.stop(wait=False)  # then the observer and every poll keep at it until the exit is seen
            except Exception:
                pass

    def _watch(self) -> None:
        while True:
            try:
                self.proc.wait(timeout=STOP_RETRY_S)
            except subprocess.TimeoutExpired:
                pass
            except Exception:
                time.sleep(STOP_RETRY_S)  # the wait failed, not the child
            if self.poll():
                return

    # -- the exit ---------------------------------------------------------------------------------
    def poll(self) -> bool:
        """Look for the exit now. True once it was seen. While a stop is wanted and the child lives, retry it."""
        if self._observed:
            return True
        try:
            code = self.proc.poll()
        except Exception:
            code = None
        if code is None:
            self._retry_stop()
            return False
        self._observe()
        return True

    def _observe(self) -> None:
        with self._lock:
            if self._observed:
                return
            self._observed = True
        pump = self._pump
        if pump is not None and pump is not threading.current_thread():
            pump.join(PUMP_JOIN_S)  # every line the child wrote is applied before the owner learns it is gone
        close_process(self.proc, stdout=pump is None or not pump.is_alive())
        try:
            self._on_exit(self)
        except Exception as error:
            say("a child owner failed to release: %s" % type(error).__name__)
        finally:
            self._done.set()

    def wait_observed(self, timeout: float) -> bool:
        """Whether the exit was seen and the owner released, within ``timeout`` seconds."""
        return self._done.wait(timeout)

    @property
    def observed(self) -> bool:
        return self._done.is_set()

    # -- stopping ---------------------------------------------------------------------------------
    def stop(self, wait: bool = True) -> bool:
        """Ask the child to end and keep asking (the observer and ``poll()`` repeat it) until its exit is seen.
        With ``wait`` it blocks one terminate-then-kill round. True if the process has exited; the owner is told
        through ``poll()``, never from here."""
        signal_now = False
        force = False
        with self._lock:
            self._stop_wanted = True
            if wait:
                self._stopping += 1
                self._attempts += 1
                self._last_attempt = time.monotonic()
            elif self._stopping == 0:
                self._attempts += 1
                self._last_attempt = time.monotonic()
                signal_now = True
                force = self._attempts > 1
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()  # a worker that reads stdin sees EOF and ends by itself
        except (OSError, ValueError):
            pass
        if wait:
            try:
                stop_process(self.proc)
            finally:
                with self._lock:
                    self._stopping -= 1
                    self._last_attempt = time.monotonic()
        elif signal_now:
            self._signal(force)
        return self._exited()

    def _exited(self) -> bool:
        try:
            return self.proc.poll() is not None
        except Exception:
            return False

    def _signal(self, force: bool) -> None:
        try:
            if force:
                self.proc.kill()
            else:
                self.proc.terminate()
        except Exception:
            pass

    def _retry_stop(self) -> None:
        with self._lock:
            if not self._stop_wanted or self._stopping > 0:
                return
            now = time.monotonic()
            if now - self._last_attempt < STOP_RETRY_S:
                return
            self._attempts += 1
            self._last_attempt = now
            force = self._attempts > 1
            announce = self._attempts >= 3 and not self._said
            if announce:
                self._said = True
        self._signal(force)
        if announce:
            say("Odicto could not stop a background process yet; it keeps trying.")
