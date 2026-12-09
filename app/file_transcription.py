"""Transcribe one audio or video file into timed subtitle cues. The setup page runs it as a child process.

    python file_transcription.py          (one JSON line on stdin names the job; stdin then stays open)

    {"input": PATH, "engine": "local", "model": "base", "language": "auto", "destination": ORIGIN}

``destination`` is the origin the user approved for a cloud engine. The worker reads its own settings and
refuses (``destination_changed``) before it sends a byte or a key if they now name another origin.

Each line on stdout is one JSON event:

    {"event": "stage", "stage": "decoding" | "downloading" | "loading" | "transcribing", "progress": 0..1,
     "engine", "model", "part", "parts", "language"?}
    {"event": "done", "engine", "model", "language", "duration", "partial", "parts", "timing",
     "cues": [{"start_ms", "end_ms", "text"}], "text"}      (``text`` only when ``timing`` is "none")
    {"event": "error", "code": ..., "retry_after"?, "partial_cues"? | "partial_text"?}

The process exits when its stdin closes, so it never outlives the setup server that started it. The engine
is the registry's (``speech_engines``): on this computer, or a cloud provider the owner chose, in which
case only the audio track of this file is sent there. The job line never carries a key; the worker reads
its own ``.env``. It never logs the words it hears.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from typing import Callable, List, Optional

import numpy as np

import local_models
import speech_engines
from subtitles import EngineError, build_cues, cues_to_dicts

SAMPLE_RATE = 16000
MAX_SECONDS = 2 * 60 * 60
# Demuxers for ordinary audio and video files. Script and playlist formats (concat, hls, ...)
# can open other files, so they stay out; PyAV refuses any file that only they could read.
ALLOWED_DEMUXERS = "mov,mp4,m4a,matroska,webm,mp3,wav,flac,ogg,aac,aiff,caf,asf,amr,w64"
GAP_SAMPLES = SAMPLE_RATE // 10  # a jump in the track this long (0.1 s) becomes silence


class FileError(Exception):
    """A failure the page explains to the user. ``code`` is one of the documented error codes."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Decoded:
    """The samples, and whether decoding stopped early at damage (``partial``)."""

    def __init__(self, samples: np.ndarray, partial: bool) -> None:
        self.samples = samples
        self.partial = partial


def decode_audio(path: str, max_seconds: float = MAX_SECONDS) -> Decoded:
    """Mono 16 kHz float32 samples of the first audio track, refused past ``max_seconds``.

    Sample 0 is the start of the file, not of the audio: when the track starts late (a video
    whose sound begins after three seconds) or skips a stretch, the missing time becomes silence,
    so cue times match what a player shows. Damage after some audio keeps that audio and sets
    ``partial``; damage from the start is unreadable.
    """
    import av

    try:
        container = av.open(path, container_options={
            "format_whitelist": ALLOWED_DEMUXERS, "protocol_whitelist": "file"})
    except Exception:
        raise FileError("unsupported") from None
    limit = int(max_seconds * SAMPLE_RATE)
    chunks: List[np.ndarray] = []
    total = 0
    partial = False
    with container:
        if not container.streams.audio:
            raise FileError("no_audio")
        origin = container.start_time / 1_000_000 if container.start_time is not None else 0.0
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

        def add(samples: np.ndarray) -> None:
            nonlocal total
            total += samples.size
            if total > limit:
                raise FileError("too_long")
            chunks.append(samples)

        def pad(count: int) -> None:
            if total + count > limit:  # checked before allocating: a huge timestamp jump costs nothing
                raise FileError("too_long")
            add(np.zeros(count, dtype=np.int16))

        def take(frames) -> None:
            for frame in frames:
                add(frame.to_ndarray().reshape(-1))

        def place(frame) -> None:
            # The resampler holds a few milliseconds back, so only a real gap is filled.
            if frame.time is None:
                return
            gap = int(round((frame.time - origin) * SAMPLE_RATE)) - total
            if gap > GAP_SAMPLES:
                pad(gap)

        try:
            for frame in container.decode(audio=0):
                place(frame)
                take(resampler.resample(frame))
            take(resampler.resample(None))
        except (FileError, MemoryError):
            raise
        except Exception:
            if not chunks:
                raise FileError("unsupported") from None
            partial = True
    if total == 0:
        raise FileError("no_audio")
    return Decoded(np.concatenate(chunks).astype(np.float32) / 32768.0, partial)


