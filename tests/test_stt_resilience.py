"""Speech resilience: Whisper hallucination guard, idle release, language hint, cloud failover."""
import io
import json
import os
import sys
import threading
import time
import unittest
from contextlib import contextmanager, redirect_stdout
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import transcriber
from config import Config
from provider_health import provider_health, reset_provider_health


def _seg(text, no_speech=None, logprob=None):
    fields = {"text": text}
    if no_speech is not None:
        fields["no_speech_prob"] = no_speech
    if logprob is not None:
        fields["avg_logprob"] = logprob
    return SimpleNamespace(**fields)


class _WhisperRun:
    def _whisper(self, segments, size="tiny.en"):
        whisper = transcriber.WhisperTranscriber.__new__(transcriber.WhisperTranscriber)
        whisper.model = MagicMock()
        whisper.model.transcribe.return_value = (iter(segments), None)
        whisper._idle_release = False
        with patch.object(Config, "WHISPER_MODEL_SIZE", size), \
                patch.object(Config, "WHISPER_VAD", False), \
                patch.object(Config, "GEMINI_TRANSCRIBE_VOCABULARY", ""):
            text = whisper.transcribe(np.ones(16000, dtype=np.float32))
        return text, whisper.model.transcribe.call_args.kwargs


class TestHallucinationGuard(_WhisperRun, unittest.TestCase):
    def test_doubtful_segment_is_dropped(self):
        text, _ = self._whisper([_seg(" Real words.", 0.1, -0.3), _seg(" ghost", 0.9, -1.5)])
        self.assertEqual(text, "Real words.")

    def test_high_no_speech_alone_or_low_logprob_alone_is_kept(self):
        text, _ = self._whisper([_seg(" Quiet but real.", 0.9, -0.4), _seg(" mumbled", 0.2, -1.6)])
        self.assertEqual(text, "Quiet but real. mumbled")

    def test_lone_phantom_phrase_on_silence_is_dropped(self):
        for phrase in ("Thank you.", "thanks for watching!", " You", "Bye.", "MBC News"):
            with self.subTest(phrase=phrase):
                text, _ = self._whisper([_seg(phrase, 0.55, -0.5)])
                self.assertEqual(text, "")

    def test_spoken_thank_you_is_kept(self):
        text, _ = self._whisper([_seg(" Thank you.", 0.05, -0.2)])
        self.assertEqual(text, "Thank you.")

    def test_phantom_phrase_inside_longer_speech_is_kept(self):
        text, _ = self._whisper([_seg(" Send the report.", 0.5, -0.3), _seg(" Thank you.", 0.55, -0.4)])
        self.assertEqual(text, "Send the report. Thank you.")

    def test_normal_speech_is_kept(self):
        text, _ = self._whisper([_seg(" Hello there,", 0.02, -0.2), _seg(" general.", 0.03, -0.25)])
        self.assertEqual(text, "Hello there, general.")

    def test_minimal_segments_without_scores_are_kept(self):
        text, _ = self._whisper([SimpleNamespace(text=" you")])
        self.assertEqual(text, "you")
        mock_segment = MagicMock()
        mock_segment.text = " Thank you."
        text, _ = self._whisper([mock_segment])
        self.assertEqual(text, "Thank you.")


class TestWhisperLanguageHint(_WhisperRun, unittest.TestCase):
    def _language(self, size, setting):
        with patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", setting):
            _, kwargs = self._whisper([_seg(" words")], size=size)
        return kwargs["language"]

    def test_multilingual_model_uses_a_single_listed_language(self):
        # "en-US" was the example text of the old Gemini-only field. The list now means the same for every engine.
        for setting, expected in (("es", "es"), (" HI ", "hi"), ("fr", "fr"), ("Hindi", "hi"), ("en-US", "en"), ("", None),
                                  ("es,fr", None), ("spa", None), ("1x", None)):
            with self.subTest(setting=setting):
                self.assertEqual(self._language("small", setting), expected)

    def test_english_model_keeps_english(self):
        self.assertEqual(self._language("tiny.en", "es"), "en")
        self.assertEqual(self._language("base.en", ""), "en")


