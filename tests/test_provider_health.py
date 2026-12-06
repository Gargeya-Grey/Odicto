"""Provider error classification, cooldown ordering and the OpenRouter free-model flag. No network."""

from __future__ import annotations

import threading
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

import openrouter_catalog as oc
import provider_health as ph
from provider_health import (
    DEFAULT_COOLDOWNS,
    ProviderError,
    ProviderHealthTracker,
    classify_provider_error,
    parse_retry_after,
    provider_display_name,
    provider_health,
    reset_provider_health,
)


class _StatusError(Exception):
    def __init__(self, message: str = "", status_code=None, headers=None):
        super().__init__(message)
        self.status_code = status_code
        self.response = SimpleNamespace(status_code=status_code, headers=headers or {})


class _GeminiAPIError(Exception):
    def __init__(self, code: int, status: str, message: str):
        super().__init__(f"{code} {status}. {message}")
        self.code = code
        self.status = status
        self.message = message


class TimeoutException(Exception):
    pass


class ConnectError(Exception):
    pass


class ReadTimeout(TimeoutException):
    pass


class _Unprintable(Exception):
    def __str__(self) -> str:
        raise RuntimeError("no text")


def _kind(exc: BaseException) -> str:
    return classify_provider_error(exc).kind


class ClassifyStatusTests(unittest.TestCase):
    def test_status_codes(self) -> None:
        cases = {
            429: "rate_limit",
            402: "quota",
            401: "auth",
            403: "auth",
            404: "model_not_found",
            500: "transient",
            502: "transient",
            503: "transient",
            504: "transient",
            400: "other",
            422: "other",
        }
        for status, kind in cases.items():
            with self.subTest(status=status):
                err = classify_provider_error(_StatusError("boom", status))
                self.assertEqual(err.kind, kind)
                self.assertEqual(err.status_code, status)

    def test_status_from_response_only(self) -> None:
        exc = Exception("x")
        exc.response = SimpleNamespace(status_code=429, headers={})
        self.assertEqual(_kind(exc), "rate_limit")

    def test_status_from_message_prefix(self) -> None:
        self.assertEqual(_kind(RuntimeError("HTTP 503 Service Unavailable")), "transient")

    def test_status_from_cause_chain(self) -> None:
        inner = _StatusError("limited", 429)
        try:
            try:
                raise inner
            except _StatusError as e:
                raise RuntimeError("wrapped") from e
        except RuntimeError as outer:
            err = classify_provider_error(outer)
        self.assertEqual(err.kind, "rate_limit")
        self.assertEqual(err.status_code, 429)

    def test_cause_chain_depth_is_bounded(self) -> None:
        deepest = _StatusError("deep", 429)
        link: BaseException = deepest
        for i in range(6):
            outer = RuntimeError(f"layer {i}")
            outer.__cause__ = link
            link = outer
        self.assertEqual(_kind(link), "other")

    def test_urllib_http_error(self) -> None:
        exc = urllib.error.HTTPError("https://x", 401, "Unauthorized", {}, None)
        self.assertEqual(_kind(exc), "auth")

    def test_429_with_insufficient_quota_is_quota(self) -> None:
        self.assertEqual(_kind(_StatusError("insufficient_quota: add credits", 429)), "quota")

    def test_known_status_beats_oserror_type(self) -> None:
        class HTTPErrorLike(OSError):
            pass

        exc = HTTPErrorLike("bad request")
        exc.response = SimpleNamespace(status_code=400, headers={})
        self.assertEqual(_kind(exc), "other")


