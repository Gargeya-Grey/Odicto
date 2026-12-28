import asyncio
import base64
import gc
import io
import json
import math
import numbers
import os
import queue
import re
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future
from concurrent.futures import wait as futures_wait
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Tuple, Union
from urllib.parse import urlsplit

import numpy as np

import gemini_models
from config import Config, clear_notice, notice as home_notice
from speech_pieces import join_pieces, split_at_pauses
from spoken_languages import better_fit, iso, same_speech
from voice_detector import only_whispered, voice_meter
from http_clients import error_summary
from provider_health import ProviderError, classify_provider_error, provider_health
from http_clients import (
    KEEPALIVE_SECONDS,
    Prewarmer,
    full_timeout,
    origin_of,
    shared_httpx_client,
    warm_httpx_origin,
)

# Lazy: importing google-genai pulls pydantic + HTTP stacks. Whisper-only
# boots never need that, so the SDK is loaded on first Gemini STT/Live use.
google_genai = None  # type: ignore
google_genai_types = None  # type: ignore
_google_genai_import_tried = False

# Filled on first Whisper load so Gemini-only boots skip ctranslate2 import.
WhisperModel = None  # type: ignore
# The faster-whisper class itself, kept when it is first imported. Only that class (never a
# test double) may trigger the model cache check.
_REAL_WHISPER_MODEL = None  # type: ignore
_PRIMARY_IDLE_SUPPORTED = False
# Real model builds that would download files right now (a count: backups load in threads).
_DOWNLOADS_PENDING = 0
_DOWNLOADS_LOCK = threading.Lock()

_genai_client_lock = threading.Lock()
# A model reload or release must not race the lazy decoder. GPU warmup also decodes.
_WHISPER_INFERENCE_LOCK = threading.RLock()


class LocalFallbackDisabled(RuntimeError):
    """A cloud transcription failed and the caller owns the local fallback."""
_genai_client = None
_genai_client_key: Optional[str] = None
_genai_client_factory = None


def _ensure_google_genai() -> None:
    """Import google-genai once. Tests that patch ``google_genai`` skip this."""
    global google_genai, google_genai_types, _google_genai_import_tried
    if google_genai is not None or _google_genai_import_tried:
        return
    _google_genai_import_tried = True
    try:
        from google import genai as _genai
        from google.genai import types as _types

        google_genai = _genai
        google_genai_types = _types
    except Exception:
        google_genai = None  # type: ignore
        google_genai_types = None  # type: ignore


def whisper_device_attempts(
    model_size: str, configured_device: str
) -> List[Tuple[str, str]]:
    """Device/quantization chain for Whisper load.

    ``auto`` keeps tiny/base on CPU (int8). Those models are small enough that
    CUDA's process-wide context (~1GB commit) costs more RAM than it saves.
    Larger models still try CUDA first. Explicit ``cuda`` / ``cpu`` win.
    """
    device = (configured_device or "auto").strip().lower()
    if device == "cuda":
        return [("cuda", "float16")]
    if device == "cpu":
        return [("cpu", "int8")]
    size = (model_size or "").strip().lower()
    if size.startswith("tiny") or size.startswith("base"):
        return [("cpu", "int8")]
    return [("cuda", "float16"), ("cpu", "int8")]


def _genai_http_options() -> dict:
    """SDK options for the shared client: no SDK retries, long-lived idle sockets.

    Retries are off because every caller has its own deadline and a local
    fallback. There is no client-wide timeout: the Live session lives as long
    as the user speaks, so unary calls pass their own ``timeout``.
    """
    options: dict = {"retry_options": {"attempts": 0}}
    try:
        import httpx

        options["client_args"] = {
            "limits": httpx.Limits(keepalive_expiry=KEEPALIVE_SECONDS)
        }
    except Exception:
        pass
    return options


def get_genai_client(api_key: str, factory=None):
    """One SDK client per process for the same API key (STT, Live, AI, polish).

    The cache is keyed by both the key and the ``Client`` factory object so
    tests that patch ``google_genai.Client`` still get a fresh mock. The
    refiner passes its own ``google_genai.Client``; in production that is
    the same class, so both modules share one client and one pool.
    """
    global _genai_client, _genai_client_key, _genai_client_factory
    key = (api_key or "").strip()
    if not key:
        return None
    if factory is None:
        _ensure_google_genai()
        if google_genai is None:
            return None
        factory = getattr(google_genai, "Client", None)
    if factory is None:
        return None
    with _genai_client_lock:
        if (
            _genai_client is not None
            and _genai_client_key == key
            and _genai_client_factory is factory
        ):
            return _genai_client
        try:
            client = factory(api_key=key, http_options=_genai_http_options())
        except Exception:
            return None
        _genai_client = client
        _genai_client_key = key
        _genai_client_factory = factory
        return client


# Explicit CUDA can briefly wait for a cold driver. Auto never waits at login.
CUDA_WAIT_SECONDS = 15.0


def wait_for_cuda_driver(max_wait_s: Optional[float] = None) -> bool:
    """Block until a child process can init CUDA, or until ``max_wait_s``.

    ``cuInit`` / ctranslate2 can heap-corrupt this process (WER ``0xc0000374``)
    if the driver is still coming up. Probe out-of-process. Returns True when
    the probe succeeds. A failed probe must not load CUDA in this process.
    Tests that inject a mock ``WhisperModel`` skip the subprocess.
    """
    mod = getattr(WhisperModel, "__module__", "") or "" if WhisperModel is not None else ""
    if "faster_whisper" not in mod:
        return True
    if _probe_cuda_subprocess():
        return True
    budget = CUDA_WAIT_SECONDS if max_wait_s is None else max(0.0, float(max_wait_s))
    if budget <= 0:
        return False
    print(
        f"CUDA not ready (GPU driver still starting). "
        f"Waiting up to {int(budget)}s, then loading Whisper on GPU...",
        flush=True,
    )
    deadline = time.monotonic() + budget
    delay = 2.0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(delay, remaining))
        if _probe_cuda_subprocess():
            waited = budget - max(0.0, deadline - time.monotonic())
            print(
                f"CUDA ready after {waited:.0f}s. Loading Whisper on GPU.",
                flush=True,
            )
            return True
        delay = min(delay * 1.5, 10.0)
        left = max(0, int(deadline - time.monotonic()))
        print(f"CUDA still not ready ({left}s left)...", flush=True)
    print(
        "CUDA probe timed out; CUDA will not be loaded in this process.",
        flush=True,
    )
    return False


def _probe_cuda_subprocess(timeout: float = 2.0) -> bool:
    code = (
        "import sys\n"
        "try:\n"
        "    import ctranslate2\n"
        "    n = int(ctranslate2.get_cuda_device_count())\n"
        "    sys.exit(0 if n > 0 else 2)\n"
        "except Exception:\n"
        "    sys.exit(2)\n"
    )
    kwargs = {
        "args": [sys.executable, "-c", code],
        "timeout": timeout,
        "capture_output": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
    try:
        result = subprocess.run(**kwargs)
        return result.returncode == 0
    except Exception:
        return False


def nvidia_card_found() -> bool:
    """For Setup: is there a card that Whisper can run on? Takes some seconds on a cold computer."""
    return sys.platform != "darwin" and _probe_cuda_subprocess(timeout=20.0)


def float32_to_pcm16_bytes(audio: np.ndarray) -> bytes:
    """Convert mono float32 PCM in [-1, 1] to little-endian 16-bit PCM bytes."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = np.mean(arr, axis=1) if arr.shape[-1] > 1 else arr.reshape(-1)
    if arr.size == 0:
        return b""
    pcm = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16)
    return np.ascontiguousarray(pcm).tobytes()


_ENCODE_BLOCK_FRAMES = 65536


def float32_to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    """Wrap mono float32 PCM as an in-memory 16-bit WAV (no disk)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate) or 16000)
        for start in range(0, len(audio), _ENCODE_BLOCK_FRAMES):
            wf.writeframesraw(float32_to_pcm16_bytes(audio[start:start + _ENCODE_BLOCK_FRAMES]))
    return buf.getvalue()


def _audio_to_wav_bytes(audio: Union[str, np.ndarray], sample_rate: int) -> bytes:
    if isinstance(audio, str):
        if not os.path.exists(audio):
            raise FileNotFoundError(f"Audio file '{audio}' does not exist.")
        with open(audio, "rb") as f:
            return f.read()
    if isinstance(audio, np.ndarray):
        return float32_to_wav_bytes(audio, sample_rate)
    raise TypeError(f"Unsupported audio type: {type(audio)}")


def float32_to_flac_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    """Encode mono float32 PCM as in-memory 16-bit FLAC (about half a WAV's size)."""
    import soundfile as sf

    if audio.size == 0:
        return b""
    buf = io.BytesIO()
    with sf.SoundFile(buf, mode="w", samplerate=int(sample_rate) or 16000,
                      channels=1, format="FLAC", subtype="PCM_16") as stream:
        for start in range(0, len(audio), _ENCODE_BLOCK_FRAMES):
            block = np.asarray(audio[start:start + _ENCODE_BLOCK_FRAMES], dtype=np.float32)
            if block.ndim > 1:
                block = np.mean(block, axis=1) if block.shape[-1] > 1 else block.reshape(-1)
            stream.write(np.clip(block, -1.0, 1.0))
    return buf.getvalue()


def encode_upload_audio(
    audio: Union[str, np.ndarray], sample_rate: int, prefer_flac: bool = False
) -> Tuple[bytes, str]:
    """Return ``(bytes, "flac" | "wav")`` for a speech upload.

    FLAC is used only when asked for and when it encodes; any FLAC failure
    falls back to WAV. File paths are uploaded as-is (WAV).
    """
    if prefer_flac and isinstance(audio, np.ndarray):
        try:
            data = float32_to_flac_bytes(audio, sample_rate)
            if data:
                return data, "flac"
        except Exception:
            pass
    return _audio_to_wav_bytes(audio, sample_rate), "wav"


def stt_deadline_seconds() -> float:
    """Per-request bound for one cloud speech call (``STT_DEADLINE_SECONDS``)."""
    try:
        value = float(Config.STT_DEADLINE_SECONDS)
    except Exception:
        value = 20.0
    return value if value > 0 else 20.0


