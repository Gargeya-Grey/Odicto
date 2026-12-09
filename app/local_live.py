"""Local live captions session for F7 tap-to-talk (Cohere / local engines).

Adapted in spirit from Simon Willison's ``simonw/cohere-transcribe-ui`` (Apache 2.0):
pure-NumPy energy VAD on 30 ms frames (noise floor = 10th percentile of the last 100
frames), periodic partial re-transcription of the open utterance, and commit on 1.0 s
of silence or a 20 s utterance cap. Reuses Odicto's existing F7 HUD caption card and
single final insertion on stop.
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
        self._committed: List[str] = []
        self._latest_partial: str = ""
        self._lock = threading.Lock()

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

    def stop(self, timeout: float = 2.5) -> str:
        """Stop capturing, finalize any open utterance, and return the full transcript."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        with self._lock:
            parts = list(self._committed)
            if self._latest_partial:
                parts.append(self._latest_partial)
            return " ".join(p for p in parts if p).strip()

    def _run(self) -> None:
        noise_ring: collections.deque = collections.deque(maxlen=NOISE_WINDOW_FRAMES)
        utterance: List[np.ndarray] = []
        utterance_samples = 0
        silent_s = 0.0
        in_speech = False
        last_partial_at = 0.0
        max_samples = int(MAX_UTTERANCE_S * SAMPLE_RATE)

        def _commit_utterance() -> None:
            nonlocal utterance, utterance_samples, silent_s, in_speech
            if not utterance:
                return
            audio = np.concatenate(utterance)
            utterance = []
            utterance_samples = 0
            silent_s = 0.0
            in_speech = False
            try:
                text = (self._transcribe(audio) or "").strip()
            except Exception:
                text = ""
            with self._lock:
                self._latest_partial = ""
                if text:
                    self._committed.append(text)
            if text:
                try:
                    self._on_final(text)
                except Exception:
                    pass

        try:
            while not self._stop.is_set() or not self._queue.empty():
                try:
                    chunk = self._queue.get(timeout=0.05)
                except queue.Empty:
                    if self._stop.is_set():
                        break
                    continue
                if chunk.size == 0:
                    continue
                for offset in range(0, chunk.size, FRAME_SAMPLES):
                    frame = chunk[offset : offset + FRAME_SAMPLES]
                    if frame.size == 0:
                        continue
                    rms = float(np.sqrt(np.mean(frame * frame)))
                    noise_ring.append(rms)
                    floor = float(np.percentile(noise_ring, 10)) if len(noise_ring) >= 5 else 0.0
                    threshold = max(MIN_SPEECH_RMS, floor * SPEECH_THRESHOLD_MULT)
                    voiced = rms >= threshold
                    if voiced:
                        in_speech = True
                        silent_s = 0.0
                    elif in_speech:
                        silent_s += frame.size / SAMPLE_RATE
                    if in_speech:
                        utterance.append(frame)
                        utterance_samples += frame.size
                if not in_speech:
                    continue
                now = time.monotonic()
                if utterance_samples >= max_samples or silent_s >= SILENCE_COMMIT_S:
                    _commit_utterance()
                    last_partial_at = now
                elif now - last_partial_at >= PARTIAL_INTERVAL_S and utterance_samples >= int(0.4 * SAMPLE_RATE):
                    last_partial_at = now
                    audio = np.concatenate(utterance)
                    try:
                        partial = (self._transcribe(audio) or "").strip()
                    except Exception:
                        partial = ""
                    if partial:
                        with self._lock:
                            self._latest_partial = partial
                        try:
                            self._on_interim(partial)
                        except Exception:
                            pass
            if utterance:
                _commit_utterance()
        except Exception:
            if callable(self._on_error):
                try:
                    self._on_error(False)
                except Exception:
                    pass