def run_job(config: dict, emit: Callable[[dict], None], *, env: Optional[dict] = None,
            max_seconds: float = MAX_SECONDS) -> dict:
    """Decode, transcribe on the chosen engine and cut into cues. Returns the ``done`` event, which it also emits."""
    engine = speech_engines.get_engine(str(config.get("engine") or ""))
    if engine is None:
        raise FileError("bad_option")
    language = str(config.get("language") or "auto")
    if engine.normalize_language(language) is None:
        raise FileError("bad_option")
    env = env if env is not None else speech_engines.read_env()
    if engine.kind == "cloud":
        if not speech_engines.has_key(engine, env):
            raise EngineError("key_missing")
        model_id = speech_engines.configured_model(engine, env)
    else:
        model_id = str(config.get("model") or engine.default_model)
        if local_models.get_model(model_id) is None:
            raise FileError("bad_option")
    seen = {"parts": 1}
    base = {"engine": engine.id, "model": model_id}

    def progress(stage: str, fraction: float, language: str = "", part: int = 0, parts: int = 0,
                 wait: float = 0.0) -> None:
        seen["parts"] = parts or seen["parts"]
        event = {"event": "stage", "stage": stage, "progress": round(max(0.0, min(1.0, fraction)), 3), **base}
        if language:
            event["language"] = language
        if parts:
            event.update(part=part, parts=parts)
        if wait:
            event["retry_in"] = round(wait, 1)
        emit(event)

    progress("decoding", 0.0)
    decoded = decode_audio(str(config.get("input") or ""), max_seconds)
    duration = decoded.samples.size / SAMPLE_RATE
    result = speech_engines.run_engine(engine, model_id, decoded.samples, language, env, progress,
                                       approved=str(config.get("destination") or ""))
    done = {"event": "done", **base, "language": result.language, "duration": round(duration, 3),
            "partial": decoded.partial, "parts": seen["parts"], "timing": result.timing, "cues": []}
    if result.timing == "none":
        done["text"] = result.plain_text
    else:
        done["cues"] = cues_to_dicts(build_cues(result.segments))
    emit(done)
    return done


def _watch_parent() -> None:
    """Exit as soon as stdin closes: the setup server ended or was killed."""
    try:
        while sys.stdin.buffer.read(1024):
            pass
    except Exception:
        pass
    os._exit(3)


MAX_CONFIG_BYTES = 64 * 1024


def main(argv: Optional[List[str]] = None, stdin=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--max-seconds", type=float, default=MAX_SECONDS)
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    def emit(event: dict) -> None:
        sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    try:
        line = (stdin if stdin is not None else sys.stdin.buffer).readline(MAX_CONFIG_BYTES)
        config = json.loads(line.decode("utf-8")) if line else None
    except (OSError, ValueError):
        config = None
    if not isinstance(config, dict):
        emit({"event": "error", "code": "failed"})
        return 1
    threading.Thread(target=_watch_parent, daemon=True, name="odicto-transcribe-parent").start()
    try:
        run_job(config, emit, max_seconds=args.max_seconds)
        return 0
    except FileError as error:
        emit({"event": "error", "code": error.code})
    except EngineError as error:
        event = {"event": "error", "code": error.code}
        if error.retry_after is not None:
            event["retry_after"] = round(error.retry_after, 1)
        partial = error.partial
        if partial is not None and partial.timing != "none":
            event["partial_cues"] = cues_to_dicts(build_cues(partial.segments))
        elif partial is not None and partial.plain_text.strip():
            event["partial_text"] = partial.plain_text.strip()  # finished parts that came back with no timings
        emit(event)
    except MemoryError:
        emit({"event": "error", "code": "too_long"})
    except Exception as error:
        # The type alone: an exception message can quote the audio's words.
        sys.stderr.write("file transcription failed: %s\n" % type(error).__name__)
        emit({"event": "error", "code": "failed"})
    return 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    # The stdin watcher still blocks in read(); normal interpreter shutdown would abort on its lock.
    os._exit(code)