class ClassifyMessageTests(unittest.TestCase):
    def test_rate_limit_markers(self) -> None:
        for text in (
            "RESOURCE_EXHAUSTED: try later",
            "Rate limit reached for model",
            "rate_limit_exceeded",
            "Too Many Requests",
        ):
            with self.subTest(text=text):
                self.assertEqual(_kind(RuntimeError(text)), "rate_limit")

    def test_gemini_resource_exhausted_quota_is_rate_limit(self) -> None:
        exc = _GeminiAPIError(429, "RESOURCE_EXHAUSTED", "Quota exceeded for metric")
        self.assertEqual(_kind(exc), "rate_limit")
        no_code = RuntimeError("RESOURCE_EXHAUSTED quota exceeded for requests per minute")
        self.assertEqual(_kind(no_code), "rate_limit")

    def test_quota_markers(self) -> None:
        for text in (
            "insufficient_quota",
            "Insufficient credits on account",
            "Payment Required",
            "check your billing details",
            "You are out of credits",
            "monthly quota exceeded",
        ):
            with self.subTest(text=text):
                self.assertEqual(_kind(RuntimeError(text)), "quota")

    def test_auth_markers(self) -> None:
        for text in (
            "invalid_api_key",
            "API_KEY_INVALID",
            "API key not valid. Please pass a valid API key.",
            "Unauthorized",
        ):
            with self.subTest(text=text):
                self.assertEqual(_kind(RuntimeError(text)), "auth")

    def test_gemini_400_api_key_invalid_is_auth(self) -> None:
        exc = _GeminiAPIError(400, "INVALID_ARGUMENT", "API key not valid")
        self.assertEqual(_kind(exc), "auth")

    def test_model_markers(self) -> None:
        self.assertEqual(_kind(RuntimeError("model_not_found")), "model_not_found")
        self.assertEqual(_kind(RuntimeError("The Model Not Found here")), "model_not_found")

    def test_other(self) -> None:
        err = classify_provider_error(ValueError("bad json"))
        self.assertEqual(err, ProviderError("other"))
        self.assertFalse(err.is_failover_eligible)

    def test_unprintable_exception_is_safe(self) -> None:
        self.assertEqual(_kind(_Unprintable()), "other")

    def test_marker_in_cause_message(self) -> None:
        outer = RuntimeError("speech failed")
        outer.__cause__ = RuntimeError("Too many requests")
        self.assertEqual(_kind(outer), "rate_limit")


class ClassifyTransientTests(unittest.TestCase):
    def test_transient_types(self) -> None:
        for exc in (
            TimeoutError("slow"),
            ConnectionError("reset"),
            ConnectionResetError("reset"),
            OSError("network down"),
            urllib.error.URLError("dns"),
            TimeoutException("httpx timeout"),
            ReadTimeout("read"),
            ConnectError("refused"),
        ):
            with self.subTest(exc=type(exc).__name__):
                self.assertEqual(_kind(exc), "transient")

    def test_transient_in_cause(self) -> None:
        outer = RuntimeError("stt failed")
        outer.__cause__ = TimeoutError()
        self.assertEqual(_kind(outer), "transient")


class FailoverEligibleTests(unittest.TestCase):
    def test_eligibility(self) -> None:
        for kind in ("rate_limit", "quota", "auth", "transient", "model_not_found"):
            self.assertTrue(ProviderError(kind).is_failover_eligible, kind)
        self.assertFalse(ProviderError("other").is_failover_eligible)

    def test_frozen(self) -> None:
        with self.assertRaises(Exception):
            ProviderError("other").kind = "auth"  # type: ignore[misc]


class RetryAfterTests(unittest.TestCase):
    def test_numeric_header(self) -> None:
        err = classify_provider_error(_StatusError("x", 429, {"Retry-After": "12"}))
        self.assertEqual(err.retry_after_s, 12.0)

    def test_header_name_is_case_insensitive(self) -> None:
        for name in ("retry-after", "RETRY-AFTER", "Retry-After"):
            with self.subTest(name=name):
                err = classify_provider_error(_StatusError("x", 429, {name: "7.5"}))
                self.assertEqual(err.retry_after_s, 7.5)

    def test_numeric_clamped(self) -> None:
        self.assertEqual(parse_retry_after("0"), 1.0)
        self.assertEqual(parse_retry_after("-5"), 1.0)
        self.assertEqual(parse_retry_after(9999), 600.0)
        self.assertEqual(parse_retry_after(3), 3.0)
        self.assertIsNone(parse_retry_after("nan"))
        self.assertEqual(parse_retry_after("inf"), None)

    def test_http_date(self) -> None:
        now = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
        value = format_datetime(now + timedelta(seconds=90), usegmt=True)
        self.assertAlmostEqual(parse_retry_after(value, now=now), 90.0, places=3)

    def test_http_date_past_and_far(self) -> None:
        now = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)
        past = format_datetime(now - timedelta(seconds=30), usegmt=True)
        far = format_datetime(now + timedelta(hours=2), usegmt=True)
        self.assertEqual(parse_retry_after(past, now=now), 1.0)
        self.assertEqual(parse_retry_after(far, now=now), 600.0)

    def test_http_date_in_header(self) -> None:
        value = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
        err = classify_provider_error(_StatusError("x", 503, {"Retry-After": value}))
        self.assertGreater(err.retry_after_s, 110.0)
        self.assertLessEqual(err.retry_after_s, 120.0)

    def test_invalid_and_missing(self) -> None:
        self.assertIsNone(parse_retry_after(None))
        self.assertIsNone(parse_retry_after(""))
        self.assertIsNone(parse_retry_after("soon"))
        self.assertIsNone(classify_provider_error(_StatusError("x", 429)).retry_after_s)
        exc = Exception("x")
        exc.response = SimpleNamespace(status_code=429, headers=object())
        self.assertIsNone(classify_provider_error(exc).retry_after_s)

    def test_header_on_cause(self) -> None:
        outer = RuntimeError("wrapped")
        outer.__cause__ = _StatusError("x", 429, {"retry-after": "20"})
        self.assertEqual(classify_provider_error(outer).retry_after_s, 20.0)

    def test_gemini_retry_delay_in_body(self) -> None:
        exc = _GeminiAPIError(429, "RESOURCE_EXHAUSTED", "{'retryDelay': '37s'}")
        err = classify_provider_error(exc)
        self.assertEqual(err.kind, "rate_limit")
        self.assertEqual(err.retry_after_s, 37.0)


class TrackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.t = ProviderHealthTracker()

    def test_default_cooldowns(self) -> None:
        for kind, seconds in DEFAULT_COOLDOWNS.items():
            with self.subTest(kind=kind):
                self.t.reset()
                applied = self.t.record_failure("stt", "groq", ProviderError(kind), now=100.0)
                self.assertEqual(applied, seconds)
                self.assertEqual(self.t.cooldown_remaining("stt", "groq", now=100.0), seconds)

    def test_expected_default_values(self) -> None:
        self.assertEqual(
            DEFAULT_COOLDOWNS,
            {
                "rate_limit": 45.0,
                "quota": 300.0,
                "auth": 300.0,
                "model_not_found": 120.0,
                "transient": 15.0,
                "other": 0.0,
            },
        )

    def test_retry_after_overrides_default(self) -> None:
        applied = self.t.record_failure("llm", "gemini", ProviderError("rate_limit", 429, 10.0), now=0.0)
        self.assertEqual(applied, 10.0)
        self.assertEqual(self.t.cooldown_remaining("llm", "gemini", now=4.0), 6.0)

    def test_expiry(self) -> None:
        self.t.record_failure("stt", "groq", ProviderError("transient"), now=0.0)
        self.assertFalse(self.t.is_available("stt", "groq", now=14.9))
        self.assertTrue(self.t.is_available("stt", "groq", now=15.0))
        self.assertEqual(self.t.cooldown_remaining("stt", "groq", now=20.0), 0.0)

    def test_other_applies_no_cooldown(self) -> None:
        self.assertEqual(self.t.record_failure("stt", "groq", ProviderError("other"), now=0.0), 0.0)
        self.assertTrue(self.t.is_available("stt", "groq", now=0.0))

    def test_success_clears(self) -> None:
        self.t.record_failure("stt", "groq", ProviderError("quota"), now=0.0)
        self.t.record_success("stt", "GROQ")
        self.assertTrue(self.t.is_available("stt", "groq", now=1.0))

    def test_longer_cooldown_is_not_shortened(self) -> None:
        self.t.record_failure("llm", "openrouter", ProviderError("quota"), now=0.0)
        self.t.record_failure("llm", "openrouter", ProviderError("transient"), now=1.0)
        self.assertEqual(self.t.cooldown_remaining("llm", "openrouter", now=1.0), 299.0)

    def test_keys_are_per_capability_and_case_insensitive(self) -> None:
        self.t.record_failure("stt", "Gemini", ProviderError("rate_limit"), now=0.0)
        self.assertFalse(self.t.is_available("STT", "gemini", now=1.0))
        self.assertTrue(self.t.is_available("llm", "gemini", now=1.0))

    def test_default_clock_is_monotonic(self) -> None:
        self.t.record_failure("stt", "groq", ProviderError("rate_limit"))
        remaining = self.t.cooldown_remaining("stt", "groq")
        self.assertGreater(remaining, 40.0)
        self.assertLessEqual(remaining, 45.0)

    def test_order_candidates(self) -> None:
        self.t.record_failure("stt", "groq", ProviderError("quota"), now=0.0)
        self.t.record_failure("stt", "gemini", ProviderError("rate_limit"), now=0.0)
        order = self.t.order_candidates(
            "stt", ["groq", "gemini", "Groq", "openrouter", "", "whisper", "openrouter"], now=1.0
        )
        self.assertEqual(order, ["openrouter", "whisper", "gemini", "groq"])

    def test_order_candidates_all_available_keeps_order(self) -> None:
        self.assertEqual(
            self.t.order_candidates("llm", ["meta", "groq", "gemini"], now=0.0),
            ["meta", "groq", "gemini"],
        )

    def test_order_candidates_after_expiry(self) -> None:
        self.t.record_failure("stt", "groq", ProviderError("transient"), now=0.0)
        self.assertEqual(self.t.order_candidates("stt", ["groq", "whisper"], now=16.0), ["groq", "whisper"])

    def test_reset(self) -> None:
        self.t.record_failure("stt", "groq", ProviderError("auth"), now=0.0)
        self.t.reset()
        self.assertTrue(self.t.is_available("stt", "groq", now=0.0))

    def test_thread_safety(self) -> None:
        errors: list[BaseException] = []
        start = threading.Barrier(8)

        def worker(index: int) -> None:
            try:
                start.wait()
                for i in range(500):
                    name = f"p{(index + i) % 5}"
                    self.t.record_failure("llm", name, ProviderError("transient"), now=float(i))
                    self.t.cooldown_remaining("llm", name, now=float(i))
                    self.t.order_candidates("llm", ["p0", "p1", "p2", "p3", "p4"], now=float(i))
                    if i % 7 == 0:
                        self.t.record_success("llm", name)
            except BaseException as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(
            sorted(self.t.order_candidates("llm", ["p0", "p1", "p2", "p3", "p4"], now=0.0)),
            ["p0", "p1", "p2", "p3", "p4"],
        )