class TestCrossPlatformIdleRelease(unittest.TestCase):
    def _engine(self, platform):
        engine = ModuleType("faster_whisper")
        native_model = MagicMock()
        engine.WhisperModel = MagicMock(return_value=native_model)
        with patch.dict(sys.modules, {"faster_whisper": engine}), \
                patch.dict(os.environ, {}), \
                patch.object(transcriber, "_ctranslate2_loaded", return_value=False), \
                patch.object(transcriber, "_PRIMARY_IDLE_SUPPORTED", False), \
                patch.object(transcriber, "WhisperModel", None), \
                patch.object(Config, "WHISPER_MODEL_SIZE", "tiny.en"), \
                patch.object(Config, "WHISPER_DEVICE", "auto"), \
                patch.object(transcriber.sys, "platform", platform), redirect_stdout(io.StringIO()):
            os.environ.pop(transcriber.MKL_FAST_MM_VAR, None)
            os.environ.pop(transcriber.MKL_FAST_MM_MARKER, None)
            whisper = transcriber.WhisperTranscriber(idle_release=True)
        return whisper, native_model

    def test_small_cpu_model_releases_on_every_platform(self):
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform=platform):
                whisper, native_model = self._engine(platform)
                self.assertIs(whisper.model, native_model)
                with patch.object(transcriber, "PRIMARY_WHISPER_IDLE_SECONDS", 0):
                    self.assertTrue(whisper.release_if_idle())
                self.assertIsNone(whisper.model)


class TestOpenRouterVocabulary(unittest.TestCase):
    def _body(self, vocabulary):
        backend = transcriber.CloudTranscriber("openrouter")
        backend._endpoint = lambda: ("https://invalid.example", "synthetic-key", "test-model")
        with patch.object(Config, "GEMINI_TRANSCRIBE_VOCABULARY", vocabulary), \
                patch.object(transcriber, "_post_bytes", return_value={"text": "ok"}) as post:
            self.assertEqual(backend.transcribe(np.ones(1600, dtype=np.float32)), "ok")
        return json.loads(post.call_args.args[1].decode("utf-8"))

    def test_vocabulary_is_sent_with_the_audio(self):
        self.assertEqual(self._body("Odicto, Kubernetes")["prompt"], "Odicto, Kubernetes")

    def test_no_vocabulary_sends_no_prompt(self):
        self.assertNotIn("prompt", self._body(""))


def _http_error(status, retry_after=None):
    error = RuntimeError(f"HTTP {status} too many requests")
    error.status_code = status
    error.response = SimpleNamespace(status_code=status,
                                     headers={"retry-after": retry_after} if retry_after else {})
    return error


