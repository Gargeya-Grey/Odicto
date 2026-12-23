import contextlib
import gc
import os

# numpy's bundled OpenBLAS sizes one worker and one large memory pool per CPU
# thread when it is imported: about 480 MB of committed memory and 15 idle
# threads on a 16-thread machine. Odicto does no large matrix work (Whisper
# decodes in ctranslate2, which has its own pool), so one BLAS thread costs no
# speed. This must run before anything imports numpy; setdefault keeps an
# explicit value from the environment.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

# A parent Odicto that used only the cloud backup Whisper turned MKL's buffer cache off
# and marked it (transcriber._backup_only_mkl_settings). This process may use Whisper as
# its main engine, so drop a marked value before ctranslate2 can load; a value the user
# set has no marker and stays.
if os.environ.pop("ODICTO_SET_MKL_DISABLE_FAST_MM", None) is not None:
    os.environ.pop("MKL_DISABLE_FAST_MM", None)

import collections
import json
import queue
from paths import ROOT, DATA_ROOT
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from typing import Optional, TextIO

import session_log
from session_log import LogLock


_LOG_MAX_BYTES = 1_000_000
_LOG_KEEP_BYTES = 256_000


class _TimestampWriter:
    """Prefix each log line with a local timestamp (pythonw has no console)."""

    def __init__(self, raw: TextIO, lock: Optional[LogLock] = None) -> None:
        self._raw = raw
        self._at_bol = True
        self._lock = lock if lock is not None else contextlib.nullcontext()

    def write(self, s: str) -> int:
        if not s:
            return 0
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        out = []
        for line in s.splitlines(keepends=True):
            if self._at_bol and line not in ("\n", "\r\n"):
                out.append(f"{stamp} {line}")
            else:
                out.append(line)
            self._at_bol = line.endswith("\n")
        with self._lock:
            self._raw.write("".join(out))
        return len(s)

    def flush(self) -> None:
        try:
            with self._lock:
                self._raw.flush()
        except Exception:
            pass

    def fileno(self) -> int:
        return self._raw.fileno()

    def reconfigure(self, **kwargs) -> None:  # type: ignore[no-untyped-def]
        reconf = getattr(self._raw, "reconfigure", None)
        if reconf is not None:
            reconf(**kwargs)


def _session_log_path() -> str:
    return os.path.join(str(DATA_ROOT), "dictation.log")


_LOG_LOCK: Optional[LogLock] = None  # set when this process attaches dictation.log


def _trim_log(path: str) -> None:
    """Keep dictation.log from growing without bound across logins.

    Runs under the log lock that every writer holds, so no other process can append between
    the read of the tail and the rewrite (session_log.LogLock). Without that lock it skips;
    a later start trims.
    """
    try:
        held = (_LOG_LOCK.hold(session_log.TRIM_WAIT_SECONDS) if _LOG_LOCK is not None
                else contextlib.nullcontext())
        with held as lock:
            if lock is not None and not lock.held:
                return
            if not os.path.exists(path) or os.path.getsize(path) <= _LOG_MAX_BYTES:
                return
            with open(path, "rb") as f:
                f.seek(max(0, os.path.getsize(path) - _LOG_KEEP_BYTES))
                tail = f.read()
            nl = tail.find(b"\n")
            if nl >= 0:
                tail = tail[nl + 1 :]
            with open(path, "wb") as f:
                f.write(tail)
    except Exception:
        pass


def _stdout_is_discarded() -> bool:
    """True when this process has no console to write to.

    pythonw starts with stdout is None. Setup's spawn_detached instead points
    stdout/stderr at NUL, which is not None — so a naive None-check would skip
    dictation.log and swallow every AI error after a setup-page restart.
    """
    if sys.stdout is None:
        return True
    try:
        name = str(getattr(sys.stdout, "name", "") or "").lower()
        if name in ("nul", "/dev/null"):
            return True
    except Exception:
        pass
    return False


_LOG_ATTACHED = False


def _is_managed_owner() -> bool:
    """The installed owner, started by its supervising launcher (managed install).

    Its stdout can be a console nobody sees: the admin task runs PowerShell, then uv,
    then python.exe. Without this the owner kept no log at all, and a startup stall
    left no trace.
    """
    # The launcher's variables alone are not enough: any child or test process inherits them.
    # Only the process odicto.cmd_managed_owner runs main in sets the in-memory mark.
    return bool(session_log.is_managed_owner() and os.environ.get("ODICTO_MANAGED_HOME")
                and os.environ.get("ODICTO_LAUNCH_TOKEN"))


def attach_pythonw_log() -> None:
    """pythonw has no console; append stdout/stderr to dictation.log.

    The managed owner always logs there too (see _is_managed_owner).
    Must run before heavy imports so a PortAudio/Qt/CUDA failure at login is
    still on disk. Append (do not overwrite) so a later restart cannot erase
    the boot crash that just happened.
    """
    if not (_stdout_is_discarded() or _is_managed_owner()):
        return
    global _LOG_ATTACHED, _LOG_LOCK
    try:
        path = _session_log_path()
        # No trim here: a second start reaches this before the instance lock and must not
        # rewrite the running owner's log. The lock holder trims (acquire_single_instance_lock).
        lock = LogLock(path)
        raw = open(path, "a", encoding="utf-8", buffering=1)
        with lock:
            raw.write(
                f"----- session {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} "
                f"pid={os.getpid()} -----\n"
            )
            raw.flush()
        _LOG_LOCK = lock
        wrapped = _TimestampWriter(raw, lock)
        sys.stdout = wrapped  # type: ignore[assignment]
        sys.stderr = wrapped  # type: ignore[assignment]
        _LOG_ATTACHED = True
        session_log.install_safe_excepthooks()
        try:
            import faulthandler

            faulthandler.enable(file=raw, all_threads=True)
        except Exception:
            pass
    except Exception:
        pass


# Redirect before importing sounddevice / Qt / ctranslate2 so login crashes
# land in dictation.log instead of vanishing with pythonw.
attach_pythonw_log()

import numpy as np

import managed_updates
from app_state import AppState
from config import Config, NOTICES, parse_hold_hotkey, normalize_modifier_name, clear_notice, notice as home_notice
from recorder import AudioRecorder, CUE_SECONDS, START_CUE_HZ, play_beep
import shortcuts
from local_live import LocalLiveSession
from transcriber import (
    CLOUD_STT_PROVIDERS,
    CloudSttFailed,
    CloudTranscriber,
    CohereTranscriber,
    GeminiLiveSession,
    GeminiTranscriber,
    WhisperTranscriber,
    build_cloud_transcriber,
    cloud_transcriber_name,
    configured_cloud_stt_fallbacks,
    engine_name,
    has_words,
    transcribe_cloud_with_failover,
    whisper_on_disk,
)
from provider_health import provider_display_name
from refiner import TextRefiner
from speech_recovery import KEEP_SECONDS as SPEECH_KEEP_SECONDS, SpeechKeeper
import voice_detector
from typer import (
    delivery_callback,
    flush_pending_restore,
    get_selected_text,
    paste_text,
)

import platforms
from platforms.base import ShortcutTakenError
from platforms.preflight import environment_problems, macos_microphone_problem
from platforms.polish_field import IneligibleField, focused_polish_field


# Stage workers use the Thread class captured at import. A deadline is only a
# deadline if its worker really runs; a caller that patches threading.Thread
# (tests do, to intercept the pipeline thread) must not turn it into a hang.
_Thread = threading.Thread
# Serialises the "first caller sets _closing" step of _shutdown.
_SHUTDOWN_GUARD = threading.Lock()
# Backoff between failed initialisation attempts; the last value repeats.
_INIT_RETRY_DELAYS_S = (2.0, 5.0, 10.0, 30.0, 60.0)

# Recent dictations live in memory only: never logged, never written to disk.
RECENT_DICTATIONS_MAX = 10
_RECENT_LOCK = threading.Lock()

# Long audio gets a longer speech deadline: 15 s plus 0.25 s per second of audio, at most
# 180 s. It applies only above LONG_AUDIO_S, where it first exceeds the 20 s default, so a
# short STT_DEADLINE_SECONDS still governs short captures.
STT_DEADLINE_BASE_S = 15.0
STT_DEADLINE_PER_AUDIO_S = 0.25
STT_DEADLINE_CAP_S = 180.0
LONG_AUDIO_S = 20.0

# People press stop while the last word still sounds. The recording then waits for its end,
# in steps of 40 ms and half a second at most.
VOICE_END_STEP_S = 0.04
VOICE_END_STEPS = 12

# The HUD pill leaves after 1.5 s at most (indicator._transition_to).
PILL_SECONDS = 1.6

_LIMIT_KINDS = ("rate_limit", "quota")


def audio_duration_seconds(audio) -> float:
    """Seconds of audio in an in-memory capture; 0.0 for a file path or anything else."""
    if isinstance(audio, (str, bytes)) or audio is None:
        return 0.0
    shape = getattr(audio, "shape", None)
    try:
        frames = int(shape[0]) if shape else len(audio)
        rate = float(Config.SAMPLE_RATE) or 16000.0
    except Exception:
        return 0.0
    return max(0.0, frames / rate)


def _keeps_failed_speech() -> bool:
    """Failed cloud speech is kept for a retry, unless local Whisper is the user's own choice and makes the text."""
    return not Config.LOCAL_SPEECH_BACKUP and Config.effective_stt_provider() != "whisper"


def _build_speech_engine(provider: str):
    """The engine for raw dictation and AI mode. Whisper loads its model here, Cohere on ``load``."""
    if provider == "gemini":
        return GeminiTranscriber()
    if provider in ("groq", "openrouter"):
        return CloudTranscriber(provider)
    if provider == "cohere":
        return CohereTranscriber(idle_release=True)
    return WhisperTranscriber(idle_release=True)


def _speech_engine_names() -> dict:
    """Every speech engine as the tray shows it: Setup's name, and a hint for the choice."""
    english = ", English only" if Config.WHISPER_MODEL_SIZE.endswith(".en") else ""
    return {
        "groq": ("Groq Whisper", "very fast"),
        "gemini": ("Gemini Transcribe", "for mixed languages"),
        "openrouter": ("OpenRouter", Config.OPENROUTER_STT_MODEL.rsplit("/", 1)[-1]),
        "cohere": ("Cohere Transcribe 2 Nano", "on this computer, 14 languages"),
        "whisper": ("Whisper", f"on this computer{english}"),
    }


def effective_stt_deadline(audio) -> float:
    """The speech stage deadline for this capture (see STT_DEADLINE_* above).

    Never shorter than STT_DEADLINE_SECONDS; the audio-scaled part stops at 180 s.
    """
    try:
        base = float(Config.STT_DEADLINE_SECONDS)
    except Exception:
        base = 20.0
    duration = audio_duration_seconds(audio)
    if duration <= LONG_AUDIO_S:
        return base
    scaled = STT_DEADLINE_BASE_S + STT_DEADLINE_PER_AUDIO_S * duration
    return max(base, min(STT_DEADLINE_CAP_S, scaled))


def _text_attr(obj, name: str) -> str:
    """A string attribute, or "" (a test double's attribute is not a string)."""
    value = getattr(obj, name, "")
    return value if isinstance(value, str) else ""


# Why the chosen speech provider did not serve. "cooldown": it failed a moment ago and was skipped.
_STT_FAILOVER_REASONS = {"rate_limit": "limit", "quota": "limit", "slow": "slow", "cooldown": "paused"}


def stt_failover_detail(primary: str, used: str, error_kind: Optional[str]) -> str:
    """HUD text for a capture another cloud speech provider served."""
    reason = _STT_FAILOVER_REASONS.get(error_kind, "down")
    return f"{provider_display_name(primary)} {reason} · used {provider_display_name(used)}"


def cloud_stt_failure_notice(error: CloudSttFailed) -> tuple:
    """(notice, detail) when every cloud speech provider failed and local Whisper serves.

    A 5xx or other unclassified failure keeps the quiet fallback it always had.
    """
    err = getattr(error, "provider_error", None)
    kind = getattr(err, "kind", "")
    route = getattr(error, "route", None) or {}
    if kind in _LIMIT_KINDS:
        tried = {a.get("provider") for a in route.get("attempts", ())
                 if isinstance(a, dict) and a.get("error_kind") != "cooldown"}
        primary = route.get("primary") or getattr(error, "provider_name", "")
        if len(tried) <= 1 and primary:
            return "stt_rate_limited", f"{provider_display_name(primary)} limit · local speech"
        return "stt_rate_limited", None
    if kind == "auth":
        return "stt_key_rejected", None
    if kind == "transient" and getattr(err, "status_code", None) is None:
        return "stt_fallback", None  # a timeout or a connection that never answered
    return "", None


def ai_failover_detail(primary: str, used: str, error_kind: str) -> str:
    reason = "limit" if error_kind in _LIMIT_KINDS else "failed"
    return f"{provider_display_name(primary)} {reason} · used {provider_display_name(used)}"


def _shortcut_failure(error: Exception) -> str:
    """One plain sentence on why the shortcuts are not bound."""
    chord = getattr(error, "chord", "")
    if not chord:
        return "Odicto could not set up its shortcuts."
    from indicator import hotkey_label  # lazy: it imports Qt

    if isinstance(error, ShortcutTakenError):
        return f"Another app already uses {hotkey_label(chord)}."
    return f"Odicto could not set up the shortcut {hotkey_label(chord)}."


def ai_failure_reason(kind: str) -> str:
    """The first half of an AI-failure HUD label."""
    if kind in _LIMIT_KINDS:
        return "AI limit hit"
    if kind == "auth":
        return "AI key rejected"
    if kind == "timeout":
        return "AI timed out"
    return "AI failed"


class _Abort(Exception):
    """End the current pipeline cycle without insertion; ``status`` goes to the HUD."""

    def __init__(self, status: Optional[str]) -> None:
        super().__init__(status or "closing")
        self.status = status


class _Stage:
    """One bounded piece of pipeline work on its own daemon thread.

    The pipeline waits on it with a deadline and may abandon it. An abandoned
    stage only stores its late result here; it never inserts text.
    """

    def __init__(self, fn, name: str) -> None:
        self.done = threading.Event()
        self.value = None
        self.error: Optional[BaseException] = None
        _Thread(target=self._run, args=(fn,), daemon=True, name=name).start()

    def _run(self, fn) -> None:
        try:
            self.value = fn()
        except BaseException as e:  # reported by the waiting pipeline
            self.error = e
        finally:
            self.done.set()

    def result(self):
        if self.error is not None:
            raise self.error
        return self.value


class _Cycle:
    """Per-capture processing token: cancel flag, capture quality, early probe."""

    def __init__(self, token: int, gap: bool = False, probe: Optional[_Stage] = None) -> None:
        self.token = token
        self.cancel = threading.Event()
        self.gap = gap
        self.probe = probe
        self.claimed = False
        self.pasting = False
        # A cycle the recovery key started: it pastes kept speech or spoken text.
        self.recovering = False
        self.recovery = None  # the speech_recovery.KeptSpeech it serves, if any
        self.history_epoch = 0  # Clear history bumps _history_epoch and aborts this cycle


