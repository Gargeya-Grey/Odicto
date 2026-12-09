from collections import deque
import sys
import threading
import time
from time import monotonic
from typing import Callable, List, Optional
import numpy as np
import sounddevice as sd
import soundfile as sf

START_CUE_HZ = 880.0
CUE_SECONDS = 0.08

# Synthetic Windows capture wrappers that mirror whichever device is currently default;
# hiding them from the microphone picker prevents duplicate/confusing choices.
_SYNTHETIC_INPUT_NAMES = frozenset({
    "microsoft sound mapper - input",
    "primary sound capture driver",
})


# Windows MME truncates device names to 31 characters; the same physical
# microphone appears with its full name on the other Windows host APIs, so a
# cut MME name can be expanded back.
_MME_NAME_LIMIT = 31
_FULL_NAME_HOST_APIS = ("Windows WASAPI", "Windows WDM-KS", "Windows DirectSound")


def _full_device_name(name: str, host_api_name: str, devices, hostapis=None) -> str:
    """Full device name for a name MME cut at 31 characters, or ``name`` stripped.

    Pass the raw PortAudio name: a cut that ends in a space is still 31 characters there.

    ``name`` is the MME device name, ``host_api_name`` its host API name, and
    ``devices`` the PortAudio device list (``hostapis`` optional: a
    ``query_hostapis()`` list). When the name is a 31-character MME cut, input
    devices on other host APIs whose name starts with it (case-insensitively)
    and is longer are matched: the first preferred API that has matches decides,
    and exactly one distinct full name replaces the cut. Ambiguous or missing
    matches keep the original name. Metadata only; never raises.
    """
    try:
        if not isinstance(name, str):
            return name
        if host_api_name != "MME" or len(name) != _MME_NAME_LIMIT:
            return name.strip()
        prefix = name.lower()
        if not prefix.strip():
            return name.strip()
        if hostapis is None:
            hostapis = list(sd.query_hostapis())
        api_names = []
        for api in hostapis:
            try:
                api_names.append(str(api.get("name", "")))
            except Exception:
                api_names.append("")
        found = {}
        for info in devices:
            try:
                if int(info.get("max_input_channels", 0)) <= 0:
                    continue
                other = str(info.get("name", "")).strip()
                if len(other) <= len(name) or not other.lower().startswith(prefix):
                    continue
                api_idx = int(info.get("hostapi", -1))
                api_name = api_names[api_idx] if 0 <= api_idx < len(api_names) else ""
                if not api_name or api_name == host_api_name:
                    continue
                found.setdefault(api_name, set()).add(other)
            except Exception:
                continue
        for api in _FULL_NAME_HOST_APIS:
            matches = found.get(api)
            if matches:
                return next(iter(matches)) if len(matches) == 1 else name.strip()
        return name.strip()
    except Exception:
        return name.strip() if isinstance(name, str) else name


def _preferred_host_api_index() -> Optional[int]:
    """Host API index of PortAudio's default input device, or None if unavailable."""
    try:
        info = sd.query_devices(kind="input")
        if isinstance(info, dict) and "hostapi" in info:
            return int(info["hostapi"])
    except Exception:
        pass
    return None


def _default_input_index() -> Optional[int]:
    """PortAudio index of the system default input device, or None."""
    try:
        default = getattr(sd.default, "device", None)
        idx = default[0] if isinstance(default, (list, tuple)) and len(default) >= 1 else default
        if isinstance(idx, (int, np.integer)) and int(idx) >= 0:
            return int(idx)
    except Exception:
        pass
    try:
        info = sd.query_devices(kind="input")
        if isinstance(info, dict) and "index" in info and int(info["index"]) >= 0:
            return int(info["index"])
    except Exception:
        pass
    return None


def list_input_devices() -> List[dict]:
    """Clean, deduplicated list of available microphones on the OS default host API.

    MME names cut at 31 characters are expanded to the device's full name (see
    ``_full_device_name``); ``index`` stays the MME index. Metadata queries
    only: never opens a stream and never raises. Each row has ``index``,
    ``name``, ``host_api``, and ``default``.
    """
    try:
        devices = list(sd.query_devices())
    except Exception:
        return []
    try:
        hostapis = list(sd.query_hostapis())
    except Exception:
        hostapis = []
    preferred_api = _preferred_host_api_index()
    default_idx = _default_input_index()
    default_name = ""
    if default_idx is not None and 0 <= default_idx < len(devices):
        default_name = str(devices[default_idx].get("name", "")).strip().lower()

    def _host_name(api_index: int) -> str:
        try:
            return str(sd.query_hostapis(api_index)["name"])
        except Exception:
            return ""

    def _collect(api_filter: Optional[int]) -> List[dict]:
        rows: List[dict] = []
        seen: set = set()
        pending: list = []
        expanded_by: dict = {}
        for index, info in enumerate(devices):
            try:
                if int(info.get("max_input_channels", 0)) <= 0:
                    continue
                api_idx = int(info.get("hostapi", -1))
                if api_filter is not None and api_idx != api_filter:
                    continue
                name = str(info.get("name", "")).strip()
                norm = name.lower()
                if not name or norm in _SYNTHETIC_INPUT_NAMES:
                    continue
                api_name = _host_name(api_idx)
                full = _full_device_name(str(info.get("name", "")), api_name, devices, hostapis)
                full_norm = full.lower()
                if full_norm != norm and full_norm in expanded_by:
                    # Two devices would show the same full name: neither is expanded.
                    expanded_by[full_norm].add(index)
                elif full_norm != norm:
                    expanded_by[full_norm] = {index}
                is_default = (index == default_idx) or (
                    bool(default_name) and norm == default_name and api_idx == preferred_api
                )
                pending.append((index, name, norm, full, full_norm, api_name, is_default))
            except Exception:
                continue
        for index, name, norm, full, full_norm, api_name, is_default in pending:
            try:
                if full_norm != norm and (len(expanded_by.get(full_norm, ())) > 1
                                          or any(other == full_norm for _, _, other, *_ in pending)):
                    full, full_norm = name, norm
                if full_norm in seen:
                    continue
                seen.add(full_norm)
                rows.append({
                    "index": index,
                    "name": full,
                    "host_api": api_name,
                    "default": bool(is_default),
                })
            except Exception:
                continue
        return rows

    rows = _collect(preferred_api)
    if not rows and preferred_api is not None:
        rows = _collect(None)
    return rows


