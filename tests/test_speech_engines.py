"""The speech engine registry: settings, readiness, part planning, the cloud adapters, and error handling."""

from __future__ import annotations

import base64
import dataclasses
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
import numpy as np

import speech_engines as se
from subtitles import EngineError, Segment, TranscribeResult, Word, build_cues, merge_results, usable_words

SR = se.SAMPLE_RATE
KEY = "gsk-never-appear-in-any-payload-0123"


def _tone(seconds: float, quiet_at=(), amplitude: float = 0.3) -> np.ndarray:
    """A steady tone with 100 ms of silence at each time in ``quiet_at``."""
    t = np.arange(int(seconds * SR)) / SR
    samples = (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    for at in quiet_at:
        samples[int(at * SR):int(at * SR) + SR // 10] = 0.0
    return samples


def _word_result(text="word", start=0.5, end=1.0, language="en") -> TranscribeResult:
    return TranscribeResult([Segment(start, end, " " + text, (Word(start, end, " " + text),))], text, "word", language)


class FakeHttp:
    """Stands in for the shared httpx client: records the request, answers with what it was told."""

    def __init__(self, status=200, body=None, headers=None, error=None):
        self.status, self.body, self.headers, self.error, self.calls = status, body or {}, headers or {}, error, []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return SimpleNamespace(status_code=self.status, headers=self.headers, json=lambda: self.body)


def _call(engine=None, **overrides):
    fields = dict(payload=b"audio-bytes", fmt="flac", language="", model="the-model", key=KEY,
                  env={}, duration=10.0, connect_timeout_s=7.0, read_timeout_s=99.0)
    fields.update(overrides)
    return se.PartCall(**fields)


# The three answer shapes below were recorded from the real services on 9 December 2026 (10 s of speech);
# only the words differ.
GROQ_ANSWER = {
    "text": " Welcome back. Today we look at the release.", "language": "English", "duration": 10.0,
    "segments": [{"id": 0, "start": 0.4, "end": 2.2, "text": " Welcome back."},
                 {"id": 1, "start": 2.4, "end": 5.0, "text": " Today we look at the release."}],
    "words": [{"word": "Welcome", "start": 0.4, "end": 0.9}, {"word": "back.", "start": 1.0, "end": 2.2},
              {"word": "Today", "start": 2.4, "end": 2.8}, {"word": "we", "start": 2.8, "end": 3.0},
              {"word": "look", "start": 3.0, "end": 3.3}, {"word": "at", "start": 3.3, "end": 3.5},
              {"word": "the", "start": 3.5, "end": 3.7}, {"word": "release.", "start": 3.7, "end": 4.4}],
}
OPENROUTER_ANSWER = {"text": "Hello there.", "language": "en", "duration": 4.0,
                     "segments": [{"start": 0.0, "end": 1.5, "text": "Hello there."}],
                     "words": [{"word": "Hello", "start": 0.0, "end": 0.6}, {"word": "there.", "start": 0.7, "end": 1.5}]}


def _gemini_response(parts):
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=parts))])


def _heard(text, words=(), **extra):
    return SimpleNamespace(audio_transcription=SimpleNamespace(
        text=text, words=[SimpleNamespace(word=w, start_offset=a, end_offset=b) for w, a, b in words], **extra),
        text=None)