class SingletonTests(unittest.TestCase):
    def tearDown(self) -> None:
        reset_provider_health()

    def test_singleton_and_reset(self) -> None:
        tracker = provider_health()
        self.assertIs(tracker, provider_health())
        tracker.record_failure("stt", "groq", ProviderError("auth"), now=0.0)
        reset_provider_health()
        self.assertIs(tracker, ph.provider_health())
        self.assertTrue(tracker.is_available("stt", "groq", now=0.0))


class DisplayNameTests(unittest.TestCase):
    def test_names(self) -> None:
        cases = {
            "groq": "Groq",
            "gemini": "Gemini",
            "openrouter": "OpenRouter",
            "meta": "Meta",
            "ollama": "Ollama",
            "whisper": "Local speech",
            "GROQ": "Groq",
            "mistral": "Mistral",
            "": "",
        }
        for raw, name in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(provider_display_name(raw), name)


class OpenRouterFreeModelTests(unittest.TestCase):
    def tearDown(self) -> None:
        oc.reset_openrouter_catalog()

    def _parse(self, rows):
        return {m["id"]: m for m in oc.parse_openrouter_models({"data": rows})["models"]}

    def test_free_flag(self) -> None:
        models = self._parse(
            [
                {"id": "meta-llama/llama-4:free", "name": "Llama", "created": 5},
                {"id": "a/zero-str", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "a/zero-num", "pricing": {"prompt": 0, "completion": 0.0}},
                {"id": "a/prompt-only", "pricing": {"prompt": "0"}},
                {"id": "a/paid", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
                {"id": "a/half-paid", "pricing": {"prompt": "0", "completion": "0.000002"}},
                {"id": "a/variable", "pricing": {"prompt": "-1", "completion": "-1"}},
                {"id": "a/no-pricing"},
                {"id": "a/empty-pricing", "pricing": {}},
                {"id": "a/bad-pricing", "pricing": {"prompt": "n/a", "completion": "0"}},
                {"id": "a/list-pricing", "pricing": ["0"]},
                {"id": "a/upper:FREE", "pricing": {"prompt": "1", "completion": "1"}},
            ]
        )
        expected = {
            "meta-llama/llama-4:free": True,
            "a/zero-str": True,
            "a/zero-num": True,
            "a/prompt-only": True,
            "a/paid": False,
            "a/half-paid": False,
            "a/variable": False,
            "a/no-pricing": False,
            "a/empty-pricing": False,
            "a/bad-pricing": False,
            "a/list-pricing": False,
            "a/upper:FREE": True,
        }
        self.assertEqual({k: v["free"] for k, v in models.items()}, expected)

    def test_existing_keys_kept(self) -> None:
        models = self._parse([{"id": "x/y:free", "name": "Y", "created": "17"}])
        self.assertEqual(models["x/y:free"], {"id": "x/y:free", "name": "Y", "created": 17, "free": True})

    def test_free_openrouter_models_reads_cache(self) -> None:
        self.assertEqual(oc.free_openrouter_models(), [])
        payload = oc.parse_openrouter_models(
            {
                "data": [
                    {"id": "a/paid", "pricing": {"prompt": "1", "completion": "1"}},
                    {"id": "b/free:free"},
                    {"id": "c/zero", "pricing": {"prompt": "0", "completion": "0"}},
                ]
            }
        )
        with oc._lock:
            oc._cache = payload
        self.assertEqual([m["id"] for m in oc.free_openrouter_models()], ["b/free:free", "c/zero"])


if __name__ == "__main__":
    unittest.main()