# Gemini unary STT keeps its 15 s cap unless the deadline is lower.
GEMINI_STT_TIMEOUT_CAP = 15.0
PREWARM_TIMEOUT_SECONDS = 2.0


MKL_FAST_MM_VAR = "MKL_DISABLE_FAST_MM"
MKL_FAST_MM_MARKER = "ODICTO_SET_MKL_DISABLE_FAST_MM"  # app/main.py reads the same name
PRIMARY_WHISPER_IDLE_SECONDS = 600.0


def _disable_mkl_buffer_cache() -> bool:
    """Respect an explicit override and apply our choice before MKL loads."""
    if _ctranslate2_loaded():
        return False
    if MKL_FAST_MM_VAR not in os.environ:
        os.environ[MKL_FAST_MM_VAR] = "1"
        os.environ[MKL_FAST_MM_MARKER] = "1"
    return os.environ[MKL_FAST_MM_VAR] == "1"


def _backup_only_mkl_settings() -> None:
    """Turn off MKL's buffer cache when Whisper is only the cloud backup.

    ctranslate2's MKL keeps about 120 MB of decode buffers for every model it has
    served, even after the model is dropped, so each idle release of the backup
    would leave that much behind. Without the cache the memory stays flat across
    releases, and a decode takes about 20% longer (0.29 s to 0.36 s for a 5 s clip
    with tiny.en). A primary that releases its weights applies the same setting
    itself. MKL reads the setting once, before ctranslate2 loads.

    Children inherit the environment (the tray's setup page, and the Odicto that its
    Save starts), so Odicto marks the value as its own: app/main.py removes a marked
    value before anything loads and decides again for its own provider.
    """
    if _ctranslate2_loaded() or MKL_FAST_MM_VAR in os.environ:
        return
    try:
        if "whisper" in (Config.effective_stt_provider(), Config.effective_live_stt_provider()):
            return
    except Exception:
        return
    _disable_mkl_buffer_cache()


def _ctranslate2_loaded() -> bool:
    return "ctranslate2" in sys.modules


def model_download_pending() -> bool:
    """True while a real faster-whisper model is built and its files are not cached.

    A launcher reads this (through the heartbeat) to tell a long first download from a
    fault. It imports nothing: the check itself runs inside ``_load_model``.
    """
    return _DOWNLOADS_PENDING > 0


def _model_files_missing(model_size: str) -> bool:
    """True when building the real model would download files. Makes no network call.

    A test double, or an existing folder, never counts. Called only after ``_load_model``
    has imported faster-whisper, so the import below is already in ``sys.modules``.
    """
    real = _REAL_WHISPER_MODEL
    if real is None or WhisperModel is not real or os.path.isdir(model_size):
        return False
    return not whisper_weights_cached(model_size)


def whisper_weights_cached(model_size: str) -> bool:
    """True when every file the model needs is in the local cache. Makes no network call."""
    try:
        from faster_whisper.utils import download_model

        folder = download_model(model_size, local_files_only=True)
        # An interrupted download can leave the weights but omit files needed to load locally.
        complete = all(os.path.isfile(os.path.join(folder, name))
                       for name in ("model.bin", "config.json", "tokenizer.json"))
        vocabulary = any(os.path.isfile(os.path.join(folder, name))
                         for name in ("vocabulary.txt", "vocabulary.json"))
        return complete and vocabulary
    except Exception:
        return False


def whisper_on_disk(model_size: str) -> bool:
    """True when the model's weights are on this computer.

    For the tray menu, which opens on the screen's own thread: ``whisper_weights_cached`` first loads
    faster-whisper (23 MB). Only the sizes that Setup offers are found.
    """
    if os.path.isdir(model_size):
        return True
    from huggingface_hub import constants

    repo = model_size.replace("/", "--") if "/" in model_size else f"*--faster-whisper-{model_size}"
    return any(Path(constants.HF_HUB_CACHE).glob(f"models--{repo}/snapshots/*/model.bin"))


# Whisper invents these on silence or noise. Compared after lower-casing and removing
# punctuation, and only when the phrase is the whole output.
PHANTOM_PHRASES = frozenset({
    "thank you",
    "thanks for watching",
    "thank you for watching",
    "you",
    "bye",
    "subtitles by",
    "mbc news",
})
NO_SPEECH_DROP = 0.65  # with AVG_LOGPROB_DROP: Whisper itself doubts the segment
AVG_LOGPROB_DROP = -1.0
PHANTOM_NO_SPEECH = 0.45  # a lone phantom phrase above this is dropped
_PUNCTUATION_RE = re.compile(r"[^\w\s]+", re.UNICODE)


def _segment_number(segment, name: str) -> float:
    """A real number attribute of a segment, else 0.0 (minimal test segments, mocks)."""
    value = getattr(segment, name, 0.0)
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        return 0.0
    return float(value)


def _phantom_key(text: str) -> str:
    return " ".join(_PUNCTUATION_RE.sub(" ", str(text or "").lower()).split())


def drop_hallucinated_segments(segments: list) -> list:
    """Remove segments that Whisper made up from silence. Keeps every likely real word.

    A segment goes when Whisper marks it as probably no speech *and* decodes it with low
    confidence. A single-segment output that is only a known phantom phrase goes when the
    no-speech probability is moderate. A segment without these attributes always stays.
    """
    kept = [
        segment for segment in segments
        if not (_segment_number(segment, "no_speech_prob") > NO_SPEECH_DROP
                and _segment_number(segment, "avg_logprob") < AVG_LOGPROB_DROP)
    ]
    if (len(kept) == 1 and _phantom_key(kept[0].text) in PHANTOM_PHRASES
            and _segment_number(kept[0], "no_speech_prob") > PHANTOM_NO_SPEECH):
        return []
    return kept


def _model_languages(model, model_name: str) -> list:
    """The listed languages as this Whisper model knows them.

    Only the large-v3 models have Cantonese. Another one takes it for Chinese, and writes nonsense when it is
    told a language that it does not have.
    """
    if str(model_name or "").endswith(".en"):
        return ["en"]
    token_id = getattr(getattr(model, "hf_tokenizer", None), "token_to_id", None)
    cantonese = "yue" if token_id is None or token_id("<|yue|>") is not None else "zh"
    return list(dict.fromkeys(cantonese if code == "yue" else code for code in Config.listed_languages()))


def _listed_instead(info, listed: list) -> str:
    """The most likely listed language when local Whisper chose one that is not listed, else ""."""
    if len(listed) < 2 or "" in listed or getattr(info, "language", "") in listed:
        return ""
    chances = dict(getattr(info, "all_language_probs", None) or ())
    return max(listed, key=lambda code: chances.get(code, 0.0)) if chances else ""