def resolve_input_device(wanted: str) -> Optional[tuple]:
    """Resolve a saved microphone name to ``(index, name)``, or None if not connected.

    Prefers the OS default host API, matches exact names first, then handles Windows
    MME's 31-character truncation via prefix matching, then unambiguous substring match.
    Metadata queries only: never opens a stream and never raises.
    """
    target = (wanted or "").strip().lower()
    if not target:
        return None
    try:
        devices = list(sd.query_devices())
    except Exception:
        return None
    preferred_api = _preferred_host_api_index()
    candidates = []
    for index, info in enumerate(devices):
        try:
            if int(info.get("max_input_channels", 0)) <= 0:
                continue
            name = str(info.get("name", "")).strip()
            norm = name.lower()
            if not name or norm in _SYNTHETIC_INPUT_NAMES:
                continue
            api_idx = int(info.get("hostapi", -1))
            candidates.append((index, name, norm, api_idx))
        except Exception:
            continue
    if not candidates:
        return None

    def _prefix_match(a: str, b: str) -> bool:
        return min(len(a), len(b)) >= 20 and (a.startswith(b) or b.startswith(a))

    pools = (
        [c for c in candidates if preferred_api is not None and c[3] == preferred_api],
        candidates,
    )
    for pool in pools:
        for index, name, norm, _ in pool:
            if norm == target:
                return index, name
        prefixed = [(len(norm), index, name) for index, name, norm, _ in pool if _prefix_match(norm, target)]
        if prefixed:
            # The longest name that shares the prefix is the closest device: a short complete name
            # that happens to start a longer saved name is another microphone.
            _, index, name = max(prefixed, key=lambda hit: hit[0])
            return index, name
    for pool in pools:
        hits = [(index, name) for index, name, norm, _ in pool if target in norm]
        if len(hits) == 1:
            return hits[0]
    return None


class _MicrophoneOpenFailed(RuntimeError):
    """Every open attempt failed and no stream was left half-open."""