class TestRegistry(unittest.TestCase):
    def test_every_engine_is_complete_and_ids_are_unique(self):
        ids = [e.id for e in se.ENGINES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([e.kind for e in se.ENGINES].count("local"), 1)
        for engine in se.ENGINES:
            self.assertTrue(engine.label and engine.kind in ("local", "cloud") and engine.timing in se.TIMING_TEXT)
            if engine.kind == "cloud":
                from config import ENV_DEFAULTS

                self.assertTrue(callable(engine.adapter), engine.id)
                self.assertIn(engine.key_setting, ENV_DEFAULTS)
                self.assertIn(engine.model_setting, ENV_DEFAULTS)
                self.assertTrue(engine.default_model and engine.provider and engine.bills)
                self.assertGreater(engine.max_payload_bytes, 0)
                self.assertGreaterEqual(engine.part_seconds, 60)
                self.assertTrue(engine.pricing_url.startswith("https://"))
                self.assertIn(engine.upload_format, ("flac", "wav"))

    def test_payload_limits_leave_room_under_the_provider_caps(self):
        for engine in se.ENGINES[1:]:
            self.assertLessEqual(engine.max_payload_bytes, 24_000_000)
        self.assertLessEqual(se.GEMINI.max_payload_bytes, 18_000_000, "inline requests stop at 20 MB")

    def test_base64_payloads_are_counted_as_the_text_they_become(self):
        self.assertEqual(se.GEMINI.payload_size(300), 400)
        self.assertEqual(se.GROQ.payload_size(300), 300)
        self.assertEqual(len(base64.b64encode(b"x" * 301)), se.GEMINI.payload_size(301))

    def test_language_rules_per_engine(self):
        self.assertEqual(se.GROQ.normalize_language("auto"), "")
        self.assertEqual(se.GROQ.normalize_language("HI"), "hi")
        self.assertIsNone(se.GROQ.normalize_language("haw"), "cloud engines take two-letter codes")
        self.assertIsNone(se.OPENROUTER.normalize_language("english"))
        self.assertEqual(se.LOCAL.normalize_language("haw"), "haw", "the model family decides for local")
        for bad in ("../x", "e", "engl", "h1", "zz9"):
            self.assertIsNone(se.LOCAL.normalize_language(bad), bad)


class TestSettingsAndReadiness(unittest.TestCase):
    def env(self, **values):
        return se.merge_env(values)

    def test_a_saved_none_value_does_not_wipe_a_default(self):
        self.assertEqual(se.merge_env({"GROQ_STT_MODEL": None})["GROQ_STT_MODEL"], "whisper-large-v3-turbo")

    def test_a_cloud_engine_is_ready_only_with_a_key_and_quotes_are_stripped(self):
        self.assertFalse(se.has_key(se.GROQ, self.env()))
        self.assertFalse(se.has_key(se.GROQ, self.env(GROQ_API_KEY='  ""  ')))
        self.assertTrue(se.has_key(se.GROQ, self.env(GROQ_API_KEY='"abc"')))
        self.assertTrue(se.has_key(se.LOCAL, self.env()))

    def test_the_model_comes_from_the_saved_setting_or_the_default(self):
        self.assertEqual(se.configured_model(se.GROQ, self.env()), "whisper-large-v3-turbo")
        self.assertEqual(se.configured_model(se.GROQ, self.env(GROQ_STT_MODEL="whisper-large-v3")), "whisper-large-v3")

    def test_gemini_uses_transcribe_1_and_reads_a_retired_id_as_its_successor(self):
        self.assertEqual(se.configured_model(se.GEMINI, self.env()), "gemini-transcribe-1")
        self.assertEqual(se.configured_model(se.GEMINI, self.env(GEMINI_TRANSCRIBE_MODEL="gemini-3.5-transcribe")),
                         "gemini-transcribe-1")
        self.assertEqual(se.configured_model(se.GEMINI, self.env(GEMINI_TRANSCRIBE_MODEL="gemini-x")), "gemini-x")
        # The table is Gemini's only: another engine keeps the same text as written.
        self.assertEqual(se.configured_model(se.OPENROUTER, self.env(OPENROUTER_STT_MODEL="gemini-3.5-transcribe")),
                         "gemini-3.5-transcribe")

    def test_same_as_dictation_follows_the_dictation_rule(self):
        cases = [
            (dict(), "local"),
            (dict(STT_PROVIDER="groq"), "local"),  # no key: dictation falls back to local
            (dict(STT_PROVIDER="groq", GROQ_API_KEY="k"), "groq"),
            (dict(STT_PROVIDER="auto"), "local"),
            (dict(STT_PROVIDER="auto", GEMINI_API_KEY="k"), "gemini"),
            (dict(STT_PROVIDER="openrouter", OPENROUTER_API_KEY="k", GROQ_API_KEY="k"), "openrouter"),
            (dict(STT_PROVIDER="nonsense"), "local"),
        ]
        for values, expected in cases:
            self.assertEqual(se.default_engine(self.env(**values)), expected, values)

    def test_the_states_mark_the_default_and_readiness(self):
        states = {s["id"]: s for s in se.engine_states(self.env(STT_PROVIDER="groq", GROQ_API_KEY="k"))}
        self.assertTrue(states["groq"]["ready"] and states["groq"]["same_as_dictation"])
        self.assertFalse(states["gemini"]["ready"])
        self.assertEqual(states["gemini"]["reason"], "No key saved.")
        self.assertTrue(states["local"]["ready"])
        self.assertEqual(sum(1 for s in states.values() if s["same_as_dictation"]), 1)

    def test_no_state_carries_a_key(self):
        env = self.env(GROQ_API_KEY=KEY, GEMINI_API_KEY=KEY + "g", OPENROUTER_API_KEY=KEY + "o")
        text = json.dumps(se.engine_states(env))
        for secret in (KEY, KEY + "g", KEY + "o"):
            self.assertNotIn(secret, text)

    def test_the_local_state_lists_every_model_with_its_disk_state(self):
        local = se.engine_states(self.env())[0]
        self.assertEqual(local["kind"], "local")
        self.assertEqual(len(local["models"]), len(se.local_models.LOCAL_MODELS))
        for row in local["models"]:
            self.assertEqual(set(row), {"id", "label", "family", "note", "approx_bytes", "bytes_on_disk",
                                        "downloaded", "dictation", "available", "languages"})

    def test_the_local_state_names_the_model_that_dictation_uses(self):
        for size in ("small", "base"):
            local = se.engine_states(self.env(WHISPER_MODEL_SIZE=size))[0]
            self.assertEqual([row["id"] for row in local["models"] if row["dictation"]], [size])

    def test_the_privacy_line_names_the_receiver_and_never_the_video(self):
        self.assertIn("Groq", se.GROQ.privacy())
        self.assertIn("never the video", se.GROQ.privacy())
        self.assertIn("stays on this computer", se.LOCAL.privacy())

    def test_reading_the_saved_file_overlays_the_defaults(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text("GROQ_API_KEY=abc\nGROQ_STT_MODEL=custom\n")
            env = se.read_env(path)
        self.assertEqual((env["GROQ_API_KEY"], env["GROQ_STT_MODEL"], env["GROQ_API_BASE"]),
                         ("abc", "custom", "https://api.groq.com/openai/v1"))
        self.assertEqual(se.read_env(Path("/nonexistent/folder/.env"))["STT_PROVIDER"], "whisper")


class TestDestinationHost(unittest.TestCase):
    """The page must say where the audio and the key really go: the saved API address, not just the provider."""

    def state(self, engine_id="groq", **values):
        values.setdefault("GROQ_API_KEY", "k")
        values.setdefault("OPENROUTER_API_KEY", "k")
        values.setdefault("GEMINI_API_KEY", "k")
        return {s["id"]: s for s in se.engine_states(se.merge_env(values))}[engine_id]

    def test_the_default_address_is_named_as_the_providers_own(self):
        for engine_id, host in (("groq", "https://api.groq.com"), ("openrouter", "https://openrouter.ai"),
                                ("gemini", "https://generativelanguage.googleapis.com")):
            state = self.state(engine_id)
            self.assertEqual((state["destination"], state["destination_custom"]), (host, False), engine_id)
            self.assertIn("(%s)" % host, state["privacy"])

    def test_a_moved_address_is_named_with_the_key_and_the_providers_own_host(self):
        state = self.state("groq", GROQ_API_BASE="https://proxy.example.com/openai/v1")
        self.assertEqual((state["destination"], state["destination_custom"]), ("https://proxy.example.com", True))
        self.assertIn("proxy.example.com", state["privacy"])
        self.assertIn("key", state["privacy"])
        self.assertIn("https://api.groq.com", state["privacy"])
        self.assertEqual(self.state("openrouter", OPENROUTER_API_BASE="https://10.0.0.5:8080/api")["destination"],
                         "https://10.0.0.5:8080")

    def test_nothing_but_the_host_is_shown(self):
        base = "https://user:hunter2@proxy.example.com:8443/secret-path/v1?token=abc123#frag"
        state = self.state("groq", GROQ_API_BASE=base)
        text = json.dumps(state)
        self.assertEqual(state["destination"], "https://proxy.example.com:8443")
        for leak in ("hunter2", "user", "secret-path", "abc123", "frag"):
            self.assertNotIn(leak, text)

    def test_gemini_follows_the_address_its_sdk_reads_from_the_settings_or_the_environment(self):
        self.assertEqual(self.state("gemini", GOOGLE_GEMINI_BASE_URL="https://gem.example.net")["destination"],
                         "https://gem.example.net")
        with mock.patch.dict("os.environ", {"GOOGLE_GEMINI_BASE_URL": "https://env.example.org/x"}):
            state = self.state("gemini")
        self.assertEqual((state["destination"], state["destination_custom"]), ("https://env.example.org", True))

    def test_an_address_that_is_not_a_web_address_is_not_ready_and_never_runs(self):
        for bad in ("not a url", "ftp://files.example.com", "file:///etc/hosts", "https://"):
            state = self.state("groq", GROQ_API_BASE=bad)
            self.assertFalse(state["ready"], bad)
            self.assertEqual(state["destination"], "", bad)
            self.assertIn("not a usable web address", state["reason"])
            with self.assertRaises(EngineError) as raised:
                se.run_engine(se.GROQ, "", _tone(1), "auto", se.merge_env({"GROQ_API_KEY": "k", "GROQ_API_BASE": bad}),
                              lambda *a, **k: None)
            self.assertEqual(raised.exception.code, "engine_unavailable", bad)

    def test_the_adapter_sends_to_the_address_the_state_names(self):
        http = FakeHttp(body={"segments": [], "words": [], "text": ""})
        env = {"GROQ_API_BASE": "https://proxy.example.com/openai/v1/"}
        with mock.patch.object(se, "guarded_client", return_value=http):
            se._groq(_call(language="en", env=env))
        self.assertEqual(http.calls[0][0], "https://proxy.example.com/openai/v1/audio/transcriptions")
        self.assertEqual(se.origin_of(http.calls[0][0]), self.state("groq", **env)["destination"])


class TestPartPlanner(unittest.TestCase):
    def test_a_short_recording_is_one_part(self):
        self.assertEqual(se.plan_parts(_tone(8), 10), [(0, 8 * SR)])

    def test_parts_cover_everything_with_no_gap_and_no_overlap(self):
        samples = _tone(47.3)
        parts = se.plan_parts(samples, 10, window_s=3)
        self.assertEqual(parts[0][0], 0)
        self.assertEqual(parts[-1][1], len(samples))
        for (_a, end), (start, _b) in zip(parts, parts[1:]):
            self.assertEqual(end, start)
        self.assertTrue(all(end > start for start, end in parts))

    def test_a_cut_lands_on_the_quiet_moment_near_its_target(self):
        samples = _tone(35, quiet_at=(12.3, 21.6))
        parts = se.plan_parts(samples, 10, window_s=3)
        cuts = [end for _start, end in parts[:-1]]
        self.assertTrue(12.3 * SR <= cuts[0] <= 12.4 * SR, cuts)
        self.assertTrue(21.6 * SR <= cuts[1] <= 21.7 * SR, cuts)

    def test_with_no_quiet_moment_a_part_is_about_the_target_length(self):
        parts = se.plan_parts(_tone(35), 10, window_s=3)
        for start, end in parts[:-1]:
            self.assertAlmostEqual((end - start) / SR, 10, delta=3.1)

    def test_the_last_part_is_never_shorter_than_the_minimum(self):
        parts = se.plan_parts(_tone(20.2), 10)
        self.assertGreaterEqual((parts[-1][1] - parts[-1][0]) / SR, se.MIN_PART_S - 0.01)

    def test_splitting_a_part_cuts_at_the_quietest_moment_of_its_middle(self):
        samples = _tone(20, quiet_at=(9.0,))
        (a, cut), (cut2, b) = se.split_part(samples, 0, len(samples))
        self.assertEqual((a, cut2, b), (0, cut, len(samples)))
        self.assertTrue(9.0 * SR <= cut <= 9.1 * SR, cut / SR)


class TestRunEngine(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.sent = []

    def engine(self, adapter=None, **overrides):
        def default(call):
            self.sent.append(call)
            return _word_result()

        fields = dict(adapter=adapter or default, part_seconds=10, max_payload_bytes=10 ** 9)
        fields.update(overrides)
        return dataclasses.replace(se.GROQ, **fields)

    def run_it(self, engine, samples, language="auto", env=None, model=""):
        env = env if env is not None else {"GROQ_API_KEY": KEY}
        return se.run_engine(engine, model, samples, language, env, lambda *a: self.events.append(a),
                             approved=se.destination(engine, env)[0])

    def test_each_part_is_sent_and_its_times_move_to_where_the_part_starts(self):
        samples = _tone(25)
        parts = se.plan_parts(samples, 10)
        result = self.run_it(self.engine(), samples)
        self.assertEqual(len(self.sent), len(parts))
        starts = [seg.start for seg in result.segments]
        for (start, _end), got in zip(parts, starts):
            self.assertAlmostEqual(got, start / SR + 0.5, places=3)
        self.assertEqual(result.timing, "word")
        self.assertEqual(result.plain_text, " ".join(["word"] * len(parts)))

    def test_what_is_sent_is_the_audio_the_key_and_the_saved_model_only(self):
        self.run_it(self.engine(), _tone(5), language="hi", env={"GROQ_API_KEY": KEY, "GROQ_STT_MODEL": "m-1"})
        call = self.sent[0]
        self.assertEqual((call.language, call.model, call.key, call.fmt), ("hi", "m-1", KEY, "flac"))
        self.assertAlmostEqual(call.duration, 5.0, places=2)
        self.assertEqual((call.connect_timeout_s, call.read_timeout_s), (se.GROQ.connect_timeout_s,
                                                                         se.GROQ.read_timeout_s))

    def test_progress_names_the_part_and_ends_at_one(self):
        self.run_it(self.engine(), _tone(25))
        reported = [(e[3], e[4]) for e in self.events]
        self.assertEqual(reported[0], (1, 3))
        self.assertEqual(self.events[-1][1], 1.0)
        self.assertEqual(self.events[-1][4], 3)

    def test_an_upload_over_the_cap_is_split_at_a_quiet_moment_and_sent_as_two(self):
        samples = _tone(10, quiet_at=(5.0,))
        # 10 s of 16-bit mono WAV is 320 KB (427 KB as base64); halves fit under 300 KB.
        engine = self.engine(upload_format="wav", base64_payload=True, max_payload_bytes=300_000, part_seconds=60)
        result = self.run_it(engine, samples)
        self.assertEqual(len(self.sent), 2)
        self.assertAlmostEqual(sum(c.duration for c in self.sent), 10.0, places=2)
        self.assertTrue(all(engine.payload_size(len(c.payload)) <= 300_000 for c in self.sent))
        self.assertAlmostEqual(result.segments[1].start, self.sent[0].duration + 0.5, places=2)
        self.assertEqual(self.events[-1][4], 2, "the part count grows when a part is split")

    def test_a_part_that_cannot_get_small_enough_is_refused_not_looped(self):
        engine = self.engine(upload_format="wav", max_payload_bytes=1000, part_seconds=60)
        with self.assertRaises(EngineError) as caught:
            self.run_it(engine, _tone(6))
        self.assertEqual(caught.exception.code, "part_too_large")
        self.assertEqual(self.sent, [])

    def test_an_error_after_some_parts_carries_what_they_heard_and_the_wait(self):
        calls = []

        def adapter(call):
            calls.append(call)
            if len(calls) == 2:
                raise EngineError("rate_limited", 120.0)
            return _word_result()

        with self.assertRaises(EngineError) as caught:
            self.run_it(self.engine(adapter), _tone(25))
        self.assertEqual((caught.exception.code, caught.exception.retry_after), ("rate_limited", 120.0))
        self.assertEqual(len(caught.exception.partial.segments), 1)
        self.assertEqual(caught.exception.partial.timing, "word")

    def test_an_error_in_the_first_part_has_nothing_partial(self):
        with self.assertRaises(EngineError) as caught:
            self.run_it(self.engine(mock.Mock(side_effect=EngineError("key_rejected"))), _tone(5))
        self.assertIsNone(caught.exception.partial)

    def test_a_dropped_connection_is_tried_once_more_only(self):
        flaky = mock.Mock(side_effect=[EngineError("network"), _word_result()])
        self.run_it(self.engine(flaky), _tone(5))
        self.assertEqual(flaky.call_count, 2)
        dead = mock.Mock(side_effect=EngineError("network"))
        with self.assertRaises(EngineError):
            self.run_it(self.engine(dead), _tone(5))
        self.assertEqual(dead.call_count, 2)
        denied = mock.Mock(side_effect=EngineError("key_rejected"))
        with self.assertRaises(EngineError):
            self.run_it(self.engine(denied), _tone(5))
        self.assertEqual(denied.call_count, 1, "other errors are not retried")

    def test_a_missing_key_or_language_is_refused_before_any_upload(self):
        for kwargs, code in (({"env": {"GROQ_API_KEY": ""}}, "key_missing"), ({"language": "haw"}, "bad_option")):
            with self.assertRaises(EngineError) as caught:
                self.run_it(self.engine(), _tone(5), **kwargs)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.sent, [])

    def test_one_text_only_part_makes_the_whole_job_text_only(self):
        answers = iter([_word_result("first"), TranscribeResult([], "second part", "none", "en")])
        result = self.run_it(self.engine(lambda call: next(answers)), _tone(15))
        self.assertEqual((result.timing, result.segments, result.plain_text), ("none", [], "first second part"))

    def test_a_silent_part_does_not_spoil_the_timing(self):
        answers = iter([_word_result("hello"), TranscribeResult([], "", "none", "")])
        result = self.run_it(self.engine(lambda call: next(answers)), _tone(15))
        self.assertEqual(result.timing, "word")

    def test_local_runs_one_part_through_its_family(self):
        family = se.local_models.FAMILIES["faster-whisper"]
        done = TranscribeResult([], "", "word", "en")
        with mock.patch.object(family, "transcribe", return_value=done) as run:
            result = se.run_engine(se.LOCAL, "base", _tone(3), "auto", {}, lambda *a: self.events.append(a))
        self.assertEqual(result, done)
        self.assertEqual(run.call_args.args[0].id, "base")
        self.assertEqual(run.call_args.args[2], "")

    def test_local_refuses_a_language_the_model_cannot_do(self):
        with self.assertRaises(EngineError) as caught:
            se.run_engine(se.LOCAL, "base.en", _tone(3), "hi", {}, lambda *a: None)
        self.assertEqual(caught.exception.code, "bad_option")


class TestProviderLimitWaits(unittest.TestCase):
    """A short provider limit is waited out on the same engine and shown; nothing switches engine."""

    def setUp(self):
        self.events = []
        self.calls = 0

    def run_with(self, failures, wait):
        def adapter(call):
            self.calls += 1
            if self.calls <= failures:
                raise EngineError("rate_limited", wait)
            return _word_result()

        engine = dataclasses.replace(se.GROQ, adapter=adapter, part_seconds=10, max_payload_bytes=10 ** 9)
        with mock.patch.object(se.time, "sleep") as slept:
            result = se.run_engine(engine, "", _tone(5), "auto", {"GROQ_API_KEY": KEY},
                                   lambda *a, **k: self.events.append((a, k)), approved="https://api.groq.com")
        return result, slept

    def test_a_short_limit_is_waited_out_on_the_same_engine(self):
        result, slept = self.run_with(failures=2, wait=21.0)
        self.assertEqual(result.timing, "word")
        self.assertEqual(self.calls, 3, "the same part is sent again, to the same engine")
        self.assertEqual([c.args[0] for c in slept.call_args_list], [22.0, 22.0])
        waiting = [(a, k) for a, k in self.events if a[0] == "waiting"]
        self.assertEqual(len(waiting), 2)
        self.assertEqual(waiting[0][1], {"wait": 21.0})

    def test_a_long_or_unknown_limit_stops_so_the_user_chooses(self):
        for wait in (se.AUTO_WAIT_MAX_S + 1, None):
            self.calls, self.events = 0, []
            with self.assertRaises(EngineError) as caught:
                self.run_with(failures=1, wait=wait)
            self.assertEqual(caught.exception.code, "rate_limited")
            self.assertFalse([a for a, _k in self.events if a[0] == "waiting"])

    def test_waits_are_capped_per_file(self):
        with self.assertRaises(EngineError) as caught:
            self.run_with(failures=se.AUTO_WAITS_MAX + 5, wait=1.0)
        self.assertEqual(caught.exception.code, "rate_limited")
        self.assertEqual(self.calls, se.AUTO_WAITS_MAX + 1)

    def test_googles_retry_delay_is_read_from_its_error(self):
        text = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'Quota exceeded for metric: "
                "generate_content_free_tier_input_token_count, limit: 10000. Please retry in 20.943620696s.'}}")
        self.assertAlmostEqual(se._gemini_retry_after(text), 20.943620696)
        self.assertEqual(se._gemini_retry_after("{'@type': 'google.rpc.RetryInfo', 'retryDelay': '21s'}"), 21.0)
        self.assertIsNone(se._gemini_retry_after("400 INVALID_ARGUMENT"))


class TestCloudAdapters(unittest.TestCase):
    def post(self, adapter, http, **call):
        with mock.patch.object(se, "guarded_client", return_value=http):
            return adapter(_call(**call))

    def test_groq_asks_for_segment_and_word_times_and_parses_the_recorded_answer(self):
        http = FakeHttp(body=GROQ_ANSWER)
        result = self.post(se._groq, http, language="en", env={"GROQ_API_BASE": "https://example.test/v1/"})
        url, kwargs = http.calls[0]
        self.assertEqual(url, "https://example.test/v1/audio/transcriptions")
        self.assertEqual(kwargs["data"], {"model": "the-model", "response_format": "verbose_json",
                                          "timestamp_granularities[]": ["segment", "word"], "language": "en"})
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer " + KEY})
        self.assertEqual(kwargs["files"]["file"][2], "audio/flac")
        self.assertNotIn(KEY, url)
        self.assertEqual(kwargs["timeout"].connect, 7.0)
        self.assertEqual(kwargs["timeout"].read, 99.0)
        self.assertEqual((result.timing, result.language), ("word", "English"))
        self.assertEqual([len(s.words) for s in result.segments], [2, 6])
        self.assertEqual(result.segments[0].words[0].text, " Welcome", "the leading space cues are joined by")

    def test_words_that_spell_only_part_of_a_segment_do_not_cost_the_rest_of_its_text(self):
        answer = {"text": "Hello brave new world", "language": "en",
                  "segments": [{"start": 0.0, "end": 2.0, "text": "Hello brave new world"}],
                  "words": [{"word": "Hello", "start": 0.0, "end": 0.4}, {"word": "world", "start": 1.6, "end": 2.0}]}
        result = merge_results([(0.0, self.post(se._groq, FakeHttp(body=answer), language="en"))])
        self.assertEqual(result.timing, "segment", "no segment has a full word list")
        self.assertEqual(usable_words(result.segments[0]), ())
        cues = build_cues(result.segments)
        self.assertEqual(" ".join(c.text for c in cues), "Hello brave new world")
        self.assertEqual((cues[0].start_ms, cues[-1].end_ms), (0, 2000), "timed as the segment")

    def test_only_the_segment_with_missing_words_loses_its_word_timing(self):
        answer = {"text": "Welcome back. Brave new world", "language": "en",
                  "segments": [{"start": 0.0, "end": 2.0, "text": " Welcome back."},
                               {"start": 2.0, "end": 4.0, "text": " Brave new world"}],
                  "words": [{"word": "Welcome", "start": 0.0, "end": 0.9}, {"word": "back.", "start": 1.0, "end": 2.0},
                            {"word": "world", "start": 3.5, "end": 4.0}]}
        result = merge_results([(0.0, self.post(se._groq, FakeHttp(body=answer), language="en"))])
        # Round 4: the label is the weakest segment with text. One phrase-timed segment makes it "segment" (the
        # first segment still has its word times: the cues below use them).
        self.assertEqual(result.timing, "segment")
        self.assertEqual([len(usable_words(s)) for s in result.segments], [2, 0])
        self.assertEqual(" ".join(c.text for c in build_cues(result.segments)), "Welcome back. Brave new world")

    def test_words_that_differ_in_case_or_punctuation_do_not_count_as_the_segment(self):
        answer = {"text": "Hello, World!", "segments": [{"start": 0.0, "end": 1.0, "text": " Hello, World!"}],
                  "words": [{"word": "hello", "start": 0.0, "end": 0.5}, {"word": "world", "start": 0.5, "end": 1.0}]}
        result = merge_results([(0.0, self.post(se._openrouter, FakeHttp(body=answer)))])
        self.assertEqual((result.timing, usable_words(result.segments[0])), ("segment", ()))
        self.assertEqual([c.text for c in build_cues(result.segments)], ["Hello, World!"])

    def test_words_that_differ_only_in_white_space_count_as_the_segment(self):
        answer = {"text": "Hello, World!", "segments": [{"start": 0.0, "end": 1.0, "text": " Hello,  World!"}],
                  "words": [{"word": "Hello,", "start": 0.0, "end": 0.5}, {"word": "World!", "start": 0.5, "end": 1.0}]}
        result = merge_results([(0.0, self.post(se._openrouter, FakeHttp(body=answer)))])
        self.assertEqual((result.timing, len(usable_words(result.segments[0]))), ("word", 2))

    def test_gemini_words_that_spell_only_part_of_the_text_keep_all_of_the_text_as_a_phrase(self):
        response = _gemini_response([_heard("Hello brave new world", [(" Hello", "0.000s", "0.400s"),
                                                                     (" world", "1.600s", "2s")])])
        result = se._gemini_result(response, 10.0, "")
        self.assertEqual(result.timing, "segment")
        self.assertEqual(result.segments[0].text, "Hello brave new world")
        self.assertEqual((result.segments[0].start, result.segments[0].end), (0.0, 10.0),
                         "no span from the provider: the whole part, never a guess from the listed words")
        self.assertEqual(" ".join(c.text for c in build_cues(result.segments)), "Hello brave new world")

    def test_a_time_past_the_end_of_the_part_is_clamped_to_it(self):
        late = dict(GROQ_ANSWER, words=GROQ_ANSWER["words"][:-1] + [{"word": "release.", "start": 3.7, "end": 10.7}])
        result = self.post(se._groq, FakeHttp(body=late))
        last = result.segments[1].words[-1]
        self.assertEqual(last.end, 10.0, "the answer said 10.7 for a 10 s part")
        self.assertTrue(all(0.0 <= w.start <= w.end <= 10.0 for s in result.segments for w in s.words))

    def test_the_parsed_answer_makes_the_expected_cues(self):
        result = self.post(se._groq, FakeHttp(body=GROQ_ANSWER))
        cues = build_cues(result.segments)
        self.assertEqual([c.text for c in cues], ["Welcome back.", "Today we look at the release."])
        self.assertEqual((cues[0].start_ms, cues[0].end_ms), (400, 2200))

    def test_openrouter_posts_json_with_base64_audio_and_parses_the_answer(self):
        http = FakeHttp(body=OPENROUTER_ANSWER)
        result = self.post(se._openrouter, http, fmt="wav", payload=b"RIFFdata", language="hi",
                           env={"OPENROUTER_API_BASE": "https://or.test/api/v1"})
        url, kwargs = http.calls[0]
        self.assertEqual(url, "https://or.test/api/v1/audio/transcriptions")
        body = kwargs["json"]
        self.assertEqual(body["model"], "the-model")
        self.assertEqual(body["response_format"], "verbose_json")
        self.assertEqual(body["timestamp_granularities"], ["segment", "word"])
        self.assertEqual(body["language"], "hi")
        self.assertEqual(base64.b64decode(body["input_audio"]["data"]), b"RIFFdata")
        self.assertEqual(body["input_audio"]["format"], "wav")
        self.assertEqual(result.timing, "word")
        self.assertEqual(result.segments[0].words[1].text, " there.")

    def test_a_model_that_returns_only_text_gives_a_text_only_result(self):
        result = self.post(se._openrouter, FakeHttp(body={"text": "Just words."}), fmt="wav")
        self.assertEqual((result.timing, result.segments, result.plain_text), ("none", [], "Just words."))

    def test_segments_without_words_give_phrase_timing(self):
        body = {"text": "A. B.", "segments": [{"start": 0.0, "end": 1.0, "text": "A."}, {"start": 1.0, "end": 2.0, "text": "B."}]}
        result = self.post(se._groq, FakeHttp(body=body))
        self.assertEqual(result.timing, "segment")
        self.assertEqual(len(build_cues(result.segments)), 2)

    def test_words_without_segments_still_make_cues(self):
        body = {"text": "Hi you.", "words": [{"word": "Hi", "start": 0.0, "end": 0.3}, {"word": "you.", "start": 0.4, "end": 0.9}]}
        result = self.post(se._groq, FakeHttp(body=body))
        self.assertEqual(result.timing, "word")
        self.assertEqual([c.text for c in build_cues(result.segments)], ["Hi you."])

    def test_malformed_entries_are_skipped_and_never_crash(self):
        body = {"text": "good", "segments": ["x", {"start": "a", "end": 1, "text": "bad"}, {"start": 0, "end": 1, "text": "good"}],
                "words": [None, {"word": 5, "start": 0, "end": 1}, {"word": "good", "start": float("nan"), "end": 1}]}
        result = self.post(se._groq, FakeHttp(body=body))
        self.assertEqual([s.text for s in result.segments], ["good"])
        self.assertIn(result.timing, ("segment", "none"))

    def test_every_error_status_is_classified_and_carries_no_provider_text(self):
        cases = [(429, {"retry-after": "42"}, "rate_limited", 42.0), (429, {}, "rate_limited", None),
                 (401, {}, "key_rejected", None), (403, {}, "key_rejected", None),
                 (413, {}, "part_too_large", None), (500, {}, "failed", None), (400, {}, "failed", None)]
        for status, headers, code, wait in cases:
            http = FakeHttp(status=status, headers=headers, body={"error": {"message": "she said a secret"}})
            with self.assertRaises(EngineError) as caught:
                self.post(se._groq, http)
            self.assertEqual((caught.exception.code, caught.exception.retry_after), (code, wait), status)
            self.assertNotIn("secret", str(caught.exception))
            self.assertIsNone(caught.exception.__cause__)

    def test_a_long_wait_is_capped_and_a_nonsense_wait_is_ignored(self):
        http = FakeHttp(status=429, headers={"retry-after": "999999"})
        with self.assertRaises(EngineError) as caught:
            self.post(se._groq, http)
        self.assertEqual(caught.exception.retry_after, se.MAX_RETRY_AFTER_S)
        http = FakeHttp(status=429, headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"})
        with self.assertRaises(EngineError) as caught:
            self.post(se._groq, http)
        self.assertIsNone(caught.exception.retry_after)

    def test_a_connection_failure_or_timeout_is_a_network_error(self):
        for error in (httpx.ConnectError("x"), httpx.ReadTimeout("x")):
            with self.assertRaises(EngineError) as caught:
                self.post(se._groq, FakeHttp(error=error))
            self.assertEqual(caught.exception.code, "network")
            self.assertIsNone(caught.exception.__cause__)

    def test_an_answer_that_is_not_json_is_a_failure(self):
        http = FakeHttp()
        http.post = lambda *a, **k: SimpleNamespace(status_code=200, headers={}, json=mock.Mock(side_effect=ValueError))
        with self.assertRaises(EngineError) as caught:
            self.post(se._groq, http)
        self.assertEqual(caught.exception.code, "failed")


class TestGeminiAdapter(unittest.TestCase):
    def run_gemini(self, response=None, error=None, **call):
        client = mock.Mock()
        if error:
            client.models.generate_content.side_effect = error
        else:
            client.models.generate_content.return_value = response
        with mock.patch.object(se, "_gemini_client", return_value=client):
            result = se._gemini(_call(**call))
        return client, result

    def test_the_request_asks_for_verbatim_text_with_word_times(self):
        response = _gemini_response([_heard("Hello world.", [("Hello", "0.400s", "0.900s"), ("world.", "1s", "1.500s")])])
        client, result = self.run_gemini(response, language="hi", payload=b"FLACDATA")
        kwargs = client.models.generate_content.call_args.kwargs
        self.assertEqual(kwargs["model"], "the-model")
        config = kwargs["config"]
        self.assertTrue(config.audio_transcription_config.word_timestamp)
        self.assertEqual(config.audio_transcription_config.mode.name, "VERBATIM")
        self.assertEqual(config.audio_transcription_config.language_codes, ["hi"])
        self.assertEqual(kwargs["contents"][0].inline_data.data, b"FLACDATA")
        self.assertEqual(kwargs["contents"][0].inline_data.mime_type, "audio/flac")
        self.assertEqual(config.http_options.timeout, 99_000)

    def test_offsets_written_as_seconds_become_word_times(self):
        response = _gemini_response([_heard("Hello world.", [("Hello", "0.400s", "0.900s"), ("world.", "1s", "1.500s")])])
        _client, result = self.run_gemini(response)
        self.assertEqual(result.timing, "word")
        words = result.segments[0].words
        self.assertEqual([(w.text, w.start, w.end) for w in words], [(" Hello", 0.4, 0.9), (" world.", 1.0, 1.5)])
        self.assertEqual(result.plain_text, "Hello world.")

    def test_a_model_that_answers_in_plain_text_is_text_only(self):
        response = _gemini_response([SimpleNamespace(audio_transcription=None, text="Plain answer.")])
        _client, result = self.run_gemini(response)
        self.assertEqual((result.timing, result.plain_text, result.segments), ("none", "Plain answer.", []))

    def test_transcription_text_without_any_times_is_text_only(self):
        _client, result = self.run_gemini(_gemini_response([_heard("No times.")]))
        self.assertEqual(result.timing, "none")

    def test_phrase_offsets_without_words_give_phrase_timing(self):
        part = _heard("A phrase.", start_offset="1.0s", end_offset="2.5s")
        _client, result = self.run_gemini(_gemini_response([part]))
        self.assertEqual((result.timing, result.segments[0].start, result.segments[0].end), ("segment", 1.0, 2.5))

    def test_an_empty_answer_is_a_silent_part_not_a_text_only_one(self):
        _client, result = self.run_gemini(_gemini_response([]))
        self.assertEqual((result.timing, result.plain_text), ("word", ""))

    def test_errors_are_classified_by_code(self):
        from google.genai import errors

        cases = [(429, "rate_limited"), (401, "key_rejected"), (403, "key_rejected"), (413, "part_too_large"),
                 (500, "failed")]
        for status, code in cases:
            error = errors.ClientError(status, {"error": {"message": "she said a secret", "status": "X"}})
            with self.assertRaises(EngineError) as caught:
                self.run_gemini(error=error)
            self.assertEqual(caught.exception.code, code, status)
            self.assertNotIn("secret", str(caught.exception))
        key = errors.ClientError(400, {"error": {"message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}})
        with self.assertRaises(EngineError) as caught:
            self.run_gemini(error=key)
        self.assertEqual(caught.exception.code, "key_rejected")
        with self.assertRaises(EngineError) as caught:
            self.run_gemini(error=OSError("socket"))
        self.assertEqual(caught.exception.code, "network")

    def test_no_client_means_the_engine_is_unavailable(self):
        with mock.patch.object(se, "_gemini_client", return_value=None):
            with self.assertRaises(EngineError) as caught:
                se._gemini(_call())
        self.assertEqual(caught.exception.code, "engine_unavailable")


class TestPersonalVocabulary(unittest.TestCase):
    def test_vocabulary_terms_deduplicates_and_respects_budget(self):
        env = {"GEMINI_TRANSCRIBE_VOCABULARY": "Odicto, odicto, Edudojo\nGargeya, " + ", ".join(f"Term{i}" for i in range(120))}
        terms = se.vocabulary_terms(env)
        self.assertEqual(terms[:3], ["Odicto", "Edudojo", "Gargeya"])
        self.assertEqual(len(terms), 100)
        prompt = se.vocabulary_prompt(env)
        self.assertLessEqual(len(prompt.encode("utf-8")), 224)
        self.assertTrue(prompt.startswith("Odicto, Edudojo, Gargeya"))
        self.assertEqual(se.vocabulary_terms({}), [])
        self.assertEqual(se.vocabulary_prompt({}), "")

    def test_groq_forwards_personal_vocabulary_when_set(self):
        fake = FakeHttp(200, GROQ_ANSWER)
        with mock.patch.object(se, "guarded_client", return_value=fake):
            se._groq(_call(env={"GEMINI_TRANSCRIBE_VOCABULARY": "Odicto, Edudojo"}))
        self.assertEqual(fake.calls[0][1]["data"].get("prompt"), "Odicto, Edudojo")
        fake_empty = FakeHttp(200, GROQ_ANSWER)
        with mock.patch.object(se, "guarded_client", return_value=fake_empty):
            se._groq(_call(env={}))
        self.assertNotIn("prompt", fake_empty.calls[0][1]["data"])

    def test_gemini_forwards_personal_vocabulary_when_set(self):
        response = _gemini_response([_heard("Odicto.", [("Odicto.", "0.1s", "0.5s")])])
        client = mock.Mock()
        client.models.generate_content.return_value = response
        with mock.patch.object(se, "_gemini_client", return_value=client):
            se._gemini(_call(env={"GEMINI_TRANSCRIBE_VOCABULARY": "Odicto, Gargeya"}))
        cfg = client.models.generate_content.call_args.kwargs["config"].audio_transcription_config
        self.assertEqual(cfg.custom_vocabulary, ["Odicto", "Gargeya"])

    def test_local_engine_forwards_initial_prompt_when_family_supports_it(self):
        seen = []

        class PromptFamily:
            supports_prompt = True

            def available(self):
                return True, ""

            def languages(self, model):
                return None

            def transcribe(self, model, samples, language, on_progress, *, initial_prompt=""):
                seen.append(initial_prompt)
                return _word_result("Odicto")

        model = se.local_models.get_model("base")
        with mock.patch.object(se.local_models, "family_of", return_value=PromptFamily()):
            se.run_engine(se.LOCAL, model.id, _tone(1.0), "en", {"GEMINI_TRANSCRIBE_VOCABULARY": "Odicto, Edudojo"},
                          lambda *a, **k: None)
            se.run_engine(se.LOCAL, model.id, _tone(1.0), "en", {}, lambda *a, **k: None)
        self.assertEqual(seen, ["Odicto, Edudojo", ""])

    def test_engine_states_report_which_engines_use_personal_vocabulary(self):
        states = {s["id"]: s for s in se.engine_states(se.merge_env({}))}
        self.assertTrue(states["local"]["supports_vocabulary"])
        self.assertTrue(states["groq"]["supports_vocabulary"])
        self.assertTrue(states["gemini"]["supports_vocabulary"])
        self.assertFalse(states["openrouter"]["supports_vocabulary"])


if __name__ == "__main__":
    unittest.main()