# Re-export hotkey helpers so existing callers/tests can import them from main.
side_exclusive_scan_codes = platforms.side_exclusive_scan_codes
is_pressed_exclusive = platforms.is_pressed_exclusive


# ---------------------------------------------------------------------------
# STRICT single-instance lock (layered per platform)
#
# Odicto installs a system-wide keyboard hook with suppression. A second Odicto
# process installing a second hook can double every keystroke system-wide.
# The platform backend owns the actual lock; this module owns the app-level flag.
# Rule: never bind hotkeys unless _INSTANCE_LOCK_HELD is True AND the platform
# backend reports its lock is held.
# ---------------------------------------------------------------------------
_INSTANCE_LOCK_HELD: bool = False
# Exit code when another owner holds a lock (this install or another one in the session). The
# managed updater reads it as "busy", not as a broken release (tools/distribution/manager.py).
EXIT_ANOTHER_OWNER = 75
_LOCK_REFUSED: bool = False


def _install_root() -> str:
    from platforms import base

    return base.install_root()


def _mutex_name_for_install() -> str:
    """Canonical install-scoped name (Windows mutex convention; kept for tests/logs)."""
    from platforms import base

    return f"Global\\Odicto_SingleInstance_{base.install_digest()}"


def acquire_single_instance_lock(timeout_ms: int = 8000) -> bool:
    """Take exclusive ownership of this install. False ⇒ must not bind keyboard hooks."""
    global _INSTANCE_LOCK_HELD, _LOCK_REFUSED

    if not platforms.acquire_lock(timeout_ms):
        # Only a lock another copy holds is "busy" (exit 75); an error is a failed start.
        _LOCK_REFUSED = platforms.lock_refusal() == "busy"
        if not _LOCK_REFUSED:
            print("!!! FATAL: Could not create the Odicto single-instance lock (see the warning "
                  "above). No other copy holds it; Odicto did not start.", flush=True)
            _INSTANCE_LOCK_HELD = False
            return False
        print(
            "!!! FATAL: Could not acquire Odicto single-instance lock.\n"
            "    Two copies would stack system-wide keyboard hooks and double every\n"
            "    typed character (even when not dictating). Another copy may be running\n"
            "    from this folder or from another install. Stop all instances,\n"
            "    then start only once.",
            flush=True,
        )
        _INSTANCE_LOCK_HELD = False
        return False

    _INSTANCE_LOCK_HELD = True
    if _LOG_ATTACHED:
        _trim_log(_session_log_path())  # only the owner rewrites the shared log
    print(
        f"Single-instance lock acquired (backend={platforms.hotkey_backend_name()}).",
        flush=True,
    )
    return True


def release_single_instance_lock() -> None:
    """Release the platform lock + drop all keyboard hooks."""
    global _INSTANCE_LOCK_HELD
    platforms.release_lock()
    _INSTANCE_LOCK_HELD = False


def use_the_session_hook_lock(environment=os.environ) -> None:
    """A real owner locks against every copy in the session. ODICTO_HOOK_LOCK_SCOPE isolates
    tests from each other; an owner that inherited it (a launch from a test shell) would lock
    against tests only and could hook beside the real owner, so the owner drops it first."""
    environment.pop("ODICTO_HOOK_LOCK_SCOPE", None)


def claim_install(pid_file: str) -> bool:
    """Leave a live owner alone; sweep orphans only under exclusive ownership."""
    if not acquire_single_instance_lock():
        return False
    try:
        from migration_guard import check_source
        check_source(ROOT)
    except RuntimeError as error:
        print(str(error), file=sys.stderr, flush=True)
        release_single_instance_lock()
        return False
    platforms.kill_other_odicto_processes(pid_file)
    # Owner only: stay resident and off efficiency cores so a hotkey after hours idle is instant.
    notes = platforms.keep_responsive()
    if notes:
        print("Responsiveness: " + "; ".join(notes) + ".", flush=True)
    return True


def ensure_can_bind_hotkeys() -> None:
    """Final gate immediately before installing hooks — raises if not exclusive owner."""
    if not _INSTANCE_LOCK_HELD or not platforms.lock_is_held():
        raise RuntimeError(
            "Refusing keyboard.hook_key: single-instance lock not held. "
            "Duplicate hooks double every keystroke system-wide."
        )


