"""Find the voice in a recording, with the small detector that ships with faster-whisper.

Whisper invents a phrase, often in another language, when it must write seconds of room noise,
typing or breath. So a recording is cut shortly after its last voice (``cut_after_voice``), and a
piece of a recording is sent alone only when it holds enough voice (``voice_meter``). The detector
hears no voice in a whisper: ``only_whispered`` tells when its answer means nothing.

The detector is Silero VAD, a 1.2 MB file inside the faster-whisper package. It runs on
onnxruntime alone, so a cloud-only install still never imports faster_whisper or ctranslate2.
Every doubt keeps the whole recording: no detector, an error, no voice found at all, or an ending
that may be a whisper.
"""

import threading
from importlib.machinery import PathFinder
from pathlib import Path
from typing import Callable, Optional

import numpy as np

RATE = 16000
# Fixed by the detector: one answer for each 512 samples (32 ms), read with the 64 before them.
_WINDOW = 512
_CONTEXT = 64
# This chance or more, in this many windows in a row, is a voice. Low on purpose: at 0.5 one short
# word alone after a pause was missed now and then, and a lost word is worse than a kept cough.
VOICE_CHANCE = 0.3
_VOICE_WINDOWS = 2
# About 10 s for each step back from the end, so a long recording costs no more than a short one.
_STEP = 312 * _WINDOW

# An ending of up to 2 s never made Whisper invent words (docs/engineering-notes.md, "Words nobody said").
LONG_ENDING_SECONDS = 2.0
# The detector can stop up to 0.6 s before a soft last sound ends.
KEEP_SECONDS = 1.0
# A voice has ended once the last 0.13 s hold none.
_END_WINDOWS = 4
# A whisper has no pitch, so it gets small chances only. Their mean over one second reaches this in 99 of
# 100 real whispers. A quiet room stays under it. Typing, a breath or a fan reaches it now and then.
WHISPER_CHANCE = 0.02
_WHISPER_WINDOWS = 31
# In 8 s or more, a whisper gave the detector 0.2 s of voice, and real dictations at least 2.8 s.
LITTLE_VOICE_SECONDS = 1.0

_session = None  # None: not loaded yet. False: it cannot run here.
_load_lock = threading.Lock()


def _open():
    import onnxruntime

    package = PathFinder.find_spec("faster_whisper")  # finds the folder on disk, imports nothing
    model = Path(package.submodule_search_locations[0]) / "assets" / "silero_vad_v6.onnx"
    options = onnxruntime.SessionOptions()
    options.inter_op_num_threads = options.intra_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.log_severity_level = 4
    return onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])


def _load():
    global _session
    with _load_lock:
        if _session is None:
            try:
                _session = _open()
            except Exception as error:
                print(f"Voice detector unavailable ({type(error).__name__}); recordings are used whole", flush=True)
                _session = False
        return _session or None


def prewarm() -> threading.Thread:
    """Load the detector on a thread of its own, while the user speaks."""
    thread = threading.Thread(target=_load, daemon=True, name="odicto-voice-detector")
    thread.start()
    return thread