class WhisperTranscriber:
    def __init__(self, backup: bool = False, *, idle_release: bool = False) -> None:
        """Initializes the Whisper model with hardware acceleration detection and safety fallbacks.

        ``backup`` marks the cloud backends' backup model, which is released when idle.
        """
        self.model: Optional[WhisperModel] = None
        self.device: str = ""
        self.compute_type: str = ""
        self._backup = backup
        self._idle_release_requested = idle_release
        self._idle_release = False
        self._prewarmer = Prewarmer()
        self._load_model()
        self._last_model_use = time.monotonic()

    def _load_model(self, *, reloading: bool = False) -> None:
        """Internal helper to load the Whisper model.

        Attempts to load on CUDA (GPU) first if auto-detected or configured, and falls
        back to optimized CPU (int8) if CUDA initialization fails or is unavailable.
        A chosen ``cuda`` that falls back says so on Home.
        """
        model_size: str = Config.WHISPER_MODEL_SIZE
        configured_device: str = Config.WHISPER_DEVICE.lower()
        devices_to_try: List[Tuple[str, str]] = whisper_device_attempts(
            model_size, configured_device
        )

        last_error: Optional[Exception] = None
        global WhisperModel, _REAL_WHISPER_MODEL, _PRIMARY_IDLE_SUPPORTED, _DOWNLOADS_PENDING
        # A small primary CPU model releases its weights when idle, on every platform.
        small_cpu = (getattr(self, "_idle_release_requested", False)
                     and not getattr(self, "_backup", False)
                     and model_size.lower().startswith(("tiny", "base"))
                     and devices_to_try == [("cpu", "int8")])
        if WhisperModel is None:
            if getattr(self, "_backup", False):
                _backup_only_mkl_settings()
            elif small_cpu and not _PRIMARY_IDLE_SUPPORTED:
                _PRIMARY_IDLE_SUPPORTED = _disable_mkl_buffer_cache()
            from faster_whisper import WhisperModel as _WhisperModel

            WhisperModel = _WhisperModel
            if str(getattr(_WhisperModel, "__module__", "")).startswith("faster_whisper"):
                _REAL_WHISPER_MODEL = _WhisperModel
        self._idle_release = small_cpu and _PRIMARY_IDLE_SUPPORTED
        if any(device == "cuda" for device, _ in devices_to_try):
            if configured_device == "auto":
                if sys.platform == "darwin" or not wait_for_cuda_driver(max_wait_s=0.0):
                    devices_to_try = [("cpu", "int8")]
            elif wait_for_cuda_driver(0.0 if sys.platform == "darwin" else None):
                devices_to_try = [*devices_to_try, ("cpu", "int8")]
            else:
                devices_to_try = [("cpu", "int8")]
        elif configured_device == "auto":
            print(
                f"Whisper '{model_size}' uses CPU under auto "
                "(skips CUDA context; set WHISPER_DEVICE=cuda to force GPU).",
                flush=True,
            )
        for device, compute_type in devices_to_try:
            try:
                print(
                    f"Attempting to load Whisper model '{model_size}' on {device} ({compute_type})..."
                )
                start_time = time.time()
                # The flag covers the constructor only (it downloads, then loads): a hang in the
                # GPU warmup after it must not look like a download.
                downloading = _model_files_missing(model_size)
                cache_options = {"local_files_only": True} if reloading and not downloading else {}
                if downloading:
                    with _DOWNLOADS_LOCK:
                        _DOWNLOADS_PENDING += 1
                try:
                    self.model = WhisperModel(
                        model_size,
                        device=device,
                        compute_type=compute_type,
                        # Reduce CPU oversubscription when using GPU; still fine on CPU.
                        cpu_threads=max(1, (os.cpu_count() or 4) // 2),
                        num_workers=1,
                        **cache_options,
                    )
                finally:
                    if downloading:
                        with _DOWNLOADS_LOCK:
                            _DOWNLOADS_PENDING -= 1
                self.device = device
                self.compute_type = compute_type
                elapsed = time.time() - start_time
                print(
                    f"Whisper model loaded successfully on {device} in {elapsed:.2f} seconds."
                )
                if device == "cuda" and self._warmup_gpu() is False:
                    self.model = None  # it loads and cannot decode, so every dictation would fail
                    continue
                if configured_device == "cuda":
                    if device == "cuda":
                        clear_notice("gpu")
                    else:
                        home_notice("gpu", "Odicto could not use the graphics card, so it uses the "
                                           "processor. You can choose Processor on the Speech page.", "speech")
                return
            except Exception as e:
                last_error = e
                print(f"Warning: Failed to load Whisper on {device} ({compute_type}): {e}")
                if device == "cpu":
                    raise e

        if not self.model:
            raise RuntimeError(
                f"Could not initialize Whisper model on any device: {last_error}"
            )

    def _warmup_gpu(self) -> bool:
        """One silent decode so the first hotkey does not pay CUDA kernel setup.

        ``WHISPER_DEVICE=cuda`` (and larger models under ``auto``) already
        keeps the weights in GPU memory. The first real ``transcribe`` still
        compiles kernels unless something has run. Skipped for test doubles:
        only a real faster-whisper model is warmed. False when the decode fails.
        """
        model = self.model
        mod = getattr(type(model), "__module__", "") if model is not None else ""
        if not isinstance(mod, str) or not mod.startswith("faster_whisper"):
            return True
        rate = int(Config.SAMPLE_RATE or 16000)
        silence = np.zeros(max(1, int(rate * 0.25)), dtype=np.float32)
        started = time.time()
        try:
            self.transcribe(silence)
        except Exception as e:
            print(f"Warning: Whisper GPU warmup failed: {e}", flush=True)
            return False
        print(
            f"Whisper is resident on the GPU. Warmup finished in "
            f"{time.time() - started:.2f}s.",
            flush=True,
        )
        return True

    def transcribe(
        self, audio: Union[str, np.ndarray], allow_local_fallback: bool = True
    ) -> str:
        """Transcribes audio to text (accepts filepath string or in-memory numpy array).

        Speed-oriented decode settings preserve accuracy for short push-to-talk clips
        (greedy beam, VAD, no timestamps).

        Args:
            audio: Path to the mono WAV file, or in-memory 1D float32 numpy array.
            allow_local_fallback: Ignored; this is the local engine. Accepted so
                every transcriber shares one signature.

        Returns:
            str: The transcribed text.
        """
        del allow_local_fallback
        if not self.model and not getattr(self, "_idle_release", False):
            raise RuntimeError("Whisper model is not loaded.")

        if isinstance(audio, str):
            if not os.path.exists(audio):
                raise FileNotFoundError(f"Audio file '{audio}' does not exist.")
        elif isinstance(audio, np.ndarray):
            if audio.size == 0:
                return ""
            # faster-whisper expects 1D float32 mono PCM in [-1, 1]
            if audio.ndim > 1:
                audio = np.squeeze(audio)
            if audio.dtype != np.float32:
                audio = audio.astype(np.float32, copy=False)
        else:
            raise TypeError(f"Unsupported audio type: {type(audio)}")

        # Hold-to-talk already bounds the utterance. Silero VAD on short clips
        # costs extra CPU and can clip the first syllable; skip it unless the
        # clip is long enough that silence-trimming pays off, or the user
        # forced WHISPER_VAD=true. It would remove a whisper as if it were noise.
        use_vad = bool(Config.WHISPER_VAD)
        if not use_vad and isinstance(audio, np.ndarray) and audio.size:
            rate = int(Config.SAMPLE_RATE or 16000)
            use_vad = audio.size / rate >= 8.0 and not only_whispered(audio, rate)

        transcribe_kwargs = {
            "beam_size": 1,
            "best_of": 1,
            "temperature": 0.0,
            "vad_filter": use_vad,
            "condition_on_previous_text": False,
            "without_timestamps": True,
            "word_timestamps": False,
        }
        vocabulary = Config.speech_vocabulary_prompt()
        if vocabulary:
            transcribe_kwargs["initial_prompt"] = vocabulary
        if use_vad:
            transcribe_kwargs["vad_parameters"] = {
                "threshold": 0.4,
                "min_silence_duration_ms": 300,
                "speech_pad_ms": 300,
            }

        # One Whisper decode at a time, process-wide: an abandoned decode (a
        # cloud fallback after the pipeline deadline) must not halve the CPU of
        # the decode that matters. segments is lazy, so consume it inside.
        with _WHISPER_INFERENCE_LOCK:
            if self.model is None:
                self._load_model(reloading=True)
            listed = _model_languages(self.model, Config.WHISPER_MODEL_SIZE)
            try:
                segments, info = self.model.transcribe(
                    audio, language=listed[0] or None if len(listed) == 1 else None, **transcribe_kwargs)
                language = _listed_instead(info, listed)
                if language:  # nothing is decoded yet: the segments are lazy
                    segments, _ = self.model.transcribe(audio, language=language, **transcribe_kwargs)
                kept = [segment for segment in segments if segment.text]
            finally:
                self._last_model_use = time.monotonic()
        return "".join(segment.text for segment in drop_hallucinated_segments(kept)).strip()

    def prewarm(self) -> None:
        """Reload a released CPU model in the background while the user speaks."""
        if getattr(self, "_idle_release", False):
            self._last_model_use = time.monotonic()
            if self.model is None:
                self._prewarmer.fire(self._reload_idle_model, name="odicto-whisper-prewarm")

    def _reload_idle_model(self) -> None:
        with _WHISPER_INFERENCE_LOCK:
            if self.model is None:
                self._load_model(reloading=True)
            self._last_model_use = time.monotonic()

    def release_if_idle(self) -> bool:
        """Free the primary CPU model after a quiet period without blocking a decode."""
        if not getattr(self, "_idle_release", False) or self.model is None:
            return False
        if not _WHISPER_INFERENCE_LOCK.acquire(blocking=False):
            return False
        try:
            deadline = self._last_model_use + PRIMARY_WHISPER_IDLE_SECONDS
            if self.model is None or time.monotonic() < deadline:
                return False
            self.model = None
            # The tokenizer and native wrappers can retain a cycle after a reload.
            gc.collect()
            return True
        finally:
            _WHISPER_INFERENCE_LOCK.release()

    def local_fallback(self, audio: Union[str, np.ndarray]) -> str:
        return self.transcribe(audio)

    def release(self) -> None:
        """Drop the model so its memory (about 740 MB committed on CPU) can be freed."""
        self.model = None


# The cloud backends' backup Whisper loads on the first cloud failure and is released
# after this long without use. The next failure loads it again (1-5 s).
WHISPER_FALLBACK_IDLE_SECONDS = 600.0


class _LocalWhisperFallback:
    """Lazy local Whisper shared by the cloud backends for failures.

    One failure would otherwise hold Whisper's memory for the rest of the session.
    Each use restarts an idle timer; the timer drops the model only when no decode
    runs and no newer use has restarted it.
    """

    _whisper: Optional[WhisperTranscriber]

    def local_fallback(self, audio: Union[str, np.ndarray]) -> str:
        """Transcribe with local Whisper, loading it on first use."""
        lock = self.__dict__.setdefault("_whisper_lock", threading.Lock())
        with lock:
            if getattr(self, "_whisper", None) is None:
                self._whisper = WhisperTranscriber(backup=True)
            whisper = self._whisper
            self._whisper_busy = getattr(self, "_whisper_busy", 0) + 1
        try:
            return whisper.transcribe(audio)
        finally:
            with lock:
                self._whisper_busy -= 1
                self._arm_whisper_release()

    def _arm_whisper_release(self) -> None:
        """Restart the idle timer. Call with ``_whisper_lock`` held."""
        previous = getattr(self, "_whisper_timer", None)
        if previous is not None:
            previous.cancel()
        self._whisper_generation = getattr(self, "_whisper_generation", 0) + 1
        timer = threading.Timer(
            WHISPER_FALLBACK_IDLE_SECONDS, self._release_idle_whisper,
            args=(self._whisper_generation,))
        timer.daemon = True
        timer.name = "odicto-whisper-idle"
        self._whisper_timer = timer
        timer.start()

    def _release_idle_whisper(self, generation: int) -> None:
        lock = self.__dict__.setdefault("_whisper_lock", threading.Lock())
        with lock:
            if generation != getattr(self, "_whisper_generation", 0) or getattr(self, "_whisper_busy", 0):
                return  # a newer use restarted the timer, or a decode still runs
            whisper = getattr(self, "_whisper", None)
            self._whisper = None
            self._whisper_timer = None
        if whisper is None:
            return
        try:
            whisper.release()
        except Exception:
            pass
        del whisper
        gc.collect()
        print(f"Local Whisper backup released after {WHISPER_FALLBACK_IDLE_SECONDS / 60:g} idle minutes.",
              flush=True)


def _encode_multipart(
    fields: dict,
    file_field: str,
    filename: str,
    file_bytes: bytes,
    file_content_type: str = "audio/wav",
) -> tuple:
    """Build a multipart body. Returns (body, content_type)."""
    boundary = "----OdictoSttBoundary7f3a9c"
    chunks: List[bytes] = []
    for name, value in fields.items():
        if value is None or value == "":
            continue
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {file_content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class _Answer(dict):
    """A JSON answer that keeps its HTTP headers."""

    headers: Mapping = {}


def _post_bytes(
    url: str, data: bytes, headers: dict, timeout: Optional[float] = None
) -> dict:
    """POST through the shared keep-alive pool and parse a JSON object.

    ``timeout`` limits each step in seconds (default ``STT_DEADLINE_SECONDS``):
    connect at most 5 s, then every single read and write. It is no limit for the
    whole request, so on a slow line the caller must stop waiting by itself.
    Raises RuntimeError on HTTP or bad JSON.
    """
    budget = stt_deadline_seconds() if timeout is None else max(0.5, float(timeout))
    try:
        resp = shared_httpx_client().post(
            url,
            content=data,
            headers=headers,
            timeout=full_timeout(min(5.0, budget), budget),
        )
    except Exception as e:
        raise RuntimeError(str(e) or type(e).__name__) from e
    if resp.status_code >= 400:
        try:
            detail = resp.text[:300]
        except Exception:
            detail = ""
        error = RuntimeError(f"HTTP {resp.status_code} {detail}".strip())
        error.status_code = resp.status_code  # type: ignore[attr-defined]
        error.response = resp  # type: ignore[attr-defined]  # Retry-After for cooldowns
        raise error
    try:
        payload = json.loads(resp.content.decode("utf-8"))
    except Exception as e:
        raise RuntimeError(f"speech response was not JSON ({e})") from e
    if not isinstance(payload, dict):
        raise RuntimeError("speech response was not a JSON object")
    answer = _Answer(payload)
    answer.headers = getattr(resp, "headers", None) or {}
    return answer


def has_words(text: Optional[str]) -> bool:
    """A transcript worth using: at least one letter or digit, in any script."""
    return any(c.isalnum() for c in text or "")


def _transcript_from_payload(payload: dict) -> Optional[str]:
    text = payload.get("text")
    if isinstance(text, str):
        return text.strip()
    return None


# The first answer waits this long for the second one, in a listed language, or 1.5 times as long as it
# took itself when that is more.
ASK_AGAIN_SECONDS = 5.0
# After the whole clip answers or fails, pieces get at most this long to finish.
PIECE_GRACE_SECONDS = 1.5
# The grace period never runs into the last half second of the speech deadline.
PIECE_DEADLINE_MARGIN_SECONDS = 0.5
# Pieces are extra requests. Split only while every Groq speech request of the last minute,
# plus this split, stays within this budget (the free tier allows 20 a minute).
SPLIT_REQUEST_BUDGET = 12
SPLIT_WINDOW_SECONDS = 60.0
# A piece that hits a rate limit without Retry-After pauses splitting this long.
SPLIT_RATE_LIMIT_PAUSE_SECONDS = 45.0


class _GroqSplitBudget:
    """Rolling count of Groq speech requests, so pause pieces never spend the quota."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stamps: deque = deque()
        self._paused_until = 0.0

    def _prune(self, now: float) -> None:
        while self._stamps and now - self._stamps[0] >= SPLIT_WINDOW_SECONDS:
            self._stamps.popleft()

    def note(self, count: int = 1) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._stamps.extend([now] * count)

    def try_take(self, count: int) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            if now < self._paused_until or len(self._stamps) + count > SPLIT_REQUEST_BUDGET:
                return False
            self._stamps.extend([now] * count)
            return True

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._paused_until = max(self._paused_until, time.monotonic() + seconds)

    def reset(self) -> None:
        with self._lock:
            self._stamps.clear()
            self._paused_until = 0.0


_split_budget = _GroqSplitBudget()

# Pieces cost up to 4 more requests. With fewer than this left today, a dictation is one request.
SPLIT_DAY_RESERVE = 200
# Each Groq model has an allowance of its own, so a spent one gives way to this one.
GROQ_STAND_INS = {"whisper-large-v3": "whisper-large-v3-turbo"}
_LIMIT_KINDS = ("rate_limit", "quota")


class _GroqAllowance:
    """What Groq said about each model: the requests left today, and until when it refuses."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._left: dict = {}
        self._refused_until: dict = {}

    def note(self, model: str, headers) -> None:
        """Groq counts requests by the day in this header (tokens by the minute are in another)."""
        try:
            left = next(int(v) for k, v in headers.items() if k.lower() == "x-ratelimit-remaining-requests")
        except (AttributeError, StopIteration, TypeError, ValueError):
            return
        with self._lock:
            self._left[model] = left

    def refuse(self, model: str, seconds: float) -> None:
        with self._lock:
            self._refused_until[model] = max(self._refused_until.get(model, 0.0), time.monotonic() + seconds)

    def model_for(self, model: str) -> str:
        """``model``, or its stand-in while Groq refuses it."""
        with self._lock:
            refused = time.monotonic() < self._refused_until.get(model, 0.0)
        return GROQ_STAND_INS.get(model, model) if refused else model

    def has_spare(self, model: str) -> bool:
        """True when extra requests are fine, also when Groq has not said how many are left."""
        with self._lock:
            return self._left.get(model, SPLIT_DAY_RESERVE) >= SPLIT_DAY_RESERVE

    def reset(self) -> None:
        with self._lock:
            self._left.clear()
            self._refused_until.clear()


_groq_allowance = _GroqAllowance()


def reset_groq_limits() -> None:
    """Forget everything about Groq's limits (tests)."""
    _split_budget.reset()
    _groq_allowance.reset()


def _start_daemon(fn: Callable, *args) -> Future:
    """Run ``fn`` on a daemon thread: a slow upload never holds the process at exit."""
    future: Future = Future()

    def run() -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(fn(*args))
        except BaseException as e:  # handed to the waiter
            future.set_exception(e)

    threading.Thread(target=run, name="odicto-stt-piece", daemon=True).start()
    return future


# What a request carries beside the model and the audio. Each one helps, and a service may refuse it.
_NO_EXTRAS = {"response_format": "json", "language": "", "vocabulary": ""}


def _groq_body(model: str, audio_bytes: bytes, audio_format: str, response_format: str, language: str,
               vocabulary: str) -> tuple:
    """Multipart body for Groq ``/audio/transcriptions``: (body, content_type)."""
    return _encode_multipart(
        {"model": model, "response_format": response_format, "prompt": vocabulary, "language": language},
        "file",
        f"clip.{audio_format}",
        audio_bytes,
        file_content_type=f"audio/{audio_format}",
    )


def _openrouter_body(model: str, audio_bytes: bytes, audio_format: str, response_format: str, language: str,
                     vocabulary: str) -> tuple:
    """JSON body for OpenRouter ``/audio/transcriptions``: (body, content_type)."""
    payload: dict = {
        "model": model,
        "input_audio": {"data": base64.b64encode(audio_bytes).decode("ascii"), "format": audio_format},
    }
    if response_format != "json":  # OpenRouter's default; not every model takes the field
        payload["response_format"] = response_format
    if language:
        payload["language"] = language
    if vocabulary:
        payload["prompt"] = vocabulary
    return json.dumps(payload).encode("utf-8"), "application/json"


def _language_name(payload: Optional[dict]) -> str:
    """The language that a ``verbose_json`` answer names, or ""."""
    value = payload.get("language") if isinstance(payload, dict) else None
    return value.strip() if isinstance(value, str) else ""


def _extras_refused(error: BaseException, service: str) -> bool:
    """True when an extra can be why the service said no: ask it for the plain text. An extra never costs the text.

    404 is OpenRouter's answer when no host of the model takes one of them.
    """
    problem = classify_provider_error(error)
    if problem.kind not in ("other", "model_not_found") or problem.status_code not in (400, 404, 422):
        return False
    print(f"{service} STT asked again with the audio alone ({error_summary(error)})", flush=True)
    return True


def _languages_differ(whole: dict, pieces: List[Optional[dict]]) -> bool:
    """True when a piece detected a language other than the whole clip's."""
    names = [_language_name(payload) for payload in (whole, *pieces)]
    return all(names) and any(not same_speech(names[0], name) for name in names[1:])


class CloudTranscriber(_LocalWhisperFallback):
    """Batch speech-to-text for Groq and OpenRouter.

    Groq takes an OpenAI-style multipart upload. OpenRouter takes base64
    JSON at ``/audio/transcriptions``, including Grok speech models by
    slug. Any failure falls back to local Whisper so dictation still pastes.
    """

    def __init__(self, kind: str) -> None:
        self.kind = (kind or "").strip().lower()
        self._whisper: Optional[WhisperTranscriber] = None
        self._whisper_lock = threading.Lock()
        self._prewarmer = Prewarmer()
        # The whole clip's failure when pause pieces carried the last text; provider
        # health records it, so a rate limit keeps its cooldown.
        self.rescued_error: Optional[BaseException] = None

    def _whisper_fallback(
        self, audio: Union[str, np.ndarray], reason: str, allow: bool = True,
        error: Optional[BaseException] = None,
    ) -> str:
        # `reason` is returned to the caller; the log line names only `error`'s type and status.
        if not allow:
            disabled = LocalFallbackDisabled(reason)
            # The log line for this failure: the cause's type and status, or our own reason text.
            disabled.log_summary = error_summary(error) if error is not None else reason
            if error is not None:
                raise disabled from error  # classify_provider_error reads the cause
            raise disabled
        label = {"groq": "Groq", "openrouter": "OpenRouter"}.get(
            self.kind, self.kind or "Cloud"
        )
        print(f"{label} STT fallback to Whisper ({error_summary(error) if error is not None else reason})", flush=True)
        return self.local_fallback(audio)

    def prewarm(self) -> None:
        """Open the TLS connection to the speech host in the background."""
        try:
            url, api_key, _model = self._endpoint()
            if not api_key or not origin_of(url):
                return
            self._prewarmer.fire(
                lambda: warm_httpx_origin(url, PREWARM_TIMEOUT_SECONDS),
                name="odicto-stt-prewarm",
            )
        except Exception:
            pass

    def _endpoint(self) -> tuple:
        """Return (url, api_key, model) for the configured backend."""
        if self.kind == "groq":
            return (
                f"{Config.GROQ_API_BASE}/audio/transcriptions",
                Config.GROQ_API_KEY.strip(),
                Config.GROQ_STT_MODEL or "whisper-large-v3-turbo",
            )
        base = (Config.OPENROUTER_API_BASE or "https://openrouter.ai/api/v1").strip().rstrip("/")
        return (
            f"{base}/audio/transcriptions",
            Config.OPENROUTER_API_KEY.strip(),
            Config.OPENROUTER_STT_MODEL or "openai/whisper-large-v3",
        )

    def _request(self, endpoint: tuple, data: bytes, fmt: str, extras: dict = _NO_EXTRAS,
                 ends_at: float = math.inf) -> dict:
        """One answer. A Groq model that is at its limit gives way to its stand-in, which has its own.

        ``ends_at``: no second model is asked after this moment.
        """
        url, api_key, chosen = endpoint
        if not self._at_groq(url):  # another host has other models, and may count by the minute
            return self._send(endpoint, data, fmt, extras)
        model = _groq_allowance.model_for(chosen)
        try:
            answer = self._send_to_groq((url, api_key, model), data, fmt, extras)
        except Exception as e:
            limit = classify_provider_error(e)
            if model not in GROQ_STAND_INS or limit.kind not in _LIMIT_KINDS or time.monotonic() >= ends_at:
                raise
            _pause_split_on_rate_limit(e)
            refused, model = model, GROQ_STAND_INS[model]
            try:
                answer = self._send_to_groq((url, api_key, model), data, fmt, extras)
            except Exception as other:
                if classify_provider_error(other).kind in (*_LIMIT_KINDS, "transient"):
                    raise  # it says when Groq can help again
                raise e  # the stand-in is no help here, so the limit is what the next service steps in for
            # Only now: a stand-in that does not work must never take the model's place.
            _groq_allowance.refuse(refused, limit.retry_after_s or SPLIT_RATE_LIMIT_PAUSE_SECONDS)
        if model != chosen:
            print(f"Groq STT used {model} ({chosen} is at its limit)", flush=True)
        return answer

    def _at_groq(self, url: str) -> bool:
        return self.kind == "groq" and urlsplit(url).hostname == "api.groq.com"

    def _send_to_groq(self, endpoint: tuple, data: bytes, fmt: str, extras: dict) -> dict:
        """``_send``, which also keeps what Groq says about the requests left, in an answer or a refusal."""
        try:
            answer = self._send(endpoint, data, fmt, extras)
        except Exception as e:
            _groq_allowance.note(endpoint[2], getattr(getattr(e, "response", None), "headers", None))
            raise
        _groq_allowance.note(endpoint[2], getattr(answer, "headers", None))
        return answer

    def _send(self, endpoint: tuple, data: bytes, fmt: str, extras: dict) -> dict:
        url, api_key, model = endpoint
        make_body = _openrouter_body if self.kind == "openrouter" else _groq_body
        body, content_type = make_body(model, data, fmt, **extras)
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": content_type}
        return _post_bytes(url, body, headers, timeout=stt_deadline_seconds())

    def _ask(self, endpoint: tuple, data: bytes, fmt: str, language: str, ends_at: float,
             name_language: bool = False) -> dict:
        """The provider's answer. One in a language that the user does not list is asked for again, once.

        ``ends_at``: nobody waits for an answer after this moment (``time.monotonic``).
        ``name_language``: the caller needs the detected language too (``verbose_json``).
        """
        listed = Config.listed_languages()
        # Only Whisper models are known to name the language (and OpenRouter hosts other models).
        name_language = name_language or (not language and len(listed) > 1 and "whisper" in endpoint[2].lower())
        extras = {"response_format": "verbose_json" if name_language else "json", "language": iso(language),
                  "vocabulary": Config.speech_vocabulary_prompt()}
        started = time.monotonic()
        try:
            first = self._request(endpoint, data, fmt, extras, ends_at)
        except Exception as e:
            if extras == _NO_EXTRAS or not _extras_refused(e, "Cloud"):
                raise
            return self._request(endpoint, data, fmt, ends_at=ends_at)
        better = better_fit(_language_name(first), listed) if name_language and _transcript_from_payload(first) else ""
        now = time.monotonic()
        took = now - started
        limit = min(max(ASK_AGAIN_SECONDS, 1.5 * took), ends_at - now - PIECE_DEADLINE_MARGIN_SECONDS)
        if not better or took >= limit:  # the same upload takes about as long again
            return first
        print(f"Cloud STT asked again in {better} (it heard {_language_name(first)})", flush=True)
        # Not on this thread: no HTTP timeout ends a slow request in time, and the first answer is good.
        again = _start_daemon(self._request, endpoint, data, fmt, {**extras, "language": iso(better)}, ends_at)
        if self.kind == "groq":
            _split_budget.note(1)
            again.add_done_callback(_watch_split_rate_limit)
        try:
            second = again.result(timeout=limit)
        except Exception:
            return first
        return dict(second, language=better) if has_words(_transcript_from_payload(second)) else first

    def transcribe(
        self,
        audio: Union[str, np.ndarray],
        mode: Optional[str] = None,
        allow_local_fallback: bool = True,
        ends_at: Optional[float] = None,
    ) -> str:
        """Transcribe. ``mode`` is accepted so callers can share Gemini's signature.

        ``allow_local_fallback=False`` raises LocalFallbackDisabled instead of
        running local Whisper; the pipeline then owns the single fallback run.
        ``ends_at`` is the end of the caller's speech stage. A provider that is asked late has
        less than its own deadline left, and a good first answer must not be lost with the stage.
        """
        del mode
        ends_at = ends_at or time.monotonic() + stt_deadline_seconds()
        self.rescued_error = None
        if isinstance(audio, np.ndarray) and audio.size == 0:
            return ""
        endpoint = self._endpoint()
        if not endpoint[1]:
            return self._whisper_fallback(audio, "no API key", allow_local_fallback)
        # Groq accepts FLAC (about half the bytes of WAV). OpenRouter's
        # transcription endpoint is not documented to accept it: keep WAV.
        try:
            audio_bytes, audio_format = encode_upload_audio(
                audio, Config.SAMPLE_RATE or 16000, prefer_flac=self.kind == "groq"
            )
        except Exception as e:
            return self._whisper_fallback(audio, f"audio encode failed: {e}", allow_local_fallback)
        if not audio_bytes:
            return ""
        language = Config.stt_language_hint()
        pieces = self._language_pieces(audio, language)
        if len(pieces) > 1:
            text, error = self._transcribe_split(audio, pieces, audio_bytes, audio_format, endpoint, ends_at)
            if text is not None:
                self.rescued_error = error
                return text
            reason = (str(error) or type(error).__name__) if error is not None else "missing or invalid transcript"
            return self._whisper_fallback(audio, reason, allow_local_fallback, error=error)
        if self.kind == "groq":
            _split_budget.note(1)
        try:
            result = self._ask(endpoint, audio_bytes, audio_format, language, ends_at)
        except Exception as e:
            return self._whisper_fallback(audio, str(e) or type(e).__name__, allow_local_fallback, error=e)
        text = _transcript_from_payload(result)
        if text is not None:
            return text
        return self._whisper_fallback(audio, "missing or invalid transcript", allow_local_fallback)

    def _language_pieces(self, audio: Union[str, np.ndarray], language: str) -> List[Tuple[int, int]]:
        """Pause cuts for Groq auto-language speech; one piece means a single request."""
        if self.kind != "groq" or language or not isinstance(audio, np.ndarray):
            return [(0, 0)]
        if not _groq_allowance.has_spare(_groq_allowance.model_for(self._endpoint()[2])):
            print("Groq STT kept one request (few left today)", flush=True)
            return [(0, 0)]
        try:
            flat, rate = _mono(audio), int(Config.SAMPLE_RATE or 16000)
            pieces = split_at_pauses(flat, rate, voice_meter(flat, rate))
        except Exception:
            return [(0, 0)]
        if len(pieces) > 1 and not _split_budget.try_take(len(pieces) + 1):
            print("Groq STT kept one request (split request budget in use)", flush=True)
            return [(0, 0)]
        return pieces

    def _transcribe_split(
        self,
        audio: np.ndarray,
        pieces: List[Tuple[int, int]],
        whole_bytes: bytes,
        whole_format: str,
        endpoint: tuple,
        ends_at: float,
    ) -> Tuple[Optional[str], Optional[BaseException]]:
        """Send the whole clip and its pause pieces in parallel.

        Whisper decodes each request in one language. The whole clip keeps the
        best punctuation; a piece that hears another language means the whole
        clip translated or dropped that part, so the joined pieces win. They also
        stand in for a whole clip that failed or came back without words.
        Returns ``(text, error of the whole clip or None)``; text is None when nothing usable came back.
        """
        flat = _mono(audio)
        rate = int(Config.SAMPLE_RATE or 16000)

        def post(data: bytes, fmt: str) -> dict:
            return self._ask(endpoint, data, fmt, "", ends_at, name_language=True)

        def post_piece(start: int, end: int) -> dict:
            data, fmt = encode_upload_audio(flat[start:end], rate, prefer_flac=True)
            return post(data, fmt)

        whole_future = _start_daemon(post, whole_bytes, whole_format)
        piece_futures = [_start_daemon(post_piece, start, end) for start, end in pieces]
        # Every upload's rate limit counts, also one whose answer is no longer needed.
        for future in [whole_future] + piece_futures:
            future.add_done_callback(_watch_split_rate_limit)
        whole: Optional[dict] = None
        whole_error: Optional[BaseException] = None
        try:
            # Bounded by the HTTP timeouts, exactly as the single-request path.
            whole = whole_future.result()
        except Exception as e:  # any failure moves to the pieces
            whole_error = e
        whole_text = _transcript_from_payload(whole) if whole is not None else None
        # A fixed bound, so the pipeline's failover and fallback keep their turn. The
        # wait ends early once a piece cannot be used, because the split can no longer win.
        left = ends_at - time.monotonic() - PIECE_DEADLINE_MARGIN_SECONDS
        _wait_for_usable_pieces(piece_futures, max(0.0, min(PIECE_GRACE_SECONDS, left)))
        piece_texts = [_piece_text(f) for f in piece_futures]
        usable = all(piece_texts)
        if has_words(whole_text):
            if usable and _languages_differ(whole, [f.result() for f in piece_futures]):
                print(f"Groq STT kept a language switch ({len(pieces)} pieces)", flush=True)
                return join_pieces(piece_texts), None
            return whole_text, None
        if usable:
            why = "failed" if whole_text is None else "came back without words"
            print(f"Groq STT used {len(pieces)} pieces (whole clip {why})", flush=True)
            return join_pieces(piece_texts), whole_error
        return whole_text, whole_error


def _mono(audio: np.ndarray) -> np.ndarray:
    """One channel for pause cuts: frames x channels averaged, as the upload encoder does."""
    if audio.ndim == 2:
        return audio.mean(axis=1, dtype=np.float32)
    return np.ravel(audio)


def _piece_text(future: Future) -> Optional[str]:
    """The words of a finished piece; None for a failed, late or invalid piece, or one without words.

    Every piece holds a voice, so a piece without words is a miss and never stands for silence.
    """
    if not future.done() or future.cancelled() or future.exception() is not None:
        return None
    payload = future.result()
    text = _transcript_from_payload(payload) if isinstance(payload, dict) else None
    return text if has_words(text) else None


def _wait_for_usable_pieces(futures: List[Future], timeout: float) -> None:
    """Wait until every piece is usable, the first that cannot be, or ``timeout``."""
    end = time.monotonic() + timeout
    pending = set(futures)
    while pending:
        left = end - time.monotonic()
        if left <= 0:
            return
        done, pending = futures_wait(pending, timeout=left, return_when=FIRST_COMPLETED)
        if any(_piece_text(f) is None for f in done):
            return


def _watch_split_rate_limit(future: Future) -> None:
    if not future.cancelled() and future.exception() is not None:
        _pause_split_on_rate_limit(future.exception())


def _pause_split_on_rate_limit(error: BaseException) -> None:
    """A piece's 429 stops further splits; the whole-clip path keeps its own health record."""
    try:
        kind = classify_provider_error(error)
    except Exception:
        return
    if kind.kind in ("rate_limit", "quota"):
        _split_budget.pause(kind.retry_after_s or SPLIT_RATE_LIMIT_PAUSE_SECONDS)


def _transcription_config_payload(mode: str) -> dict:
    """Unary Interactions API transcription_config (official Gemini Transcribe 1 shape)."""
    cfg: dict = {"mode": {"type": "smart" if mode == "smart" else "verbatim"}}
    langs = Config.gemini_transcribe_language_codes()
    cfg["language_codes"] = langs
    vocab = Config.gemini_transcribe_vocabulary()
    if vocab:
        cfg["custom_vocabulary"] = vocab
    return cfg


class GeminiTranscriber(_LocalWhisperFallback):
    """Cloud STT via Gemini Transcribe 1 (unary Interactions API).

    Falls back to local Whisper on missing key, SDK errors, or empty output.
    """

    def __init__(self) -> None:
        self._client = None
        self._whisper: Optional[WhisperTranscriber] = None
        self._whisper_lock = threading.Lock()
        self._prewarmer = Prewarmer()
        api_key = Config.GEMINI_API_KEY.strip()
        _ensure_google_genai()
        if google_genai is None:
            print(
                "Warning: google-genai is not installed — Gemini STT unavailable.",
                flush=True,
            )
            return
        if not api_key:
            print(
                "Warning: GEMINI_API_KEY empty — Gemini STT will fall back to Whisper.",
                flush=True,
            )
            return
        self._client = get_genai_client(api_key)
        if self._client is None:
            print("Warning: Could not create Gemini STT client.", flush=True)

    def _whisper_fallback(
        self, audio: Union[str, np.ndarray], reason: str, allow: bool = True,
        error: Optional[BaseException] = None,
    ) -> str:
        # `reason` is returned to the caller; the log line names only `error`'s type and status.
        if not allow:
            disabled = LocalFallbackDisabled(reason)
            # The log line for this failure: the cause's type and status, or our own reason text.
            disabled.log_summary = error_summary(error) if error is not None else reason
            if error is not None:
                raise disabled from error  # classify_provider_error reads the cause
            raise disabled
        print(f"Gemini STT fallback to Whisper ({error_summary(error) if error is not None else reason})", flush=True)
        return self.local_fallback(audio)

    def prewarm(self) -> None:
        """Open the shared SDK client's connection in the background.

        A model metadata GET is free and uses the same pooled connection as
        ``interactions.create``.
        """
        try:
            client = self._client
            if client is None:
                return
            model = Config.GEMINI_TRANSCRIBE_MODEL or gemini_models.TRANSCRIBE_MODEL
            timeout_ms = int(PREWARM_TIMEOUT_SECONDS * 1000)
            self._prewarmer.fire(
                lambda: client.models.get(
                    model=model, config={"http_options": {"timeout": timeout_ms}}
                ),
                name="odicto-stt-prewarm",
            )
        except Exception:
            pass

    def transcribe(
        self,
        audio: Union[str, np.ndarray],
        mode: Optional[str] = None,
        allow_local_fallback: bool = True,
    ) -> str:
        if isinstance(audio, np.ndarray) and audio.size == 0:
            return ""
        if self._client is None:
            return self._whisper_fallback(audio, "no Gemini client", allow_local_fallback)

        try:
            audio_bytes, audio_format = encode_upload_audio(
                audio, Config.SAMPLE_RATE or 16000, prefer_flac=True
            )
        except Exception as e:
            return self._whisper_fallback(audio, f"audio encode failed: {e}", allow_local_fallback)
        if not audio_bytes:
            return ""

        resolved = (mode or Config.gemini_transcribe_mode()).strip().lower()
        model = Config.GEMINI_TRANSCRIBE_MODEL or gemini_models.TRANSCRIBE_MODEL
        config = _transcription_config_payload(resolved)
        plain = {"mode": config["mode"], "language_codes": []}

        def ask(transcription_config):
            return self._client.interactions.create(
                model=model,
                timeout=min(GEMINI_STT_TIMEOUT_CAP, stt_deadline_seconds()),
                input=[
                    {
                        "type": "audio",
                        "data": base64.b64encode(audio_bytes).decode("ascii"),
                        "mime_type": f"audio/{audio_format}",
                    }
                ],
                generation_config={"transcription_config": transcription_config},
            )

        try:
            try:
                interaction = ask(config)
            except Exception as e:
                if config == plain or not _extras_refused(e, "Gemini"):
                    raise
                interaction = ask(plain)
        except Exception as e:
            detail = str(getattr(e, "message", "")) or str(e)
            return self._whisper_fallback(audio, detail.strip() or type(e).__name__, allow_local_fallback, error=e)

        text = getattr(interaction, "output_text", None)
        if isinstance(text, str):
            return text.strip()
        return self._whisper_fallback(audio, "missing or invalid Gemini transcript", allow_local_fallback)


# Cloud speech providers in their default failover order, and the key each one needs.
CLOUD_STT_PROVIDERS = ("groq", "gemini", "openrouter")
_CLOUD_STT_KEYS = {
    "groq": "GROQ_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}
# A failover attempt starts only when at least this much of the deadline is left.
FAILOVER_MIN_REMAINING_S = 3.0
# An engine with no answer after this long gets company: the next one with a saved key hears the
# recording too, and the first text wins. A long recording takes longer to send and to write.
SLOW_SECONDS = 3.0
SLOW_PER_AUDIO_SECOND = 0.1
SLOW_SECONDS_CAP = 10.0


class CloudSttFailed(LocalFallbackDisabled):
    """Every cloud speech provider tried has failed. The caller runs local Whisper.

    ``provider_error`` and ``provider_name`` describe the last failure; ``route`` is the
    same metadata a success returns, so the HUD can say exactly what happened.
    """

    def __init__(self, reason: str, *, provider_name: str, provider_error: ProviderError,
                 route: dict) -> None:
        super().__init__(reason)
        self.provider_name = provider_name
        self.provider_error = provider_error
        self.route = route


def _cloud_key_saved(name: str) -> bool:
    attr = _CLOUD_STT_KEYS.get(name)
    return bool(attr) and bool(str(getattr(Config, attr, "") or "").strip())


def configured_cloud_stt_fallbacks(primary: str) -> List[str]:
    """Other cloud speech providers with a saved key, ready ones first."""
    current = str(primary or "").strip().lower()
    candidates = [name for name in CLOUD_STT_PROVIDERS
                  if name != current and _cloud_key_saved(name)]
    return provider_health().order_candidates("stt", candidates)


def cloud_transcriber_name(engine) -> str:
    """``groq``, ``gemini`` or ``openrouter`` for a cloud transcriber; else ``""``."""
    if isinstance(engine, GeminiTranscriber):
        return "gemini"
    if isinstance(engine, CloudTranscriber):
        return engine.kind
    return str(getattr(engine, "provider_name", "") or "").strip().lower()


def engine_name(engine) -> str:
    """The ``STT_PROVIDER`` value of an engine that runs."""
    return cloud_transcriber_name(engine) or ("cohere" if isinstance(engine, CohereTranscriber) else "whisper")


def build_cloud_transcriber(name: str):
    """A fresh transcriber for one cloud provider. HTTP and SDK pools are shared."""
    if name == "gemini":
        return GeminiTranscriber()
    if name in ("groq", "openrouter"):
        return CloudTranscriber(name)
    raise ValueError(f"unknown cloud speech provider: {name}")


def _slow_after(audio: Union[str, np.ndarray]) -> float:
    """Seconds without an answer after which a second provider is asked too."""
    length = len(audio) / (Config.SAMPLE_RATE or 16000) if isinstance(audio, np.ndarray) else 0.0
    return max(SLOW_SECONDS, min(SLOW_SECONDS_CAP, SLOW_PER_AUDIO_SECOND * length))


def _answer_from(name: str, engine, audio: Union[str, np.ndarray], mode: Optional[str], ends_at: float) -> str:
    """One provider's text. It keeps the health record, so an answer that comes too late counts too."""
    health = provider_health()
    try:
        if engine is None:
            engine = build_cloud_transcriber(name)
        # Only this one can ask twice, and so needs to know when the stage ends.
        limit = {"ends_at": ends_at} if isinstance(engine, CloudTranscriber) else {}
        text = engine.transcribe(audio, mode=mode, allow_local_fallback=False, **limit)
    except Exception as exc:
        err = classify_provider_error(exc)
        health.record_failure("stt", name, err)
        print(f"{_display(name)} STT failed ({err.kind}: {error_summary(exc)})", flush=True)
        raise
    rescued = getattr(engine, "rescued_error", None)
    if isinstance(rescued, BaseException):
        health.record_failure("stt", name, classify_provider_error(rescued))
    else:
        health.record_success("stt", name)
    return text or ""


def _say_skipped(name: str) -> None:
    left = provider_health().cooldown_remaining("stt", name)
    print(f"{_display(name)} STT skipped for {left:.0f} s more after its last failure", flush=True)


def transcribe_cloud_with_failover(
    primary_transcriber,
    audio: Union[str, np.ndarray],
    *,
    deadline_s: float = 20.0,
    allow_failover: bool = True,
    mode: Optional[str] = None,
    cancel: Optional[threading.Event] = None,
) -> Tuple[str, dict]:
    """Transcribe with the primary cloud provider, and with other keyed providers when it fails or is slow.

    Returns ``(text, route)``. ``route`` holds ``primary``, ``used``, ``error_kind`` (why the
    primary did not serve: its failure's kind, ``slow``, or ``cooldown`` when it was skipped),
    ``failover`` and ``attempts``. A primary in cooldown is skipped when another provider is
    ready. A failover-eligible error moves on to the next provider. After ``_slow_after`` with no
    answer one more provider is asked beside the slow one. Both need ``FAILOVER_MIN_REMAINING_S``
    left of ``deadline_s``, and nobody is asked once ``cancel`` is set. The first text wins. An
    answer without words proves nothing by itself: the text is ``""`` only when every provider that
    was asked gave one. With no text and a failure this raises ``CloudSttFailed`` (a
    ``LocalFallbackDisabled``); local Whisper never runs here.
    """
    primary = cloud_transcriber_name(primary_transcriber)
    route: dict = {"primary": primary, "used": None, "error_kind": None,
                   "failover": False, "attempts": []}
    if primary not in _CLOUD_STT_KEYS:
        text = primary_transcriber.transcribe(audio)
        route["used"] = primary or "whisper"
        return text, route
    health = provider_health()
    ends_at = time.monotonic() + deadline_s
    fallbacks = configured_cloud_stt_fallbacks(primary) if allow_failover else []
    plan: List[Tuple[str, object]] = [(primary, primary_transcriber)]
    plan += [(name, None) for name in fallbacks]
    if fallbacks and not health.is_available("stt", primary):
        if any(health.is_available("stt", name) for name in fallbacks):
            plan = plan[1:]
            route["error_kind"] = "cooldown"
            route["failover"] = True
            route["attempts"].append({"provider": primary, "error_kind": "cooldown"})
            _say_skipped(primary)
    last_error: Optional[BaseException] = None
    last_kind: Optional[ProviderError] = None
    last_name = primary
    heard_nothing = ""  # a provider that answered without words
    asked: dict = {}  # each running request (a Future) and its provider

    def ask_next() -> None:
        """Ask the next provider of the plan that is not cooling down."""
        while plan:
            name, engine = plan.pop(0)
            if name == primary or health.is_available("stt", name):
                asked[_start_daemon(_answer_from, name, engine, audio, mode, ends_at)] = name
                return
            route["attempts"].append({"provider": name, "error_kind": "cooldown"})
            _say_skipped(name)

    def time_left() -> float:
        return ends_at - time.monotonic()

    slow_after, helped = _slow_after(audio), False
    ask_next()
    while asked:
        # One helper at most: more uploads at once would slow each other down.
        may_help = bool(plan) and not helped and time_left() - slow_after >= FAILOVER_MIN_REMAINING_S
        done = futures_wait(asked, slow_after if may_help else max(0.0, time_left()), FIRST_COMPLETED).done
        if cancel is not None and cancel.is_set():
            break
        if not done:
            if not may_help:
                last_error = TimeoutError(f"no answer in {deadline_s:g} s")
                last_kind = classify_provider_error(last_error)
                break
            helped = True
            route["error_kind"] = route["error_kind"] or "slow"
            print(f"No speech answer from {_display(next(iter(asked.values())))} yet; asking the next provider too", flush=True)
            ask_next()
            continue
        answer = next(future for future in asked if future in done)  # two at once: the one asked first
        name, exc = asked.pop(answer), answer.exception()
        if exc is None:
            if has_words(answer.result()):
                route["used"], route["failover"] = name, name != primary
                print(f"Speech answered by {_display(name)}", flush=True)
                return answer.result(), route
            heard_nothing = name
            continue
        err = classify_provider_error(exc)
        route["attempts"].append({"provider": name, "error_kind": err.kind})
        if name == primary:
            route["error_kind"] = err.kind
        last_error, last_kind, last_name = exc, err, name
        if asked:
            continue
        if not err.is_failover_eligible or time_left() < FAILOVER_MIN_REMAINING_S:
            break
        ask_next()
    if heard_nothing and last_error is None:
        route["used"], route["failover"] = heard_nothing, heard_nothing != primary
        return "", route
    error = last_kind or ProviderError(kind="other")
    failed = CloudSttFailed(
        f"{_display(last_name)} speech failed ({error.kind})",
        provider_name=last_name, provider_error=error, route=route)
    failed.log_summary = error_summary(last_error) if last_error is not None else error.kind
    if last_error is not None:
        raise failed from last_error
    raise failed


def _display(name: str) -> str:
    from provider_health import provider_display_name

    return provider_display_name(name)


class GeminiLiveSession:
    """One tap-to-talk Live API session (Manual VAD).

    Audio chunks are pushed from the recorder callback; interim text is
    delivered on the caller thread via ``on_interim``. ``stop()`` returns the
    concatenated finalized transcript (may be empty — caller should fall back).
    """

    def __init__(
        self,
        on_interim: Optional[Callable[[str], None]] = None,
        on_final: Optional[Callable[[str], None]] = None,
        client=None,
        on_error: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._on_interim = on_interim
        self._on_final = on_final
        self._on_error = on_error
        self._error_logged = False
        self._activity_ended = threading.Event()
        self._auth_rejected = threading.Event()
        self._rate_limited = threading.Event()
        self._sdk_client = client
        self._chunks: queue.Queue = queue.Queue(maxsize=128)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._final_parts: List[str] = []
        self._error: Optional[str] = None
        self._final_wait_s: float = 0.8
        self._incomplete_audio = threading.Event()
        self._cancel_requested = threading.Event()
        self._transport_lock = threading.Lock()
        self._loop = None
        self._task = None

    @property
    def needs_batch_fallback(self) -> bool:
        """Whether a live draft/final may omit audio from the complete recording."""
        return (self._incomplete_audio.is_set() or bool(self._error)
                or self._rate_limited.is_set())

    @property
    def rate_limited(self) -> bool:
        """Whether Gemini refused for rate limit or quota. A unary Gemini retry would waste
        the wait, so F7 stop can go straight to the next speech provider."""
        return self._rate_limited.is_set()

    @property
    def auth_rejected(self) -> bool:
        """Whether Google refused the API key. A batch call with it is refused too."""
        return self._auth_rejected.is_set()

    @staticmethod
    def _is_auth_rejection(error: BaseException) -> bool:
        """Did Google refuse the key itself? A 403 alone may only deny one model, so it
        counts only when the message names the API key."""
        link = error
        for _ in range(4):  # the error, then the exceptions it was raised from
            if link is None:
                break
            codes = {getattr(link, "code", None), getattr(link, "status_code", None),
                     getattr(getattr(link, "response", None), "status_code", None)}
            text = f"{getattr(link, 'status', '')} {getattr(link, 'message', '')} {link}".lower()
            if 401 in codes or "unauthenticated" in text:
                return True
            # The Live socket closes with code 1008, "API key not valid".
            if codes & {403, 1008} and "api key" in text:
                return True
            link = link.__cause__ or link.__context__
        return False

    def _log_error(self) -> None:
        # Only the type, an HTTP status and our own note: provider text can echo the request.
        note = (" - API key rejected" if self.auth_rejected
                else " - rate limited" if self.rate_limited else "")
        print(f"Gemini Live STT error: {self._error}{note}", flush=True)
        self._error_logged = True

    def _record_error(self, error: BaseException) -> None:
        """Log at once and tell the app, so the HUD need not stay silent.

        The first error stays the diagnostic. A later one can still show that the key
        was refused, and then the app is told again.
        """
        self._note_rate_limit(error)
        rejected = self._is_auth_rejection(error)
        first = not self._error
        newly_rejected = rejected and not self._auth_rejected.is_set()
        if not (first or newly_rejected):
            return
        if first:
            self._error = error_summary(error)
        if newly_rejected:
            self._auth_rejected.set()
        self._notify_error()

    def _note_rate_limit(self, error: BaseException) -> None:
        """Mark a rate-limit or quota refusal once and start Gemini's speech cooldown."""
        try:
            err = classify_provider_error(error)
        except Exception:
            return
        if err.kind not in ("rate_limit", "quota") or self._rate_limited.is_set():
            return
        self._rate_limited.set()
        provider_health().record_failure("stt", "gemini", err)

    def _notify_error(self) -> None:
        self._log_error()
        if self._on_error is not None:
            try:
                self._on_error(self.auth_rejected)
            except Exception:
                pass

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._thread_main, daemon=True, name="odicto-live-stt"
        )
        self._thread.start()

    def push_audio(self, chunk: np.ndarray) -> None:
        with self._transport_lock:
            if self._stop.is_set():
                return
            owned_chunk = np.array(chunk, dtype=np.float32, order="C", copy=True)
            try:
                self._chunks.put_nowait(owned_chunk)
            except queue.Full:
                self._incomplete_audio.set()
                try:
                    self._chunks.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._chunks.put_nowait(owned_chunk)
                except queue.Full:
                    pass

    def stop(self, timeout: float = 8.0, final_wait_s: float = 0.8) -> str:
        """Join the session. ``final_wait_s`` bounds how long the single Live
        call may keep streaming its authoritative final after stream end.

        Timed-out I/O is cancelled on its owning event loop, with at most a
        further 0.5 seconds allowed for transport/executor cleanup.
        """
        self._final_wait_s = max(0.0, final_wait_s)
        with self._transport_lock:
            if not self._stop.is_set():
                self._stop.set()
                try:
                    self._chunks.put_nowait(None)  # type: ignore[arg-type]
                except queue.Full:
                    pass  # sender drains queued PCM, then observes stop
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, timeout))
            if self._thread.is_alive():
                self._incomplete_audio.set()
                self._cancel_requested.set()
                with self._transport_lock:
                    loop, task = self._loop, self._task
                if loop is not None and task is not None:
                    try:
                        loop.call_soon_threadsafe(task.cancel)
                    except RuntimeError:
                        pass  # loop finished between snapshot and cancellation
                self._thread.join(timeout=0.5)
        if self._error and not self._error_logged:
            self._log_error()  # an error set without _record_error (older callers, tests)
        return " ".join(p for p in self._final_parts if p).strip()

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run_owned())
        except asyncio.CancelledError:
            pass  # stop() deliberately cancelled the session's own task
        except Exception as e:
            self._record_error(e)  # logs the error once

    def _observe_task(self, task) -> None:
        """Retrieve a finished task's exception so asyncio never prints it verbatim."""
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self._record_error(error)

    @staticmethod
    def _loop_exception(_loop, context) -> None:
        error = context.get("exception")
        print(f"Gemini Live task error: {error_summary(error) if error is not None else 'unknown'}",
              flush=True)

    async def _run_owned(self) -> None:
        with self._transport_lock:
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()
        self._loop.set_exception_handler(self._loop_exception)
        try:
            # stop() may time out before this worker has started its event loop.
            if self._cancel_requested.is_set():
                return
            await self._run()
        finally:
            with self._transport_lock:
                self._loop = self._task = None

    async def _run(self) -> None:
        _ensure_google_genai()
        if google_genai is None or google_genai_types is None:
            self._error = "google-genai not installed"  # fixed text only: no provider text
            self._notify_error()
            return
        api_key = Config.GEMINI_API_KEY.strip()
        if not api_key:
            self._error = "GEMINI_API_KEY empty"
            self._notify_error()
            return
        client = self._sdk_client or get_genai_client(api_key)
        if client is None:
            self._error = "no Gemini client"
            self._notify_error()
            return
        mode = Config.gemini_transcribe_mode()
        mode_enum = (
            google_genai_types.AudioTranscriptionConfigMode.SMART
            if mode == "smart"
            else google_genai_types.AudioTranscriptionConfigMode.VERBATIM
        )
        vocab = Config.gemini_transcribe_vocabulary() or None
        langs = Config.gemini_transcribe_language_codes()
        transcribe_cfg = google_genai_types.AudioTranscriptionConfig(
            language_codes=langs or None,
            custom_vocabulary=vocab,
            mode=mode_enum,
        )
        live_cfg = google_genai_types.LiveConnectConfig(
            response_modalities=["TEXT"],
            realtime_input_config=google_genai_types.RealtimeInputConfig(
                automatic_activity_detection=google_genai_types.AutomaticActivityDetection(
                    disabled=True
                )
            ),
            input_audio_transcription=transcribe_cfg,
        )
        model = Config.GEMINI_TRANSCRIBE_LIVE_MODEL or gemini_models.TRANSCRIBE_LIVE_MODEL
        sample_rate = int(Config.SAMPLE_RATE or 16000)
        mime = f"audio/pcm;rate={sample_rate}"
        try:
            async with client.aio.live.connect(model=model, config=live_cfg) as session:
                await session.send_realtime_input(
                    activity_start=google_genai_types.ActivityStart()
                )
                receiver = asyncio.create_task(self._recv_loop(session))
                receiver.add_done_callback(self._observe_task)
                await self._send_loop(session, mime)
                # The service answers the end with the final, and that final can arrive
                # before this send returns, so the end is marked first.
                self._activity_ended.set()
                try:
                    await session.send_realtime_input(
                        activity_end=google_genai_types.ActivityEnd()
                    )
                except Exception:
                    # The service may never learn that the speech ended, so no text it
                    # sends can be trusted to cover all of it.
                    self._incomplete_audio.set()
                # asyncio.wait never raises the receiver's own error (a TimeoutError from
                # the stream included); _observe_task records it below.
                await asyncio.wait({receiver}, timeout=self._final_wait_s)
                if receiver.done():
                    self._observe_task(receiver)
                else:
                    receiver.cancel()
        except Exception as e:
            self._record_error(e)

    async def _send_loop(self, session, mime: str) -> None:
        while True:
            try:
                chunk = await asyncio.to_thread(self._chunks.get, True, 0.15)
            except queue.Empty:
                if self._stop.is_set():
                    break
                continue
            if chunk is None:
                break
            pcm = float32_to_pcm16_bytes(chunk)
            if not pcm:
                continue
            try:
                await session.send_realtime_input(
                    audio=google_genai_types.Blob(data=pcm, mime_type=mime)
                )
            except Exception as e:
                self._record_error(e)
                break
        try:
            await session.send_realtime_input(audio_stream_end=True)
        except Exception:
            pass

    async def _recv_loop(self, session) -> None:
        """Pass on the live text, and return when the final for the whole speech is in.

        The rule (docs/engineering-notes.md, "F7 stop wait"): the service answers
        activity_end with one input_transcription that holds the whole utterance, so the
        first final after the end is the authoritative text and ends the wait. Nothing
        else marks the transcription complete: ``finished`` is never set, and
        generation_complete and turn_complete belong to the model turn, which the SDK
        says has no order relative to the transcription.

        ``receive()`` returns at each end of a model turn. A turn can end before the
        final, so this listens again until the final arrives or the caller's wait ends.
        """
        try:
            while True:
                messages = 0
                async for response in session.receive():
                    messages += 1
                    if self._take(response):
                        return
                if messages == 0:  # the stream has ended
                    if not self._stop.is_set():
                        self._incomplete_audio.set()  # the rest of the speech was never sent
                    return
        except Exception as e:
            if self._stop.is_set() and getattr(e, "code", None) == 1000:
                # The SDK raises a normal close (1000) as an APIError. It is no error,
                # but it came before the final (a final returns above), so the draft
                # may lack the last words: transcribe the whole recording.
                self._incomplete_audio.set()
                return
            raise

    def _take(self, response) -> bool:
        """Pass one message on. True when it holds the final after the end of the speech."""
        server = getattr(response, "server_content", None)
        if server is None:
            return False
        interim = getattr(server, "interim_input_transcription", None)
        text = getattr(interim, "text", None) if interim is not None else None
        if isinstance(text, str) and text.strip() and self._on_interim:
            try:
                self._on_interim(text.strip())
            except Exception:
                pass
        final = getattr(server, "input_transcription", None)
        text = getattr(final, "text", None) if final is not None else None
        if not (isinstance(text, str) and text.strip()):
            return False
        self._final_parts.append(text.strip())
        if self._on_final:
            try:
                self._on_final(text.strip())
            except Exception:
                pass
        return self._activity_ended.is_set()