class DictationApp:
    # Longest wait for an in-flight insertion (and clipboard flush) at shutdown.
    _SHUTDOWN_LOCK_TIMEOUT_S: float = 3.0

    def __init__(self, *, runtime: bool = False) -> None:
        """Initializes the background dictation app, setting up state and loading model instances."""
        print("==================================================")
        print("              Initializing Odicto               ")
        print("==================================================")
        try:
            rev = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5,
                cwd=str(ROOT),
            ).stdout.strip()
            if rev:
                print(f"Code version: git {rev}")
        except Exception:
            pass
        try:
            from version import app_version

            print(f"Odicto {app_version()}")
        except Exception:
            pass
        try:
            print(
                f"Resolved: provider={Config.LLM_PROVIDER} "
                f"model={Config.effective_llm_model()} "
                f"effort={Config.effective_reasoning_effort() or '(default)'} "
                f"prompt={Config.prompt_source_label()}"
            )
        except Exception as e:
            print(f"Warning: could not resolve config at boot: {e}")

        self.temp_dir: str = tempfile.gettempdir()
        self.audio_filepath: str = os.path.join(
            self.temp_dir, "dictation_recording.wav"
        )
        self.pid_file = os.path.join(
            str(DATA_ROOT), "dictation.pid"
        )

        self.state: AppState = AppState.IDLE
        self.state_lock: threading.Lock = threading.Lock()
        self.last_status: Optional[str] = None
        self._last_cycle_end: float = 0.0
        self._record_started_at: float = 0.0
        self.use_llm: bool = False
        self.ready: bool = False
        self._runtime_enabled = runtime
        self._closing = threading.Event()
        self._health_wakeup = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._init_lock = threading.Lock()

        # Hold-to-talk chord bookkeeping (set during hotkey bind).
        # Dictation chord (HOTKEY) and optional AI chord (AI_HOTKEY) share one primary key.
        self._hotkey_modifiers: tuple = ()
        self._ai_hotkey_modifiers: tuple = ()
        self._hotkey_primary: str = ""
        self._hotkey_physically_held: bool = False
        # Modifiers physically held at the moment the primary key went down, so the
        # mode decision is stable for the whole capture (releases mid-hold don't
        # flip it). Raw chord modifiers are stored so legacy AI_MODIFIER probing
        # can be re-checked against the held set.
        self._pressed_mods_at_press: tuple = ()
        # Per-capture override: True → force AI mode, False → force raw dictation,
        # None → decided by chord at press time.
        self._capture_mode_override: Optional[bool] = None
        # F6 (CTRL_KEEP_CONTEXT_KEYS): opt-in multi-turn memory for this capture.
        self._keep_history: bool = False

        # F7 (LIVE_HOTKEY): tap-to-talk. Distinct from hold-to-talk chords.
        self.live_active: bool = False
        self._live_session: Optional[GeminiLiveSession] = None
        self._live_key_held: bool = False
        self._live_committed: str = ""
        self.live_preview: str = ""
        # True from the frame the paste key is sent until the cycle ends; the HUD
        # shows Done then while the clipboard restore wait still runs.
        self.paste_delivered: bool = False
        self._speech_backends = {}
        self._live_build = threading.Lock()
        # The tray's speech engine switch: one at a time, and the last click wins.
        self._engine_switch = threading.Lock()
        self._wanted_engine: str = ""
        self._live_epoch: int = 0

        # Processing cycle (cancel / deadline token) and capture bookkeeping.
        self._cycle: Optional[_Cycle] = None
        self._cycle_seq: int = 0
        self._capture_seq: int = 0
        self._early_probe: Optional[_Stage] = None
        # Init/preflight error code shown by the HUD (see indicator.INIT_REASON_LABELS).
        self.status_detail: Optional[str] = None
        # Provider-specific HUD text for the current notice ("Groq limit · used Gemini").
        self.last_notice_detail: Optional[str] = None
        # The last RECENT_DICTATIONS_MAX insertions, newest first. RAM only (see _recent).
        self._recent_dictations: collections.deque = collections.deque(
            maxlen=RECENT_DICTATIONS_MAX)
        # Captures no speech service could transcribe yet. RAM only (speech_recovery).
        self._speech_keeper = SpeechKeeper()
        self._speech_seq: int = 0  # shared monotonic order across spoken entries and kept audio
        self._history_epoch: int = 0  # incremented by Clear history to cancel in-flight recovery
        self.recover_hotkey = ""  # the recovery shortcut that bound; the HUD names only this one
        self._preflight_error: Optional[str] = None
        self._hooks_bound: bool = False
        # What start-up is doing now (mic|speech|ai|hotkeys) and why the last attempt
        # failed. Published in the heartbeat so a launcher can tell a wait from a fault.
        self._init_stage: Optional[str] = None
        self._init_reason: Optional[str] = None

        self.ollama_process = None
        self.recorder: Optional[AudioRecorder] = None
        self.transcriber = None
        self.refiner: Optional[TextRefiner] = None
        self.indicator = None

        # Instantiate indicator immediately so BOOTING UI appears while models load.
        if Config.SHOW_VISUAL_INDICATOR:
            try:
                from indicator import DictationIndicator

                self.indicator = DictationIndicator(self)
                print(
                    f"HUD enabled (python={sys.executable})",
                    flush=True,
                )
            except Exception as e:
                print(f"!!! Failed to start visual indicator: {e}", file=sys.stderr)
                self.indicator = None
        else:
            print("HUD disabled (SHOW_VISUAL_INDICATOR=false)")

        if runtime:
            self._start_hotkey_worker()
        threading.Thread(
            target=self.initialize_app, daemon=True, name="dictation-init"
        ).start()
        if runtime:
            threading.Thread(target=self._monitor_runtime, daemon=True,
                             name="odicto-runtime-health").start()

    def _monitor_runtime(self) -> None:
        """Publish only lifecycle metadata; never audio, transcripts or credentials."""
        if not getattr(self, "_runtime_enabled", False) or not platforms.lock_is_held():
            return  # test instances and nonowners must never overwrite runtime evidence
        path = os.path.join(str(DATA_ROOT), "dictation-health.json")
        temporary = path + f".{os.getpid()}.tmp"
        managed = os.environ.get("ODICTO_MANAGED_HOME")
        updates = managed_updates.Watch(managed) if managed else None
        while not self._closing.is_set():
            self._health_wakeup.clear()
            try:
                if updates:
                    self._tell_update(updates.tick())
            except Exception:
                pass  # updating must not break dictation
            try:
                microphone = self.recorder.health_snapshot() if self.recorder else None
                ready = (self.ready and microphone is not None and not microphone["closed"]
                         and microphone["callback_count"] > 0 and microphone["callback_age_s"] <= 3)
                snapshot = {"pid": os.getpid(), "updated_at": time.time(),
                            "launch_token": os.environ.get("ODICTO_LAUNCH_TOKEN", ""),
                            "mac_app": os.environ.get("ODICTO_MAC_APP", ""),
                            "code_root": str(ROOT),
                            "ready": ready, "state": self.state.name,
                            "status": self.last_status,
                            "initialized": bool(self.ready),
                            "init": self._init_snapshot(),
                            "notices": NOTICES,
                            "microphone": microphone}
                with open(temporary, "w", encoding="utf-8") as f:
                    json.dump(snapshot, f)
                os.replace(temporary, path)
                if self.ready and self.state == AppState.IDLE and isinstance(self.transcriber, WhisperTranscriber):
                    self.transcriber.release_if_idle()
            except Exception:
                pass  # diagnostics must not break dictation
            self._health_wakeup.wait(2.0)
        try:
            os.remove(temporary)
        except OSError:
            pass

    def _tell_update(self, news: str | None) -> None:
        """Say that an install did not work: on Setup's Home and as a tray message."""
        if not news:
            return
        home_notice("update", news, "updates")
        if self.indicator is not None:
            self.indicator.show_news(news)

    def _init_snapshot(self) -> dict:
        """The start-up stage and the last failed reason, for the heartbeat.

        A model that is not in the local cache shows as ``speech-download``: the speech
        step is then a long download, not a fault. Never raises.
        """
        stage = getattr(self, "_init_stage", None)
        try:
            import transcriber
            if stage == "speech" and transcriber.model_download_pending():
                stage = "speech-download"
        except Exception:
            pass  # diagnostics must not break dictation
        snapshot = {"stage": stage, "reason": getattr(self, "_init_reason", None)}
        if snapshot["reason"] == "hotkeys" and getattr(self, "_init_detail", ""):
            snapshot["detail"] = self._init_detail  # one plain sentence, for Home
        return snapshot

    # ------------------------------------------------------------------ UI push
    def _start_hotkey_worker(self) -> None:
        self._hotkey_actions = queue.SimpleQueue()
        self._hotkey_worker = threading.Thread(target=self._run_hotkey_actions,
                                               daemon=True, name="odicto-hotkey-actions")
        self._hotkey_worker.start()

    def _run_hotkey_actions(self) -> None:
        while True:
            action = self._hotkey_actions.get()
            if action is None or self._closing.is_set():
                return
            try:
                self._execute_hotkey_action(*action)
            except Exception as error:
                from http_clients import error_summary
                print(f"Hotkey action failed: {error_summary(error)}", file=sys.stderr)

    def _dispatch_hotkey(self, kind, snapshot=(), use_llm=None) -> None:
        if getattr(self, "_closing", None) is not None and self._closing.is_set():
            return
        action = (kind, snapshot, use_llm)
        if getattr(self, "_runtime_enabled", False):
            self._hotkey_actions.put(action)
        else:
            self._execute_hotkey_action(*action)

    def _execute_hotkey_action(self, kind, snapshot, use_llm) -> None:
        if kind == "primary":
            self._pressed_mods_at_press = snapshot
            if Config.HOTKEY_TOGGLE and self.state == AppState.RECORDING and not self.live_active:
                self.on_release()
            else:
                self.on_press(use_llm=use_llm)
        elif kind == "release":
            self.on_release()
        elif kind == "live":
            self.on_live_toggle()
        elif kind == "polish":
            self._start_polish_selection()
        elif kind == "recover":
            self._recover_speech()
        elif kind == "reset":
            self._reset_context_via_hotkey()
        elif kind == "cancel":
            self._cancel_processing()
        elif kind == "limit":
            # Same stop-and-process path as a second chord / F7 tap, but only
            # for the capture that reached the limit.
            if snapshot != self._capture_seq or self.state != AppState.RECORDING:
                return
            if self.live_active:
                self.on_live_toggle()
            else:
                self.on_release()

    def _on_recording_limit(self) -> None:
        """Recorder callback (own daemon thread): stop through the ordered worker."""
        print(f"Recording limit reached ({Config.MAX_RECORDING_SECONDS} s)", flush=True)
        self._dispatch_hotkey("limit", self._capture_seq)

    def _cancel_processing(self) -> None:
        """CANCEL_HOTKEY: abandon the current PROCESSING cycle; no insertion."""
        with self.state_lock:
            cycle = self._cycle
            if self.state != AppState.PROCESSING or cycle is None or cycle.pasting:
                return
            cycle.cancel.set()
        print(">>> Cancel requested; nothing will be inserted.", flush=True)

    def _notify_ui(self) -> None:
        """Push current state to the indicator on the Qt UI thread (non-blocking)."""
        indicator = self.indicator
        if indicator is None:
            return
        try:
            indicator.notify_state_changed()
        except Exception:
            pass

    def _on_live_interim(self, text: str, epoch: Optional[int] = None) -> None:
        with self.state_lock:
            if not self.live_active or (epoch is not None and epoch != self._live_epoch):
                return
            self.live_preview = f"{self._live_committed} {(text or '').strip()}".strip()
        self._notify_ui()

    def _on_live_final(self, text: str, epoch: Optional[int] = None) -> None:
        with self.state_lock:
            if not self.live_active or (epoch is not None and epoch != self._live_epoch):
                return
            piece = (text or "").strip()
            if not piece:
                return
            self._live_committed = f"{self._live_committed} {piece}".strip()
            self.live_preview = self._live_committed
        self._notify_ui()

    def _on_live_error(self, rejected: bool, epoch: Optional[int] = None) -> None:
        """The Live call failed while recording: say so now. Capture goes on for batch STT."""
        with self.state_lock:
            if not self.live_active or (epoch is not None and epoch != self._live_epoch):
                return
            self.last_status = "live_key_rejected" if rejected else "live_unavailable"
        self._notify_ui()

    def _live_backend(self, provider: Optional[str] = None):
        """Return (and cache) the transcriber object for F7 batch fallback.

        Whisper can download its model here. A retry waits for that one instead of starting another.
        """
        provider = provider or Config.effective_live_stt_provider()
        if provider == Config.effective_stt_provider():
            return self.transcriber
        with self._live_build:
            backend = self._speech_backends.get(provider)
            if backend is None:
                backend = (GeminiTranscriber() if provider == "gemini" else
                           CloudTranscriber(provider) if provider in ("groq", "openrouter") else
                           CohereTranscriber(idle_release=True) if provider == "cohere" else
                           WhisperTranscriber())
                self._speech_backends[provider] = backend
            return backend

    def _live_transcribe(self, audio, allow_local_fallback: bool = True) -> str:
        return self._live_backend().transcribe(
            audio, allow_local_fallback=allow_local_fallback)

    def _speech_backend(self, live: bool):
        """The transcriber object that served this capture (for local fallback)."""
        if live:
            provider = Config.effective_live_stt_provider()
            if provider != Config.effective_stt_provider():
                return self._speech_backends.get(provider)
        return self.transcriber

    # ------------------------------------------------------ speech engine switch
    def speech_engines(self) -> list:
        """The engines that can make the next text, for the tray. Empty while Odicto starts."""
        if not self.ready:
            return []
        running = engine_name(self.transcriber)
        return [{"id": provider, "label": f"{name}  ·  {hint}", "running": provider == running}
                for provider, (name, hint) in _speech_engine_names().items()
                if provider == running or (whisper_on_disk(Config.WHISPER_MODEL_SIZE) if provider == "whisper"
                                           else Config.stt_has_credentials(provider))]

    def use_speech_engine(self, provider: str) -> None:
        """Tray: ``provider`` makes the text from the next dictation on, and after a restart too."""
        self._wanted_engine = provider
        threading.Thread(target=self._switch_engine, args=(provider,), daemon=True,
                         name="odicto-engine-switch").start()

    def _switch_engine(self, provider: str) -> None:
        """The old engine serves until the new one is loaded and no dictation runs. It stays when that fails."""
        name = _speech_engine_names()[provider][0].split()[0]
        with self._engine_switch:
            if self._wanted_engine != provider:
                return  # a later click
            if engine_name(self.transcriber) == provider:
                Config.STT_PROVIDER = provider  # Whisper can stand in for an engine that cannot run
                self._save_speech_engine(provider, name)
                return
            if provider not in CLOUD_STT_PROVIDERS:
                self._show_idle_status("engine_loading", f"Loading {name}")
            try:
                engine = _build_speech_engine(provider)
                if provider == "cohere":
                    engine.load()
            except Exception as error:
                from http_clients import error_summary
                print(f"!!! {name} did not start: {error_summary(error)}", file=sys.stderr, flush=True)
                self._show_idle_status("engine_failed", f"{name} did not start")
                return
            unused = [engine]
            while self._wanted_engine == provider and not self._closing.is_set():
                with self.state_lock:
                    if self.state == AppState.IDLE:
                        unused = [self.transcriber, self._speech_backends.pop(provider, None)]
                        self.transcriber, Config.STT_PROVIDER = engine, provider
                        break
                self._closing.wait(0.1)
            if self.transcriber is engine:
                self._save_speech_engine(provider, name)
            for old in unused:
                release = getattr(old, "release", None)
                if callable(release):
                    release()  # a local model: about 2 GB for Cohere
            gc.collect()

    def _save_speech_engine(self, provider: str, name: str) -> None:
        """Keep the tray's choice for the next start, and say which engine works now."""
        from setup_web import set_env_key

        said = f"Speech · {name}"
        try:
            set_env_key("STT_PROVIDER", provider)
        except Exception as error:
            print(f"!!! The speech engine is not saved: {type(error).__name__}", file=sys.stderr, flush=True)
            said = f"{name} · not saved"
        print(f"Speech engine: {provider} (chosen in the tray)", flush=True)
        # A dictation that ended just now has its own words on the pill first.
        self._closing.wait(max(0.0, self._last_cycle_end + PILL_SECONDS - time.monotonic()))
        self._show_idle_status("engine_switched", said)

    def _transcribe_for_pipeline(self, audio, use_llm: bool,
                                 allow_local_fallback: bool = True) -> str:
        """Raw dictation and AI mode share the selected speech provider and model.

        ``use_llm`` only decides whether the transcript is then sent to the
        assistant. It does not switch the speech engine.
        """
        del use_llm
        return self.transcriber.transcribe(audio, allow_local_fallback=allow_local_fallback)

    def _set_state(self, new_state: AppState) -> None:
        """Update app state and immediately notify the indicator, and Setup through the heartbeat."""
        self.state = new_state
        self._notify_ui()
        wakeup = getattr(self, "_health_wakeup", None)
        if wakeup is not None:
            wakeup.set()

    # ------------------------------------------------------------------ boot
    def initialize_app(self) -> None:
        """Runs the slow model loading and server initialization in a background thread.

        Single-flight: a second caller (tests call it directly while the
        dictation-init thread also runs) waits for the first and then only
        re-checks the finished state. Two concurrent runs would race on the
        check-then-assign of recorder/transcriber/refiner and could swap in a
        second instance after the first one was already handed out.
        """
        init_lock = self.__dict__.setdefault("_init_lock", threading.Lock())
        with init_lock:
            if self.ready:
                return  # the other caller already finished initialisation
            self._initialize_app_once()

    def _initialize_app_once(self) -> None:
        # STRICT: never install keyboard hooks without exclusive single-instance ownership.
        # __main__ acquires first; unit tests call initialize_app() directly so we
        # acquire here only if the lock is not already held (never double-wait).
        if not _INSTANCE_LOCK_HELD:
            if not claim_install(self.pid_file):
                print(
                    "!!! FATAL: single-instance lock not held — refusing init/hooks.",
                    file=sys.stderr,
                    flush=True,
                )
                self.last_status = "error"
                self._notify_ui()
                return
        else:
            # __main__ already killed orphans + acquired the lock before constructing
            # this app, so there is nothing left to clean up here.
            pass

        try:
            if self._runtime_enabled and platforms.lock_is_held():
                with open(self.pid_file, "w") as f:
                    f.write(str(os.getpid()))
        except Exception as e:
            print(f"Warning: Could not write PID file: {e}")

        self._report_environment()

        # Retry the failed steps with backoff until ready or shutdown. A failed
        # start must not leave a lock-holding process with no hooks and no retry.
        attempt = 0
        while True:
            reason = self._init_attempt()
            self._init_reason = reason if reason != "closing" else None
            if reason is None:
                wakeup = getattr(self, "_health_wakeup", None)
                if wakeup is not None:
                    wakeup.set()
                break
            if reason == "closing" or self._closing.is_set():
                return
            delay = _INIT_RETRY_DELAYS_S[min(attempt, len(_INIT_RETRY_DELAYS_S) - 1)]
            attempt += 1
            self.status_detail = self._preflight_error or reason
            self.last_status = "init_error"
            self._notify_ui()
            print(
                f"!!! Not ready ({reason}); retry {attempt} in {delay:.0f} s",
                file=sys.stderr,
                flush=True,
            )
            if self._closing.wait(delay):
                return

        self.status_detail = None
        self.last_status = None
        if self.indicator is not None:
            try:
                if self._preflight_error:
                    # Hotkeys bound, but the OS may still block them: say why once.
                    self.status_detail = self._preflight_error
                    self.last_status = "preflight"
                    self.indicator.notify_state_changed()
                else:
                    # Fade out the boot HUD; thread-safe via Qt signals inside hide_indicator path
                    self.indicator.notify_state_changed()
                    # Explicit hide once ready (idle, no last_status → hidden)
                    self.indicator.hide_indicator()
            except Exception:
                pass

        print("--------------------------------------------------")
        print(f"Application ready! Global Hotkey: '{Config.HOTKEY}'")
        stt_name = Config.stt_model_label()
        mode_name = Config.gemini_transcribe_mode()
        chord_verb = "Tap" if Config.HOTKEY_TOGGLE else "Hold"
        chord_how = (
            "tap again to stop"
            if Config.HOTKEY_TOGGLE
            else "release to stop"
        )
        print(
            f"  - {chord_verb} '{Config.HOTKEY}': RECORD and paste transcript "
            f"({stt_name}, {mode_name}; {chord_how})."
        )
        if Config.AI_HOTKEY:
            print(
                f"  - {chord_verb} '{Config.AI_HOTKEY}': RECORD and paste a fresh AI reply "
                f"({stt_name}, then LLM; no previous conversation; {chord_how})."
            )
        elif Config.AI_MODIFIER:
            print(
                f"  - {chord_verb} '{Config.HOTKEY}+{Config.AI_MODIFIER}': "
                "RECORD and paste a fresh AI reply "
                f"({stt_name}, then LLM; no previous conversation; {chord_how})."
            )
        keep_keys = ", ".join(k for k in Config.CTRL_KEEP_CONTEXT_KEYS if k)
        if keep_keys:
            print(
                f"  - Hold {keep_keys.upper()} + '{Config.HOTKEY}' (or the AI chord): "
                "same AI reply, but keep / continue conversation memory."
            )
        if Config.LIVE_HOTKEY:
            live_provider = Config.effective_live_stt_provider()
            live_stt_name = (
                Config.GEMINI_TRANSCRIBE_LIVE_MODEL
                if live_provider == "gemini"
                else Config.stt_model_label(live_provider)
            )
            print(
                f"  - Tap '{Config.LIVE_HOTKEY}': start live dictation; tap again to "
                f"stop and paste ({live_stt_name})."
            )
        print("Press Ctrl+C in this terminal window to terminate.")
        print("==================================================")
        # Dictation is ready. Only now the AI service, which can be slow or fail.
        self._prepare_ai()
        if getattr(self, "_runtime_enabled", False) and self.refiner is not None:
            self.refiner.warm_deferred_client()

    def _prepare_ai(self) -> None:
        """Build the AI engine when it is missing. Never raises; Home says why AI answers are off.

        Asked once after the start, then once for each Ask AI or polish that finds no engine.
        """
        with self.__dict__.setdefault("_ai_lock", threading.Lock()):
            if self.refiner is not None or self._closing.is_set():
                return
            if Config.LLM_PROVIDER == "ollama" and not self._ensure_ollama_running():
                home_notice("ai", "Odicto could not start Ollama, so Ask AI gives your spoken words for now. "
                                  "Check that Ollama is installed, or choose another service on the AI page.", "ai")
                return
            try:
                refiner = TextRefiner(defer_openai=getattr(self, "_runtime_enabled", False))
                refiner.preload()
            except Exception as e:
                print(f"!!! AI init error: {e}", file=sys.stderr)
                home_notice("ai", "Odicto could not start the AI, so Ask AI gives your spoken words for now. "
                                  "Check the AI page.", "ai")
                return
            self.refiner = refiner
            clear_notice("ai")

    def _report_environment(self) -> None:
        """Print preflight problems and config warnings once; remember the first error."""
        try:
            problems = list(environment_problems() or [])
        except Exception:
            problems = []
        for problem in problems:
            print(f"Preflight {problem.severity}: {problem.message}", flush=True)
            if problem.severity == "error" and self._preflight_error is None:
                self._preflight_error = problem.code
        for warning in list(getattr(Config, "CONFIG_WARNINGS", None) or []):
            print(f"Config warning: {warning}", flush=True)

    def _init_attempt(self) -> Optional[str]:
        """Build whatever is still missing and bind hooks. None means ready.

        Returns a short reason code (indicator.INIT_REASON_LABELS) on failure,
        or "closing" when shutdown began. Every step is idempotent so a retry
        only repeats the steps that failed. The stage is published only while a
        step runs.
        """
        try:
            return self._init_steps()
        finally:
            self._init_stage = None

    def _init_step_done(self, step: str) -> None:
        """A step worked: an older failure of that same step no longer describes start-up."""
        if getattr(self, "_init_reason", None) == step:
            self._init_reason = None

    def _init_steps(self) -> Optional[str]:
        if self.recorder is None:
            self._init_stage = "mic"
            refused = macos_microphone_problem()
            if refused is not None:
                # macOS gives silence then: wait on the microphone, as when none answers.
                print(f"!!! Microphone init error: {refused.message}", file=sys.stderr)
                return "mic"
            try:
                recorder = AudioRecorder(
                    sample_rate=Config.SAMPLE_RATE,
                    channels=Config.CHANNELS,
                    max_seconds=Config.MAX_RECORDING_SECONDS,
                    start_cue_enabled=Config.PLAY_AUDIO_CUES,
                    input_device=Config.AUDIO_INPUT_DEVICE,
                )
                recorder.set_limit_callback(self._on_recording_limit)
            except Exception as e:
                print(f"!!! Microphone init error: {e}", file=sys.stderr)
                return "mic"
            # The first open shows the macOS prompt, and the answer can come during the open.
            refused = macos_microphone_problem()
            if refused is not None:
                try:
                    recorder.close()
                except Exception as e:
                    print(f"!!! Microphone close error: {e}", file=sys.stderr)
                print(f"!!! Microphone init error: {refused.message}", file=sys.stderr)
                return "mic"
            self.recorder = recorder
            self._init_step_done("mic")
        if self.transcriber is None:
            self._init_stage = "speech"
            try:
                self.transcriber = _build_speech_engine(Config.effective_stt_provider())
            except Exception as e:
                print(f"!!! Speech engine init error: {e}", file=sys.stderr)
                return "speech"
            self._init_step_done("speech")

        # Bind global press/release hooks for hold-to-talk (ctrl+grave / ctrl+shift+grave).
        self._init_stage = "hotkeys"
        try:
            with self._lifecycle_lock:
                if self._closing.is_set():
                    self.recorder.close()
                    return "closing"
                if not self._hooks_bound:
                    self._bind_hotkeys()
                    self._hooks_bound = True
                self.ready = True
                self._init_step_done("hotkeys")
        except Exception as e:
            print(f"!!! Failed to bind hotkey '{Config.HOTKEY}': {e}", file=sys.stderr)
            # A partial bind must not survive into the retry (stacked hooks).
            try:
                platforms.unhook_all()
            except Exception:
                pass
            self.recover_hotkey = ""
            self._init_detail = _shortcut_failure(e)
            return "hotkeys"
        return None

    def _prewarm_for_capture(self, use_llm: bool, speech: bool = True) -> None:
        """Wake provider connections while the user speaks. Never blocks or raises.

        ``speech=False`` (F8 polish) warms only the AI connection.
        """
        if speech and getattr(self, "_runtime_enabled", False):
            voice_detector.prewarm()
        targets = [self.transcriber] if speech else []
        if use_llm:
            targets.append(getattr(self, "refiner", None))
        for target in targets:
            prewarm = getattr(target, "prewarm", None)
            if target is None or not callable(prewarm):
                continue
            try:
                prewarm()
            except Exception:
                pass

    def _beep(self, frequency: float, name: str) -> None:
        """Play a short audio cue off the hot path."""
        threading.Thread(
            target=play_beep, args=(frequency, CUE_SECONDS), daemon=True, name=name
        ).start()

    @staticmethod
    def _normalize_chord_mods(mods: tuple) -> tuple[str, ...]:
        return tuple(normalize_modifier_name(m) for m in mods)

    @staticmethod
    def _modifier_families(mods: tuple) -> set[str]:
        return {
            normalize_modifier_name(m.removeprefix("left ").removeprefix("right "))
            for m in mods
        }

    @staticmethod
    def _side_modifiers_match(mods: tuple) -> bool:
        for modifier in mods:
            norm = normalize_modifier_name(modifier)
            if norm.startswith(("left ", "right ")):
                side, family = norm.split(" ", 1)
                opposite = ("right " if side == "left" else "left ") + family
                if (
                    not platforms.is_pressed_exclusive(norm)
                    or platforms.is_pressed_exclusive(opposite)
                ):
                    return False
        return True

    @classmethod
    def _modifiers_match_exact(cls, required_mods: tuple) -> bool:
        normalized = cls._normalize_chord_mods(required_mods)
        required_families = cls._modifier_families(normalized)
        actual_families = {
            mod for mod in ("ctrl", "shift", "alt", "cmd") if platforms.is_pressed(mod)
        }
        if actual_families != required_families:
            return False
        return cls._side_modifiers_match(normalized)

    def _mods_in_snapshot(self, mods: tuple, snapshot=None) -> bool:
        """True if the active modifier families at press time exactly match ``mods``."""
        snap = self._pressed_mods_at_press if snapshot is None else snapshot
        snapshot_families = {m for m in snap if m in ("ctrl", "shift", "alt", "cmd")}
        if not mods:
            return not snapshot_families
        normalized = self._normalize_chord_mods(mods)
        if snapshot_families != self._modifier_families(normalized):
            return False
        return self._side_modifiers_match(normalized)

    def _match_active_chord(self, snapshot=None) -> Optional[bool]:
        """Which hold-to-talk chord is active at primary-key press time.

        Uses the modifiers that were physically held when the key went down, so a
        mid-hold release can't flip the mode mid-capture. Matches exact modifier
        families so unrelated shortcuts like Cmd+Ctrl+Q never trigger Ctrl+Q.

        Returns:
            True  → AI chord (AI_HOTKEY or HOTKEY+AI_MODIFIER)
            False → dictation chord (HOTKEY)
            None  → no chord; let the key through for normal typing
        """
        if self._ai_hotkey_modifiers:
            if self._mods_in_snapshot(self._ai_hotkey_modifiers, snapshot):
                return True
            if self._mods_in_snapshot(self._hotkey_modifiers, snapshot):
                return False
            return None

        # Legacy: HOTKEY + optional AI_MODIFIER extra key
        if Config.AI_MODIFIER and platforms.is_pressed_exclusive(Config.AI_MODIFIER):
            try:
                ai_mod_norm = normalize_modifier_name(Config.AI_MODIFIER)
            except ValueError:
                if self._mods_in_snapshot(self._hotkey_modifiers, snapshot):
                    return True
            else:
                combined = (*self._hotkey_modifiers, ai_mod_norm)
                if self._mods_in_snapshot(combined, snapshot):
                    return True
        if self._mods_in_snapshot(self._hotkey_modifiers, snapshot):
            return False
        return None

    def _bind_hotkeys(self) -> None:
        """Hook the primary key; mode is chosen by which modifier chord is held.

        For chords like ``ctrl+grave`` / ``ctrl+shift+grave`` we hook ``grave``
        (the `` ` `` key) and require the matching modifiers. The key is only
        suppressed when a chord matches, so bare `` ` `` still types normally.
        """
        dict_mods, primary = parse_hold_hotkey(Config.HOTKEY)
        self._hotkey_modifiers = self._normalize_chord_mods(dict_mods)
        self._hotkey_primary = primary
        self._hotkey_physically_held = False
        self._live_key_held = False

        if Config.AI_HOTKEY:
            ai_mods, ai_primary = parse_hold_hotkey(Config.AI_HOTKEY)
            if ai_primary != primary:
                raise ValueError(
                    f"AI_HOTKEY primary '{ai_primary}' != HOTKEY primary '{primary}'"
                )
            self._ai_hotkey_modifiers = self._normalize_chord_mods(ai_mods)
        else:
            self._ai_hotkey_modifiers = ()

        ensure_can_bind_hotkeys()

        def hook(key, handler, suppress, modifier_sets=((),), can_decline=False):
            backend = platforms.hotkey_backend_name()
            options = {"modifier_sets": modifier_sets} if backend == "x11" else {}
            if backend == "pynput":
                options["can_decline"] = can_decline
            try:
                platforms.hook_key(key, handler, suppress=suppress, **options)
            except Exception as error:
                error.chord = "+".join((*modifier_sets[0], key))  # for the sentence Home shows
                raise

        def primary_handler(event: object) -> bool:
            event_type = getattr(event, "event_type", None)
            if event_type == platforms.KEY_DOWN:
                if self._hotkey_physically_held:
                    return False
                # Freeze the modifiers AND any override keys at the exact instant
                # the key went down so mid-hold releases don't flip the mode.
                snapshot = [
                    m
                    for m in ("ctrl", "shift", "alt", "cmd")
                    if platforms.is_pressed(m)
                ]
                for keep_key in Config.CTRL_KEEP_CONTEXT_KEYS:
                    try:
                        if keep_key and platforms.is_pressed(keep_key):
                            snapshot.append(keep_key)
                    except Exception:
                        pass
                snapshot = tuple(snapshot)
                match = self._match_active_chord(snapshot)
                if match is None:
                    return True  # no chord — allow normal typing (e.g. bare `)
                self._hotkey_physically_held = True
                self._dispatch_hotkey("primary", snapshot, match)
                return False  # suppress so ` does not leak into the focused app
            if event_type == platforms.KEY_UP:
                if not self._hotkey_physically_held:
                    return True
                self._hotkey_physically_held = False
                if not Config.HOTKEY_TOGGLE:
                    self._dispatch_hotkey("release")
                return False
            return True

        # suppress=True installs a system-wide keyboard hook (all keys, all apps).
        # Only one process may do this — guarded by _INSTANCE_LOCK_HELD above.
        primary_modifiers = [dict_mods]
        if self._ai_hotkey_modifiers:
            primary_modifiers.append(self._ai_hotkey_modifiers)
        elif Config.AI_MODIFIER:
            modifier = Config.AI_MODIFIER.removeprefix("left ").removeprefix("right ")
            if modifier in ("ctrl", "control", "shift", "alt", "cmd", "win", "windows"):
                primary_modifiers.append((*dict_mods, Config.AI_MODIFIER))
        hook(primary, primary_handler, True, tuple(primary_modifiers), can_decline=True)

        def hook_beside(name, key, handler, suppress, modifier_sets=((),), can_decline=False) -> bool:
            """Hook the key of a shortcut that dictation works without. False when it is off for now: Home says why."""
            failed = f"unbound_{name.lower()}"
            clear_notice(failed)
            try:
                hook(key, handler, suppress, modifier_sets, can_decline)
                return True
            except (RuntimeError, ValueError) as error:
                # Another app may let go of its key, so Odicto waits, but not for the two extras.
                if isinstance(error, ShortcutTakenError) and name not in ("POLISH_HOTKEY", "RECOVER_HOTKEY"):
                    raise
                print(f"Warning: the shortcut of {name} is not bound: {error}", file=sys.stderr, flush=True)
                home_notice(failed, f"{_shortcut_failure(error)} {shortcuts.NAMES[name]} is off for now.", "controls")
                return False

        def bind_tap(name: str, action: str) -> str:
            """The single-tap shortcut of setting ``name``, with exact modifiers; its key is suppressed when it acts.

            "" when it is off.
            """
            chord = getattr(Config, name)
            if not chord:
                return ""
            mods, key = parse_hold_hotkey(chord)
            mods = self._normalize_chord_mods(mods)
            held = [False]

            def handler(event):
                if getattr(event, "event_type", None) == platforms.KEY_DOWN:
                    if held[0]:
                        return False
                    if not self._modifiers_match_exact(mods):
                        return True
                    held[0] = True
                    self._dispatch_hotkey(action)
                    return False
                if getattr(event, "event_type", None) == platforms.KEY_UP and held[0]:
                    held[0] = False
                    return False
                return True

            return chord if hook_beside(name, key, handler, True, (mods,), can_decline=True) else ""

        polish_hotkey = bind_tap("POLISH_HOTKEY", "polish")
        if polish_hotkey:
            print(f"Selection polish hotkey bound: '{polish_hotkey}'", flush=True)
        self.recover_hotkey = bind_tap("RECOVER_HOTKEY", "recover")
        if self.recover_hotkey:
            print(f"Recovery hotkey bound: '{self.recover_hotkey}' (brings back what you said)", flush=True)

        # Persistent reset: a direct key hook (not add_hotkey) that clears the AI
        # multi-turn memory immediately, no recording needed. add_hotkey fails to
        # fire for a plain single key in the keyboard library (0.13.5), so we hook
        # the scan code directly like the dictation chord.
        reset_key: str = (Config.RESET_CONTEXT_HOTKEY or "").strip().lower()
        if reset_key:
            def reset_handler(event: object) -> bool:
                if getattr(event, "event_type", None) == platforms.KEY_UP:
                    # Fire on release so a quick tap still registers exactly once.
                    self._dispatch_hotkey("reset")
                return True  # never suppress; F5 keeps its normal app behavior

            if hook_beside("RESET_CONTEXT_HOTKEY", reset_key, reset_handler, False):
                print(
                    f"Reset-context hotkey bound: '{reset_key}' "
                    f"(clears AI multi-turn memory)",
                    flush=True,
                )

        cancel_key: str = (Config.CANCEL_HOTKEY or "").strip().lower()
        live_primary = (Config.LIVE_HOTKEY or "").split("+")[-1].strip().lower()
        if cancel_key and cancel_key in (primary, reset_key, live_primary):
            print(f"Warning: CANCEL_HOTKEY '{cancel_key}' is already bound; cancel disabled.",
                  flush=True)
        elif cancel_key:
            def cancel_handler(event: object) -> bool:
                if getattr(event, "event_type", None) == platforms.KEY_DOWN:
                    # Only enqueue; the worker ignores it outside PROCESSING.
                    self._dispatch_hotkey("cancel")
                return True  # never suppress; the key keeps its normal app behavior

            if hook_beside("CANCEL_HOTKEY", cancel_key, cancel_handler, False):
                print(
                    f"Cancel hotkey bound: '{cancel_key}' (while processing: insert nothing)",
                    flush=True,
                )

        live_raw = (Config.LIVE_HOTKEY or "").strip()
        if live_raw:
            live_mods, live_primary = parse_hold_hotkey(live_raw)
            live_mods = self._normalize_chord_mods(live_mods)

            def live_handler(event: object) -> bool:
                event_type = getattr(event, "event_type", None)
                if event_type == platforms.KEY_DOWN:
                    if self._live_key_held:
                        return False  # key-repeat while held
                    if not self._modifiers_match_exact(live_mods):
                        return True  # modifiers do not match; let normal typing through
                    self._live_key_held = True
                    self._dispatch_hotkey("live")
                    return False  # suppress so the shortcut does not leak into the focused app
                if event_type == platforms.KEY_UP:
                    if not self._live_key_held:
                        return True
                    self._live_key_held = False
                    return False
                return True

            if hook_beside("LIVE_HOTKEY", live_primary, live_handler, True, (live_mods,), can_decline=True):
                print(
                    f"Live tap-to-talk hotkey bound: '{live_raw}' "
                    f"(press to start, press again to stop and paste)",
                    flush=True,
                )

        print(
            f"Hotkeys bound: primary='{primary}' "
            f"dictation_mods={list(dict_mods) or '(none)'} "
            f"ai_mods={list(self._ai_hotkey_modifiers) or Config.AI_MODIFIER or '(none)'} "
            f"(single-instance lock held)",
            flush=True,
        )

    def _ensure_ollama_running(self) -> bool:
        """Starts a local Ollama server if port 11434 is not already listening. True when it listens."""
        import socket

        port_open = False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            try:
                s.connect(("127.0.0.1", 11434))
                port_open = True
            except Exception:
                pass

        if port_open:
            print("Ollama server is already running on port 11434.")
            return True

        print("Ollama server is offline. Spawning Ollama server process...")
        try:
            # A server that still boots from the last try is waited for, not started twice.
            if self.ollama_process is None or self.ollama_process.poll() is not None:
                self.ollama_process = platforms.spawn_detached(["ollama", "serve"])
            print("Waiting for Ollama server to boot...")
            boot_start = time.time()
            while time.time() - boot_start < 10.0:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(0.2)
                    try:
                        s.connect(("127.0.0.1", 11434))
                        print("Ollama server is active and port 11434 is bound!")
                        return True
                    except Exception:
                        time.sleep(0.2)
            print("Warning: Ollama did not become ready within 10s.")
        except Exception as e:
            print(f"Warning: Failed to launch Ollama server: {e}")
        return False

    def run(self) -> None:
        """Blocks the main thread running the indicator event loop or keyboard wait."""
        try:
            if self.indicator is not None:
                self.indicator.start()
            else:
                platforms.wait()
        except KeyboardInterrupt:
            print("\nReceived termination signal. Shutting down dictation app...")
        finally:
            self._shutdown()

    def remove_pid_file(self) -> None:
        """This end was asked for. A pid file that stays behind means a crash, and Odicto then starts again."""
        if self._runtime_enabled and platforms.lock_is_held():
            try:
                with open(self.pid_file, encoding="ascii") as f:
                    owned = f.read().strip() == str(os.getpid())
                if owned:
                    os.remove(self.pid_file)
            except OSError:
                pass

    def _shutdown(self) -> None:
        """Release resources, keyboard hooks, PID file, and any Ollama we spawned.

        Order matters: set _closing and drop the hooks FIRST, outside any lock.
        The pipeline holds _lifecycle_lock across paste_text (native clipboard,
        long typed input); Quit must never wait on that with hooks installed.
        Once _closing is set the pipeline re-checks it under the lock, so no new
        insertion can start.
        """
        with _SHUTDOWN_GUARD:
            if self._closing.is_set():
                return
            self._closing.set()
            wakeup = getattr(self, "_health_wakeup", None)
            if wakeup is not None:
                wakeup.set()
        actions = getattr(self, "_hotkey_actions", None)
        if actions is not None:
            actions.put(None)
        self.ready = False
        try:
            platforms.unhook_all()
        except Exception as e:
            print(f"Warning: unhook failed: {e}", file=sys.stderr)
        # A paste waiting PASTE_DELAY_SECONDS (up to 10 s) before it restores
        # the user's clipboard must restore now, not after the process is gone.
        try:
            import typer as _typer
            restore_now = getattr(_typer, "request_restore_now", None)
            if callable(restore_now):
                restore_now()
        except Exception as e:
            print(f"Warning: could not hurry the clipboard restore: {e}", file=sys.stderr)
        acquired = self._lifecycle_lock.acquire(timeout=self._SHUTDOWN_LOCK_TIMEOUT_S)
        cycle = getattr(self, "_cycle", None)
        if not acquired and cycle is not None and cycle.pasting:
            # The insertion is restoring the user's original clipboard: allow it
            # one more bounded wait so that snapshot is not lost at exit.
            acquired = self._lifecycle_lock.acquire(timeout=self._SHUTDOWN_LOCK_TIMEOUT_S)
        if not acquired:
            print("Warning: an insertion is still running; continuing shutdown.",
                  file=sys.stderr, flush=True)
        try:
            self._live_epoch += 1
            self.live_active = False
        finally:
            if acquired:
                self._lifecycle_lock.release()
        try:
            if self._live_session is not None:
                try:
                    if self.recorder is not None:
                        self.recorder.remove_chunk_listener(self._live_session.push_audio)
                except Exception:
                    pass
                self._live_session.stop(timeout=1.0)
                self._live_session = None
        except Exception:
            pass
        try:
            if self.recorder is not None:
                self.recorder.close()
        except Exception:
            pass

        # Drop system-wide hooks ASAP so normal typing is not filtered by a dying process.
        try:
            platforms.unhook_all()
        except Exception:
            pass

        # Put the user's clipboard back now instead of after process exit.
        # Bounded: an insertion still typing holds the clipboard lock.
        try:
            flusher = _Thread(target=flush_pending_restore, daemon=True,
                              name="odicto-clipboard-flush")
            flusher.start()
            flusher.join(self._SHUTDOWN_LOCK_TIMEOUT_S)
        except Exception:
            pass

        self._cleanup_temp_file()
        self.clear_recent_dictations()

        self.remove_pid_file()

        if getattr(self, "ollama_process", None) is not None:
            print("Shutting down Ollama server to free system memory...")
            platforms.terminate_process_tree(self.ollama_process)

    def _cleanup_temp_file(self) -> None:
        """Removes the temporary WAV recording file if it exists."""
        if os.path.exists(self.audio_filepath):
            try:
                os.remove(self.audio_filepath)
            except Exception as e:
                print(f"Warning: Failed to clean up temporary audio file: {e}")

    def _reset_context_via_hotkey(self) -> None:
        """Hotkey handler: clear AI multi-turn memory without a recording."""
        if self.refiner is not None:
            self.refiner.reset_context()
        if self.indicator is not None:
            try:
                self.indicator.flash_reset_notice()
            except Exception:
                pass

    def _apply_chord_overrides(self) -> None:
        """Read hold-time modifier chords for one-shot mode overrides.

        F6 (or any key in Config.CTRL_KEEP_CONTEXT_KEYS) held while the primary
        key goes down forces AI mode AND keeps conversation memory for that
        capture. Plain F6 alone does nothing. Without F6, AI replies are fresh.

        The press-time snapshot (taken by the key-down handler) already includes
        the keep-context keys, so this is a pure set intersection.
        """
        self._capture_mode_override = None
        self._keep_history = False
        keep_keys = set(Config.CTRL_KEEP_CONTEXT_KEYS)
        keep_keys.discard("")
        if not keep_keys:
            return

        if any(k in keep_keys for k in self._pressed_mods_at_press):
            self._capture_mode_override = True
            self._keep_history = True
            print("Context: F6 held — AI reply keeps conversation memory", flush=True)

    # ----------------------------------------------------------- hotkey handlers
    def on_press(self, event: object = None, use_llm: Optional[bool] = None) -> None:
        """Handler triggered when the hold-to-talk primary key goes down.

        Args:
            use_llm: When provided by the chord matcher, selects AI vs raw mode.
                     When None (tests / legacy), falls back to live modifier checks.
        """
        if not self.ready or self.recorder is None:
            return

        with self.state_lock:
            if self.state != AppState.IDLE:
                return

            # Cooldown prevents accidental double-fires right after a cycle ends.
            now = time.monotonic()
            cooldown_s = Config.RETRIGGER_COOLDOWN_MS / 1000.0
            if now - self._last_cycle_end < cooldown_s:
                return

            if use_llm is None:
                matched = self._match_active_chord()
                self.use_llm = bool(matched) if matched is not None else False
            else:
                self.use_llm = bool(use_llm)

            # Per-capture override wins: e.g. holding F6 forces AI + keep memory.
            self._apply_chord_overrides()
            if self._capture_mode_override is not None:
                self.use_llm = self._capture_mode_override
                self._capture_mode_override = None

            self._record_started_at = now
            self.last_status = None
            self.paste_delivered = False
            # Ordinary captures cannot inherit a previous F7 preview.
            self._live_committed = self.live_preview = ""
            self.live_active = False
            try:
                self.recorder.start()
            except Exception as e:
                print(f"!!! Failed to start recorder: {e}", file=sys.stderr)
                self.last_status = "error"
                self._set_state(AppState.IDLE)
                return

            if self._closing.is_set():
                return
            self._record_started_at = time.monotonic()
            self._capture_seq += 1
            self._early_probe = None
            self._set_state(AppState.RECORDING)
            if Config.PLAY_AUDIO_CUES:
                self._beep(START_CUE_HZ, "beep-start")

            # Toggle mode: the chord is released right after this tap, so read
            # the selection/image now (off the hook thread; the probe waits for
            # modifier release) instead of after STT. Hold mode keeps the chord
            # down while speaking, so it still probes at release. Only the
            # runtime owner touches the real clipboard here.
            if (self.use_llm and Config.HOTKEY_TOGGLE and self.refiner is not None
                    and getattr(self, "_runtime_enabled", False)):
                self._early_probe = _Stage(self._capture_selection, "odicto-sel-early")
            self._prewarm_for_capture(self.use_llm)

            mode_str = "AI refined" if self.use_llm else "raw dictation"
            hint = (
                "tap the same chord again when finished"
                if Config.HOTKEY_TOGGLE
                else "Hold key and speak"
            )
            print(f"\n>>> Recording ({mode_str})... ({hint})")

    def _let_the_last_word_end(self, live: bool) -> None:
        """Keep recording while a voice still sounds. Runs on the hotkey worker, before any lock."""
        if self.recorder is None or self.state != AppState.RECORDING or self.live_active != live:
            return
        if (time.monotonic() - self._record_started_at) * 1000.0 < Config.MIN_HOLD_MS:
            return  # an accidental tap
        for _ in range(VOICE_END_STEPS):
            if not voice_detector.speaking_at_end(self.recorder.newest_audio(1.0), Config.SAMPLE_RATE):
                return
            if self._closing.wait(VOICE_END_STEP_S):
                return

    def on_release(self, event: object = None) -> None:
        """Handler triggered when the hotkey is physically released."""
        self._let_the_last_word_end(live=False)
        with self.state_lock:
            if self.state == AppState.PROCESSING:
                print(
                    "!!! System busy. Still refining previous transcription. Please wait..."
                )
                return

            if self.state != AppState.RECORDING or self.recorder is None:
                return
            if self.live_active:
                return  # F7 live tap owns the mic

            # The early selection probe belongs to this capture only.
            probe, self._early_probe = self._early_probe, None
            hold_ms = (time.monotonic() - self._record_started_at) * 1000.0
            if hold_ms < Config.MIN_HOLD_MS:
                # Accidental tap — discard without processing.
                try:
                    self.recorder.stop()
                except Exception:
                    pass
                if self.recorder is not None:
                    self.recorder.clear()
                self.last_status = None
                self._set_state(AppState.IDLE)
                # Debounce rapid accidental taps too: stamp the cycle end here so
                # RETRIGGER_COOLDOWN_MS applies even when no pipeline ever ran.
                self._last_cycle_end = time.monotonic()
                print(">>> Hold too short; ignored.")
                return

            self._set_state(AppState.PROCESSING)

            # Hot path: keep audio in memory only (no disk write).
            try:
                success: bool = self.recorder.stop(filepath=None)
            except Exception as e:
                print(f"!!! Failed to stop recorder: {e}", file=sys.stderr)
                self.last_status = "error"
                self.recorder.clear()
                self._live_committed = self.live_preview = ""
                self._last_cycle_end = time.monotonic()
                self._set_state(AppState.IDLE)
                return
            if Config.PLAY_AUDIO_CUES:
                self._beep(440.0, "beep-stop")
            if not success:
                print("!!! Warning: No audio captured. Resetting to idle.")
                self.recorder.clear()
                self._last_cycle_end = time.monotonic()
                self.last_status = "empty"
                self._set_state(AppState.IDLE)
                return

            # Snapshot mode flags for the worker so a future press can't flip them mid-flight.
            use_llm = self.use_llm
            keep_history = self._keep_history
            audio = self.recorder.last_audio_array
            # A gap/overflow keeps the audio; the HUD says it may miss words.
            gap = getattr(self.recorder, "last_capture_gap", False) is True
            if gap:
                print("Warning: the microphone had a gap during this capture.", flush=True)
            if getattr(self.recorder, "last_capture_limited", False) is True:
                print("Capture stopped at the recording limit.", flush=True)
            self._cycle_seq += 1
            self._cycle = _Cycle(self._cycle_seq, gap=gap, probe=probe)

            # IMPORTANT: do NOT call get_selected_text() here on the keyboard-hook
            # thread. Synthetic copy input from inside a low-level hook is
            # unreliable, and AI mode still has modifiers physically held on
            # primary-key release — which pollutes the copy chord.
            # Selection is captured in the pipeline worker instead, or by the
            # toggle-mode probe that on_press started on its own thread.

            print(">>> Processing transcription and refinement...")
            threading.Thread(
                target=self.process_and_paste,
                args=(audio, use_llm, "", keep_history, ""),
                daemon=True,
                name="dictation-pipeline",
            ).start()

    def on_live_toggle(self, event: object = None) -> None:
        """Preview in the HUD; insert once after the second tap finalizes capture."""
        if not self.ready or self.recorder is None:
            return
        self._let_the_last_word_end(live=True)
        with self.state_lock:
            if self.state == AppState.PROCESSING:
                return
            if self.state == AppState.IDLE:
                now = time.monotonic()
                if now - self._last_cycle_end < Config.RETRIGGER_COOLDOWN_MS / 1000.0:
                    return
                self._live_epoch += 1
                epoch = self._live_epoch
                self.use_llm = False
                self._keep_history = False
                self._record_started_at = now
                self.last_status = None
                self.paste_delivered = False
                self._live_committed = self.live_preview = ""
                try:
                    live_provider = Config.effective_live_stt_provider()
                    if live_provider == "gemini":
                        session = GeminiLiveSession(
                            on_interim=lambda text: self._on_live_interim(text, epoch),
                            on_final=lambda text: self._on_live_final(text, epoch),
                            on_error=lambda rejected: self._on_live_error(rejected, epoch),
                            client=getattr(self.transcriber, "_client", None),
                        )
                        self._live_session = session
                        self.recorder.add_chunk_listener(session.push_audio)
                        session.start()
                    elif live_provider == "cohere":
                        session = LocalLiveSession(
                            transcribe_fn=lambda *args, **kwargs: self._live_backend("cohere").transcribe(
                                *args, **kwargs),
                            on_interim=lambda text: self._on_live_interim(text, epoch),
                            on_final=lambda text: self._on_live_final(text, epoch),
                            on_error=lambda rejected: self._on_live_error(rejected, epoch),
                        )
                        self._live_session = session
                        self.recorder.add_chunk_listener(session.push_audio)
                        session.start()
                    self.recorder.start()
                    if self._closing.is_set():
                        return
                    self._record_started_at = time.monotonic()
                    self._capture_seq += 1
                    self.live_active = True
                    self._set_state(AppState.RECORDING)
                    if Config.PLAY_AUDIO_CUES:
                        self._beep(START_CUE_HZ, "beep-start")
                    self._prewarm_for_capture(False)
                except Exception as e:
                    print(f"!!! Live start failed: {e}", file=sys.stderr)
                    session = self._live_session
                    self._live_session = None
                    if session is not None:
                        self.recorder.remove_chunk_listener(session.push_audio)
                        threading.Thread(target=session.stop, kwargs={"timeout": 0.4}, daemon=True).start()
                    self.live_active = False
                    self.last_status = "error"
                    self._set_state(AppState.IDLE)
                return
            if self.state != AppState.RECORDING or not self.live_active:
                return
            # Set PROCESSING before releasing the hook lock. No new capture can
            # race the final callback, recorder cleanup, polish or insertion.
            self.live_active = False
            self.last_status = "finalizing"
            self._set_state(AppState.PROCESSING)
            session = self._live_session
            self._live_session = None
            if session is not None:
                self.recorder.remove_chunk_listener(session.push_audio)
            try:
                captured = self.recorder.stop(filepath=None, filter_room_noise=False)
            except Exception as e:
                print(f"!!! Failed to stop live recorder: {e}", file=sys.stderr)
                self.last_status = "error"
                captured = False
            short = (time.monotonic() - self._record_started_at) * 1000 < Config.MIN_HOLD_MS
            audio = self.recorder.last_audio_array if captured and not short else None
            epoch = self._live_epoch
            gap = bool(captured) and getattr(self.recorder, "last_capture_gap", False) is True
            self._cycle_seq += 1
            self._cycle = _Cycle(self._cycle_seq, gap=gap)
            if Config.PLAY_AUDIO_CUES:
                self._beep(440.0, "beep-stop")
        threading.Thread(target=self._finish_live_session,
                         args=(session, audio, epoch, short or not captured),
                         daemon=True, name="odicto-live-stop").start()

    def _finish_live_session(self, session, audio, epoch: int, discard: bool = False) -> None:
        try:
            final = session.stop(timeout=4.0, final_wait_s=2.5) if session else ""
            if epoch != self._live_epoch:
                return
            if discard:
                if self.last_status != "error":
                    self.last_status = "empty"
                self._finish_cycle()
                return
            # A final/draft from this one Live call avoids a second STT request. The captions of a
            # local engine are only captions: the whole recording makes the text.
            incomplete = session is not None and getattr(session, "needs_batch_fallback", False) is True
            captions_only = getattr(session, "captions_only", False) is True
            heard = next((text for text in (final, self.live_preview) if has_words(text)), "")
            transcript = "" if incomplete or captions_only else heard.strip()
            if incomplete:
                print("Live audio delivery incomplete; transcribing the full recording.")
            rejected = session is not None and getattr(session, "auth_rejected", False) is True
            limited = session is not None and getattr(session, "rate_limited", False) is True
            flags = {}
            if rejected:
                flags["live_key_rejected"] = True
            elif limited:
                flags["live_rate_limited"] = True
            self.process_and_paste(audio, False, "", False, transcript, live=True, **flags)
        except Exception as e:
            from http_clients import error_summary
            print(f"!!! Live finish failed: {error_summary(e)}", file=sys.stderr)
            if epoch == self._live_epoch:
                self.last_status = "error"
                self._finish_cycle()

    def _start_polish_selection(self):
        with self.state_lock:
            if not self.ready or self.state != AppState.IDLE or self._closing.is_set():
                return
            self._cycle_seq += 1
            self._cycle = _Cycle(self._cycle_seq)
            self.paste_delivered = False
            self.last_status = "polishing"
            self.last_notice_detail = None
            self._set_state(AppState.PROCESSING)
        # The selection probe takes a moment: open the AI connection meanwhile.
        self._prewarm_for_capture(True, speech=False)
        threading.Thread(target=self._polish_selection, daemon=True,
                         name="odicto-selection-polish").start()

    def _polish_selection(self):
        cycle = self._claim_cycle()
        try:
            target = platforms.foreground_window_id()
            if target is None or platforms.foreground_is_terminal(Config.EXTRA_TERMINAL_APPS):
                self.last_status = "polish_target"
                return
            field = focused_polish_field(target, Config.POLISH_MAX_CHARS)
            if field is None and platforms.foreground_is_ide_host():
                # Some IDEs copy the current line with an empty selection.
                self.last_status = "polish_target"
                return
            text = field.text if field is not None else get_selected_text(timeout=0.35)
            if not text.strip():
                self.last_status = "polish_no_selection"
                return
            if platforms.foreground_window_id() != target:
                self.last_status = "polish_target"
                return
            if self.refiner is None:
                self._run_stage(self._prepare_ai, Config.LLM_DEADLINE_SECONDS, cycle, "odicto-ai-start")
            if self.refiner is None:
                self.last_status = "polish_fallback"
                return
            refiner = self.refiner
            identity = self._app_identity_now()
            if identity:
                ask = lambda: refiner.polish(text, app_identity=identity)  # noqa: E731
            else:
                ask = lambda: refiner.polish(text)  # noqa: E731
            outcome, stage = self._run_stage(ask, Config.LLM_DEADLINE_SECONDS, cycle,
                                             "odicto-selection-edit")
            if outcome == "timeout":
                self.last_status = "polish_fallback"
                return
            result = stage.result()
            if not result or refiner.last_notice:
                kind = _text_attr(refiner, "last_error_kind")
                self.last_status = ("polish_rate_limited" if kind in _LIMIT_KINDS else
                                    "polish_key_rejected" if kind == "auth" else
                                    "polish_fallback")
                return
            if result == text:
                self.last_status = "polish_unchanged"
                return
            with self.state_lock:
                if cycle.cancel.is_set() or self._cycle is not cycle:
                    raise _Abort("cancelled")
            if self._closing.is_set():
                return  # no copy chord into the target after shutdown began
            if (platforms.foreground_window_id() != target
                    or (field is None and get_selected_text(timeout=0.35) != text)
                    or platforms.foreground_window_id() != target):
                self.last_status = "polish_target"
                return
            with self._lifecycle_lock:
                if self._closing.is_set():
                    return
                with self.state_lock:
                    if cycle.cancel.is_set() or self._cycle is not cycle:
                        raise _Abort("cancelled")
                    cycle.pasting = True
                def delivered() -> None:
                    self.last_status = "polished"
                    self._on_paste_delivered()

                def select_field() -> None:
                    if (self._closing.is_set() or cycle.cancel.is_set()
                            or platforms.foreground_window_id() != target):
                        raise _Abort("polish_target")
                    current = focused_polish_field(target, Config.POLISH_MAX_CHARS)
                    if (current != field or self._closing.is_set() or cycle.cancel.is_set()
                            or not current.select() or platforms.foreground_window_id() != target):
                        raise _Abort("polish_target")

                with delivery_callback(delivered):
                    if field is None:
                        paste_text(result)
                    else:
                        paste_text(result, before_inject=select_field)
                restore_lost = self._paste_restore_failed()
            self._remember_dictation(result, "polish")
            if restore_lost:
                # The text was replaced, but the previous clipboard is gone: say so.
                print("Warning: the previous clipboard could not be restored.", flush=True)
            self.last_status = "clipboard_not_restored" if restore_lost else "polished"
        except IneligibleField:
            self.last_status = "polish_target"
        except _Abort as stop:
            self.last_status = stop.status
        except Exception as error:
            print(f"Selection polish failed: {type(error).__name__}", flush=True)
            self.last_status = "polish_fallback"
        finally:
            self._finish_cycle()

    def _capture_selection(self) -> tuple[str, Optional[bytes]]:
        """Capture highlighted text and/or clipboard image off the hook thread."""
        # Brief settle so physical modifier key-ups finish after the chord.
        time.sleep(0.02)
        if self._closing.is_set():
            return "", None
        try:
            image_bytes = (self.indicator.capture_clipboard_image()
                           if Config.AI_CLIPBOARD_IMAGE and self.indicator is not None else None)
        except Exception as e:
            print(f"Warning: image capture failed: {e}", flush=True)
            image_bytes = None

        try:
            context = get_selected_text(timeout=0.35)
        except Exception as e:
            print(f"Warning: text selection capture failed: {e}", flush=True)
            context = ""
        if context and len(context) > 12000:
            context = context[:12000]
        # The app that owns the selection; app-aware AI styles the reply for it.
        return context, image_bytes, self._app_identity_now()

    def _app_identity_now(self) -> Optional[dict]:
        """The foreground app's ``{"app", "category"}`` (never a window title), or None.

        Only the runtime owner asks the platform. Never raises.
        """
        if not getattr(self, "_runtime_enabled", False):
            return None
        try:
            identity = platforms.foreground_app_identity()
        except Exception:
            return None
        return dict(identity) if isinstance(identity, dict) and identity else None

    # ------------------------------------------------------- recent dictations
    def _recent(self) -> collections.deque:
        """The in-memory ring. Callers hold _RECENT_LOCK."""
        store = getattr(self, "_recent_dictations", None)
        if store is None:
            store = self._recent_dictations = collections.deque(maxlen=RECENT_DICTATIONS_MAX)
        return store

    def _next_speech_seq_locked(self) -> int:
        """Monotonic capture order for callers holding _RECENT_LOCK."""
        seq = getattr(self, "_speech_seq", 0) + 1
        self._speech_seq = seq
        return seq

    def _next_speech_seq(self) -> int:
        with _RECENT_LOCK:
            return self._next_speech_seq_locked()

    def _current_history_epoch(self) -> int:
        return getattr(self, "_history_epoch", 0)

    def _remember_dictation(self, text: str, mode: str, seq: Optional[int] = None) -> None:
        """Keep a transcript or reply in RAM for the tray. Never logged or written to disk."""
        with _RECENT_LOCK:
            self._remember_locked(text, mode, seq=seq)

    def _remember_locked(self, text: str, mode: str, seq: Optional[int] = None,
                         live: bool = False) -> None:
        """_remember_dictation for a caller that holds _RECENT_LOCK."""
        if isinstance(text, str) and text.strip():
            entry_seq = self._next_speech_seq_locked() if seq is None else seq
            self._recent().appendleft({
                "text": text, "mode": mode, "ts": time.time(),
                "seq": entry_seq, "live": bool(live),
            })

    def recent_dictations(self) -> list:
        """Newest first; shallow copies with the public schema, so a caller cannot edit the ring."""
        with _RECENT_LOCK:
            return [{"text": e["text"], "mode": e["mode"], "ts": e["ts"]} for e in self._recent()]

    def copy_recent_dictation(self, index: int = 0) -> bool:
        """Put one recent text on the clipboard. True when it was written."""
        entries = self.recent_dictations()
        try:
            text = entries[int(index)]["text"] if int(index) >= 0 else None
        except (IndexError, KeyError, TypeError, ValueError):
            text = None
        if not text:
            return False
        try:
            import typer as _typer
            lock = getattr(_typer, "_CLIPBOARD_LOCK", None)
        except Exception:
            lock = None
        # A paste in progress owns the clipboard; never wait on it for long.
        if lock is not None and not lock.acquire(timeout=1.0):
            return False
        try:
            return bool(platforms.clipboard_write(text))
        except Exception as error:
            print(f"Warning: could not copy a recent dictation: {type(error).__name__}", flush=True)
            return False
        finally:
            if lock is not None:
                lock.release()

    def clear_recent_dictations(self) -> None:
        with _RECENT_LOCK:
            self._history_epoch = getattr(self, "_history_epoch", 0) + 1
            self._recent().clear()
            self._keeper().clear()
        with self.state_lock:
            cycle = getattr(self, "_cycle", None)
            if cycle is not None and cycle.recovering:
                cycle.cancel.set()

    def active_mic_name(self) -> str:
        """Cached name of the currently open microphone, or '' if unavailable."""
        recorder = getattr(self, "recorder", None)
        reader = getattr(recorder, "active_device_name", None)
        try:
            return str(reader() or "").strip() if callable(reader) else ""
        except Exception:
            return ""

    def kept_speech_count(self) -> int:
        """Non-expired captures whose audio is kept in RAM (tray)."""
        return self._keeper().count(time.monotonic())

    def retry_kept_speech_now(self) -> bool:
        """Tray: retry the newest kept audio now, off the UI thread. True when one started."""
        with _RECENT_LOCK:
            epoch = self._current_history_epoch()
            item, _busy = self._keeper().claim_newest(time.monotonic())
        if item is None:
            return False
        threading.Thread(target=self._retry_kept_for_tray, args=(item, epoch), daemon=True,
                         name="odicto-speech-retry-now").start()
        return True

    def process_and_paste(
        self,
        audio,
        use_llm: bool,
        pre_context: str = "",
        keep_history: bool = False,
        pre_transcript: str = "",
        *, live: bool = False, live_key_rejected: bool = False,
        live_rate_limited: bool = False,
    ) -> None:
        """Worker: STT (and selection/image, in parallel for AI) → optional LLM → paste.

        STT and the LLM/polish step each run on a stage thread under a wall-clock
        deadline. The worker waits for done, deadline, cancel or shutdown, and
        only the worker that owns this cycle may insert text.

        AI mode never pastes over a selection when the AI step fails: the spoken
        text goes to the recent-dictations ring instead and the HUD says so.
        """
        self.last_status = None
        self.last_notice_detail = None
        cycle = self._claim_cycle()
        recovery = cycle.recovery
        refined_text = ""
        restore_lost = False
        try:
            if self._closing.is_set():
                return
            if cycle.cancel.is_set():
                raise _Abort("cancelled")
            if self.transcriber is None:
                raise RuntimeError("Transcriber not initialized")

            start_time: float = time.time()

            # Raw dictation never probes the clipboard. AI mode overlaps the
            # selection/image probe with STT so clipboard wait does not delay it;
            # in toggle mode the probe already started with the capture.
            context = (pre_context or "").strip()
            image_bytes: Optional[bytes] = None
            app_identity: Optional[dict] = None
            sel_stage: Optional[_Stage] = None
            # Also without an AI engine: a highlighted selection is never replaced by the instruction.
            if use_llm and not context:
                sel_stage = cycle.probe or _Stage(self._capture_selection, "odicto-sel")

            # Prefer the in-memory buffer; fall back to disk only if missing.
            audio_source = audio
            if audio_source is None:
                audio_source = self.audio_filepath

            stt_started = time.time()
            stt_notice = ""
            stt_detail: Optional[str] = None
            raw_text: str = (pre_transcript or "").strip()
            if raw_text:
                self._log_text("Kept Transcript" if cycle.recovering else "Live Transcript", raw_text,
                               f"committed in {time.time() - stt_started:.2f}s")
            else:
                max_deadline: Optional[float] = None
                if recovery is not None:
                    max_deadline = self._keeper().remaining(recovery, time.monotonic())
                    if max_deadline <= 0:
                        print(">>> Kept speech expired. Nothing inserted.", flush=True)
                        raise _Abort("nothing_to_recover")
                raw_text, stt_notice, stt_detail = self._run_stt(
                    audio_source, use_llm, live, cycle, live_key_rejected,
                    live_rate_limited, max_deadline=max_deadline)
                raw_text = raw_text or ""
                self._log_text("Raw Transcript", raw_text, f"STT {time.time() - stt_started:.2f}s")

            if sel_stage is not None:
                sel_wait_started = time.time()
                outcome = self._await_stage(sel_stage, 1.5, cycle)
                self._raise_for(outcome)
                context, image_bytes = "", None
                if outcome == "timeout":
                    print("Warning: selection capture failed: TimeoutError", flush=True)
                elif sel_stage.error is not None:
                    e = sel_stage.error
                    err_msg = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
                    print(f"Warning: selection capture failed: {err_msg}", flush=True)
                elif isinstance(sel_stage.value, tuple):
                    context, image_bytes = sel_stage.value[:2]
                    if len(sel_stage.value) > 2 and isinstance(sel_stage.value[2], dict):
                        app_identity = sel_stage.value[2] or None
                elif isinstance(sel_stage.value, str):
                    context = sel_stage.value
                sel_elapsed = time.time() - sel_wait_started
                if context or image_bytes:
                    ctx_parts = []
                    if context:
                        preview = ""
                        if Config.LOG_TRANSCRIPTS:
                            preview = f' "{context[:80]}{"..." if len(context) > 80 else ""}"'
                        ctx_parts.append(f"text ({len(context)} chars){preview}")
                    if image_bytes:
                        ctx_parts.append(f'image ({len(image_bytes)} bytes PNG)')
                    print(
                        f"Context captured in {sel_elapsed:.2f}s — {' + '.join(ctx_parts)}",
                        flush=True,
                    )
                else:
                    print(
                        f"Context: (none after {sel_elapsed:.2f}s — no text/image selected)",
                        flush=True,
                    )

            if self._closing.is_set():
                return
            if cycle.recovering:
                with _RECENT_LOCK:
                    cleared = self._current_history_epoch() != cycle.history_epoch
                if cleared or (recovery is not None and self._keeper().remaining(recovery, time.monotonic()) <= 0):
                    print(">>> Kept speech expired or was cleared. Nothing inserted.", flush=True)
                    self.last_status = "nothing_to_recover"
                    return
            if cycle.cancel.is_set():
                raise _Abort("cancelled")
            if not has_words(raw_text):
                if voice_detector.voice_heard(audio_source, Config.SAMPLE_RATE):
                    # A service can answer without a word though somebody spoke.
                    print("!!! No words came back, but a voice is in the recording.", file=sys.stderr, flush=True)
                    self._keep_failed_speech(audio_source, cycle, live)
                print(">>> Empty transcription. Paste cancelled.")
                self.last_status = "empty"
                return
            capture_seq: Optional[int] = None
            if not cycle.recovering:
                capture_seq = self._next_speech_seq()
                if use_llm:
                    # The spoken words stay one key away, whatever the AI step answers.
                    self._remember_dictation(raw_text, "spoken", seq=capture_seq)

            if use_llm and self.refiner is None:
                self._run_stage(self._prepare_ai, Config.LLM_DEADLINE_SECONDS, cycle, "odicto-ai-start")
            notice = "ai_fallback" if use_llm and self.refiner is None else ""
            notice_detail: Optional[str] = None
            # Text the probe read from the target app: a paste would overwrite it.
            selection_in_target = bool(context) and sel_stage is not None
            if notice and selection_in_target:
                self.last_notice_detail = f"{ai_failure_reason('')} · text kept"
                self.last_status = "ai_kept_selection"
                return
            if use_llm and self.refiner is not None:
                if not keep_history and getattr(self.refiner, "conversation_history", None):
                    print(
                        f"Context: fresh AI reply (history {len(self.refiner.conversation_history)} msgs ignored)",
                        flush=True,
                    )
                refiner = self.refiner
                # The memory token is fixed here, on the pipeline thread, before
                # the stage starts: an abandon that lands before the worker even
                # reaches refine() still makes that call stale.
                pin = self._pin_ai_generation(refiner)
                try:
                    extra = {"app_identity": app_identity} if app_identity else {}

                    def ask():
                        with pin():
                            return refiner.refine(raw_text, context=context,
                                                  image_bytes=image_bytes, keep_history=keep_history,
                                                  **extra)

                    outcome, stage = self._run_stage(ask, Config.LLM_DEADLINE_SECONDS, cycle,
                                                     "odicto-llm")
                except _Abort:
                    self._abandon_ai(refiner)
                    raise
                if outcome == "timeout":
                    self._abandon_ai(refiner)
                    # Same as an AI failure: the user's words still arrive (or, over a
                    # selection, go to the recent dictations).
                    print(f"!!! AI reply timed out after {Config.LLM_DEADLINE_SECONDS:g}s.",
                          file=sys.stderr, flush=True)
                    refined_text, notice = raw_text, "ai_timeout"
                else:
                    refined_text = stage.result() or ""
                    notice = getattr(refiner, "last_notice", "")
                if notice in ("ai_fallback", "ai_timeout"):
                    kind = "timeout" if notice == "ai_timeout" else _text_attr(refiner, "last_error_kind")
                    if selection_in_target:
                        # Never replace the user's highlighted text with the raw instruction.
                        # The spoken text is already in the recent ring.
                        print(f"!!! AI step failed ({kind or 'no reply'}); the selection is kept and "
                              "the spoken text is in the tray's recent dictations.",
                              file=sys.stderr, flush=True)
                        self.last_notice_detail = f"{ai_failure_reason(kind)} · text kept"
                        self.last_status = "ai_kept_selection"
                        return
                    if kind in _LIMIT_KINDS:
                        notice = "ai_rate_limited"
                    elif kind == "auth":
                        notice = "ai_key_rejected"
                else:
                    moved_from = _text_attr(refiner, "last_failover_from")
                    used = _text_attr(refiner, "last_provider_used")
                    if moved_from and used and not notice:
                        notice = "ai_failover"
                        notice_detail = ai_failover_detail(
                            moved_from, used, _text_attr(refiner, "last_error_kind"))
                self._log_text("Refined Text (AI)", refined_text)
            else:
                # Raw dictation: transcript only; no selection probe / no LLM.
                refined_text = raw_text
                self._log_text("Raw Text (Bypass)", refined_text)

            if not refined_text.strip():
                self.last_status = "empty"
                return

            # Shutdown and final insertion share a gate: once closing begins,
            # late STT/LLM results can never inject input into another app.
            # Only the worker that still owns this cycle may insert.
            with self._lifecycle_lock:
                if self._closing.is_set():
                    return
                if cycle.recovering:
                    with _RECENT_LOCK:
                        cleared = self._current_history_epoch() != cycle.history_epoch
                    if cleared:
                        print(">>> Kept speech was cleared. Nothing inserted.", flush=True)
                        raise _Abort("nothing_to_recover")
                with self.state_lock:
                    if cycle.cancel.is_set() or self._cycle is not cycle:
                        raise _Abort("cancelled")
                    cycle.pasting = True
                # Commit history / consume kept audio BEFORE injecting keystrokes:
                # 1) Clear history before this point aborts a recovery paste cleanly.
                # 2) Clear history after this point removes it and nothing re-adds it.
                # 3) A paste error never loses the spoken transcript.
                if cycle.recovering:
                    with _RECENT_LOCK:
                        if self._current_history_epoch() != cycle.history_epoch:
                            print(">>> Kept speech was cleared. Nothing inserted.", flush=True)
                            raise _Abort("nothing_to_recover")
                        if recovery is not None:
                            if not self._keeper().consume(recovery, time.monotonic()):
                                print(">>> Kept speech expired or was cleared. Nothing inserted.", flush=True)
                                raise _Abort("nothing_to_recover")
                            self._remember_locked(refined_text, "live" if live else "dictation",
                                                  seq=recovery.seq)
                        else:
                            self._remember_locked(refined_text, "live" if live else "dictation")
                else:
                    self._remember_dictation(
                        refined_text,
                        "live" if live else "ai" if use_llm else "dictation",
                        seq=capture_seq,
                    )
                with delivery_callback(self._on_paste_delivered):
                    if live:
                        # Keep the final payload for asynchronous paste consumers.
                        paste_text(refined_text, restore_clipboard=False)
                    else:
                        paste_text(refined_text)
                        restore_lost = self._paste_restore_failed()

            elapsed: float = time.time() - start_time
            print(f">>> Text pasted successfully in {elapsed:.2f} seconds!")
            if cycle.recovering and not notice and not cycle.gap:
                notice = "speech_recovered"
            if not (isinstance(notice, str) and notice):
                notice = stt_notice or ("mic_gap" if cycle.gap else "")
                notice_detail = stt_detail if stt_notice else None
            if not live and restore_lost:
                # Text arrived, but the user's previous clipboard is gone: say so
                # above any other caveat.
                print("Warning: the previous clipboard could not be restored.", flush=True)
                notice, notice_detail = "clipboard_not_restored", None
            # Detail first: the HUD reads the status, then its detail.
            self.last_notice_detail = notice_detail
            self.last_status = notice or "success"

        except _Abort as stop:
            if stop.status == "cancelled":
                print(">>> Cancelled. Nothing inserted.", flush=True)
            if stop.status:
                self.last_status = stop.status
        except platforms.base.TextDeliveryUnavailable as error:
            if self.indicator is not None and not self._closing.is_set() and not cycle.cancel.is_set():
                self.indicator.show_copy_result(refined_text, str(error))
                self.last_status = "copy_ready"
            else:
                self.last_status = "error"
            print("Text delivery needs explicit copying; no input was sent.", file=sys.stderr)
        except Exception as e:
            from http_clients import error_summary
            print(f"!!! Pipeline Error: {error_summary(e)}", file=sys.stderr)
            self.last_status = "error"
        finally:
            if recovery is not None:
                self._keeper().release(recovery, time.monotonic())  # undelivered: stays until expiry
            self._finish_cycle()

    def _on_paste_delivered(self) -> None:
        """Pipeline thread, inside paste_text: the text is in the target app.

        The HUD shows Done now; PROCESSING and the clipboard wait continue until
        paste_text returns, and the notice logic may then replace the label.
        """
        self.paste_delivered = True
        from indicator import SUCCESS_STATUSES

        if self.last_status not in SUCCESS_STATUSES:
            self.last_status = "success"
        self._notify_ui()

    # ------------------------------------------------------------ pipeline stages
    def _claim_cycle(self) -> _Cycle:
        """Take the cycle created when this capture entered PROCESSING (or a new one)."""
        with self.state_lock:
            cycle = self._cycle
            if cycle is None or cycle.claimed:
                self._cycle_seq += 1
                cycle = _Cycle(self._cycle_seq)
                self._cycle = cycle
            cycle.claimed = True
            return cycle

    def _await_stage(self, stage: _Stage, seconds: float, cycle: _Cycle) -> str:
        """Wait for done, deadline, cancel or shutdown, whichever comes first."""
        deadline = time.monotonic() + max(0.0, float(seconds))
        while True:
            if cycle.cancel.is_set():
                return "cancelled"
            if self._closing.is_set():
                return "closing"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "done" if stage.done.is_set() else "timeout"
            if stage.done.wait(min(0.05, remaining)):
                return "done"

    @staticmethod
    def _pin_ai_generation(refiner):
        """Return a context-manager factory that pins the refiner's memory
        generation read NOW (caller thread) for the stage thread's refine()."""
        read = getattr(refiner, "history_generation", None)
        pinned = getattr(refiner, "pinned_generation", None)
        if callable(read) and callable(pinned):
            try:
                generation = read()
                return lambda: pinned(generation)
            except Exception:
                pass
        return contextlib.nullcontext

    @staticmethod
    def _paste_restore_failed() -> bool:
        """True when typer reports the last paste could not restore the clipboard."""
        try:
            import typer as _typer
            check = getattr(_typer, "last_paste_restore_failed", None)
            return callable(check) and check() is True
        except Exception:
            return False

    @staticmethod
    def _abandon_ai(refiner) -> None:
        """The AI stage was given up: its late reply or failure must not edit memory."""
        abandon = getattr(refiner, "abandon_inflight", None)
        if callable(abandon):
            try:
                abandon()
            except Exception as e:
                print(f"Warning: could not detach the abandoned AI call: {e}", flush=True)

    @staticmethod
    def _raise_for(outcome: str) -> None:
        if outcome == "cancelled":
            raise _Abort("cancelled")
        if outcome == "closing":
            raise _Abort(None)

    def _run_stage(self, fn, seconds: float, cycle: _Cycle, name: str):
        """Run fn on a stage thread; return ("done"|"timeout", stage) or abort."""
        stage = _Stage(fn, name)
        outcome = self._await_stage(stage, seconds, cycle)
        self._raise_for(outcome)
        return outcome, stage

    def _run_stt(self, audio_source, use_llm: bool, live: bool, cycle: _Cycle,
                 live_key_rejected: bool = False, live_rate_limited: bool = False,
                 max_deadline: Optional[float] = None) -> tuple:
        """Transcribe under the speech deadline. Returns (text, notice, notice detail).

        The deadline is effective_stt_deadline(): STT_DEADLINE_SECONDS, longer for long
        audio (capped by ``max_deadline`` when retrying kept audio near expiry). A cloud
        transcriber runs through transcribe_cloud_with_failover, so a refused, failing or
        slow provider gets help from another keyed cloud provider.

        The pipeline owns the one local-Whisper fallback: cloud transcribers are
        called with allow_local_fallback=False, so a cloud request that fails or
        is abandoned at the deadline never starts a second, competing Whisper
        run. A cloud failure or timeout gets one local retry under a second
        deadline, and the HUD says why.
        """
        audio_source = voice_detector.cut_after_voice(audio_source, Config.SAMPLE_RATE)
        seconds = effective_stt_deadline(audio_source)
        if max_deadline is not None:
            seconds = max(0.05, min(seconds, max_deadline))
        captured_live = live  # the capture's mode; ``live`` below is the route that served it
        # Google refused the Live key. Config.live_key_rejected_stt_provider() names the
        # provider that serves the text (the HUD says the same); a different name than the
        # normal provider means a Gemini batch call, which the same key would fail.
        skip_cloud = False
        skip_reason = ""
        live_rate_limited_failover = False
        engine = self.transcriber
        if live and live_key_rejected:
            live = False
            skip_cloud = Config.live_key_rejected_stt_provider() != Config.effective_stt_provider()
            skip_reason = "API key rejected"
        elif live and live_rate_limited and Config.effective_live_stt_provider() == "gemini":
            # Gemini refused the Live call for rate limit or quota: a unary Gemini call
            # now would wait out the same limit. Go to the next keyed cloud provider, or
            # local Whisper.
            live = False
            if Config.effective_stt_provider() == "gemini":
                skip_reason = "rate limited"
                try:
                    fallbacks = configured_cloud_stt_fallbacks("gemini")
                    engine = build_cloud_transcriber(fallbacks[0]) if fallbacks else None
                except Exception as error:
                    print(f"Backup speech provider unavailable: {type(error).__name__}", flush=True)
                    engine = None
                skip_cloud = engine is None
                live_rate_limited_failover = not skip_cloud

        def _call_live():
            backend = self._live_backend(Config.effective_live_stt_provider())
            if cloud_transcriber_name(backend) in CLOUD_STT_PROVIDERS:
                return transcribe_cloud_with_failover(
                    backend, audio_source, deadline_s=seconds, cancel=cycle.cancel)
            return self._live_transcribe(audio_source, allow_local_fallback=False), None

        failover = not skip_cloud and (
            live or cloud_transcriber_name(engine) in CLOUD_STT_PROVIDERS
        )
        if live and not skip_cloud:
            primary = _call_live
        elif failover:
            primary = lambda: transcribe_cloud_with_failover(  # noqa: E731
                engine, audio_source, deadline_s=seconds, cancel=cycle.cancel)
        else:
            primary = lambda: self._transcribe_for_pipeline(  # noqa: E731
                audio_source, use_llm, allow_local_fallback=False)
        if skip_cloud:
            outcome, stage = "skipped", None
        else:
            outcome, stage = self._run_stage(primary, seconds, cycle, "odicto-stt")
            if outcome == "done" and stage.error is None:
                if not failover:
                    return stage.value, "", None
                text, route = stage.value
                if route is None:
                    return text, "", None
                if live_rate_limited_failover:
                    # The Live call hit Gemini's limit; another provider served the batch.
                    used = route.get("used") or cloud_transcriber_name(engine)
                    return text, "stt_failover", stt_failover_detail("gemini", used, "rate_limit")
                if route.get("failover") and route.get("used"):
                    return text, "stt_failover", stt_failover_detail(
                        route.get("primary", ""), route["used"], route.get("error_kind"))
                return text, "", None
        provider = (Config.effective_live_stt_provider() if live else
                    Config.effective_stt_provider())
        backend = self._speech_backend(live)
        if engine_name(backend) == "cohere":
            provider = "cohere"  # the config names Whisper as soon as Setup has deleted the model
        fallback = getattr(backend, "local_fallback", None)
        from http_clients import error_summary

        def _keep(name: str) -> None:
            if outcome == "skipped":
                why = skip_reason
            elif outcome == "done" and stage.error is None:
                why = "no words"
            else:
                why = error_summary(stage.error or TimeoutError())
            print(f"!!! No text from {name} ({why}).", file=sys.stderr, flush=True)
            self._keep_failed_speech(audio_source, cycle, captured_live)

        if provider == "whisper" or not callable(fallback) or _keeps_failed_speech():
            _keep(provider)  # a cloud user never gets a local model unasked
        detail: Optional[str] = None
        if outcome == "skipped":
            print(f"{provider} STT skipped ({skip_reason}); using local Whisper", flush=True)
            if skip_reason == "rate limited":
                notice, detail = "stt_rate_limited", "Gemini limit · local speech"
            else:
                notice = ""
        elif outcome == "done":
            error = stage.error
            print(f"{provider} STT fallback to Whisper ({error_summary(error)})", flush=True)
            if isinstance(error, CloudSttFailed):
                notice, detail = cloud_stt_failure_notice(error)
            else:
                notice = ""
        else:
            print(f"!!! {provider} speech timed out after {seconds:g}s; trying local Whisper.",
                  file=sys.stderr, flush=True)
            notice = "stt_fallback"
        outcome, stage = self._run_stage(lambda: fallback(audio_source), seconds, cycle,
                                         "odicto-stt-local")
        if outcome == "done" and stage.error is None and has_words(stage.value):
            return stage.value, notice, detail
        _keep("local Whisper")

    # ------------------------------------------------------------ kept speech
    def _keeper(self) -> SpeechKeeper:
        keeper = getattr(self, "_speech_keeper", None)
        if keeper is None:
            keeper = self._speech_keeper = SpeechKeeper()
        return keeper

    def _recover_key_label(self) -> str:
        """The recovery shortcut as the HUD writes it; "" when none bound."""
        from indicator import hotkey_label

        return hotkey_label(getattr(self, "recover_hotkey", ""))

    def _kept_label(self) -> str:
        """HUD text for kept speech: names the bound recovery key, or the tray."""
        key = self._recover_key_label()
        return f"Speech failed · {key} to retry" if key else "Speech failed · see tray"

    def _ready_label(self) -> str:
        key = self._recover_key_label()
        return f"Text ready · {key} to paste" if key else "Text ready · see tray"

    def _keep_failed_speech(self, audio, cycle: _Cycle, live: bool) -> None:
        """No engine that may run made text: keep the audio in RAM.

        Always raises: _Abort("speech_kept"), _Abort("nothing_to_recover") if a retried item
        expired or was cleared, or _Abort("stt_timeout") with no audio to keep.
        """
        keeper = self._keeper()
        item = cycle.recovery
        now = time.monotonic()
        if item is not None:
            with _RECENT_LOCK:
                cleared = self._current_history_epoch() != cycle.history_epoch
            if cleared or keeper.remaining(item, now) <= 0:
                raise _Abort("nothing_to_recover")
        elif isinstance(audio, np.ndarray) and audio.size:
            with _RECENT_LOCK:
                seq = self._next_speech_seq_locked()
                keeper.keep(audio, now, seq=seq, gap=cycle.gap, live=live)
        else:
            raise _Abort("stt_timeout")
        print("!!! Speech failed; the audio is kept in memory for a retry.", file=sys.stderr, flush=True)
        self.last_notice_detail = self._kept_label()
        raise _Abort("speech_kept")

    def _retry_kept_for_tray(self, item, epoch: int) -> None:
        """Explicit tray retry: transcribe kept audio into Recent Dictations without pasting."""
        keeper = self._keeper()
        released = False
        try:
            remaining = keeper.remaining(item, time.monotonic())
            audio = item.audio
            if remaining <= 0 or audio is None:
                return
            engine = self._live_backend() if item.live else self.transcriber
            name = Config.effective_live_stt_provider() if item.live else cloud_transcriber_name(engine)
            seconds = max(0.05, min(effective_stt_deadline(audio), remaining))
            if name in CLOUD_STT_PROVIDERS:
                ask = lambda: transcribe_cloud_with_failover(  # noqa: E731
                    build_cloud_transcriber(name), audio, deadline_s=seconds)[0]
            else:
                ask = lambda: engine.transcribe(audio)  # noqa: E731
            stage = _Stage(ask, "odicto-speech-retry")
            try:
                if not stage.done.wait(seconds):
                    raise TimeoutError(f"no answer in {seconds:g}s")
                text = (stage.result() or "").strip()
            except Exception as error:
                from http_clients import error_summary
                print(f"Speech retry failed ({error_summary(error)})", flush=True)
                keeper.release(item, time.monotonic())
                released = True
                if keeper.remaining(item, time.monotonic()) > 0:
                    self._show_idle_status("speech_kept", self._kept_label())
                return
            if not has_words(text):
                print("Speech retry failed (empty answer)", flush=True)
                keeper.release(item, time.monotonic())
                released = True
                if keeper.remaining(item, time.monotonic()) > 0:
                    self._show_idle_status("speech_kept", self._kept_label())
                return
            ready = "Text ready · see tray"
            with _RECENT_LOCK:
                now = time.monotonic()
                if self._current_history_epoch() != epoch or not keeper.consume(item, now):
                    return
                self._remember_locked(text, "spoken", seq=item.seq, live=item.live)
                spoken = self._last_spoken_locked()
                newer_kept = keeper.newest_seq(now)
                is_newest = ((spoken is None or spoken.get("seq", 0) <= item.seq)
                             and (newer_kept is None or newer_kept <= item.seq))
                if is_newest:
                    ready = self._ready_label()
            released = True
            self._log_text("Recovered Transcript", text)
            self._show_idle_status("speech_ready", ready)
        except Exception as error:
            print(f"Speech retry failed: {type(error).__name__}", file=sys.stderr, flush=True)
        finally:
            if not released:
                keeper.release(item, time.monotonic())

    def _recover_speech(self) -> None:
        """RECOVER_HOTKEY: retry the newest kept audio now, or paste the last spoken text."""
        if not self.ready or self.state != AppState.IDLE:
            return
        keeper = self._keeper()
        with _RECENT_LOCK:
            epoch = self._current_history_epoch()
            spoken = self._last_spoken_locked()
            min_seq = spoken.get("seq", 0) + 1 if spoken is not None else 0
            item, busy = keeper.claim_newest(time.monotonic(), min_seq=min_seq)
        if item is not None:
            if not self._start_recovery_cycle(item, history_epoch=epoch):
                keeper.release(item, time.monotonic())
            return
        if busy:
            self._show_idle_status("speech_kept", "Speech failed · retrying")
            return
        if spoken is not None:
            is_live = bool(spoken.get("live") or spoken.get("mode") == "live")
            self._start_recovery_cycle(None, spoken["text"], history_epoch=epoch, live=is_live)
        else:
            self._show_idle_status("nothing_to_recover", None)

    def _start_recovery_cycle(self, item, text: str = "", history_epoch: Optional[int] = None,
                              live: bool = False) -> bool:
        """One pipeline cycle that pastes ``text`` or transcribes kept audio and pastes it."""
        audio = None if text else (item.audio if item is not None else None)
        if not text and audio is None:
            return False
        if history_epoch is None:
            with _RECENT_LOCK:
                history_epoch = self._current_history_epoch()
        with self.state_lock:
            if not self.ready or self.state != AppState.IDLE or self._closing.is_set():
                return False
            self._cycle_seq += 1
            cycle = self._cycle = _Cycle(self._cycle_seq, gap=bool(item is not None and item.gap))
            cycle.recovering = True
            cycle.recovery = item
            cycle.history_epoch = history_epoch
            self.paste_delivered = False
            self.last_status = None
            self.last_notice_detail = None
            self._set_state(AppState.PROCESSING)
        threading.Thread(target=self.process_and_paste, args=(audio, False, "", False, text),
                         kwargs={"live": bool(live or (item is not None and item.live))},
                         daemon=True, name="dictation-recovery").start()
        return True

    def _last_spoken_locked(self) -> Optional[dict]:
        """Newest spoken or dictated entry of the last SPEECH_KEEP_SECONDS (holds _RECENT_LOCK)."""
        cutoff = time.time() - SPEECH_KEEP_SECONDS
        best: Optional[dict] = None
        for entry in self._recent():
            if (entry.get("mode") in ("spoken", "dictation", "live") and entry.get("text")
                    and entry.get("ts", 0) >= cutoff):
                if best is None or entry.get("seq", 0) > best.get("seq", 0):
                    best = entry
        return dict(best) if best is not None else None

    def _last_spoken(self) -> Optional[dict]:
        """The newest spoken or dictated entry of the last SPEECH_KEEP_SECONDS, or None."""
        with _RECENT_LOCK:
            return self._last_spoken_locked()

    def _show_idle_status(self, status: str, detail: Optional[str]) -> None:
        """A HUD message outside a capture; dropped while one runs (the key still works)."""
        with self.state_lock:
            if self.state != AppState.IDLE or self._closing.is_set():
                return
            self.last_notice_detail = detail
            self.last_status = status
        self._notify_ui()

    @staticmethod
    def _log_text(label: str, text: str, timing: str = "") -> None:
        """Transcripts and replies reach dictation.log only with LOG_TRANSCRIPTS=true."""
        text = text or ""
        suffix = f" ({timing})" if timing else ""
        if Config.LOG_TRANSCRIPTS:
            print(f'{label}: "{text}"{suffix}')
        else:
            print(f"{label}: {len(text)} chars{suffix}")

    def _finish_cycle(self) -> None:
        """Idempotent cycle teardown shared by raw and AI pipeline workers."""
        try:
            if self.recorder is not None:
                self.recorder.clear()
            self._cleanup_temp_file()
        except Exception:
            pass
        self._last_cycle_end = time.monotonic()
        with self.state_lock:
            # Keep captions through finalization, then discard this capture's UI data.
            self._live_committed = self.live_preview = ""
            self._cycle = None
            if self._closing.is_set():
                self.paste_delivered = False
                return
            self._set_state(AppState.IDLE)
            # Cleared after IDLE: a HUD sync in between must not see PROCESSING
            # without delivery and redraw the ring under Done.
            self.paste_delivered = False
            print("System Idle. Ready.")

