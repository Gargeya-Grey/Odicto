"""One local-model download at a time for the setup page, in a child process the page can cancel.

The child runs ``python local_models.py download <id>``. Ending that process is how Cancel works, and it
reads its stdin until EOF, so it never outlives Setup. Progress is read from the disk (the family's
``inspect``), not from the child, so a family that reports nothing still shows a moving figure. Nothing
here logs a model's name or a path.

The child is owned by a ``SupervisedChild``: the download's lease is released only by ``_exited`` (its
``on_exit_observed``), and every status poll, cancel and shutdown asks the child for its exit as well.
"""
from __future__ import annotations

import secrets
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

import local_models
import speech_engines
from supervised_child import SupervisedChild

CHILD = Path(local_models.__file__).resolve().parent / "local_models.py"


def _lease_key(model: local_models.LocalModel) -> tuple:
    return (speech_engines.LOCAL.id, model.id)


def start_download(model_id: str) -> subprocess.Popen:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.Popen([sys.executable, str(CHILD), "download", model_id], stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(CHILD.parent),
                            creationflags=flags)


class ModelJobs:
    def __init__(self, launcher: Callable[[str], subprocess.Popen] = start_download,
                 leases: Optional[local_models.ModelLeases] = None) -> None:
        self.leases = leases if leases is not None else local_models.ModelLeases()
        self._launcher = launcher
        self._lock = threading.Lock()
        self._model: Optional[local_models.LocalModel] = None
        self._child: Optional[SupervisedChild] = None
        self._owner = ""  # the lease token of the running download: one per download, never shared
        self._cancelled = False
        self._error = ""
        self._closed = False

    def start(self, model: local_models.LocalModel) -> str:
        """"started", "running" (this download runs already), "busy" (another one runs, or Setup closes), "stopping"
        (the last one was stopped and its process has not gone), "in_use" (a Subtitles job, a delete or another
        download holds this model) or "failed" (the process would not start, or nothing could watch it: it is
        then ended, and the model is given back only once its exit was seen)."""
        self._poll()
        key = _lease_key(model)
        owner = "download:" + secrets.token_hex(8)
        with self._lock:
            if self._closed:
                return "busy"
            if self._child is not None:
                if self._cancelled or self._error:
                    return "stopping"
                return "running" if self._model == model else "busy"
            if not self.leases.acquire(key, owner):
                return "in_use"
            try:
                proc = self._launcher(model.id)
            except Exception:
                self.leases.release(key, owner)
                self._error, self._model = "failed", model
                return "failed"
            child = SupervisedChild(proc, lambda _child: self._exited(_child, model, owner), name="odicto-model")
            self._model, self._child, self._owner, self._cancelled, self._error = model, child, owner, False, ""
            started = child.start()
            if not started:
                self._error = "failed"
        if not started:
            child.poll()  # already gone: released now. Otherwise the child stays owned and ``_poll`` sees it end.
            return "failed"
        return "started"

    def _exited(self, child: SupervisedChild, model: local_models.LocalModel, owner: str) -> None:
        """The download's exit was seen (``SupervisedChild.on_exit_observed``): the one place it gives the model back."""
        family = local_models.family_of(model)
        with self._lock:
            stopped = self._child is child and self._cancelled
        ok = False
        try:
            there = family.inspect(model).downloaded
            ok = there and child.proc.poll() == 0
            if not there:   # after a failure the complete files stay, because "Try again" uses them
                (family.delete_unfinished if stopped else family.delete_parts)(model)
        except Exception:
            pass
        with self._lock:
            if self._child is child:
                self._child = None
                if self._error != "failed":
                    self._error = "" if (ok or self._cancelled) else "download_failed"
            self.leases.release(_lease_key(model), owner)

    def _poll(self) -> None:
        """Ask the running download whether it exited, here and now (never with ``_lock`` held)."""
        with self._lock:
            child = self._child
        if child is not None:
            child.poll()

    def maintain(self) -> None:
        """Setup's own once-a-second tick: a download's exit is seen, and a wanted stop repeated, whether or not a
        page is polling. Never called with ``_lock`` held."""
        self._poll()

    def cancel(self, model_id: str = "") -> bool:
        """Stop the download, or forget a failed one; with a model's id only when it is that one's. False when there
        was nothing to do."""
        self._poll()
        with self._lock:
            if model_id and (self._model is None or self._model.id != model_id):
                return False
            child = self._child
            had_error = bool(self._error)
            self._cancelled = child is not None
            self._error = ""
        if child is None:
            return had_error
        child.stop()
        child.poll()
        return True

    def active_model(self) -> Optional[str]:
        self._poll()
        with self._lock:
            return self._model.id if self._child is not None and self._model is not None else None

    def status(self) -> dict:
        self._poll()
        with self._lock:
            model, running, error = self._model, self._child is not None, self._error
        if model is None or not (running or error):
            return {"state": "idle", "model": "", "bytes": 0, "total": 0, "error": ""}
        done = 0
        family = local_models.family_of(model)
        if running and family is not None:
            try:
                done = family.inspect(model).bytes_on_disk
            except Exception:
                done = 0
        return {"state": "downloading" if running else "error", "model": model.id, "bytes": done,
                "total": model.approx_bytes, "error": error}

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            child = self._child
            self._cancelled = True
        if child is not None:
            child.stop()
            child.poll()