class AudioRecorder:
    """Always-on input stream with a ring buffer.

    The stream is opened once (startup) and left running, so pressing the hotkey
    costs zero device-open/prime latency — the mic is already delivering audio.
    ``start()`` only flips the capture flag; the callback copies the same chunks
    into the ring buffer and the active session buffer. This prevents the first
    ~50-100ms of speech from being lost while Windows opens the device.
    """

    # Ring buffer size in seconds. Long enough to always retain the pre-roll
    # window we need to bridge a key press, short enough to bound memory (~1MB).
    RING_SECONDS: int = 5
    # Pre-roll copied into a session when recording starts (seconds).
    PRE_ROLL_SECONDS: float = 0.4
    # Callback silence (seconds) that counts as a gap in, or death of, the stream.
    GAP_SECONDS: float = 3.0
    # Peak (full scale 1.0) below which a whole second of input is a dead endpoint.
    # About 33 steps of 16-bit audio; room noise on any real mic is higher.
    DEAD_PEAK: float = 1e-3
    # HUD voice bands: log-spaced from BANDS_LO_HZ to BANDS_HI_HZ. Band power in dB maps
    # BANDS_FLOOR_DB..BANDS_CEIL_DB to 0..1. Speech carries less energy higher up, so each
    # band above the lowest gains BANDS_TILT_DB; without it a fricative never lights the top row.
    # First calibration, before any real-microphone tuning.
    BANDS_LO_HZ: float = 90.0
    BANDS_HI_HZ: float = 6000.0
    BANDS_FLOOR_DB: float = -60.0
    BANDS_CEIL_DB: float = -22.0
    BANDS_TILT_DB: float = 2.0
    # Host buffer (seconds) for the Windows MME host API. With "low", 4 busy threads cost
    # 0.25 to 2.3 s of audio in 6 s; with 1.0 they cost none (docs/engineering-notes.md,
    # "Microphone host buffers"). Other host APIs were not measured and keep "low".
    MME_LATENCY_SECONDS: float = 1.0

    def __init__(self, sample_rate: int = 16000, channels: int = 1, max_seconds: float = 0,
                 *, start_cue_enabled: bool = False, input_device: str = "") -> None:
        """Initializes the audio recorder and opens the persistent input stream.

        Args:
            sample_rate: The sample rate for recording, default 16000 (Whisper optimized).
            channels: The number of audio channels, default 1 (mono).
            max_seconds: Longest session kept, in seconds; 0 means no limit.
            start_cue_enabled: Play a soft beep when recording starts.
            input_device: Preferred microphone name; blank uses the system default.
        """
        self.sample_rate: int = sample_rate
        self.start_cue_enabled = start_cue_enabled
        self.channels: int = channels
        self._preferred_device: str = (input_device or "").strip()
        self._device_fallback: bool = False
        self.recording: bool = False
        self.audio_data: List[np.ndarray] = []
        self.last_audio_array: Optional[np.ndarray] = None
        self._stream: Optional[sd.InputStream] = None
        self._lock: threading.Lock = threading.Lock()
        self._stream_lock = threading.RLock()
        self._callback_ready = threading.Event()
        # Session quality flags. A gap or overflow keeps the audio and flags it;
        # the limit stops appending. stop() publishes them as last_capture_*.
        self._session_gap = False
        self._session_limited = False
        self._session_frames = 0
        try:
            max_seconds = float(max_seconds or 0)
        except (TypeError, ValueError):
            max_seconds = 0.0
        self.max_seconds: float = max(0.0, max_seconds)
        self._max_samples = int(sample_rate * self.max_seconds)
        self._limit_callback: Optional[Callable[[], None]] = None
        self.last_capture_gap: bool = False
        self.last_capture_limited: bool = False
        self._device_index = None
        # Smoothed peak level 0..1 for the live UI waveform (updated from audio callback).
        self._level: float = 0.0
        # Warnings are deferred to the runtime heartbeat, away from audio input.
        self._last_status_log: float = 0.0
        self._STATUS_LOG_MIN_INTERVAL = 5.0
        # Ring buffer (persistent, always capturing) and its per-session window.
        self._ring = deque()
        self._ring_frames = 0
        self._ring_samples = int(sample_rate * self.RING_SECONDS)
        self._session_samples = int(sample_rate * self.PRE_ROLL_SECONDS)
        # Optional live-STT listeners. Invoked on the audio thread with a copy
        # of each captured mono chunk; listeners must never block.
        self._chunk_listeners: List[Callable[[np.ndarray], None]] = []
        self._closed = threading.Event()
        self._last_callback = time.monotonic()
        self._callback_count = 0
        self._pending_status = None
        self._input_peak = 0.0
        self._device_info = {}
        self._last_capture_signal = None
        # Set when a dead-quiet reconnect ran; cleared by the next real signal.
        self._dead_reopened = False
        # Each opened stream gets a generation; only the current one may write.
        # A stream that survived a failed close can never feed the ring/session.
        self._generation = 0
        # Streams whose abort/close failed; retried before reopen and at close().
        self._stale_streams: List[object] = []

        # Open the device once. At login the WASAPI endpoint may not exist yet,
        # so retry with backoff instead of failing the whole app on first try.
        self._open_persistent_stream()

    def _input_latency(self, device=None):
        """Latency for the device about to open: deep for Windows MME, else "low".

        ``device`` is the index about to open (a fallback choice); None means the cached
        index, or the default input. Metadata queries only; this never opens a stream.
        Any failure gives "low".
        """
        if sys.platform != "win32":
            return "low"
        try:
            index = self._device_index if device is None else device
            info = sd.query_devices(kind="input") if index is None else sd.query_devices(index)
            if str(sd.query_hostapis(info["hostapi"])["name"]) == "MME":
                return self.MME_LATENCY_SECONDS
        except Exception:
            pass
        return "low"

    # Input device names to prefer when PortAudio has no default input, best first. WSLg gives
    # an ALSA "pulse" device (libasound2-plugins) and no default.
    FALLBACK_INPUT_NAMES = ("pulse", "pipewire", "default")

    def _fallback_input_device(self):
        """Index of an input device to use when PortAudio has no default input, else None.

        Only used when no device is chosen (``_device_index`` is None) and the default input
        query fails: "pulse", then "pipewire", then "default", then the first input device.
        A system with a default input, or no input device at all, gets None, which keeps the
        old behaviour. Metadata queries only; this never opens a stream and never raises.
        """
        try:
            sd.query_devices(kind="input")
            return None
        except Exception:
            pass
        try:
            inputs = [(index, str(info["name"])) for index, info in enumerate(sd.query_devices())
                      if int(info["max_input_channels"]) > 0]
        except Exception:
            return None
        if not inputs:
            return None
        for wanted in self.FALLBACK_INPUT_NAMES:
            for index, name in inputs:
                if name.strip().lower() == wanted:
                    return index, name
        return inputs[0]

    def _open_persistent_stream(self, delays=(0.0, 0.5, 1.0, 2.0, 4.0)) -> None:
        """Open and start the always-on input stream, retrying a cold audio stack."""
        last_error: Optional[BaseException] = None
        for attempt, delay in enumerate(delays):
            if self._closed.is_set():
                return
            if delay:
                time.sleep(delay)
            stream = None
            with self._lock:
                self._generation += 1
                generation = self._generation

            def bound_callback(indata, frames, time_info, status, _gen=generation):
                self._callback(indata, frames, time_info, status, _generation=_gen)

            device = self._device_index
            using_preferred = False
            if device is None and self._preferred_device:
                resolved = resolve_input_device(self._preferred_device)
                if resolved is not None:
                    device = resolved[0]
                    using_preferred = True
                    self._device_fallback = False
                    if attempt == 0:
                        print(f"Using preferred microphone '{resolved[1]}' (device {device}).", flush=True)
                else:
                    self._device_fallback = True
                    if attempt == 0:
                        print(
                            f"Preferred microphone '{self._preferred_device}' not connected; "
                            "using system default.",
                            flush=True,
                        )
            elif device is None:
                self._device_fallback = False
            if device is None:
                fallback = self._fallback_input_device()
                if fallback is not None:
                    device = fallback[0]
                    print(f"No default microphone; using '{fallback[1]}' (device {device}).", flush=True)
            device_choices = (device, None) if using_preferred else (device,)
            for chosen in device_choices:
                if chosen is None and using_preferred:
                    self._device_fallback = True
                    print(
                        f"Preferred microphone '{self._preferred_device}' could not open; "
                        "falling back to system default.",
                        flush=True,
                    )
                    fallback = self._fallback_input_device()
                    if fallback is not None:
                        chosen = fallback[0]
                preferred = self._input_latency(chosen)
                # A driver may refuse the deep buffer; the same attempt then tries "low".
                for latency in ((preferred, "low") if preferred != "low" else ("low",)):
                    stream = None
                    try:
                        stream = sd.InputStream(
                            device=chosen,
                            samplerate=self.sample_rate,
                            channels=self.channels,
                            callback=bound_callback,
                            dtype="float32",
                            blocksize=1024,
                            latency=latency,
                        )
                        if self._closed.is_set():
                            stream.close()
                            return
                        stream.start()
                        self._stream = stream
                        # Metadata only, off the audio callback; no second capture stream.
                        try:
                            index = stream.device
                            if isinstance(index, (int, np.integer)):
                                self._device_index = int(index)
                                info = sd.query_devices(int(index))
                                api_name = str(sd.query_hostapis(info["hostapi"])["name"])
                                name = _full_device_name(str(info["name"]), api_name, list(sd.query_devices()))
                                self._device_info = {"index": int(index), "name": name,
                                                     "host_api": api_name,
                                                     "sample_rate": self.sample_rate, "channels": self.channels}
                        except Exception:
                            self._device_info = {}
                        if attempt:
                            print(
                                f"Microphone ready after {attempt + 1} attempts.",
                                flush=True,
                            )
                        return
                    except Exception as e:
                        last_error = e
                        print(f"Microphone not ready ({e}); retrying...", flush=True)
                        if stream is not None:
                            try:
                                stream.abort()
                            except Exception:
                                pass
                            # A failed close propagates unchanged: it must never
                            # authorize another open (see _MicrophoneOpenFailed).
                            try:
                                stream.close(ignore_errors=False)
                            except Exception:
                                self._stale_streams.append(stream)
                                raise
        raise _MicrophoneOpenFailed(
            f"Could not open microphone after {len(delays)} attempts: {last_error}"
        ) from last_error

    def _refresh_device_list(self) -> None:
        """Re-enumerate PortAudio devices so a re-plugged endpoint gets a fresh index."""
        try:
            sd._terminate()
        except Exception:
            pass
        try:
            sd._initialize()
        except Exception:
            pass

    def _retry_stale_streams(self) -> bool:
        """Retry closing streams whose earlier close failed; True when none remain."""
        remaining = []
        for stream in self._stale_streams:
            try:
                try:
                    stream.abort()
                except Exception:
                    pass
                stream.close(ignore_errors=False)
            except Exception:
                remaining.append(stream)
        self._stale_streams = remaining
        return not remaining

    def _reopen_stream(self) -> None:
        """Reopen the cached device; on failure refresh PortAudio and use the default."""
        try:
            self._open_persistent_stream(delays=(0.0,))
            return
        except _MicrophoneOpenFailed as e:
            if self._closed.is_set():
                raise
            print(f"Cached microphone failed ({e}); refreshing device list...", flush=True)
        # The cached index can point at a removed or renumbered endpoint.
        self._refresh_device_list()
        self._device_index = None
        self._device_info = {}
        self._open_persistent_stream(delays=(0.0,))

    def set_limit_callback(self, fn: Optional[Callable[[], None]]) -> None:
        """Register fn, called once per session when max_seconds is reached.

        fn runs on a new daemon thread, never on the audio callback thread and
        never while recorder locks are held.
        """
        with self._lock:
            self._limit_callback = fn

    def _fire_limit_callback(self, fn: Callable[[], None]) -> None:
        def run() -> None:
            try:
                fn()
            except Exception as e:
                print(f"Recording limit handler failed: {e}", flush=True)
        try:
            threading.Thread(target=run, name="odicto-rec-limit", daemon=True).start()
        except Exception:
            pass

    def active_device_name(self) -> str:
        """Cached name of the currently open microphone, or '' if unknown. Never queries PortAudio."""
        info = getattr(self, "_device_info", None)
        return str(info.get("name", "")).strip() if isinstance(info, dict) else ""

    def health_snapshot(self) -> dict:
        """Observe the existing stream; never reopen or alter the microphone."""
        with self._lock:
            latest = self._ring[-1] if self._ring else None
            peak = self._input_peak
            callback_count = self._callback_count
            status, self._pending_status = self._pending_status, None
        if status is not None:
            self._log_status_throttled(status)
        # Snapshot calculation uses an immutable chunk outside the callback lock.
        # Silence is legitimate input, never a reason to reset a microphone.
        rms = float(np.sqrt(np.mean(latest * latest))) if latest is not None and latest.size else 0.0
        return {"callback_age_s": round(time.monotonic() - self._last_callback, 2),
                "callback_count": callback_count,
                "closed": self._closed.is_set(), "device": dict(self._device_info),
                "preferred_device": getattr(self, "_preferred_device", ""),
                "device_fallback": bool(getattr(self, "_device_fallback", False)),
                "input_peak": round(peak, 6), "input_rms": round(rms, 6),
                "last_capture": dict(self._last_capture_signal) if self._last_capture_signal else None}

    def _log_status_throttled(self, status: object) -> None:
        """Log deferred PortAudio warnings from the runtime heartbeat."""
        now = time.monotonic()
        if (now - self._last_status_log) < self._STATUS_LOG_MIN_INTERVAL:
            return
        self._last_status_log = now
        try:
            print(f"Audio stream status: {status}", flush=True)
        except Exception:
            pass

    def _callback(self, indata: np.ndarray, frames: int, time: object, status: object,
                  _generation: Optional[int] = None) -> None:
        """Internal callback for sounddevice input stream to capture audio chunks.

        Streams pass their generation; a stale one returns at once. Direct calls
        (no generation) are treated as the current stream.
        """
        if _generation is not None and _generation != self._generation:
            return
        # Live meter (outside lock first for RMS compute, then short lock for store).
        try:
            peak = float(np.max(np.abs(indata))) if indata.size else 0.0
            # Soft-knee so quiet speech still moves the waveform.
            level = min(1.0, peak * 3.2)
        except Exception:
            peak = level = 0.0
        limit_fn = None
        with self._lock:
            if self._closed.is_set():
                return
            if _generation is not None and _generation != self._generation:
                return
            now = monotonic()
            if now - self._last_callback > self.GAP_SECONDS:
                # Stale pre-roll must not bridge a gap; the session keeps its audio.
                self._ring.clear()
                self._ring_frames = 0
                if self.recording:
                    self._session_gap = True
            if self.recording and getattr(status, "input_overflow", False):
                self._session_gap = True
            self._last_callback = now
            if peak >= self.DEAD_PEAK:
                self._dead_reopened = False  # signal is back: a later dead spell may reconnect again
            self._callback_count += 1
            self._input_peak = peak
            if status:
                # No disk/console I/O in the real-time callback.
                self._pending_status = status
            chunk = indata.copy()
            # Always keep the ring fresh; drop the oldest data when it overflows.
            self._ring.append(chunk)
            self._ring_frames += len(chunk)
            while self._ring and self._ring_frames > self._ring_samples:
                excess = self._ring_frames - self._ring_samples
                oldest = self._ring[0]
                if len(oldest) <= excess:
                    self._ring_frames -= len(self._ring.popleft())
                else:
                    self._ring[0] = oldest[excess:].copy()
                    self._ring_frames -= excess
            if self.recording:
                # Session buffer is always 1D mono float32 (pre-roll is mixed in
                # start()); mix multi-channel frames down to mono and flatten so
                # concatenation in stop() never mixes dimensions.
                if chunk.ndim > 1:
                    if chunk.shape[1] > 1:
                        session_chunk = np.mean(chunk, axis=1).reshape(-1)
                    else:
                        session_chunk = chunk.reshape(-1)
                else:
                    session_chunk = chunk
                listeners = []
                if self._max_samples:
                    room = self._max_samples - self._session_frames
                    if room <= 0:
                        session_chunk = None
                        if not self._session_limited:
                            # Pre-roll alone filled a very small limit.
                            self._session_limited = True
                            limit_fn = self._limit_callback
                    elif len(session_chunk) >= room:
                        session_chunk = session_chunk[:room]
                        self._session_limited = True
                        limit_fn = self._limit_callback
                if session_chunk is not None:
                    self.audio_data.append(session_chunk)
                    self._session_frames += len(session_chunk)
                    listeners = list(self._chunk_listeners)
                # Exponential smooth toward current peak.
                self._level = (0.55 * self._level) + (0.45 * level)
            else:
                listeners = []
                self._level = 0.0
            self._callback_ready.set()
        if limit_fn is not None:
            # Exactly once per session: only the chunk that fills the last room
            # reaches here. The handler runs off the audio thread, lock-free.
            self._fire_limit_callback(limit_fn)
        for fn in listeners:
            try:
                fn(session_chunk)
            except Exception:
                pass

    def get_level(self) -> float:
        """Returns a smoothed 0..1 mic level for the visualizer."""
        with self._lock:
            return self._level

    def get_waveform(self, n: int) -> list:
        """Cheap per-bar envelope from the latest captured samples.

        Splits the most recent callback chunk into ``n`` RMS buckets so
        the HUD tracks the actual voice instead of a synthetic sine. O(chunk).
        """
        n = max(1, int(n))
        with self._lock:
            if not self.recording or not self.audio_data:
                return [0.0] * n
            arr = np.asarray(self.audio_data[-1], dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return [0.0] * n
        if arr.size < n:
            # Repeat-pad so quiet/short callbacks still fill the bars.
            reps = int(np.ceil(n / max(1, arr.size)))
            arr = np.tile(arr, reps)[: n]
        # Vectorized bucket RMS — one reduce, no Python loop over samples.
        usable = (arr.size // n) * n
        if usable <= 0:
            return [0.0] * n
        shaped = arr[:usable].reshape(n, -1)
        rms = np.sqrt(np.mean(shaped * shaped, axis=1))
        # Speech is often quiet in float32; a modest gain keeps peaks readable.
        levels = np.clip(rms * 5.5, 0.0, 1.0)
        return levels.astype(np.float32).tolist()

    def get_bands(self, n: int = 5) -> list:
        """Spectral band levels of the newest callback block, lowest band first, each 0..1."""
        n = max(1, int(n))
        with self._lock:
            if not self.recording or not self.audio_data:
                return [0.0] * n
            block = np.asarray(self.audio_data[-1], dtype=np.float32).reshape(-1)
        if block.size < 2:
            return [0.0] * n
        window = np.hanning(block.size)
        spectrum = np.abs(np.fft.rfft(block * window)) ** 2
        # One-sided spectrum scaled so a sine of amplitude A reads A**2 / 2 in its band.
        spectrum *= 2.0 / (block.size * float(np.sum(window * window)))
        freqs = np.fft.rfftfreq(block.size, 1.0 / self.sample_rate)
        top = min(self.BANDS_HI_HZ, self.sample_rate / 2.0)
        edges = np.geomspace(self.BANDS_LO_HZ, top, n + 1)
        band = np.searchsorted(edges, freqs, side="right") - 1
        inside = (band >= 0) & (band < n)
        power = np.bincount(band[inside], weights=spectrum[inside], minlength=n)
        db = 10.0 * np.log10(power + 1e-12) + self.BANDS_TILT_DB * np.arange(n)
        levels = (db - self.BANDS_FLOOR_DB) / (self.BANDS_CEIL_DB - self.BANDS_FLOOR_DB)
        return np.clip(levels, 0.0, 1.0).astype(np.float32).tolist()

    def add_chunk_listener(self, fn: Callable[[np.ndarray], None]) -> None:
        """Register a live-audio consumer (called from the input callback)."""
        with self._lock:
            if fn not in self._chunk_listeners:
                self._chunk_listeners.append(fn)

    def remove_chunk_listener(self, fn: Callable[[np.ndarray], None]) -> None:
        with self._lock:
            self._chunk_listeners = [x for x in self._chunk_listeners if x != fn]

    def start(self) -> None:
        """Reuse healthy input; reconnect a stale endpoint before capture."""
        with self._stream_lock:
            if self._closed.is_set():
                raise RuntimeError("Microphone closed; restart Odicto")
            dead_quiet = not self.recording and self._ring_is_dead_quiet()
            if not self.recording and (
                time.monotonic() - self._last_callback > self.GAP_SECONDS or dead_quiet
            ):
                # A USB endpoint can return while its old stream stays dead,
                # or keeps calling back with near-zero samples. Reconnect only
                # on demand, after closing the previous stream.
                if dead_quiet:
                    self._dead_reopened = True
                if self._stream is not None:
                    stream = self._stream
                    # Retire the old stream's generation first: if the driver
                    # keeps it alive, its callbacks are ignored from now on.
                    with self._lock:
                        self._generation += 1
                    try:
                        stream.abort()
                    except Exception:
                        pass  # close() below decides whether the stream is gone
                    try:
                        stream.close(ignore_errors=False)
                    except Exception:
                        # A dead stream that refuses to close must not wedge
                        # every later start(); this attempt still fails, so no
                        # second endpoint opens on top of it now. Keep the
                        # handle so later reopen/close() can retry closing it.
                        self._stale_streams.append(stream)
                        raise
                    finally:
                        self._stream = None
                if not self._retry_stale_streams():
                    # Never open a second endpoint while a native stream that
                    # refuses to close may still be alive.
                    raise RuntimeError(
                        "Microphone is still held by a previous stream; reconnect it or restart Odicto"
                    )
                with self._lock:
                    self._ring.clear()
                    self._ring_frames = 0
                self._callback_ready.clear()
                self._reopen_stream()
                if not self._callback_ready.wait(1.0):
                    raise RuntimeError("Microphone unavailable; reconnect it and try again")
            self._start_capture()

    def _ring_is_dead_quiet(self) -> bool:
        """True when the last second or more of input is below any live mic's noise floor.

        A stream can stay open and keep its callbacks coming while the endpoint
        behind it delivers near-zero samples (a fresh stream on the same device
        then hears normally). A working microphone, even in a silent room, sits
        well above ``DEAD_PEAK``; quiet speech is far above it. Checked only at
        hotkey time, on the existing ring, so it never opens a device by itself.
        """
        with self._lock:
            # One reconnect per quiet spell: a muted or noise-gated mic is also
            # silent after a reopen, and must not reopen on every press.
            if self._dead_reopened or self._ring_frames < self.sample_rate:
                return False
            parts = list(self._ring)  # chunks are never mutated after they are queued
        peak = max((float(np.max(np.abs(part))) for part in parts if part.size), default=0.0)
        return peak < self.DEAD_PEAK

    def _start_capture(self) -> None:
        with self._lock:
            if self.recording:
                return
            if (self._closed.is_set() or self._stream is None
                    or time.monotonic() - self._last_callback > self.GAP_SECONDS):
                raise RuntimeError("Microphone stopped; restart Odicto")
            self._quiet_frame_power = self._idle_noise_power()
            # Seed the session with the tail of the always-running ring buffer so
            # the first spoken syllable (which often starts before Windows would
            # have delivered the first callback) is not clipped.
            pre_roll: List[np.ndarray] = []
            pre_len = 0
            for part in reversed(self._ring):
                if pre_len + len(part) > self._session_samples:
                    keep = max(0, self._session_samples - pre_len)
                    if keep > 0:
                        pre_roll.insert(0, part[-keep:])
                    break
                pre_roll.insert(0, part)
                pre_len += len(part)
            # Chunks can be multi-channel (CHANNELS=2); mix the pre-roll to mono
            # now so the session stays 1D and concatenation in stop() is clean.
            if pre_roll:
                if self.channels > 1:
                    pre_mono = [np.mean(part, axis=1) for part in pre_roll]
                    pre_roll = pre_mono
                elif pre_roll[0].ndim > 1:
                    # channels=1 but chunks arrived 2D (tests / drivers that
                    # always emit (frames,1)) — flatten each chunk.
                    pre_roll = [part.reshape(-1) for part in pre_roll]
            if self._max_samples and sum(len(part) for part in pre_roll) > self._max_samples:
                # Keep the newest pre-roll when the limit is shorter than it.
                kept: List[np.ndarray] = []
                kept_len = 0
                for part in reversed(pre_roll):
                    take = min(len(part), self._max_samples - kept_len)
                    if take <= 0:
                        break
                    kept.insert(0, part[-take:])
                    kept_len += take
                pre_roll = kept
            self.audio_data = pre_roll
            self._session_frames = sum(len(part) for part in pre_roll)
            self._preroll_frames = self._session_frames
            self._session_gap = False
            self._session_limited = False
            self.last_capture_gap = False
            self.last_capture_limited = False
            self.last_audio_array = None
            self._level = 0.0
            self.recording = True
            # Listener delivery stays ordered with the input callback. Consumers
            # only enqueue chunks and must not block or re-enter the recorder.
            for part in pre_roll:
                for listener in self._chunk_listeners:
                    try:
                        listener(part)
                    except Exception:
                        pass

    def _frame_power(self, audio: np.ndarray) -> np.ndarray:
        frame = max(1, self.sample_rate // 50)
        whole = audio.size // frame * frame
        blocks = audio[:whole].reshape(-1, frame)
        power = np.einsum("ij,ij->i", blocks, blocks) / frame
        tail = audio[whole:]
        if tail.size:
            power = np.append(power, np.dot(tail, tail) / tail.size)
        return power

    def _idle_noise_power(self) -> float:
        """Use half a second of stable, low-level room tone before the pre-roll."""
        count = self.sample_rate // 2
        end = self._ring_frames - self._session_samples
        if end < count or count == 0:
            return 0.0
        offset = 0
        parts = []
        for chunk in self._ring:
            first = max(0, end - count - offset)
            last = min(len(chunk), end - offset)
            if first < last:
                parts.append(chunk[first:last])
            offset += len(chunk)
            if offset >= end:
                break
        reference = np.concatenate(parts, axis=0)
        if reference.ndim == 2:
            reference = reference.mean(axis=1)
        power = self._frame_power(reference)
        low, median, high = np.percentile(power, (10, 50, 90))
        # A loud or changing reference can contain speech. Disable adaptive
        # filtering for that capture instead of learning the speaker as noise.
        if high > 0.003 ** 2 or high > 1.6 * low:
            return 0.0
        return float(median * 1.6)

    def stop(self, filepath: Optional[str] = None, *, filter_room_noise: bool = True) -> bool:
        """Stops recording and keeps the captured buffer in memory.

        Optionally saves to a WAV file when a filepath is provided (debug / fallback).
        The hot path should leave filepath=None to avoid disk IO latency.

        Args:
            filepath: Optional path to save the audio file.
            filter_room_noise: Ignore calibrated room noise for batch dictation.
                Live captions already have a recognizer listening to the full stream.

        Captured audio is never discarded because of an overflow or a callback
        gap: it is kept and flagged in ``last_capture_gap``. ``last_capture_limited``
        is True when the session reached ``max_seconds``.

        Returns:
            bool: True if audio above the calibrated room noise was captured.

        Raises:
            RuntimeError: The stream died and the session holds no audio at all.
        """
        with self._lock:
            if not self.recording:
                return False
            self.recording = False
            self._level = 0.0
            stream_dead = time.monotonic() - self._last_callback > self.GAP_SECONDS
            self.last_capture_gap = self._session_gap or stream_dead
            self.last_capture_limited = self._session_limited
            chunks = self.audio_data
            self.audio_data = []
            self._session_frames = 0
            if not any(len(part) for part in chunks):
                self.last_audio_array = None
                if stream_dead:
                    raise RuntimeError("Microphone interrupted; please record again")
                return False

        # A long capture must not hold the callback lock during allocation/copy.
        data: np.ndarray = np.concatenate(chunks, axis=0)

        # Flatten to 1D float32 for faster-whisper (skips disk write/read).
        # Session chunks are already mono (mixed in the callback); this is a
        # safety net for pre-roll or legacy paths that left 2D data.
        arr = np.asarray(data, dtype=np.float32)
        if arr.ndim > 1:
            if arr.shape[1] > 1:
                arr = np.mean(arr, axis=1)
            else:
                arr = arr.reshape(-1)
        self.last_audio_array = np.ascontiguousarray(arr, dtype=np.float32)
        # Retain only magnitude statistics after pipeline cleanup, so status can
        # assess completed speech rather than whatever room noise happens now.
        self._last_capture_signal = {"seconds": round(arr.size / self.sample_rate, 2),
                                     "rms": round(float(np.sqrt(np.dot(arr, arr) / arr.size)), 6) if arr.size else 0.0}

        if filepath:
            try:
                sf.write(filepath, data, self.sample_rate)
            except Exception as e:
                print(f"Warning: Failed to write debug WAV to {filepath}: {e}")
        if self.last_capture_gap or not filter_room_noise:
            return bool(np.any(arr))
        # With no usable calibration, only digital silence is eligible.
        active = np.flatnonzero(self._frame_power(arr) > self._quiet_frame_power)
        if not active.size:
            return False
        # Preserve the complete utterance, including internal pauses. Leave
        # 300 ms after the last active frame for soft word endings.
        frame = max(1, self.sample_rate // 50)
        if self.start_cue_enabled and self._only_start_cue(arr, active, frame):
            return False
        end = (active[-1] + 1) * frame + int(self.sample_rate * 0.3)
        if arr.size - end >= self.sample_rate // 2:
            self.last_audio_array = self.last_audio_array[:end]
        return True

    def _only_start_cue(self, audio: np.ndarray, active: np.ndarray, frame: int) -> bool:
        """Test whether the known start tone explains all above-floor sound."""
        first = int(active[0]) * frame
        last = (int(active[-1]) + 1) * frame
        length = int(CUE_SECONDS * self.sample_rate)
        if (first < self._preroll_frames - frame
                or first > self._preroll_frames + self.sample_rate // 2
                or last - first > length + 2 * frame):
            return False
        # Allow for output latency and the microphone's phase and gain. Only
        # the decision uses this copy; overlapping speech keeps its original PCM.
        window = audio[max(0, first - frame):last + frame].copy()
        if window.size < length:
            return False
        sine = _cue_wave(START_CUE_HZ, CUE_SECONDS, self.sample_rate)
        cosine = _cue_wave(START_CUE_HZ, CUE_SECONDS, self.sample_rate, phase=np.pi / 2)
        score = np.correlate(window, sine) ** 2 + np.correlate(window, cosine) ** 2
        onset = int(score.argmax())
        segment = window[onset:onset + length]
        basis = np.column_stack((sine, cosine))
        gains = np.linalg.lstsq(basis, segment, rcond=None)[0]
        fitted = basis @ gains
        if np.dot(fitted, fitted) < 0.5 * np.dot(segment, segment):
            return False
        segment -= fitted
        # The lowest measurable residual after a 16-bit loopback is one PCM step.
        return bool(np.max(self._frame_power(window)) <= max(self._quiet_frame_power, (1 / 32768) ** 2))

    def close(self) -> None:
        """Closes the persistent stream (app shutdown only)."""
        self._closed.set()
        with self._stream_lock:
            stream, self._stream = self._stream, None
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            # Shutdown never forgets a stream that refused to close earlier.
            self._retry_stale_streams()
            self._stale_streams = []
        with self._lock:
            self.recording = False
            self.audio_data = []
            self._ring.clear()
            self._ring_frames = 0

    def clear(self) -> None:
        """Drops the last captured buffer to free memory."""
        self.last_audio_array = None


def _cue_wave(frequency: float, duration: float, sample_rate: int, phase: float = 0.0) -> np.ndarray:
    """Sine with 10 ms fades, shared by cue playback and echo recognition."""
    n_samples = max(1, int(sample_rate * duration))
    t: np.ndarray = np.linspace(0, duration, n_samples, endpoint=False, dtype=np.float32)
    wave = np.sin(2.0 * np.pi * frequency * t + phase)

    # Fade in/out by 10ms to smooth out the start/stop click
    fade_len = min(int(sample_rate * 0.01), len(wave) // 2)
    if fade_len > 0:
        fade_in = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        fade_out = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
        wave[:fade_len] *= fade_in
        wave[-fade_len:] *= fade_out

    return wave


def play_beep(frequency: float, duration: float, volume: float = 0.12) -> None:
    """Play a short, click-free audio cue."""
    sample_rate = 16000
    sd.play(volume * _cue_wave(frequency, duration, sample_rate), sample_rate)
    sd.wait()