def use_usable_shortcuts() -> None:
    """Bind only shortcuts that work: a saved bad one never keeps Odicto from starting."""
    result, refused = shortcuts.usable(Config.shortcut_values())
    for name in (*shortcuts.FIELDS, "AI_MODIFIER"):
        setattr(Config, name, result[name])
    Config.CTRL_KEEP_CONTEXT_KEYS = tuple(
        key for key in result["CTRL_KEEP_CONTEXT_KEYS"].split(",") if key)
    for refusal in refused:
        now = shortcuts.label(result[refusal.field])
        message = f"{refusal.reason} " + (f"It uses {now} for now." if now else "It is off for now.")
        print(f"Warning: {message}", flush=True)
        if shortcuts.chosen(refusal.field, refusal.value):
            home_notice(f"shortcut_{refusal.field.lower()}", message, "controls")


def leave_without_lock() -> None:
    """End a start that may not hook the keyboard. A running copy is no refusal: exit 75."""
    if _LOCK_REFUSED:
        sys.exit(EXIT_ANOTHER_OWNER)
    print("Cannot start Odicto [lock]: Odicto could not check that only one copy runs. "
          "Restart the computer and try again.", file=sys.stderr, flush=True)
    sys.exit(2)


def stop_for_startup_blockers(blockers) -> None:
    """Print each blocker, lead a macOS user to the missing switch, then exit 2.

    The message comes first and the exit is unconditional: the macOS consent prompt and
    System Settings pane are best effort, so a failure there never changes the outcome.
    No hook is bound before this point or after it.
    """
    for problem in blockers:
        print(f"Cannot start Odicto [{problem.code}]: {problem.message}", file=sys.stderr, flush=True)
    try:
        from platforms.preflight import guide_to_consent
        guide_to_consent(blockers)
    except Exception:
        pass
    sys.exit(2)


if __name__ == "__main__":
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(line_buffering=True)  # type: ignore
        except AttributeError:
            pass

    # STRICT single-instance: take lock, sweep orphans, then construct the app
    # (which binds a system-wide keyboard hook). Never skip this gate.
    use_the_session_hook_lock()
    from platforms.preflight import environment_problems
    startup_blockers = [problem for problem in environment_problems() if problem.severity == "error"]
    if startup_blockers:
        stop_for_startup_blockers(startup_blockers)

    _pid_path = os.path.join(_install_root(), "dictation.pid")
    if not claim_install(_pid_path):
        leave_without_lock()

    # Write PID as soon as we own the install so start scripts can confirm
    # launch without waiting for Whisper load / initialize_app.
    try:
        with open(_pid_path, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
    except Exception as e:
        print(f"Warning: Could not write PID file early: {e}", flush=True)

    # The lock is held: listen for the per-install quit signal (admin-mode stop, no UAC).
    import windows_admin
    windows_admin.start_quit_listener(_install_root(), lambda: globals().get("app"))

    use_usable_shortcuts()
    Config.validate()

    try:
        app = DictationApp(runtime=True)
        app.run()
    finally:
        release_single_instance_lock()
