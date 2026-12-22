"""Live captions for F7 from an engine that runs on this computer (Cohere).

Adapted in spirit from Simon Willison's ``simonw/cohere-transcribe-ui`` (Apache 2.0):
pure-NumPy energy VAD on 30 ms frames (noise floor = 10th percentile of the last 100
frames), periodic partial re-transcription of the open utterance, and commit on 1.0 s
of silence or a 20 s utterance cap. Shows in Odicto's existing F7 caption card.

These are captions only. When F7 stops, the whole recording takes the normal dictation
path, and that makes the text: a caption can hold words nobody said (the real model
writes some for a cough), and a slow computer falls behind the speech.
"""
from __future__ import annotations

import collections
import queue
import threading
import time
from typing import Callable, List, Optional

import numpy as np

SAMPLE_RATE = 16000
FRAME_SAMPLES = int(0.03 * SAMPLE_RATE)  # 30 ms = 480 samples
NOISE_WINDOW_FRAMES = 100
SPEECH_THRESHOLD_MULT = 3.0
MIN_SPEECH_RMS = 0.004
PARTIAL_INTERVAL_S = 0.35
SILENCE_COMMIT_S = 1.0
MAX_UTTERANCE_S = 20.0


class LocalLiveSession:
    """Streams live captions from a local transcriber while F7 is recording."""

    captions_only = True

    def __init__(
        self,
        transcribe_fn: Callable[[np.ndarray], str],
        on_interim: Callable[[str], None],
        on_final: Callable[[str], None],
        on_error: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._transcribe = transcribe_fn
        self._on_interim = on_interim
        self._on_final = on_final
        self._on_error = on_error
        self._queue: queue.Queue = queue.Queue(maxsize=256)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="odicto-local-live")
        self._thread.start()

    def push_audio(self, chunk: np.ndarray) -> None:
        """Recorder chunk listener: never blocks the audio thread."""
        if self._stop.is_set():
            return
        try:
            self._queue.put_nowait(np.asarray(chunk, dtype=np.float32).reshape(-1))
        except queue.Full:
            pass

    def stop(self, timeout: float = 0.0, final_wait_s: float = 0.0) -> str:
        """End the captions at once. Takes the Gemini session's waits, but there is no text to wait for."""
        self._stop.set()
        return ""

    def _caption(self, utterance: List[np.ndarray], show: Callable[[str], None]) -> None:
        try:
            text = (self._transcribe(np.concatenate(utterance)) or "").strip()
            if text and not self._stop.is_set():
                show(text)
        except Exception:
            pass  # a caption is missing, never a word of the text

    def _run(self) -> None:
        noise_ring: collections.deque = collections.deque(maxlen=NOISE_WINDOW_FRAMES)
        utterance: List[np.ndarray] = []  # the open sentence; empty between sentences
        utterance_samples = 0
        silent_s = 0.0
        last_partial_at = 0.0
        max_samples = int(MAX_UTTERANCE_S * SAMPLE_RATE)
        try:
            while not self._stop.is_set():
                try:
                    chunk = self._queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                for offset in range(0, chunk.size, FRAME_SAMPLES):
                    frame = chunk[offset : offset + FRAME_SAMPLES]
                    rms = float(np.sqrt(np.mean(frame * frame)))
                    noise_ring.append(rms)
                    floor = float(np.percentile(noise_ring, 10)) if len(noise_ring) >= 5 else 0.0
                    voiced = rms >= max(MIN_SPEECH_RMS, floor * SPEECH_THRESHOLD_MULT)
                    if voiced or utterance:
                        utterance.append(frame)
                        utterance_samples += frame.size
                        silent_s = 0.0 if voiced else silent_s + frame.size / SAMPLE_RATE
                now = time.monotonic()
                if utterance_samples >= max_samples or silent_s >= SILENCE_COMMIT_S:
                    self._caption(utterance, self._on_final)
                    utterance, utterance_samples, silent_s = [], 0, 0.0
                    last_partial_at = now
                elif (now - last_partial_at >= PARTIAL_INTERVAL_S and utterance_samples >= int(0.4 * SAMPLE_RATE)
                      and self._queue.empty()):  # a slow computer first hears all it missed
                    last_partial_at = now
                    self._caption(utterance, self._on_interim)
        except Exception:
            if callable(self._on_error):
                try:
                    self._on_error(False)
                except Exception:
                    pass
