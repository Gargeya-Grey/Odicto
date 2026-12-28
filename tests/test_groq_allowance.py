"""A small daily allowance at Groq: no extra requests, and Turbo before another service. Through the real HTTP edge."""
import contextlib
import io
import json
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from config import Config
from provider_health import provider_health, reset_provider_health
import transcriber
from tests.test_speech_pieces import _clip

LARGE, TURBO = "whisper-large-v3", "whisper-large-v3-turbo"
SPENT = json.dumps({"error": {"message": "Rate limit reached on requests per day (RPD): Limit 100, Used 100. "
                                         "Upgrade at https://console.groq.com/settings/billing",
                              "code": "rate_limit_exceeded"}})


class _Groq:
    """Groq's side of the wire: each model has requests left today, and every answer says how many."""

    def __init__(self, **left):
        self.left = {LARGE: left.get("large"), TURBO: left.get("turbo")}
        self.broken = left.get("broken", {})
        self.asked = []

    def post(self, _url, content, headers, timeout):
        model = re.search(rb'name="model"\r\n\r\n([^\r]+)', content).group(1).decode()
        self.asked.append(model)
        if model in self.broken:
            return SimpleNamespace(status_code=self.broken[model], text="{}", content=b"{}", headers={})
        left = self.left[model]
        if left == 0:
            return SimpleNamespace(status_code=429, text=SPENT, content=SPENT.encode(), headers={
                "Retry-After": "864", "x-ratelimit-remaining-requests": "0"})
        said = {}
        if left is not None:
            self.left[model] = left - 1
            said = {"X-RateLimit-Remaining-Requests": str(left - 1)}
        body = json.dumps({"text": f"text of {model}", "language": "English"}).encode()
        return SimpleNamespace(status_code=200, text="", content=body, headers=said)


