"""One file transcription at a time for the setup page: upload folders, the worker process, results.

Ownership is the design. ``reserve`` makes a job with a fresh private folder and records it in a
registry; the upload handler holds that job object (never looks it up again) and reports when its
writer has closed; the supervised worker reports when it has exited. A folder is deleted only by
its own job, once neither the writer nor the worker can still touch it, and a result is published
only after that deletion was tried, so the page always learns whether cleanup is still pending. A
folder that cannot be deleted yet (an antivirus scan holds it) stays in the registry and is retried
on every status poll, sweep and shutdown. ``sweep`` deletes only folders the registry does not know
(a crash's leftovers), under the same lock as ``reserve``, so it can never take a new upload's
folder. Nothing here logs what was said, and the worker's command line names only a random folder.

The worker is owned by a ``SupervisedChild`` (``supervised_child.py``). ``job.running`` is set when it launches and
cleared only by ``_exited``, the child's ``on_exit_observed``: nothing else lets go of the job, its slot, its folder
or its model, and the status poll, sweep and shutdown all ask the child for its exit (``_poll_children``).
"""
from __future__ import annotations

import json
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from local_models import ModelLeases
from supervised_child import (REAP_TRIES, STOP_RETRY_S, STOP_WAIT_S, SupervisedChild, close_process, reap_process,  # noqa: F401
                              say as _say, stop_process)
from subtitles import ENGINE_ERROR_CODES, cues_from_dicts, cues_to_dicts, format_srt, format_txt, format_vtt

WORKER = Path(__file__).resolve().parent / "file_transcription.py"
ACTIVE = frozenset({"uploading", "starting", "decoding", "downloading", "loading", "transcribing", "waiting"})
TERMINAL = frozenset({"done", "error", "cancelled"})
_STAGES = frozenset({"decoding", "downloading", "loading", "transcribing", "waiting"})
_ERROR_CODES = frozenset({"unsupported", "no_audio", "too_long"}) | ENGINE_ERROR_CODES
_TIMINGS = frozenset({"word", "segment", "none"})
_LABEL_RE = re.compile(r"^[A-Za-z0-9._:/ -]{1,128}$")
MAX_TEXT_CHARS = 5_000_000  # a text-only result: two hours of speech is far below this
UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{16,64}$")
_FOLDER_RE = re.compile(r"^[0-9a-f]{24}$")
DELETE_TRIES = 5
DELETE_PAUSE_S = 0.2
EARLY_CANCEL_KEEP_S = 600.0
EARLY_CANCEL_MAX = 64
RESULT_KEEP_S = 600.0  # a finished result waits this long for its page, if that page has not read it
RESULT_KEEP_MAX = 8
MAINTAIN_DELETE_S = 5.0  # the tick retries failed deletes no more often than this


class UploadCancelled(Exception):
    """The page cancelled this upload before the server reserved a job for it."""


class JobsClosed(Exception):
    """Setup is shutting down and takes no new upload."""


class ModelInUse(Exception):
    """The chosen model is held by a download, a delete, or a job whose worker has not exited yet."""


class ChildStartError(OSError):
    """The worker process started but could not be given its job. ``proc`` is that process, still running: the
    caller owns it from here and must end it (a ``SupervisedChild`` does)."""

    def __init__(self, proc) -> None:
        super().__init__("the worker could not be given its job")
        self.proc = proc


