"""Groq speech keeps the spoken language: pause pieces and the parallel decision; no network."""
import base64
import json
import re
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from config import Config
import speech_pieces
import transcriber
import voice_detector
from tests.voice_sounds import room, typing, voice

RATE = 16000


def _speech(seconds, rng):
    t = np.arange(int(seconds * RATE)) / RATE
    return (0.3 * np.sin(2 * np.pi * 220 * t) + rng.normal(0, 0.02, t.size)).astype(np.float32)


def _quiet(seconds, rng):
    return rng.normal(0, 0.002, int(seconds * RATE)).astype(np.float32)


def _clip(*parts):
    """("s", 3.0) speech, ("p", 1.0) pause."""
    rng = np.random.default_rng(7)
    return np.concatenate([_speech(s, rng) if kind == "s" else _quiet(s, rng) for kind, s in parts])


class TestSplitAtPauses(unittest.TestCase):
    def assertCovers(self, pieces, audio):
        self.assertEqual(pieces[0][0], 0)
        self.assertEqual(pieces[-1][1], audio.size)
        for (a_start, a_end), (b_start, _b_end) in zip(pieces, pieces[1:]):
            self.assertEqual(a_end, b_start)

    def test_cuts_in_the_middle_of_long_pauses(self):
        audio = _clip(("s", 3.0), ("p", 1.0), ("s", 3.0), ("p", 1.0), ("s", 3.0))
        pieces = speech_pieces.split_at_pauses(audio, RATE)
        self.assertEqual(len(pieces), 3)
        self.assertCovers(pieces, audio)
        self.assertAlmostEqual(pieces[0][1] / RATE, 3.5, delta=0.05)
        self.assertAlmostEqual(pieces[1][1] / RATE, 7.5, delta=0.05)

    def test_short_pause_short_clip_and_steady_noise_stay_whole(self):
        cases = {
            "short pause": _clip(("s", 3.0), ("p", 0.3), ("s", 3.0)),
            "short clip": _clip(("s", 2.0), ("p", 1.0), ("s", 1.5)),
            "no dynamic range": np.random.default_rng(1).normal(0, 0.1, 10 * RATE).astype(np.float32),
            "silence": np.zeros(10 * RATE, dtype=np.float32),
        }
        for name, audio in cases.items():
            with self.subTest(name):
                self.assertEqual(speech_pieces.split_at_pauses(audio, RATE), [(0, audio.size)])

    def test_piece_count_and_length_are_bounded(self):
        parts = []
        for _ in range(12):
            parts += [("s", 1.0), ("p", 0.6)]
        audio = _clip(*parts, ("s", 1.0))
        pieces = speech_pieces.split_at_pauses(audio, RATE)
        self.assertLessEqual(len(pieces), speech_pieces.MAX_PIECES)
        self.assertGreater(len(pieces), 1)
        self.assertCovers(pieces, audio)
        for start, end in pieces:
            self.assertGreaterEqual(end - start, int(speech_pieces.MIN_PIECE_SECONDS * RATE))

    def test_longest_pause_wins_when_pieces_would_be_too_short(self):
        audio = _clip(("s", 3.0), ("p", 0.5), ("s", 0.5), ("p", 1.5), ("s", 3.0))
        pieces = speech_pieces.split_at_pauses(audio, RATE)
        self.assertEqual(len(pieces), 2)
        self.assertAlmostEqual(pieces[0][1] / RATE, 4.75, delta=0.05)

    def test_one_short_pause_in_a_long_even_clip_still_cuts(self):
        audio = _clip(("s", 4.75), ("p", 0.5), ("s", 4.75))
        pieces = speech_pieces.split_at_pauses(audio, RATE)
        self.assertEqual(len(pieces), 2)
        self.assertAlmostEqual(pieces[0][1] / RATE, 5.0, delta=0.05)

    def test_digital_silence_padding_does_not_set_the_floor(self):
        audio = np.concatenate([np.zeros(RATE // 2, dtype=np.float32),
                                _clip(("s", 3.0), ("p", 1.0), ("s", 3.0))])
        self.assertEqual(len(speech_pieces.split_at_pauses(audio, RATE)), 2)

    def test_noise_gated_interior_silence_cuts_but_edge_padding_does_not(self):
        rng = np.random.default_rng(3)
        gated = np.concatenate([_speech(3.0, rng), np.zeros(RATE, dtype=np.float32), _speech(3.0, rng)])
        self.assertEqual(len(speech_pieces.split_at_pauses(gated, RATE)), 2)
        padded = np.concatenate([np.zeros(RATE, dtype=np.float32), _speech(6.0, rng),
                                 np.zeros(RATE, dtype=np.float32)])
        self.assertEqual(speech_pieces.split_at_pauses(padded, RATE), [(0, padded.size)])

    def test_rejects_unusable_input(self):
        self.assertEqual(speech_pieces.split_at_pauses(np.zeros((10, 2), dtype=np.float32), RATE), [(0, 20)])
        self.assertEqual(speech_pieces.split_at_pauses(np.zeros(10, dtype=np.float32), 0), [(0, 10)])


class TestEveryPieceHoldsAVoice(unittest.TestCase):
    """Whisper writes "Thank you for watching" for a piece of noise and guesses the language of one short word."""

    def _split(self, audio):
        return speech_pieces.split_at_pauses(audio, RATE, voice_detector.voice_meter(audio, RATE))

    def test_noise_is_never_a_piece_of_its_own(self):
        said, typed, hush = voice(4.0), typing(3.0), room(0.8)
        scenes = {
            "at the end": ([said, hush, typed], 1),
            "at the start": ([typed, hush, said], 1),
            "in the middle": ([said, hush, typed, hush, said], 2),
        }
        for name, (parts, expected) in scenes.items():
            with self.subTest(name):
                audio = np.concatenate(parts)
                self.assertGreater(len(speech_pieces.split_at_pauses(audio, RATE)), expected, "the scene tempts a cut")
                pieces = self._split(audio)
                self.assertEqual(len(pieces), expected)
                self.assertEqual((pieces[0][0], pieces[-1][1]), (0, audio.size))

    def test_one_short_word_is_not_a_piece_of_its_own(self):
        audio = np.concatenate([voice(4.0), room(3.6), voice(0.4, syllable=0.2), room(0.6)])
        self.assertEqual(len(speech_pieces.split_at_pauses(audio, RATE)), 2, "the scene tempts a cut")
        self.assertEqual(self._split(audio), [(0, audio.size)])

    def test_two_sentences_are_still_two_pieces(self):
        audio = np.concatenate([voice(3.0), room(1.0), voice(3.0, pitch=190)])
        pieces = self._split(audio)
        self.assertEqual(len(pieces), 2)
        self.assertAlmostEqual(pieces[0][1] / RATE, 3.5, delta=0.1)

    def test_a_speaker_the_detector_cannot_hear_is_split_as_before(self):
        audio = _clip(("s", 3.0), ("p", 1.0), ("s", 3.0))  # tones, not a voice
        self.assertEqual(self._split(audio), speech_pieces.split_at_pauses(audio, RATE))
        self.assertEqual(len(self._split(audio)), 2)


class TestJoinPieces(unittest.TestCase):
    def test_joins_with_one_space_and_skips_empty_pieces(self):
        self.assertEqual(speech_pieces.join_pieces([" Okay, ready. ", "", "लेकिन रुको।", None, "Y luego."]),
                         "Okay, ready. लेकिन रुको। Y luego.")

    def test_no_space_between_no_space_scripts(self):
        self.assertEqual(speech_pieces.join_pieces(["今日は", "晴れです"]), "今日は晴れです")
        self.assertEqual(speech_pieces.join_pieces(["今日は", "OK"]), "今日は OK")
        self.assertEqual(speech_pieces.join_pieces(["１２３", "４５６"]), "１２３ ４５６")

    def test_frame_levels_match_in_blocks(self):
        audio = np.random.default_rng(5).normal(0, 0.1, 320 * 9000 + 17).astype(np.float32)
        frames = audio[: 320 * 9000].astype(np.float64).reshape(9000, 320)
        expected = 20 * np.log10(np.maximum(np.sqrt(np.mean(frames * frames, axis=1)), 1e-9))
        np.testing.assert_allclose(speech_pieces._frame_levels_db(audio, 320), expected, rtol=1e-12)


class _FakeGroq:
    """Answers each upload by its audio length; ``encode_upload_audio`` is patched to tag it."""

    def __init__(self, whole_samples, replies):
        self.whole_samples = whole_samples
        self.replies = replies  # samples -> payload dict, Exception, or callable
        self.bodies = []
        self.lock = threading.Lock()

    @staticmethod
    def encode(audio, _rate, prefer_flac=False):
        return f"samples={np.ravel(audio).size}".encode(), "flac" if prefer_flac else "wav"

    def post(self, _url, body, _headers, timeout=None):
        with self.lock:
            self.bodies.append(body)
        match = re.search(rb"samples=(\d+)", body)
        if match is None:  # OpenRouter: base64 audio inside JSON
            match = re.search(rb"samples=(\d+)", base64.b64decode(json.loads(body)["input_audio"]["data"]))
        samples = int(match.group(1))
        reply = self.replies["whole" if samples == self.whole_samples else samples]
        if callable(reply):
            reply = reply()
        if isinstance(reply, Exception):
            raise reply
        return reply


class TestGroqKeepsSpokenLanguage(unittest.TestCase):
    def setUp(self):
        self.audio = _clip(("s", 3.0), ("p", 1.0), ("s", 4.0))
        self.pieces = speech_pieces.split_at_pauses(self.audio, RATE)
        self.assertEqual(len(self.pieces), 2)
        self.first, self.second = (end - start for start, end in self.pieces)
        self.assertNotEqual(self.first, self.second)
        transcriber._split_budget.reset()
        self.addCleanup(transcriber._split_budget.reset)

    def _run(self, replies, kind="groq", language="", allow_local_fallback=True, stage_seconds=None):
        fake = _FakeGroq(self.audio.size, replies)
        backend = transcriber.CloudTranscriber(kind)
        backend._endpoint = lambda: ("https://example.invalid/transcribe", "synthetic-key", "whisper-large-v3-turbo")
        with patch.object(transcriber, "_post_bytes", side_effect=fake.post), patch.object(
            transcriber, "encode_upload_audio", side_effect=fake.encode
        ), patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", language), patch.object(
            Config, "GEMINI_TRANSCRIBE_VOCABULARY", ""
        ), patch.object(backend, "local_fallback", return_value="local text") as local:
            if stage_seconds:
                text, _route = transcriber.transcribe_cloud_with_failover(
                    backend, self.audio, deadline_s=stage_seconds, allow_failover=False)
            else:
                text = backend.transcribe(self.audio, allow_local_fallback=allow_local_fallback)
        return text, fake, local

    def test_one_language_keeps_the_whole_clip_text(self):
        text, fake, local = self._run({
            "whole": {"text": "I think we should ship by next week because users wait.", "language": "English"},
            self.first: {"text": "I think we should ship by next week.", "language": "English"},
            self.second: {"text": "Because users wait.", "language": "english"},
        })
        self.assertEqual(text, "I think we should ship by next week because users wait.")
        self.assertEqual(len(fake.bodies), 3)
        for body in fake.bodies:
            self.assertIn(b"verbose_json", body)
            self.assertNotIn(b'name="language"', body)
        local.assert_not_called()

    def test_a_language_switch_uses_the_pieces_in_order(self):
        text, _fake, _local = self._run({
            "whole": {"text": "So the release is ready. But I think we should test once more.", "language": "English"},
            self.first: {"text": "So the release is ready.", "language": "English"},
            self.second: {"text": "लेकिन मुझे लगता है कि एक बार और टेस्ट करना चाहिए।", "language": "Hindi"},
        })
        self.assertEqual(text, "So the release is ready. लेकिन मुझे लगता है कि एक बार और टेस्ट करना चाहिए।")

    def test_a_noisy_ending_is_never_sent_alone(self):
        # Alone, it came back as "Thank you for watching" in Japanese and replaced the good text.
        self.audio = np.concatenate([voice(4.0), room(0.8), typing(3.0)])
        text, fake, _local = self._run({"whole": {"text": "I will send it today.", "language": "English"}})
        self.assertEqual((text, len(fake.bodies)), ("I will send it today.", 1))

    def test_failed_whole_clip_uses_the_pieces(self):
        text, _fake, local = self._run({
            "whole": RuntimeError("HTTP 500"),
            self.first: {"text": "one", "language": "English"},
            self.second: {"text": "two", "language": "English"},
        })
        self.assertEqual(text, "one two")
        local.assert_not_called()

    def test_failed_piece_keeps_the_whole_clip(self):
        text, _fake, _local = self._run({
            "whole": {"text": "whole text", "language": "English"},
            self.first: RuntimeError("HTTP 429 rate limit"),
            self.second: {"text": "दो", "language": "Hindi"},
        })
        self.assertEqual(text, "whole text")

    def test_missing_piece_language_keeps_the_whole_clip(self):
        text, _fake, _local = self._run({
            "whole": {"text": "whole text", "language": "English"},
            self.first: {"text": "one"},
            self.second: {"text": "दो", "language": "Hindi"},
        })
        self.assertEqual(text, "whole text")

    def test_everything_failing_goes_to_the_existing_fallback(self):
        replies = {"whole": RuntimeError("HTTP 503"), self.first: RuntimeError("x"), self.second: RuntimeError("y")}
        text, _fake, local = self._run(replies)
        self.assertEqual(text, "local text")
        local.assert_called_once()
        with self.assertRaises(transcriber.LocalFallbackDisabled):
            self._run(replies, allow_local_fallback=False)

    def test_slow_piece_does_not_hold_the_whole_clip(self):
        release = threading.Event()

        def slow():
            release.wait(5)
            return {"text": "late", "language": "Hindi"}

        with patch.object(transcriber, "PIECE_GRACE_SECONDS", 0.2):
            started = time.monotonic()
            try:
                text, _fake, _local = self._run({
                    "whole": {"text": "whole text", "language": "English"},
                    self.first: {"text": "one", "language": "English"},
                    self.second: slow,
                })
            finally:
                release.set()
            elapsed = time.monotonic() - started
        self.assertEqual(text, "whole text")
        self.assertLess(elapsed, 2.0)

    def test_empty_piece_never_drops_the_whole_clip_words(self):
        text, _fake, _local = self._run({
            "whole": {"text": "So the release is ready. लेकिन रुको।", "language": "English"},
            self.first: {"text": "", "language": "English"},
            self.second: {"text": "लेकिन रुको।", "language": "Hindi"},
        })
        self.assertEqual(text, "So the release is ready. लेकिन रुको।")

    def test_failed_whole_and_failed_piece_do_not_wait_for_a_hung_piece(self):
        release = threading.Event()
        try:
            started = time.monotonic()
            text, _fake, local = self._run({
                "whole": RuntimeError("HTTP 503"),
                self.first: RuntimeError("HTTP 503"),
                self.second: lambda: release.wait(5) and {"text": "late", "language": "Hindi"},
            })
            elapsed = time.monotonic() - started
        finally:
            release.set()
        self.assertEqual(text, "local text")
        local.assert_called_once()
        self.assertLess(elapsed, 2.0)

    def test_split_requests_stay_inside_the_rolling_budget(self):
        replies = {"whole": {"text": "whole text", "language": "English"},
                   self.first: {"text": "one", "language": "English"},
                   self.second: {"text": "two", "language": "English"}}
        transcriber._split_budget.note(transcriber.SPLIT_REQUEST_BUDGET - 2)
        text, fake, _local = self._run(replies)
        self.assertEqual((text, len(fake.bodies)), ("whole text", 1))
        self.assertIn(b"\r\n\r\njson\r\n", fake.bodies[0])

    def test_piece_rate_limit_pauses_splitting(self):
        limited = RuntimeError("HTTP 429 rate limit")
        limited.status_code = 429
        replies = {"whole": {"text": "whole text", "language": "English"},
                   self.first: limited,
                   self.second: {"text": "two", "language": "English"}}
        text, fake, _local = self._run(replies)
        self.assertEqual((text, len(fake.bodies)), ("whole text", 3))
        text, fake, _local = self._run(replies)
        self.assertEqual((text, len(fake.bodies)), ("whole text", 1))

    def test_failed_whole_clip_with_an_empty_piece_is_a_failure(self):
        text, _fake, local = self._run({
            "whole": RuntimeError("HTTP 500"),
            self.first: {"text": "", "language": "English"},
            self.second: {"text": "two", "language": "English"},
        })
        self.assertEqual(text, "local text")
        local.assert_called_once()

    def test_the_pieces_replace_a_whole_clip_without_words(self):
        # Each piece holds 2 s of voice or more, so its words are no invention for noise.
        for empty in ("", "."):
            with self.subTest(empty):
                text, _fake, _local = self._run({
                    "whole": {"text": empty, "language": "English"},
                    self.first: {"text": "The first half.", "language": "English"},
                    self.second: {"text": "धन्यवाद", "language": "Hindi"},
                })
                self.assertEqual(text, "The first half. धन्यवाद")

    def test_a_piece_without_words_makes_no_half_text(self):
        for empty in ("", "..."):
            with self.subTest(empty):
                text, _fake, local = self._run({
                    "whole": {"text": "", "language": "English"},
                    self.first: {"text": "The first half.", "language": "English"},
                    self.second: {"text": empty, "language": "English"},
                })
                self.assertEqual(text, "")
                local.assert_not_called()

    def test_invalid_piece_ends_the_wait_for_a_hung_piece(self):
        release = threading.Event()
        try:
            started = time.monotonic()
            text, _fake, _local = self._run({
                "whole": RuntimeError("HTTP 500"),
                self.first: {"error": "no text"},
                self.second: lambda: release.wait(5) and {"text": "late", "language": "Hindi"},
            })
            elapsed = time.monotonic() - started
        finally:
            release.set()
        self.assertEqual(text, "local text")
        self.assertLess(elapsed, 2.0)

    def test_failed_whole_clip_waits_a_hung_piece_only_for_the_grace_period(self):
        release = threading.Event()
        with patch.object(transcriber, "PIECE_GRACE_SECONDS", 0.2):
            try:
                started = time.monotonic()
                text, _fake, local = self._run({
                    "whole": RuntimeError("HTTP 500"),
                    self.first: {"text": "one", "language": "English"},
                    self.second: lambda: release.wait(5) and {"text": "late", "language": "Hindi"},
                })
                elapsed = time.monotonic() - started
            finally:
                release.set()
        self.assertEqual(text, "local text")
        local.assert_called_once()
        self.assertLess(elapsed, 2.0)

    def test_failed_piece_ends_the_wait_when_the_whole_clip_answered(self):
        release = threading.Event()
        with patch.object(transcriber, "PIECE_GRACE_SECONDS", 3.0):
            try:
                started = time.monotonic()
                text, _fake, _local = self._run({
                    "whole": {"text": "whole text", "language": "English"},
                    self.first: RuntimeError("HTTP 500"),
                    self.second: lambda: release.wait(5) and {"text": "late", "language": "Hindi"},
                })
                elapsed = time.monotonic() - started
            finally:
                release.set()
        self.assertEqual(text, "whole text")
        self.assertLess(elapsed, 1.5)

    def test_pieces_that_rescue_a_rate_limited_whole_clip_keep_the_cooldown(self):
        from provider_health import provider_health

        limited = RuntimeError("HTTP 429 rate limit")
        limited.status_code = 429
        fake = _FakeGroq(self.audio.size, {
            "whole": limited,
            self.first: {"text": "one", "language": "English"},
            self.second: {"text": "two", "language": "English"},
        })
        backend = transcriber.CloudTranscriber("groq")
        backend._endpoint = lambda: ("https://example.invalid/transcribe", "synthetic-key", "whisper-large-v3-turbo")
        health = provider_health()
        health.reset()
        self.addCleanup(health.reset)
        with patch.object(transcriber, "_post_bytes", side_effect=fake.post), patch.object(
            transcriber, "encode_upload_audio", side_effect=fake.encode
        ), patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", ""), patch.object(
            Config, "GEMINI_TRANSCRIBE_VOCABULARY", ""
        ):
            text, route = transcriber.transcribe_cloud_with_failover(backend, self.audio, allow_failover=False)
        self.assertEqual((text, route["used"]), ("one two", "groq"))
        self.assertFalse(health.is_available("stt", "groq"))

    def test_grace_period_stays_inside_the_speech_deadline(self):
        # A helper that starts late has less than the full deadline: the end of the stage counts.
        for deadline, stage in ((0.7, None), (20.0, 0.7)):
            release = threading.Event()
            with self.subTest(stage=stage), patch.object(Config, "STT_DEADLINE_SECONDS", deadline):
                transcriber._split_budget.reset()
                try:
                    started = time.monotonic()
                    text, _fake, _local = self._run({
                        "whole": {"text": "whole text", "language": "English"},
                        self.first: {"text": "one", "language": "English"},
                        self.second: lambda: release.wait(5) and {"text": "late", "language": "Hindi"},
                    }, stage_seconds=stage)
                    elapsed = time.monotonic() - started
                finally:
                    release.set()
                self.assertEqual(text, "whole text")
                self.assertLess(elapsed, 0.7)

    def test_rate_limit_from_any_upload_pauses_splitting(self):
        limited = RuntimeError("HTTP 429 rate limit")
        limited.status_code = 429
        replies = {"whole": limited,
                   self.first: {"text": "one", "language": "English"},
                   self.second: {"text": "two", "language": "English"}}
        text, fake, _local = self._run(replies)
        self.assertEqual((text, len(fake.bodies)), ("one two", 3))
        text, fake, _local = self._run(replies)
        self.assertEqual(len(fake.bodies), 1)

    def test_late_piece_rate_limit_still_pauses_splitting(self):
        limited = RuntimeError("HTTP 429 rate limit")
        limited.status_code = 429
        finished = threading.Event()

        def late_limit():
            time.sleep(0.2)
            finished.set()
            return limited

        with patch.object(transcriber, "PIECE_GRACE_SECONDS", 0.01):
            text, _fake, _local = self._run({
                "whole": {"text": "whole text", "language": "English"},
                self.first: {"text": "one", "language": "English"},
                self.second: late_limit,
            })
        self.assertEqual(text, "whole text")
        self.assertTrue(finished.wait(2))
        time.sleep(0.05)
        self.assertFalse(transcriber._split_budget.try_take(1))

    def test_stereo_audio_is_cut_on_one_channel(self):
        mono = self.audio
        stereo = np.stack([mono, mono], axis=1)
        self.assertEqual(transcriber._mono(stereo).shape, mono.shape)
        backend = transcriber.CloudTranscriber("groq")
        with patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", ""):
            self.assertEqual(backend._language_pieces(stereo, ""), self.pieces)

    def test_uploads_run_on_daemon_threads(self):
        self.assertTrue(transcriber._start_daemon(lambda: threading.current_thread().daemon).result(timeout=2))

    def test_language_hint_and_openrouter_send_one_request(self):
        whole = {"whole": {"text": "one request", "language": "Hindi"}}
        text, fake, _local = self._run(whole, language="hi")
        self.assertEqual(text, "one request")
        self.assertEqual(len(fake.bodies), 1)
        self.assertIn(b'name="language"', fake.bodies[0])
        self.assertIn(b"\r\n\r\njson\r\n", fake.bodies[0])
        text, fake, _local = self._run(whole, kind="openrouter")
        self.assertEqual((text, len(fake.bodies)), ("one request", 1))


if __name__ == "__main__":
    unittest.main()
