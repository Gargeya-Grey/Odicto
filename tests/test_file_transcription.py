"""The file transcription worker: bounded decoding, the Whisper call, events, and error codes."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile

import file_transcription as ft
import local_models
import speech_engines
import transcriber
from subtitles import EngineError, TranscribeResult
from tests import speech_fakes as fakes


def _wav(folder: str, seconds: float, rate: int = 44100, name: str = "clip.wav") -> str:
    path = os.path.join(folder, name)
    t = np.arange(int(seconds * rate)) / rate
    soundfile.write(path, (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), rate, subtype="PCM_16")
    return path


def _video_with_late_sound(folder: str, offset_s: float, gap_s: float = 0.0) -> str:
    """A 5 s Matroska video whose 1 s tone starts at ``offset_s``, optionally split by a ``gap_s`` hole."""
    import fractions

    import av

    path = os.path.join(folder, "late.mkv")
    out = av.open(path, "w", format="matroska")
    video = out.add_stream("mjpeg", rate=10)
    video.width, video.height, video.pix_fmt = 64, 48, "yuvj420p"
    audio = out.add_stream("pcm_s16le", rate=16000)
    audio.layout = "mono"
    black = av.VideoFrame.from_ndarray(np.zeros((48, 64, 3), np.uint8), format="rgb24").reformat(format="yuvj420p")
    for i in range(50):
        black.pts, black.time_base = i, fractions.Fraction(1, 10)
        for packet in video.encode(black):
            out.mux(packet)
    for packet in video.encode():
        out.mux(packet)
    tone = (0.3 * np.sin(2 * np.pi * 440 * np.arange(16000) / 16000) * 32767).astype(np.int16)
    for k in range(10):
        frame = av.AudioFrame.from_ndarray(tone[k * 1600:(k + 1) * 1600].reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = 16000
        frame.pts = int((offset_s + (gap_s if k >= 5 else 0.0)) * 16000) + k * 1600
        frame.time_base = fractions.Fraction(1, 16000)
        for packet in audio.encode(frame):
            out.mux(packet)
    for packet in audio.encode():
        out.mux(packet)
    out.close()
    return path


def _word(start, end, text):
    return SimpleNamespace(start=start, end=end, word=text, probability=0.9)


def _segment(start, end, text, words=(), no_speech_prob=0.0, avg_logprob=-0.2):
    return SimpleNamespace(start=start, end=end, text=text, words=list(words),
                           no_speech_prob=no_speech_prob, avg_logprob=avg_logprob)


class _FakeModel:
    calls = []

    def __init__(self, segments, language="en"):
        self._segments = segments
        self._language = language

    def transcribe(self, audio, **kwargs):
        _FakeModel.calls.append((audio, kwargs))
        return iter(self._segments), SimpleNamespace(language=self._language)


class TestDecode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_a_wav_becomes_mono_16k_float(self):
        decoded = ft.decode_audio(_wav(self.tmp.name, 1.0))
        self.assertFalse(decoded.partial)
        audio = decoded.samples
        self.assertEqual(audio.dtype, np.float32)
        self.assertAlmostEqual(audio.size / ft.SAMPLE_RATE, 1.0, delta=0.05)
        self.assertLessEqual(float(np.abs(audio).max()), 1.0)

    def test_audio_past_the_limit_is_refused(self):
        with self.assertRaises(ft.FileError) as caught:
            ft.decode_audio(_wav(self.tmp.name, 2.0), max_seconds=1.0)
        self.assertEqual(caught.exception.code, "too_long")

    def test_a_file_that_is_not_media_is_unsupported(self):
        path = os.path.join(self.tmp.name, "notes.mp3")
        with open(path, "w") as handle:
            handle.write("not audio at all")
        with self.assertRaises(ft.FileError) as caught:
            ft.decode_audio(path)
        self.assertEqual(caught.exception.code, "unsupported")

    def test_a_script_that_opens_other_files_is_refused(self):
        _wav(self.tmp.name, 1.0, name="inner.wav")
        path = os.path.join(self.tmp.name, "list.mp3")
        with open(path, "w") as handle:
            handle.write("ffconcat version 1.0\nfile inner.wav\n")
        with self.assertRaises(ft.FileError) as caught:
            ft.decode_audio(path)
        self.assertEqual(caught.exception.code, "unsupported")

    def test_sound_that_starts_late_in_a_video_keeps_its_time(self):
        audio = ft.decode_audio(_video_with_late_sound(self.tmp.name, 3.0)).samples
        loud = np.flatnonzero(np.abs(audio) > 0.05)
        self.assertAlmostEqual(loud[0] / ft.SAMPLE_RATE, 3.0, delta=0.02)

    def test_a_hole_in_the_sound_becomes_silence(self):
        audio = ft.decode_audio(_video_with_late_sound(self.tmp.name, 0.0, gap_s=2.0)).samples
        loud = np.abs(audio) > 0.05
        self.assertFalse(loud[int(0.6 * ft.SAMPLE_RATE):int(2.4 * ft.SAMPLE_RATE)].any(), "the hole is silent")
        self.assertTrue(loud[int(2.6 * ft.SAMPLE_RATE):int(2.9 * ft.SAMPLE_RATE)].any(), "sound resumes at 2.5 s")

    def test_padding_counts_toward_the_length_limit(self):
        with self.assertRaises(ft.FileError) as caught:
            ft.decode_audio(_video_with_late_sound(self.tmp.name, 3.0), max_seconds=2.0)
        self.assertEqual(caught.exception.code, "too_long")

    def test_a_huge_jump_is_refused_before_any_memory_is_taken(self):
        path = _video_with_late_sound(self.tmp.name, 3.0)
        real_zeros = np.zeros
        asked = []

        def zeros(count, *args, **kwargs):
            asked.append(count)
            return real_zeros(count, *args, **kwargs)

        with mock.patch.object(ft.np, "zeros", zeros), self.assertRaises(ft.FileError) as caught:
            ft.decode_audio(path, max_seconds=2.0)
        self.assertEqual(caught.exception.code, "too_long")
        self.assertEqual(asked, [], "the 3 s of padding was never allocated")

    def test_damage_after_some_audio_keeps_it_and_says_partial(self):
        import av

        real_open = av.open

        class _Broken:
            def __init__(self, container):
                self._c = container

            def __getattr__(self, name):
                return getattr(self._c, name)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._c.close()

            def decode(self, **kwargs):
                for index, frame in enumerate(self._c.decode(**kwargs)):
                    if index == 5:
                        raise av.error.InvalidDataError(1094995529, "Invalid data found when processing input")
                    yield frame

        path = _wav(self.tmp.name, 3.0)
        with mock.patch.object(av, "open", lambda *a, **k: _Broken(real_open(*a, **k))):
            decoded = ft.decode_audio(path)
        self.assertTrue(decoded.partial)
        self.assertGreater(decoded.samples.size, 0)
        self.assertLess(decoded.samples.size / ft.SAMPLE_RATE, 2.9)

    def test_running_out_of_memory_is_not_mistaken_for_damage(self):
        with mock.patch.object(ft.np, "concatenate", side_effect=MemoryError):
            with self.assertRaises(MemoryError):
                ft.decode_audio(_wav(self.tmp.name, 1.0))

    def test_an_empty_recording_has_no_audio(self):
        path = os.path.join(self.tmp.name, "empty.wav")
        soundfile.write(path, np.zeros(0, dtype=np.float32), 16000, subtype="PCM_16")
        with self.assertRaises(ft.FileError) as caught:
            ft.decode_audio(path)
        self.assertEqual(caught.exception.code, "no_audio")


class TestRunJob(unittest.TestCase):
    """The worker's job: decode, run the chosen engine, cut cues. Local Whisper runs on a fake model here."""

    def setUp(self):
        fakes.use_real_faster_whisper(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = _wav(self.tmp.name, 3.0)
        self.events = []
        _FakeModel.calls = []
        for patcher in (mock.patch.object(transcriber, "whisper_weights_cached", return_value=True),):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _run(self, segments, language="auto", model="base", **kwargs):
        factory = mock.Mock(return_value=_FakeModel(segments))
        with mock.patch.object(local_models.FAMILIES["faster-whisper"], "model_factory", factory):
            done = ft.run_job({"input": self.path, "engine": "local", "model": model, "language": language},
                              self.events.append, env={}, **kwargs)
        return done, factory

    def test_words_become_timed_cues_and_the_events_arrive_in_order(self):
        done, factory = self._run([
            _segment(0.2, 1.4, " Hello world.", [_word(0.2, 0.7, " Hello"), _word(0.8, 1.4, " world.")]),
            _segment(2.0, 2.8, " Again.", [_word(2.0, 2.8, " Again.")]),
        ])
        self.assertEqual(done["cues"], [
            {"start_ms": 200, "end_ms": 1400, "text": "Hello world."},
            {"start_ms": 2000, "end_ms": 2800, "text": "Again."},
        ])
        self.assertEqual((done["language"], done["engine"], done["model"], done["timing"], done["parts"]),
                         ("en", "local", "base", "word", 1))
        self.assertIs(done["partial"], False)
        self.assertAlmostEqual(done["duration"], 3.0, delta=0.05)
        stages = [e.get("stage", e["event"]) for e in self.events]
        self.assertEqual(stages[:3], ["decoding", "loading", "transcribing"])
        self.assertEqual(self.events[-1], done)
        self.assertEqual(factory.call_args.kwargs["device"], "cpu")
        self.assertEqual(factory.call_args.kwargs["compute_type"], "int8")
        self.assertEqual(factory.call_args.args[0], "base", "the registry row's spec reaches the family")

    def test_stage_events_name_the_engine_and_the_model(self):
        self._run([])
        for event in self.events:
            if event["event"] == "stage":
                self.assertEqual((event["engine"], event["model"]), ("local", "base"))

    def test_the_whisper_call_asks_for_word_times_and_voice_detection(self):
        self._run([])
        _audio, kwargs = _FakeModel.calls[0]
        self.assertTrue(kwargs["word_timestamps"])
        self.assertTrue(kwargs["vad_filter"])
        self.assertIsNone(kwargs["language"], "auto detects the language")

    def test_a_chosen_language_is_passed_on(self):
        self._run([], language="hi")
        self.assertEqual(_FakeModel.calls[0][1]["language"], "hi")

    def test_silence_hallucinations_are_dropped(self):
        done, _ = self._run([_segment(0.0, 2.0, " Thank you.", no_speech_prob=0.9, avg_logprob=-1.5)])
        self.assertEqual(done["cues"], [])

    def test_unknown_options_are_refused_before_any_work(self):
        for config in ({"engine": "nope", "model": "base"}, {"engine": "local", "model": "huge"},
                       {"engine": "local", "model": "base", "language": "zz9"},
                       {"engine": "local", "model": "base.en", "language": "hi"}):
            factory = mock.Mock()
            with mock.patch.object(local_models.FAMILIES["faster-whisper"], "model_factory", factory):
                with self.assertRaises((ft.FileError, EngineError)) as caught:
                    ft.run_job(dict(config, input=self.path), self.events.append, env={})
            self.assertEqual(caught.exception.code, "bad_option", config)
            factory.assert_not_called()

    def test_an_english_only_model_takes_english_and_automatic(self):
        done, _ = self._run([], language="en", model="base.en")
        self.assertEqual(done["model"], "base.en")
        self.assertEqual(_FakeModel.calls[0][1]["language"], "en")

    def test_a_missing_model_reports_its_download_and_a_failed_one_says_so(self):
        failing = mock.Mock(side_effect=OSError("offline"))
        job = {"input": self.path, "engine": "local", "model": "base", "language": "auto"}
        with mock.patch.object(local_models.FAMILIES["faster-whisper"], "model_factory", failing):
            with mock.patch.object(transcriber, "whisper_weights_cached", return_value=False):
                with self.assertRaises(EngineError) as caught:
                    ft.run_job(job, self.events.append, env={})
            self.assertEqual(caught.exception.code, "model_download")
            self.assertIn("downloading", [e.get("stage") for e in self.events])
            with self.assertRaises(EngineError) as caught:
                ft.run_job(job, self.events.append, env={})
        self.assertEqual(caught.exception.code, "model_load")

    def test_a_cloud_engine_without_a_key_stops_before_the_file_is_read(self):
        with mock.patch.object(ft, "decode_audio") as decode:
            with self.assertRaises(EngineError) as caught:
                ft.run_job({"input": self.path, "engine": "groq", "model": "", "language": "auto"},
                           self.events.append, env={"GROQ_API_KEY": ""})
        self.assertEqual(caught.exception.code, "key_missing")
        decode.assert_not_called()

    def test_a_text_only_answer_finishes_as_text_without_cues(self):
        text_only = TranscribeResult([], "Plain words only.", "none", "en")
        with mock.patch.object(speech_engines, "run_engine", return_value=text_only):
            done = ft.run_job({"input": self.path, "engine": "local", "model": "base", "language": "auto"},
                              self.events.append, env={})
        self.assertEqual((done["timing"], done["cues"], done["text"]), ("none", [], "Plain words only."))


class TestMain(unittest.TestCase):
    def _main(self, side_effect, line=None):
        out, err = io.StringIO(), io.StringIO()
        line = line if line is not None else json.dumps({"input": "x.wav", "engine": "local", "model": "base",
                                                          "language": "auto"}).encode() + b"\n"
        with mock.patch.object(ft, "run_job", side_effect=side_effect), \
                mock.patch.object(ft.threading, "Thread"), \
                redirect_stdout(out), redirect_stderr(err):
            code = ft.main([], stdin=io.BytesIO(line))
        return code, [json.loads(text) for text in out.getvalue().splitlines()], err.getvalue()

    def test_a_file_error_becomes_its_error_event(self):
        code, events, _ = self._main(ft.FileError("too_long"))
        self.assertEqual((code, events), (1, [{"event": "error", "code": "too_long"}]))

    def test_an_engine_error_carries_the_wait_and_what_finished(self):
        from subtitles import Segment, TranscribeResult, Word

        error = EngineError("rate_limited", 120.0)
        error.partial = TranscribeResult([Segment(0.0, 1.0, " Hi.", (Word(0.0, 1.0, " Hi."),))], "Hi.", "word", "en")
        code, events, _ = self._main(error)
        self.assertEqual(code, 1)
        self.assertEqual(events, [{"event": "error", "code": "rate_limited", "retry_after": 120.0,
                                   "partial_cues": [{"start_ms": 0, "end_ms": 1000, "text": "Hi."}]}])

    def test_a_text_only_partial_carries_its_text_and_no_cues(self):
        from subtitles import TranscribeResult

        error = EngineError("network")
        error.partial = TranscribeResult([], " some words ", "none", "")
        _code, events, _ = self._main(error)
        self.assertEqual(events, [{"event": "error", "code": "network", "partial_text": "some words"}])

    def test_an_empty_partial_adds_nothing(self):
        from subtitles import TranscribeResult

        error = EngineError("network")
        error.partial = TranscribeResult([], "  ", "none", "")
        self.assertEqual(self._main(error)[1], [{"event": "error", "code": "network"}])

    def test_an_unexpected_error_never_prints_its_message(self):
        code, events, err = self._main(RuntimeError("the secret words she said"))
        self.assertEqual((code, events), (1, [{"event": "error", "code": "failed"}]))
        self.assertNotIn("secret", err)
        self.assertIn("RuntimeError", err)

    def test_a_missing_or_broken_job_line_is_a_failure_not_a_crash(self):
        for line in (b"", b"not json\n", b"[1, 2]\n"):
            code, events, _ = self._main(None, line=line)
            self.assertEqual((code, events), (1, [{"event": "error", "code": "failed"}]), line)

    def test_the_job_line_is_read_before_the_parent_watch_takes_stdin(self):
        # The watcher thread reads the rest of stdin until EOF; the job line must already be taken.
        stdin = io.BytesIO(b'{"engine": "local"}\n')
        taken = []

        def start_watch(**kwargs):
            taken.append(stdin.tell() > 0)
            return mock.Mock()

        with mock.patch.object(ft.threading, "Thread", side_effect=start_watch), \
                mock.patch.object(ft, "run_job"), redirect_stdout(io.StringIO()):
            ft.main([], stdin=stdin)
        self.assertEqual(taken, [True])


if __name__ == "__main__":
    unittest.main()