class TestGroqAllowance(unittest.TestCase):
    def setUp(self):
        self.audio = _clip(("s", 3.0), ("p", 1.0), ("s", 4.0))  # two pieces, so three requests
        for reset in (transcriber.reset_groq_limits, reset_provider_health):
            reset()
            self.addCleanup(reset)
        self.log = io.StringIO()

    def _dictate(self, groq, model=LARGE, audio=None):
        """The text, who served it, and the models that Groq was asked for."""
        groq.asked.clear()
        with patch.object(transcriber, "shared_httpx_client", return_value=groq), patch.multiple(
            Config, GROQ_API_KEY="synthetic-key", GROQ_STT_MODEL=model, GEMINI_API_KEY="", OPENROUTER_API_KEY="",
            GEMINI_TRANSCRIBE_LANGUAGE="", GEMINI_TRANSCRIBE_VOCABULARY="",
        ), contextlib.redirect_stdout(self.log):
            text, route = transcriber.transcribe_cloud_with_failover(
                transcriber.CloudTranscriber("groq"), self.audio if audio is None else audio)
        return text, route["used"], list(groq.asked)

    def test_a_small_allowance_costs_one_request_for_each_dictation(self):
        groq = _Groq(large=100)
        self._dictate(groq)  # the first answer tells how many are left
        for _ in range(3):
            self.assertEqual(self._dictate(groq), (f"text of {LARGE}", "groq", [LARGE]))

    def test_a_large_or_unknown_allowance_still_sends_the_pieces(self):
        for groq in (_Groq(large=2000), _Groq()):
            transcriber.reset_groq_limits()
            self._dictate(groq)
            self.assertEqual(len(self._dictate(groq)[2]), 3)

    def test_turbo_answers_when_the_model_has_none_left(self):
        groq = _Groq(large=0, turbo=100)
        short = self.audio[:32000]
        self.assertEqual(self._dictate(groq, audio=short), (f"text of {TURBO}", "groq", [LARGE, TURBO]))
        self.assertEqual(self._dictate(groq, audio=short), (f"text of {TURBO}", "groq", [TURBO]),
                         "the spent model is not asked again before its time")
        self.assertEqual(self._dictate(groq)[2], [TURBO], "a spent model also ends the extra pieces")
        self.assertIn(f"used {TURBO}", self.log.getvalue())

    def test_the_chosen_model_comes_back_after_its_pause(self):
        groq, short = _Groq(large=0, turbo=100), self.audio[:32000]
        self._dictate(groq, audio=short)
        groq.left[LARGE] = 5
        now = transcriber.time.monotonic()
        with patch.object(transcriber.time, "monotonic", lambda: now + 601):
            self.assertEqual(self._dictate(groq, audio=short)[2], [LARGE])

    def test_no_text_when_both_are_spent_so_the_next_service_is_asked(self):
        for groq in (_Groq(large=0, turbo=0), _Groq(large=0, broken={TURBO: 404})):
            transcriber.reset_groq_limits()
            reset_provider_health()
            with self.assertRaises(transcriber.CloudSttFailed):
                self._dictate(groq, audio=self.audio[:32000])
            self.assertEqual(groq.asked[:2], [LARGE, TURBO])

    def test_a_stand_in_that_does_not_work_never_costs_the_text(self):
        """Its 400 or 404 says nothing about the recording: the next service steps in, for the limit."""
        gemini = SimpleNamespace(transcribe=lambda *_args, **_kwargs: "text of Gemini")
        for status in (400, 404):
            with self.subTest(status):
                transcriber.reset_groq_limits()
                reset_provider_health()
                groq = _Groq(large=0, broken={TURBO: status})
                with patch.object(transcriber, "shared_httpx_client", return_value=groq), patch.multiple(
                    Config, GROQ_API_KEY="synthetic-key", GROQ_STT_MODEL=LARGE, GEMINI_API_KEY="synthetic-key",
                    OPENROUTER_API_KEY="", GEMINI_TRANSCRIBE_LANGUAGE="Hindi", GEMINI_TRANSCRIBE_VOCABULARY="",
                ), patch.object(transcriber, "build_cloud_transcriber", return_value=gemini), \
                        contextlib.redirect_stdout(self.log):
                    text, route = transcriber.transcribe_cloud_with_failover(
                        transcriber.CloudTranscriber("groq"), self.audio[:32000])
                self.assertEqual((text, route["used"]), ("text of Gemini", "gemini"))
                self.assertIn(route["error_kind"], ("rate_limit", "quota"))
                self.assertEqual(groq.asked, [LARGE, TURBO])
                self.assertGreater(provider_health().cooldown_remaining("stt", "groq"), 500)
                groq.left[LARGE] = 5
                self.assertEqual(self._dictate(groq, audio=self.audio[:32000])[2], [LARGE], "not locked out")

    def test_another_host_keeps_its_model_and_its_pieces(self):
        with patch.object(Config, "GROQ_API_BASE", "https://proxy.example.invalid/v1"):
            groq = _Groq(large=50)
            self._dictate(groq)
            self.assertEqual(len(self._dictate(groq)[2]), 3)
            transcriber.reset_groq_limits()
            groq = _Groq(large=0, turbo=100)
            with self.assertRaises(transcriber.CloudSttFailed):
                self._dictate(groq, audio=self.audio[:32000])
            self.assertEqual(set(groq.asked), {LARGE})

    def test_no_second_model_is_asked_after_the_end_of_the_stage(self):
        groq = _Groq(large=0, turbo=100)
        with patch.object(transcriber, "shared_httpx_client", return_value=groq), self.assertRaises(RuntimeError):
            transcriber.CloudTranscriber("groq")._request(
                ("https://api.groq.com/openai/v1/audio/transcriptions", "synthetic-key", LARGE), b"x", "flac",
                ends_at=transcriber.time.monotonic() - 1)
        self.assertEqual(groq.asked, [LARGE])

    def test_a_refusal_never_shortens_a_longer_one(self):
        allowance = transcriber._GroqAllowance()
        allowance.refuse(LARGE, 600)
        allowance.refuse(LARGE, 0)
        self.assertEqual(allowance.model_for(LARGE), TURBO)

    def test_only_a_limit_changes_the_model(self):
        for model, groq in ((LARGE, _Groq(broken={LARGE: 401})), (LARGE, _Groq(broken={LARGE: 500})),
                            (TURBO, _Groq(turbo=0))):
            transcriber.reset_groq_limits()
            reset_provider_health()
            with self.assertRaises(transcriber.CloudSttFailed):
                self._dictate(groq, model, audio=self.audio[:32000])
            self.assertEqual(set(groq.asked), {model})

    def test_the_log_names_the_service_that_answered(self):
        self._dictate(_Groq(large=100), audio=self.audio[:32000])
        self.assertIn("Speech answered by Groq", self.log.getvalue())
        self.assertNotIn("text of", self.log.getvalue())


if __name__ == "__main__":
    unittest.main()