class CohereTranscriber:
    """Local Cohere Transcribe 2 Nano (ONNX Runtime) speech backend.

    Lazy-loads the ONNX sessions on first transcription and releases them after
    ``_IDLE_SECONDS`` of inactivity so idle RAM returns to baseline.
    """

    _IDLE_SECONDS = 600.0  # 10 minutes

    def __init__(self, idle_release: bool = True, repo_id: Optional[str] = None):
        self._idle_release = bool(idle_release)
        self._repo_id = repo_id
        self._model = None
        self._lock = threading.Lock()
        self._idle_timer: Optional[threading.Timer] = None
        self._prewarmer = Prewarmer()

    def _cancel_timer(self) -> None:
        timer = self._idle_timer
        self._idle_timer = None
        if timer is not None:
            timer.cancel()

    def _arm_timer(self) -> None:
        if not self._idle_release:
            return
        self._cancel_timer()
        timer = threading.Timer(self._IDLE_SECONDS, self.release)
        timer.daemon = True
        timer.start()
        self._idle_timer = timer

    def _ensure_model(self):
        if self._model is None:
            from cohere_onnx import CohereOnnxModel, cohere_folder
            kwargs = {"repo_id": self._repo_id} if self._repo_id else {}
            self._model = CohereOnnxModel(cohere_folder(**kwargs))
        return self._model

    def prewarm(self) -> None:
        """Load the model in the background while the user speaks."""
        if self._model is None:
            self._prewarmer.fire(self.load, name="odicto-cohere-prewarm")

    def load(self) -> None:
        """Load the model now. Raises when it is not on this computer."""
        with self._lock:
            self._cancel_timer()
            try:
                self._ensure_model()
            finally:
                self._arm_timer()

    def transcribe(
        self,
        audio_data,
        mode: Optional[str] = None,
        allow_local_fallback: bool = True,
    ) -> str:
        """Transcribe 16 kHz mono float32 audio (or a WAV file path), every word unless ``mode`` is "smart"."""
        if audio_data is None:
            return ""
        if isinstance(audio_data, (str, os.PathLike)):
            audio = _read_wav_float32(str(audio_data))
        else:
            audio = np.asarray(audio_data, dtype=np.float32).reshape(-1)
        if audio.size == 0:
            return ""
        clean = (mode or "").strip().lower() == "smart"
        lang = Config.stt_language_hint()
        with self._lock:
            self._cancel_timer()
            try:
                model = self._ensure_model()
                return model.transcribe(audio, language=lang, clean=clean)
            finally:
                self._arm_timer()

    def release(self) -> None:
        """Unload ONNX sessions to free RAM."""
        with self._lock:
            self._cancel_timer()
            model = self._model
            self._model = None
            if model is not None:
                model.close()

    def close(self) -> None:
        self.release()


def _read_wav_float32(path: str) -> np.ndarray:
    """Read a PCM WAV file as mono float32 in [-1, 1]."""
    import wave
    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if width == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        return np.zeros(0, dtype=np.float32)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data