class _TwoCloudEngines(unittest.TestCase):
    """Groq and Gemini with saved keys and stand-in answers: Groq refuses, Gemini answers."""

    def setUp(self):
        reset_provider_health()
        self.addCleanup(reset_provider_health)
        self.gemini_client = MagicMock()
        self.gemini_client.interactions.create.return_value = SimpleNamespace(output_text=" Gemini words. ")
        self.groq_post = MagicMock(side_effect=_http_error(429, "30"))
        for target in (
            patch.object(Config, "GROQ_API_KEY", "synthetic-groq"),
            patch.object(Config, "GEMINI_API_KEY", "synthetic-gemini"),
            patch.object(Config, "OPENROUTER_API_KEY", ""),
            patch.object(transcriber, "_ensure_google_genai"),
            patch.object(transcriber, "google_genai", MagicMock()),
            patch.object(transcriber, "get_genai_client", return_value=self.gemini_client),
            patch.object(transcriber, "_post_bytes", self.groq_post),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.audio = np.ones(16000, dtype=np.float32)

    def _run(self, primary, **kwargs):
        with redirect_stdout(io.StringIO()):
            return transcriber.transcribe_cloud_with_failover(primary, self.audio, **kwargs)


class TestCloudFailover(_TwoCloudEngines):
    def test_fallbacks_need_a_saved_key_and_exclude_the_primary(self):
        self.assertEqual(transcriber.configured_cloud_stt_fallbacks("groq"), ["gemini"])
        with patch.object(Config, "OPENROUTER_API_KEY", "synthetic-or"):
            self.assertEqual(transcriber.configured_cloud_stt_fallbacks("gemini"), ["groq", "openrouter"])

    def test_groq_rate_limit_fails_over_to_gemini_and_cools_groq(self):
        text, route = self._run(transcriber.CloudTranscriber("groq"))
        self.assertEqual(text, "Gemini words.")
        self.assertEqual(route["primary"], "groq")
        self.assertEqual(route["used"], "gemini")
        self.assertEqual(route["error_kind"], "rate_limit")
        self.assertTrue(route["failover"])
        self.assertFalse(provider_health().is_available("stt", "groq"))
        self.assertAlmostEqual(provider_health().cooldown_remaining("stt", "groq"), 30.0, delta=1.0)
        self.assertTrue(provider_health().is_available("stt", "gemini"))

    def test_cooling_primary_is_skipped(self):
        self._run(transcriber.CloudTranscriber("groq"))
        self.groq_post.reset_mock()
        text, route = self._run(transcriber.CloudTranscriber("groq"))
        self.assertEqual(text, "Gemini words.")
        self.groq_post.assert_not_called()
        self.assertEqual(route, {"primary": "groq", "used": "gemini", "error_kind": "cooldown",
                                 "failover": True,
                                 "attempts": [{"provider": "groq", "error_kind": "cooldown"}]})

    def test_all_cloud_providers_failing_raises_a_structured_error(self):
        self.gemini_client.interactions.create.side_effect = _http_error(429)
        with self.assertRaises(transcriber.CloudSttFailed) as caught:
            self._run(transcriber.CloudTranscriber("groq"))
        failed = caught.exception
        self.assertIsInstance(failed, transcriber.LocalFallbackDisabled)
        self.assertEqual(failed.provider_error.kind, "rate_limit")
        self.assertEqual(failed.provider_name, "gemini")
        self.assertEqual([a["provider"] for a in failed.route["attempts"]], ["groq", "gemini"])
        self.assertFalse(provider_health().is_available("stt", "gemini"))

    def test_success_clears_a_cooldown_and_needs_no_failover(self):
        self.groq_post.side_effect = None
        self.groq_post.return_value = {"text": "Groq words."}
        text, route = self._run(transcriber.CloudTranscriber("groq"))
        self.assertEqual((text, route["used"], route["failover"]), ("Groq words.", "groq", False))
        self.gemini_client.interactions.create.assert_not_called()

    def test_non_eligible_error_does_not_fail_over(self):
        self.groq_post.side_effect = None
        self.groq_post.return_value = {}  # no transcript: not a provider outage
        with self.assertRaises(transcriber.CloudSttFailed) as caught:
            self._run(transcriber.CloudTranscriber("groq"))
        self.assertEqual(caught.exception.provider_error.kind, "other")
        self.gemini_client.interactions.create.assert_not_called()

    def test_failover_off_or_no_time_left_stays_on_the_primary(self):
        for kwargs in ({"allow_failover": False}, {"deadline_s": 2.0}):
            with self.subTest(**kwargs):
                reset_provider_health()
                with self.assertRaises(transcriber.CloudSttFailed):
                    self._run(transcriber.CloudTranscriber("groq"), **kwargs)
                self.gemini_client.interactions.create.assert_not_called()

    def test_plain_cloud_transcribe_still_falls_back_to_whisper(self):
        backend = transcriber.CloudTranscriber("groq")
        with patch.object(backend, "local_fallback", return_value="local words"), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(backend.transcribe(self.audio), "local words")


class TestASlowEngineGetsCompany(_TwoCloudEngines):
    """Gemini sometimes needs 10 s or more. With a second key saved, nobody waits for it that long."""

    def setUp(self):
        super().setUp()
        self.groq_post.side_effect = None
        self.groq_post.return_value = {"text": "Groq words."}
        self.release = threading.Event()  # what a slow engine waits for
        self.addCleanup(self.release.set)
        patcher = patch.object(transcriber, "SLOW_SECONDS", 0.05)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _slow(self, answer):
        """An engine that answers ``answer`` (or raises it) once ``self.release`` is set."""
        def call(*_args, **_kwargs):
            self.release.wait(10)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return call

    def _slow_gemini(self, text="Gemini words."):
        self.gemini_client.interactions.create.side_effect = self._slow(SimpleNamespace(output_text=text))

    def test_the_second_engine_is_asked_and_the_first_text_wins(self):
        self._slow_gemini()
        text, route = self._run(transcriber.GeminiTranscriber())
        self.assertEqual(text, "Groq words.")
        self.assertEqual((route["primary"], route["used"], route["failover"], route["error_kind"]),
                         ("gemini", "groq", True, "slow"))
        self.assertTrue(provider_health().is_available("stt", "gemini"), "slow is not broken")

    def test_the_slow_engine_still_wins_when_it_answers_first(self):
        self._slow_gemini("Gemini words.")

        def groq(*_args, **_kwargs):
            self.release.set()  # Gemini answers while Groq still works
            finished.wait(10)
            return {"text": "Groq words."}

        finished = threading.Event()
        self.addCleanup(finished.set)
        self.groq_post.side_effect = groq
        text, route = self._run(transcriber.GeminiTranscriber())
        self.assertEqual((text, route["used"], route["failover"]), ("Gemini words.", "gemini", False))

    def _helper(self, answer):
        """Groq answers ``answer`` (or raises it) at once, and the slow engine a moment later."""
        def call(*_args, **_kwargs):
            threading.Timer(0.1, self.release.set).start()
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.groq_post.side_effect = call

    def test_a_helper_without_words_ends_nothing(self):
        for answer in (_http_error(429, "30"), RuntimeError("no transcript in the answer"), {"text": " "}):
            with self.subTest(answer=str(answer)):
                reset_provider_health()
                self.release.clear()
                self._slow_gemini("Gemini words.")
                self._helper(answer)
                text, route = self._run(transcriber.GeminiTranscriber())
                self.assertEqual((text, route["used"], route["failover"]), ("Gemini words.", "gemini", False))

    def test_an_empty_answer_of_the_slow_engine_waits_for_the_helper(self):
        self._slow_gemini(" ")

        def groq(*_args, **_kwargs):
            self.release.set()  # Gemini says "no words" while Groq still works
            time.sleep(0.2)
            return {"text": "Groq words."}

        self.groq_post.side_effect = groq
        text, route = self._run(transcriber.GeminiTranscriber())
        self.assertEqual((text, route["used"], route["failover"]), ("Groq words.", "groq", True))

    def test_no_words_from_anybody_is_no_failure(self):
        """The recording holds no speech: there is nothing to keep for a retry."""
        for slow, deadline in ((SimpleNamespace(output_text=""), 20.0), (_http_error(503), 20.0), (None, 0.5)):
            with self.subTest(slow=slow), patch.object(transcriber, "FAILOVER_MIN_REMAINING_S", 0.1), patch.object(
                    Config, "OPENROUTER_API_KEY", "synthetic-or"):
                reset_provider_health()
                self.release.clear()
                self._helper({"text": ""})
                if slow is None:  # it never answers
                    self.gemini_client.interactions.create.side_effect = lambda *_a, **_k: threading.Event().wait(3)
                else:
                    self.gemini_client.interactions.create.side_effect = self._slow(slow)
                self.groq_post.reset_mock()
                text, route = self._run(transcriber.GeminiTranscriber(), deadline_s=deadline)
                self.assertEqual((text, self.groq_post.call_count), ("", 1), "no third service hears it")
                self.assertIn(route["used"], ("groq", "gemini"))

    def test_a_late_failure_of_the_slow_engine_is_remembered(self):
        self.gemini_client.interactions.create.side_effect = self._slow(_http_error(429, "30"))
        self.assertEqual(self._run(transcriber.GeminiTranscriber())[0], "Groq words.")
        self.assertTrue(provider_health().is_available("stt", "gemini"))
        self.release.set()
        for _ in range(200):
            if not provider_health().is_available("stt", "gemini"):
                break
            time.sleep(0.01)
        self.assertFalse(provider_health().is_available("stt", "gemini"))

    def test_one_helper_at_most(self):
        self._slow_gemini("Gemini words.")
        asked = []

        def slow_post(url, *_args, **_kwargs):
            asked.append(url)
            if len(asked) == 1:
                threading.Timer(0.3, self.release.set).start()
            self.release.wait(10)
            return {"text": "late words"}

        self.groq_post.side_effect = slow_post
        with patch.object(Config, "OPENROUTER_API_KEY", "synthetic-or"):
            self._run(transcriber.GeminiTranscriber())
        self.assertEqual(len(asked), 1)

    def test_with_one_saved_key_the_slow_engine_is_waited_for(self):
        self._slow_gemini("Gemini words.")
        threading.Timer(0.2, self.release.set).start()
        with patch.object(Config, "GROQ_API_KEY", ""):
            text, route = self._run(transcriber.GeminiTranscriber())
        self.assertEqual((text, route["used"], route["error_kind"]), ("Gemini words.", "gemini", None))
        self.groq_post.assert_not_called()

    def test_after_a_cancel_nobody_else_hears_the_recording(self):
        self._slow_gemini()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(transcriber.CloudSttFailed):
            self._run(transcriber.GeminiTranscriber(), cancel=cancel)
        self.groq_post.assert_not_called()

    def test_no_answer_before_the_deadline_is_a_timeout(self):
        self._slow_gemini()
        started = time.monotonic()
        with patch.object(Config, "GROQ_API_KEY", ""), self.assertRaises(transcriber.CloudSttFailed) as caught:
            self._run(transcriber.GeminiTranscriber(), deadline_s=0.1)
        self.assertEqual(caught.exception.provider_error.kind, "transient")
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_good_first_answer_survives_a_second_question_near_the_end(self):
        """Asked again in a listed language with little time left, the words were lost with the stage."""
        asked = []

        def post(*_args, timeout=None, **_kwargs):
            asked.append(timeout)
            if len(asked) == 1:
                return {"text": "good first words", "language": "Urdu"}
            time.sleep(min(timeout, 3.0))
            raise TimeoutError("timed out")

        self.groq_post.side_effect = post
        with patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", "English, Hindi"):
            text, _route = self._run(transcriber.CloudTranscriber("groq"), deadline_s=1.0, allow_failover=False)
        self.assertEqual((text, len(asked)), ("good first words", 2))

    def test_a_long_recording_gets_more_time(self):
        with patch.object(transcriber, "SLOW_SECONDS", 3.0):
            for seconds, patience in ((5, 3.0), (30, 3.0), (60, 6.0), (600, 10.0)):
                with self.subTest(seconds=seconds):
                    self.assertAlmostEqual(transcriber._slow_after(np.zeros(seconds * 16000, np.float32)), patience)


class TestLiveRateLimit(unittest.TestCase):
    def setUp(self):
        reset_provider_health()
        self.addCleanup(reset_provider_health)

    def _api_error(self, code, message):
        error = RuntimeError(f"{code} {message}")
        error.code, error.message = code, message
        return error

    def test_rate_limit_marks_the_session_and_cools_gemini(self):
        seen = []
        session = transcriber.GeminiLiveSession(on_error=seen.append)
        with redirect_stdout(io.StringIO()):
            session._record_error(self._api_error(429, "RESOURCE_EXHAUSTED"))
        self.assertTrue(session.rate_limited)
        self.assertFalse(session.auth_rejected)
        self.assertTrue(session.needs_batch_fallback)
        self.assertEqual(seen, [False])
        self.assertFalse(provider_health().is_available("stt", "gemini"))

    def test_rate_limit_after_another_error_still_counts(self):
        session = transcriber.GeminiLiveSession()
        with redirect_stdout(io.StringIO()):
            session._record_error(RuntimeError("socket closed"))
            session._record_error(self._api_error(1011, "Quota exceeded for this project"))
        self.assertTrue(session.rate_limited)
        self.assertFalse(provider_health().is_available("stt", "gemini"))

    def test_other_errors_leave_rate_limit_off(self):
        session = transcriber.GeminiLiveSession()
        with redirect_stdout(io.StringIO()):
            session._record_error(RuntimeError("socket closed"))
        self.assertFalse(session.rate_limited)
        self.assertTrue(provider_health().is_available("stt", "gemini"))

    def test_rate_limited_connect_is_seen_through_the_session(self):
        client = MagicMock()
        client.aio.live.connect.side_effect = self._api_error(429, "RESOURCE_EXHAUSTED")
        session = transcriber.GeminiLiveSession(client=client)
        with patch.object(transcriber, "_ensure_google_genai"), \
                patch.object(transcriber, "google_genai", MagicMock()), \
                patch.object(transcriber, "google_genai_types", MagicMock()), \
                patch.object(Config, "GEMINI_API_KEY", "synthetic-key"), \
                redirect_stdout(io.StringIO()):
            session.start()
            self.assertEqual(session.stop(timeout=3), "")
        self.assertTrue(session.rate_limited)
        self.assertTrue(session.needs_batch_fallback)
        self.assertFalse(provider_health().is_available("stt", "gemini"))


if __name__ == "__main__":
    unittest.main()