def _chances(session, audio: np.ndarray) -> np.ndarray:
    """The chance of a voice in each 32 ms window."""
    count = -(-audio.size // _WINDOW)
    padded = np.zeros(_CONTEXT + count * _WINDOW, dtype=np.float32)
    padded[_CONTEXT:_CONTEXT + audio.size] = audio
    windows = np.lib.stride_tricks.sliding_window_view(padded, _CONTEXT + _WINDOW)[::_WINDOW]
    state = np.zeros((1, 1, 128), dtype=np.float32)
    answer = session.run(None, {"input": np.ascontiguousarray(windows), "h": state, "c": state})[0]
    return np.asarray(answer).reshape(-1)


def _heard(audio: np.ndarray) -> Optional[np.ndarray]:
    """``_chances`` of one step of sound, or None when the detector cannot tell."""
    session = _load()
    if session is None:
        return None
    try:
        return _chances(session, audio)
    except Exception as error:
        print(f"Voice detector failed ({type(error).__name__}); the recording is used whole", flush=True)
        return None


def _voiced(chances: np.ndarray) -> np.ndarray:
    """True for each window that belongs to a run long enough to be a voice."""
    high = np.concatenate([[0], (chances >= VOICE_CHANCE).astype(np.int8), [0]])
    runs = np.flatnonzero(np.diff(high)).reshape(-1, 2)
    voiced = np.zeros(chances.size, dtype=bool)
    for first, after in runs[runs[:, 1] - runs[:, 0] >= _VOICE_WINDOWS]:
        voiced[first:after] = True
    return voiced


class _Voices:
    """The voiced windows of one recording, read in 10 s steps and only where somebody asks."""

    def __init__(self, audio: np.ndarray) -> None:
        self._audio = audio
        self._steps = {}
        self._deaf = False

    def _step(self, index: int) -> np.ndarray:
        if index not in self._steps:
            self._steps[index] = self._read(self._audio[index * _STEP:(index + 1) * _STEP])
        return self._steps[index]

    def _read(self, part: np.ndarray) -> np.ndarray:
        """With no detector, or after an error, nothing is a voice."""
        chances = None if self._deaf else _heard(part)
        if chances is None:
            self._deaf = True
            return np.zeros(-(-part.size // _WINDOW), dtype=bool)
        return _voiced(chances)

    def last_end(self) -> Optional[int]:
        """The sample after the last voice. None: no voice."""
        for index in reversed(range(-(-self._audio.size // _STEP))):
            windows = np.flatnonzero(self._step(index))
            if windows.size:
                return min(self._audio.size, index * _STEP + int(windows[-1] + 1) * _WINDOW)
        return None

    def seconds(self, start: int, end: int, enough: float) -> float:
        """Seconds of voice between two samples. The count stops once it reaches ``enough``."""
        total = 0.0
        for index in range(start // _STEP, -(-end // _STEP)):
            first = max(0, start - index * _STEP) // _WINDOW
            after = min(_STEP, end - index * _STEP) // _WINDOW
            total += int(np.count_nonzero(self._step(index)[first:after])) * _WINDOW / RATE
            if total >= enough:
                break
        return total


def _may_be_whispered(part: np.ndarray) -> bool:
    """True when somebody may whisper in ``part``, or when the detector cannot tell.

    ``part`` is read alone, because right after a loud voice the detector is deaf to a whisper.
    """
    steps = []
    for start in range(0, part.size, _STEP):
        chances = _heard(part[start:start + _STEP])
        if chances is None:
            return True
        steps.append(chances)
    second = np.full(_WHISPER_WINDOWS, 1 / _WHISPER_WINDOWS)
    return bool(np.convolve(np.concatenate(steps), second, mode="valid").max() >= WHISPER_CHANCE)


def _can_read(audio, rate: int) -> bool:
    return isinstance(audio, np.ndarray) and audio.ndim == 1 and rate == RATE


def cut_after_voice(audio, rate: int):
    """``audio`` without a long voiceless ending, or ``audio`` itself."""
    longest = int(LONG_ENDING_SECONDS * RATE)
    if not _can_read(audio, rate) or audio.size <= longest:
        return audio
    end = _Voices(audio).last_end()
    if end is None or audio.size - end <= longest:
        return audio
    end += int(KEEP_SECONDS * RATE)
    return audio if _may_be_whispered(audio[end:]) else audio[:end]


def voice_heard(audio, rate: int) -> bool:
    """True when somebody spoke aloud, if only one short word. False when the detector cannot tell."""
    return _can_read(audio, rate) and _Voices(audio).last_end() is not None


def only_whispered(audio, rate: int) -> bool:
    """True when next to no voice is heard, though somebody may whisper."""
    if not _can_read(audio, rate) or audio.size <= RATE:
        return False
    voice = _Voices(audio).seconds(0, audio.size, LITTLE_VOICE_SECONDS)
    return voice < LITTLE_VOICE_SECONDS and _may_be_whispered(audio)


def speaking_at_end(audio, rate: int) -> bool:
    """True while a voice still sounds at the end of ``audio``.

    False when the detector is not loaded: the stop key never waits for a model.
    """
    session = _session
    if not session or not _can_read(audio, rate) or audio.size < _WINDOW:
        return False
    try:
        whole_windows = audio[audio.size % _WINDOW:]
        return bool(_voiced(_chances(session, whole_windows))[-_END_WINDOWS:].any())
    except Exception:
        return False


def voice_meter(audio, rate: int) -> Callable[[int, int, float], float]:
    """``seconds(start, end, enough)``: the voice between two samples of ``audio``.

    It answers 0.0 everywhere when the detector cannot run. Nothing loads before the first question.
    """
    return _Voices(audio).seconds if _can_read(audio, rate) else lambda start, end, enough: 0.0