def start_worker(path: Path, engine: str, model: str, language: str, destination: str = "") -> subprocess.Popen:
    """The worker process. Its job is one JSON line on stdin (never a key: the worker reads its own .env),
    and stdin then stays open: when this process dies, the worker sees EOF and exits. ``destination`` is the
    origin the user approved for a cloud engine; the worker refuses to send anywhere else. If the job cannot be
    written, the running process is handed back inside ``ChildStartError``: this function never lets go of a
    child it started, and never decides its fate."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    proc = subprocess.Popen(
        [sys.executable, str(WORKER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(WORKER.parent),
        creationflags=flags,
    )
    try:
        line = json.dumps({"input": str(path), "engine": engine, "model": model, "language": language,
                           "destination": destination})
        proc.stdin.write(line.encode("utf-8") + b"\n")
        proc.stdin.flush()
    except (OSError, ValueError):
        raise ChildStartError(proc) from None
    return proc


def private_folder(path: Path) -> None:
    """Make a new folder only this account can open: mode 0700 on POSIX; on Windows an explicit
    protected access list, so it inherits nothing from a shared parent. Fails if it exists."""
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from tools.distribution.manager import private_directory

    private_directory(path)


class Job:
    """One upload and its transcription. The upload handler keeps this object for the whole request."""

    def __init__(self, job_id: str, folder: Path, engine: str, model: str, language: str, upload_id: str,
                 destination: str = "") -> None:
        self.id = job_id
        self.destination = destination  # the origin the user approved; the worker checks it again
        self.folder = folder
        self.path = folder / "upload"
        self.engine = engine
        self.model = model
        self.language = language
        self.part = 0
        self.parts = 0
        self.timing = ""
        self.text = ""
        self.retry_after: Optional[float] = None
        self.retry_in = 0.0  # seconds the worker waits for a provider limit, while state is "waiting"
        self.partial_cues: list = []
        self.partial_text = ""  # what finished parts said, when they came back with no timings
        self.upload_id = upload_id
        self.state = "uploading"
        self.progress = 0.0
        self.detected = ""
        self.duration = 0.0
        self.partial = False
        self.error = ""
        self.cues: list = []
        self.child: Optional[SupervisedChild] = None  # the worker; its exit is the only thing that clears ``running``
        # ``writing`` holds the folder from reservation until the worker has launched (or the upload
        # failed), so nothing can delete it in the hand-off between the two.
        self.writing = True
        self.running = False
        self.final: Optional[dict] = None
        self.lease: Optional[tuple] = None  # the model this job holds until its worker has exited
        self.cleaned = False
        self.delete_failed = False  # a delete was tried and did not succeed; retried later
        self.delivered = False
        self.finished_at: Optional[float] = None


class TranscriptionJobs:
    def __init__(self, spool_dir, *, launcher: Callable[..., subprocess.Popen] = start_worker,
                 make_private: Callable[[Path], None] = private_folder,
                 leases: Optional[ModelLeases] = None) -> None:
        self.leases = leases if leases is not None else ModelLeases()
        self._spool = Path(spool_dir)
        self._launcher = launcher
        self._make_private = make_private
        self._lock = threading.Lock()
        self._jobs: Dict[str, Job] = {}
        self._slot: Optional[Job] = None
        self._early_cancels: Dict[str, float] = {}
        self._orphans: set = set()  # folders no job owns whose delete failed
        self._closed = False
        self._next_delete_try = 0.0  # ``maintain`` retries deletes no sooner than this (monotonic seconds)

    # -- reservation and upload ------------------------------------------------------------
    def reserve(self, engine: str, model: str, language: str, upload_id: str = "",
                destination: str = "") -> Optional[Job]:
        """A new job with a fresh private folder, or None while another job runs.

        Raises UploadCancelled when the page already cancelled this upload id, JobsClosed while Setup
        shuts down, ModelInUse when a download, a delete or an earlier job's worker still holds the model,
        and OSError when the folder cannot be made (no space, no permission).
        """
        upload_id = upload_id if UPLOAD_ID_RE.match(upload_id or "") else ""
        self._poll_children()
        with self._lock:
            if self._closed:
                raise JobsClosed()
            self._forget_old_cancels()
            if upload_id and self._early_cancels.pop(upload_id, None) is not None:
                raise UploadCancelled()
            if self._slot is not None and self._holds(self._slot):
                return None
            job_id = secrets.token_hex(12)
            lease = (engine, model) if model else None
            if lease is not None and not self.leases.acquire(lease, "job:" + job_id):
                raise ModelInUse()
            try:
                self._spool.mkdir(parents=True, exist_ok=True)
                folder = self._spool / secrets.token_hex(12)
                self._make_private(folder)
            except BaseException:
                if lease is not None:
                    self.leases.release(lease, "job:" + job_id)
                raise
            job = Job(job_id, folder, engine, model, language, upload_id, destination)
            job.lease = lease
            self._forget_old_results()
            self._jobs[job.id] = job
            self._slot = job
            return job

    def writer_done(self, job: Job, problem: str = "") -> None:
        """The upload handler closed its file. With no ``problem`` the job stays held until ``start``."""
        with self._lock:
            if not problem and job.state == "uploading":
                return
            job.writing = False
            if problem and job.state == "uploading":
                job.state, job.error = "error", problem
        self._settle(job)

    def start(self, job: Job) -> bool:
        """Launch the worker, handing the folder from the upload to the worker under one lock.

        Whatever happens after the process exists, the job owns it until its exit is seen: a job line that could
        not be written, or a thread that could not start, only ends it faster (``_exited`` still does the release).
        """
        broken = False
        with self._lock:
            if job.state == "uploading":
                proc = None
                try:
                    proc = self._launcher(job.path, job.engine, job.model, job.language, job.destination)
                except ChildStartError as error:  # it runs, but cannot take its job: own it and end it
                    proc, broken = error.proc, True
                except Exception:
                    job.state, job.error = "error", "failed"
                if proc is not None:
                    job.child = SupervisedChild(proc, lambda _child, job=job: self._exited(job),
                                                on_line=lambda raw, job=job: self._on_line(job, raw),
                                                name="odicto-transcribe", stop_when_output_ends=True)
                    job.running = True
                    job.state = "error" if broken else "starting"
                    job.error = "failed" if broken else ""
            job.writing = False
        child = job.child
        if child is None:
            self._settle(job)
            return False
        threads_ok = child.start()
        if not threads_ok:
            with self._lock:
                if job.state in ACTIVE:
                    job.state, job.error = "error", "failed"
        if broken or not threads_ok:
            child.stop()
            child.poll()  # settles the job now when the worker is already gone; the observer does it otherwise
            return False
        return True

    def _exited(self, job: Job) -> None:
        """The worker's exit was seen (``SupervisedChild.on_exit_observed``): the one place a job lets go of it."""
        with self._lock:
            job.running = False
        self._settle(job)

    def _poll_children(self) -> None:
        """Ask every running worker whether it exited, here and now (never with ``_lock`` held: ``_exited`` takes it)."""
        with self._lock:
            children = [j.child for j in self._jobs.values() if j.running and j.child is not None]
        for child in children:
            child.poll()

    # -- the worker ------------------------------------------------------------------------
    def _on_line(self, job: Job, raw: bytes) -> None:
        try:
            event = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return
        if isinstance(event, dict):
            self._apply(job, event)

    def _apply(self, job: Job, event: dict) -> None:
        kind = event.get("event")
        with self._lock:
            if job.state not in ACTIVE:
                return
            if kind == "stage" and event.get("stage") in _STAGES:
                job.state = event["stage"]
                job.progress = _fraction(event.get("progress"))
                if isinstance(event.get("language"), str):
                    job.detected = event["language"][:32]
                job.engine, job.model = _label(event.get("engine"), job.engine), _label(event.get("model"), job.model)
                job.part, job.parts = _count(event.get("part")), _count(event.get("parts"))
                job.retry_in = _number(event.get("retry_in")) if job.state == "waiting" else 0.0
            elif kind in ("done", "error") and job.final is None:
                job.final = event  # published by _settle, after the worker exits and its folder is gone

    def _publish(self, job: Job) -> None:
        """Turn the worker's last word into the job's result. Called with the lock held."""
        if job.state not in ACTIVE:
            return
        event = job.final or {"event": "error", "code": "failed"}
        job.finished_at = time.monotonic()
        if event.get("event") == "done":
            job.cues = cues_from_dicts(event.get("cues") if isinstance(event.get("cues"), list) else [])
            job.detected = str(event.get("language") or job.detected)[:32]
            job.engine, job.model = _label(event.get("engine"), job.engine), _label(event.get("model"), job.model)
            job.parts = _count(event.get("parts"))
            job.timing = event.get("timing") if event.get("timing") in _TIMINGS else "word"
            text = event.get("text")
            job.text = text[:MAX_TEXT_CHARS] if job.timing == "none" and isinstance(text, str) else ""
            job.duration = _number(event.get("duration"))
            job.partial = event.get("partial") is True
            job.progress = 1.0
            job.state = "done"
        else:
            code = event.get("code")
            job.error = code if code in _ERROR_CODES else "failed"
            retry = _number(event.get("retry_after"))
            job.retry_after = retry if retry > 0 else None
            partial = event.get("partial_cues")
            job.cues = cues_from_dicts(partial if isinstance(partial, list) else [])
            kept = event.get("partial_text")
            job.partial_text = kept[:MAX_TEXT_CHARS] if isinstance(kept, str) and not job.cues else ""
            job.state = "error"

    # -- cleanup ---------------------------------------------------------------------------
    @staticmethod
    def _holds(job: Job) -> bool:
        """Whether this job still uses the slot and its model: it is active, or its worker has not exited."""
        return job.state in ACTIVE or job.running

    def _release_model(self, job: Job) -> None:
        """Give the model back once the job is over and its worker has exited. Called with the lock held."""
        if job.lease is not None and not self._holds(job):
            self.leases.release(job.lease, "job:" + job.id)
            job.lease = None

    def _settle(self, job: Job, tries: int = DELETE_TRIES) -> None:
        """Delete the job's folder once nothing can touch it, then publish its result."""
        with self._lock:
            if job.writing or job.running or job.cleaned:
                if not (job.writing or job.running):
                    self._publish(job)
                self._release_model(job)
                return
        deleted = _delete(job.folder, tries)
        with self._lock:
            job.cleaned = deleted
            job.delete_failed = not deleted
            self._publish(job)
            self._release_model(job)
        if not deleted:
            _say("Odicto could not delete the upload folder %s yet; it will retry." % job.folder.name)

    def sweep(self) -> None:
        """Retry folders that could not be deleted, and delete folders no job owns (a crash's leftovers)."""
        self._poll_children()
        with self._lock:
            pending = [j for j in self._jobs.values() if j.delete_failed]
        for job in pending:
            self._settle(job, tries=1)
        with self._lock:
            owned = {j.folder.name for j in self._jobs.values()}
            try:
                entries = list(self._spool.iterdir())
            except OSError:
                entries = []
            for entry in entries:
                if entry.name not in owned and _FOLDER_RE.match(entry.name) and not entry.is_symlink() \
                        and entry.is_dir():
                    if _delete(entry, 1):
                        self._orphans.discard(entry.name)
                    else:
                        self._orphans.add(entry.name)
            self._orphans &= {e.name for e in entries}

    def maintain(self, now: Optional[float] = None) -> None:
        """Setup's own once-a-second tick: ownership stays correct when no page is polling. Every tick asks each
        running worker whether it exited (which also repeats a wanted stop), so a job whose observer thread could
        not start is still released. At most every ``MAINTAIN_DELETE_S`` it retries deletes that failed (a job's
        folder, or a crash's leftover). Never called with ``_lock`` held: it takes it, and ``_exited`` does too."""
        self._poll_children()
        now = time.monotonic() if now is None else now
        if now < self._next_delete_try or not self.cleanup_pending():
            return
        self._next_delete_try = now + MAINTAIN_DELETE_S
        self.sweep()

    def cleanup_pending(self) -> bool:
        """Whether a delete was tried and failed. A delete still in progress does not count."""
        with self._lock:
            return bool(self._orphans) or any(j.delete_failed for j in self._jobs.values())

    # -- the page's view ------------------------------------------------------------------------
    def status(self, job_id: str) -> Optional[dict]:
        self._poll_children()
        if self.cleanup_pending():
            self.sweep()
        pending = self.cleanup_pending()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            settled = not (job.writing or job.running) and (job.cleaned or job.delete_failed)
            payload = {"job": job.id, "state": job.state, "progress": round(job.progress, 3),
                       "language": job.detected, "error": job.error, "engine": job.engine, "model": job.model,
                       "part": job.part, "parts": job.parts, "settled": settled, "cleanup_pending": pending,
                       "retry_in": job.retry_in}
            if job.state == "done":
                payload["duration"] = job.duration
                payload["partial"] = job.partial
                payload["timing"] = job.timing
                payload["cues"] = cues_to_dicts(job.cues)
                payload["text"] = job.text
                payload["files"] = _files(job.cues, job.text)
            elif job.state == "error":
                if job.retry_after is not None:
                    payload["retry_after"] = job.retry_after
                if job.cues:  # the parts that finished before the engine stopped
                    payload["partial_cues"] = cues_to_dicts(job.cues)
                    payload["partial_files"] = _files(job.cues, "")
                elif job.partial_text.strip():  # the same, from an engine that gave no timings
                    payload["partial_text"] = True
                    payload["partial_files"] = _files([], job.partial_text)
            return payload

    def job_for_upload(self, upload_id: str) -> str:
        """The id of the job the page's upload id belongs to, or "". For a page that lost the answer to its upload."""
        upload_id = upload_id if UPLOAD_ID_RE.match(upload_id or "") else ""
        with self._lock:
            job = self._find("", upload_id) if upload_id else None
            return job.id if job is not None else ""

    def active_target(self) -> Optional[tuple]:
        """``(engine, model)`` of the job that holds the slot, or None. That includes a cancelled job whose
        worker has not exited yet. Deleting that model must wait (the shared ``leases`` enforce it)."""
        self._poll_children()
        with self._lock:
            job = self._slot
            return (job.engine, job.model) if job is not None and self._holds(job) else None

    def acknowledge(self, job_id: str) -> None:
        """The page has shown this job's result; it may be dropped when the next upload arrives."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.state in TERMINAL:
                job.delivered = True

    def _find(self, job_id: str, upload_id: str) -> Optional[Job]:
        job = self._jobs.get(job_id) if job_id else None
        if job is None and upload_id and UPLOAD_ID_RE.match(upload_id):
            job = next((j for j in self._jobs.values() if j.upload_id == upload_id), None)
        return job

    def cancel(self, job_id: str = "", upload_id: str = "") -> Optional[str]:
        """Stop a job named by its id or by the page's upload id, and return that job's id. An upload
        id with no job yet is remembered, so the upload is refused when it arrives; that returns "".
        Nothing to cancel returns None. One lock covers the lookup and the cancel."""
        upload_id = upload_id if UPLOAD_ID_RE.match(upload_id or "") else ""
        with self._lock:
            job = self._find(job_id, upload_id)
            if job is None:
                if not upload_id:
                    return None
                self._forget_old_cancels()
                if len(self._early_cancels) >= EARLY_CANCEL_MAX:
                    self._early_cancels.pop(min(self._early_cancels, key=self._early_cancels.get))
                self._early_cancels[upload_id] = time.monotonic()
                return ""
            if job.state in ACTIVE:
                job.state = "cancelled"
            job.cues = []
            child = job.child if job.running else None
        if child is not None:
            child.stop()  # one round now; the observer and every poll keep asking until the exit is seen
            child.poll()
            child.wait_observed(2 * STOP_WAIT_S + 1.0)  # released only by ``_exited``, once the worker is gone
        else:
            self._settle(job)  # a writer still open settles it itself when it closes
        return job.id

    def is_cancelled(self, job: Job) -> bool:
        with self._lock:
            return job.state == "cancelled"

    def shutdown(self, final: bool = False) -> None:
        """Refuse new uploads, cancel everything, stop workers, and delete what can be deleted.

        ``final`` runs after the server's request threads have ended: no writer is left then, so every
        job's folder is deleted, even one whose handler stopped before ``start``.
        """
        with self._lock:
            self._closed = True
            jobs = list(self._jobs.values())
            if final:
                for job in jobs:
                    job.writing = False
            for job in jobs:
                if job.state in ACTIVE:
                    job.state = "cancelled"
            children = [j.child for j in jobs if j.running and j.child is not None]
        for child in children:
            child.stop()
        deadline = time.monotonic() + STOP_WAIT_S
        while time.monotonic() < deadline:
            for child in children:
                child.poll()
            with self._lock:
                if not any(j.running for j in jobs):
                    break
            time.sleep(0.02)
        with self._lock:
            loose = [j for j in jobs if not (j.cleaned or j.writing or j.running)]
        for job in loose:
            self._settle(job)
        self.sweep()

    def _forget_old_results(self) -> None:
        """Drop finished jobs whose result was read, or waited too long. Called with the lock held."""
        now = time.monotonic()
        done = [j for j in self._jobs.values() if j.cleaned and j.state in TERMINAL]
        for job in done:
            if job.finished_at is None:
                job.finished_at = now
        keep = sorted((j for j in done if not j.delivered and now - j.finished_at <= RESULT_KEEP_S),
                      key=lambda j: j.finished_at)[-RESULT_KEEP_MAX:]
        for job in done:
            if job not in keep:
                self._jobs.pop(job.id, None)

    def _forget_old_cancels(self) -> None:
        now = time.monotonic()
        for key, when in list(self._early_cancels.items()):
            if now - when > EARLY_CANCEL_KEEP_S:
                del self._early_cancels[key]


def _files(cues, text: str) -> dict:
    """The download files. A text-only result has no times, so only its text file exists."""
    if text:
        return {"srt": "", "vtt": "", "txt": text.strip() + "\n"}
    return {"srt": format_srt(cues), "vtt": format_vtt(cues), "txt": format_txt(cues)}


def _label(value, fallback: str) -> str:
    return value if isinstance(value, str) and _LABEL_RE.match(value) else fallback


def _count(value) -> int:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10000 else 0


def _delete(folder: Path, tries: int) -> bool:
    for attempt in range(tries):
        try:
            shutil.rmtree(folder)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt + 1 < tries:
                time.sleep(DELETE_PAUSE_S)
    return False


def _fraction(value) -> float:
    return min(1.0, max(0.0, _number(value)))


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if value == value else 0.0
