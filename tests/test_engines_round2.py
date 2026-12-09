"""Engines review round 2: ten defects, each with a test that failed before its fix.

1  consent is bound to the destination the worker really sends to
2  an origin (scheme, host, port), never only a host, and only https
3  Gemini calls exactly the origin it disclosed
5  a model lease has one owner and is not re-entrant
6  a word list that does not spell the provider's text never costs text
7  delete verifies the model's own folder, not the scanner's view
8  a worker is settled only when its exit was seen
9  a thread that cannot start never leaves a child without an owner
10 an unexpected failure after finished parts keeps them
(4 is the page: tests/test_setup_subtitles_page.py and tests/test_setup_transcribe.py.)
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
import numpy as np

import file_transcription as ft
import local_models as lm
import model_jobs as mj
import speech_engines as se
import supervised_child as sc
import transcription_jobs as tj
from subtitles import EngineError, Segment, TranscribeResult, Word, build_cues
from tests import speech_fakes as fakes
from tests.test_local_models import FW, _cache_repo, needs_symlinks
from tests.test_speech_engines import FakeHttp, KEY, _call, _gemini_response, _heard, _tone, _word_result

NOT_ENCRYPTED = "This address is not encrypted (https). Odicto does not send audio or keys over it."


def _wait(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _engine(adapter, **overrides):
    return dataclasses.replace(se.GROQ, adapter=adapter, part_seconds=10, max_payload_bytes=10 ** 9, **overrides)


# ---------------------------------------------------------------------------------------------------------
# 1  The worker checks the destination the user approved against the one it would use now
# ---------------------------------------------------------------------------------------------------------
class TestConsentIsBoundToTheWorkersDestination(unittest.TestCase):
    ENV = se.merge_env({"GROQ_API_KEY": KEY})
    APPROVED = "https://api.groq.com"

    def test_the_engine_refuses_before_any_byte_when_the_address_moved_after_the_approval(self):
        sent = []
        engine = _engine(lambda call: sent.append(call) or _word_result())
        moved = dict(self.ENV, GROQ_API_BASE="https://other.example.net/openai/v1")
        with self.assertRaises(EngineError) as raised:
            se.run_engine(engine, "", _tone(1), "auto", moved, lambda *a, **k: None, approved=self.APPROVED)
        self.assertEqual(raised.exception.code, "destination_changed")
        self.assertEqual(sent, [], "no audio and no key left")

    def test_the_engine_runs_when_the_approved_destination_is_the_one_it_resolves(self):
        sent = []
        engine = _engine(lambda call: sent.append(call) or _word_result())
        se.run_engine(engine, "", _tone(1), "auto", self.ENV, lambda *a, **k: None, approved=self.APPROVED)
        self.assertEqual(len(sent), 1)

    def test_a_caller_that_names_no_destination_is_refused_for_an_engine_with_an_address(self):
        sent = []
        engine = _engine(lambda call: sent.append(call) or _word_result())
        with self.assertRaises(EngineError) as raised:
            se.run_engine(engine, "", _tone(1), "auto", self.ENV, lambda *a, **k: None)
        self.assertEqual(raised.exception.code, "destination_changed")
        self.assertEqual(sent, [])

    def test_the_worker_reads_fresh_settings_and_compares_them_with_the_job_line(self):
        sent = []
        engine = _engine(lambda call: sent.append(call) or _word_result())
        decoded = ft.Decoded(_tone(2), False)
        moved = dict(self.ENV, GROQ_API_BASE="https://other.example.net/openai/v1")
        events = []
        with mock.patch.object(ft.speech_engines, "ENGINES", (se.LOCAL, engine)), \
                mock.patch.object(ft, "decode_audio", return_value=decoded):
            with self.assertRaises(EngineError) as raised:
                ft.run_job({"input": "x", "engine": "groq", "language": "auto", "destination": self.APPROVED},
                           events.append, env=moved)
            self.assertEqual(raised.exception.code, "destination_changed")
            self.assertEqual(sent, [])
            ft.run_job({"input": "x", "engine": "groq", "language": "auto", "destination": self.APPROVED},
                       events.append, env=self.ENV)
        self.assertEqual(len(sent), 1)

    def test_the_worker_reports_the_error_code_the_page_knows(self):
        from subtitles import ENGINE_ERROR_CODES

        self.assertIn("destination_changed", ENGINE_ERROR_CODES)
        self.assertIn("destination_changed", tj._ERROR_CODES)

    def test_the_job_line_carries_the_approved_destination_and_no_key(self):
        captured = []

        class Proc:
            def __init__(self, *a, **k):
                self.stdin = SimpleNamespace(write=lambda b: captured.append(b), flush=lambda: None, close=lambda: None)
                self.stdout = io.BytesIO()

        with mock.patch.object(tj.subprocess, "Popen", Proc):
            tj.start_worker(Path("/x/upload"), "groq", "", "en", "https://api.groq.com")
        line = json.loads(b"".join(captured).decode())
        self.assertEqual(line["destination"], "https://api.groq.com")
        self.assertNotIn(KEY, json.dumps(line))

    def test_the_reservation_hands_the_destination_to_the_launcher(self):
        seen = []

        def launcher(path, engine, model, language, destination=""):
            seen.append((engine, destination))
            return subprocess.Popen(["true"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        with tempfile.TemporaryDirectory() as tmp:
            jobs = tj.TranscriptionJobs(Path(tmp) / "spool", launcher=launcher)
            self.addCleanup(jobs.shutdown)
            job = jobs.reserve("groq", "", "auto", "", destination="https://api.groq.com")
            job.path.write_bytes(b"x")
            jobs.writer_done(job)
            jobs.start(job)
        self.assertEqual(seen, [("groq", "https://api.groq.com")])


# ---------------------------------------------------------------------------------------------------------
# 2  An origin, and only over https
# ---------------------------------------------------------------------------------------------------------
class TestDestinationIsAnHttpsOrigin(unittest.TestCase):
    def state(self, engine_id="groq", **values):
        for key in ("GROQ_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY"):
            values.setdefault(key, "k")
        return {s["id"]: s for s in se.engine_states(se.merge_env(values))}[engine_id]

    def test_the_destination_is_scheme_host_and_a_non_default_port(self):
        self.assertEqual(self.state("groq")["destination"], "https://api.groq.com")
        self.assertEqual(self.state("groq", GROQ_API_BASE="https://proxy.example.com:8443/v1/")["destination"],
                         "https://proxy.example.com:8443")
        self.assertEqual(self.state("groq", GROQ_API_BASE="https://Proxy.Example.com:443/v1")["destination"],
                         "https://proxy.example.com")
        self.assertEqual(se.origin_of("https://[::1]:9000/x"), "https://[::1]:9000")

    def test_http_and_https_to_one_host_are_two_destinations(self):
        self.assertNotEqual(se.origin_of("https://api.example.com/v1"), se.origin_of("http://api.example.com/v1"))

    def test_an_unencrypted_address_is_not_ready_and_says_why(self):
        for base in ("http://proxy.example.com/v1", "http://localhost:8080/v1", "HTTP://10.0.0.5/v1"):
            state = self.state("groq", GROQ_API_BASE=base)
            self.assertFalse(state["ready"], base)
            self.assertEqual(state["reason"], NOT_ENCRYPTED, base)
            self.assertEqual(state["destination"], "", base)

    def test_an_unencrypted_address_never_runs_and_sends_nothing(self):
        sent = []
        engine = _engine(lambda call: sent.append(call) or _word_result())
        env = se.merge_env({"GROQ_API_KEY": KEY, "GROQ_API_BASE": "http://proxy.example.com/v1"})
        with self.assertRaises(EngineError) as raised:
            se.run_engine(engine, "", _tone(1), "auto", env, lambda *a, **k: None, approved="http://proxy.example.com")
        self.assertEqual(raised.exception.code, "engine_unavailable")
        self.assertEqual(sent, [])

    def test_the_privacy_line_names_the_origin(self):
        self.assertIn("https://api.groq.com", self.state("groq")["privacy"])


# ---------------------------------------------------------------------------------------------------------
# 3  Gemini calls the origin it disclosed, whatever the SDK's environment switches say
# ---------------------------------------------------------------------------------------------------------
class TestGeminiCallsTheDisclosedOrigin(unittest.TestCase):
    SWITCHES = {"GOOGLE_GENAI_USE_ENTERPRISE": "true", "GOOGLE_GENAI_USE_VERTEXAI": "true",
                "GOOGLE_CLOUD_PROJECT": "some-project", "GOOGLE_CLOUD_LOCATION": "us-central1",
                "GOOGLE_API_KEY": "key-from-the-environment"}

    def requested_urls(self, env, switches):
        seen = []

        def refuse(self_, request, *args, **kwargs):
            seen.append(str(request.url))
            raise httpx.ConnectError("blocked in the test")

        with mock.patch.dict(os.environ, switches), mock.patch.object(httpx.Client, "send", refuse):
            with self.assertRaises(EngineError):
                se._gemini(_call(env=env, key="the-key", fmt="flac"))
        return seen

    def disclosed(self, **values):
        states = {s["id"]: s for s in se.engine_states(se.merge_env(dict({"GEMINI_API_KEY": "k"}, **values)))}
        return states["gemini"]["destination"]

    def test_vertex_and_enterprise_switches_do_not_move_the_call(self):
        env = se.merge_env({})
        urls = self.requested_urls(env, self.SWITCHES)
        self.assertTrue(urls, "the adapter made a request")
        origin = self.disclosed()
        for url in urls:
            self.assertTrue(url.startswith(origin + "/"), (url, origin))
            self.assertNotIn("aiplatform", url)
            self.assertIn("/v1beta/models/", url, "the Gemini API, not the Vertex path")

    def test_a_saved_address_is_the_one_called_even_with_the_switches_on(self):
        env = se.merge_env({"GOOGLE_GEMINI_BASE_URL": "https://gem.example.net/proxy"})
        urls = self.requested_urls(env, self.SWITCHES)
        self.assertTrue(urls)
        self.assertTrue(all(u.startswith("https://gem.example.net/") for u in urls), urls)
        self.assertEqual(self.disclosed(GOOGLE_GEMINI_BASE_URL="https://gem.example.net/proxy"),
                         "https://gem.example.net")

    def test_the_process_environment_address_is_disclosed_and_called_the_same_way(self):
        switches = dict(self.SWITCHES, GOOGLE_GEMINI_BASE_URL="https://env.example.org/x")
        urls = self.requested_urls(se.merge_env({}), switches)
        with mock.patch.dict(os.environ, switches):
            origin = self.disclosed()
        self.assertEqual(origin, "https://env.example.org")
        self.assertTrue(all(u.startswith(origin + "/") for u in urls), urls)


# ---------------------------------------------------------------------------------------------------------
# 5  A lease has one owner
# ---------------------------------------------------------------------------------------------------------
class TestLeasesAreNotReentrant(unittest.TestCase):
    KEY = ("local", "base")

    def test_the_same_owner_cannot_take_a_held_model_twice(self):
        leases = lm.ModelLeases()
        self.assertTrue(leases.acquire(self.KEY, "delete:a"))
        self.assertFalse(leases.acquire(self.KEY, "delete:a"))
        leases.release(self.KEY, "delete:a")
        self.assertTrue(leases.acquire(self.KEY, "delete:a"))

    def test_two_downloads_of_one_model_cannot_both_start(self):
        registry = fakes.registered()
        registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        leases = lm.ModelLeases()
        procs = []

        def launch(model_id):
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.PIPE)
            procs.append(proc)
            return proc

        first, second = mj.ModelJobs(launch, leases=leases), mj.ModelJobs(launch, leases=leases)
        self.addCleanup(first.shutdown)
        self.addCleanup(second.shutdown)
        model = lm.get_model("fake-1")
        self.assertEqual(first.start(model), "started")
        self.assertEqual(second.start(model), "in_use")
        self.assertEqual(len(procs), 1)

    def test_each_download_holds_the_lease_under_its_own_token(self):
        registry = fakes.registered()
        registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        leases = lm.ModelLeases()
        jobs = mj.ModelJobs(
            lambda model_id: subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                              stdin=subprocess.PIPE),
            leases=leases,
        )
        self.addCleanup(jobs.shutdown)
        self.assertEqual(jobs.start(lm.get_model("fake-1")), "started")
        holder = leases.holder(("local", "fake-1"))
        self.assertTrue(holder.startswith("download:") and len(holder) > len("download:"), holder)


# ---------------------------------------------------------------------------------------------------------
# 6  Words that do not spell the provider's text never cost text
# ---------------------------------------------------------------------------------------------------------
class TestIncompleteWordsKeepTheFullText(unittest.TestCase):
    def post(self, adapter, body, **call):
        with mock.patch.object(se, "guarded_client", return_value=FakeHttp(body=body)):
            return adapter(_call(**call))

    def assert_full_text_as_one_segment(self, result, text, duration):
        self.assertEqual(result.timing, "segment")
        self.assertEqual(len(result.segments), 1)
        self.assertEqual(result.segments[0].text, text)
        self.assertEqual((result.segments[0].start, result.segments[0].end), (0.0, duration))
        self.assertEqual(" ".join(c.text for c in build_cues(result.segments)), text)

    def test_words_alone_that_miss_some_of_the_text_keep_the_whole_text(self):
        body = {"text": "Hello brave new world", "language": "en",
                "words": [{"word": "Hello", "start": 0.5, "end": 0.9}, {"word": "world", "start": 1.6, "end": 2.0}]}
        for adapter in (se._groq, se._openrouter):
            self.assert_full_text_as_one_segment(self.post(adapter, body, duration=10.0), "Hello brave new world", 10.0)

    def test_segments_that_do_not_spell_the_text_keep_the_whole_text(self):
        body = {"text": "One. Two. Three.", "language": "en",
                "segments": [{"start": 0.0, "end": 1.0, "text": " One."}, {"start": 1.0, "end": 2.0, "text": " Two."}],
                "words": [{"word": "One.", "start": 0.0, "end": 1.0}, {"word": "Two.", "start": 1.0, "end": 2.0}]}
        result = self.post(se._groq, body, duration=10.0)
        self.assert_full_text_as_one_segment(result, "One. Two. Three.", 10.0)

    def test_complete_words_without_segments_still_make_word_cues(self):
        body = {"text": "Hello world", "language": "en",
                "words": [{"word": "Hello", "start": 0.5, "end": 0.9}, {"word": "world", "start": 1.0, "end": 1.5}]}
        result = self.post(se._groq, body, duration=10.0)
        self.assertEqual((result.timing, len(result.segments[0].words)), ("word", 2))

    def test_gemini_words_that_miss_text_keep_it_all_over_the_whole_part_when_the_answer_has_no_span(self):
        response = _gemini_response([_heard("Hello brave new world", [(" Hello", "0.000s", "0.400s"),
                                                                     (" world", "1.600s", "2s")])])
        result = se._gemini_result(response, 10.0, "")
        self.assert_full_text_as_one_segment(result, "Hello brave new world", 10.0)


# ---------------------------------------------------------------------------------------------------------
# 7  Delete checks the model's own folder
# ---------------------------------------------------------------------------------------------------------
class TestDeleteChecksTheModelsOwnFolder(unittest.TestCase):
    def setUp(self):
        fakes.use_real_faster_whisper(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, "hub")
        os.makedirs(self.cache)
        patcher = mock.patch.object(__import__("huggingface_hub").constants, "HF_HUB_CACHE", self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tiny = lm.get_model("tiny")

    def blind_scanner(self):
        from huggingface_hub import scan_cache_dir as real

        def omits_everything(*args, **kwargs):
            return dataclasses.replace(real(*args, **kwargs), repos=frozenset())

        return mock.patch("huggingface_hub.scan_cache_dir", side_effect=omits_everything)

    @needs_symlinks
    def test_a_repository_the_scanner_omits_is_not_reported_as_deleted(self):
        folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        with self.blind_scanner():
            with self.assertRaises(lm.ModelBusy):
                FW.delete(self.tiny)
        self.assertTrue(folder.exists(), "nothing was deleted, and nothing was claimed")

    @needs_symlinks
    def test_a_scan_that_fails_while_the_folder_exists_is_a_failure_not_a_success(self):
        _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        with mock.patch("huggingface_hub.scan_cache_dir", side_effect=ValueError("corrupt cache")):
            with self.assertRaises(Exception):
                FW.delete(self.tiny)

    @needs_symlinks
    def test_a_folder_that_cannot_be_read_back_is_a_failure_not_a_success(self):
        _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        with self.blind_scanner(), mock.patch("os.walk", side_effect=PermissionError("denied")):
            with self.assertRaises(Exception):
                FW.delete(self.tiny)

    def test_an_absent_model_is_still_a_quiet_delete(self):
        FW.delete(self.tiny)


# ---------------------------------------------------------------------------------------------------------
# 8, 9  A worker is settled only after its exit was seen; no child without an owner
# ---------------------------------------------------------------------------------------------------------
class StubbornProc:
    """A child that ignores terminate and kill until ``die`` is called."""

    def __init__(self, stdout=b""):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(stdout)
        self.code = None
        self.terminated = self.killed = 0
        self.obeys = False

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        if self.code is None:
            time.sleep(min(timeout or 0.05, 0.05))
            if self.code is None:
                raise subprocess.TimeoutExpired("stub", timeout or 0)
        return self.code

    def terminate(self):
        self.terminated += 1
        if self.obeys:
            self.code = -15

    def kill(self):
        self.killed += 1
        if self.obeys:
            self.code = -9

    def die(self):
        self.code = 0


class TestSettledMeansExited(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(sc, "STOP_RETRY_S", 0.02)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(sc, "STOP_WAIT_S", 0.02)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_worker_that_will_not_die_keeps_the_job_unsettled_and_the_model_leased(self):
        proc = StubbornProc(b'{"event": "done", "language": "en", "duration": 1, "cues": []}\n')
        leases = lm.ModelLeases()
        jobs = tj.TranscriptionJobs(Path(self.tmp.name) / "spool", launcher=lambda *a: proc, leases=leases)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        job = jobs.reserve("local", "base", "auto")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        jobs.start(job)
        self.assertTrue(_wait(lambda: proc.killed >= 2), "it keeps trying to end the worker")
        status = jobs.status(job.id)
        self.assertFalse(status["settled"], "the worker has not exited")
        self.assertNotEqual(leases.holder(("local", "base")), "", "the model is still owned")
        self.assertTrue(job.running)
        self.assertIsNone(jobs.reserve("local", "base", "auto"), "the slot is held too")
        proc.die()
        self.assertTrue(_wait(lambda: jobs.status(job.id)["settled"]), "settled once the exit was seen")
        self.assertEqual(leases.holder(("local", "base")), "")
        self.assertFalse(job.running)

    def test_a_cancel_of_a_worker_that_will_not_die_is_not_confirmed(self):
        proc = StubbornProc()
        leases = lm.ModelLeases()
        jobs = tj.TranscriptionJobs(Path(self.tmp.name) / "spool", launcher=lambda *a: proc, leases=leases)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        job = jobs.reserve("local", "base", "auto")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        jobs.start(job)
        jobs.cancel(job.id)
        self.assertFalse(jobs.status(job.id)["settled"])
        self.assertNotEqual(leases.holder(("local", "base")), "")


class TestAChildAlwaysHasAnOwner(unittest.TestCase):
    class NoThreads:
        """``threading.Thread`` whose ``start`` fails, as it does when the process is out of threads."""

        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    def test_a_download_whose_waiter_cannot_start_is_stopped_and_released(self):
        registry = fakes.registered()
        registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        leases = lm.ModelLeases()
        proc = StubbornProc()
        proc.obeys = True
        jobs = mj.ModelJobs(lambda model_id: proc, leases=leases)
        with mock.patch.object(mj.threading, "Thread", self.NoThreads):
            outcome = jobs.start(lm.get_model("fake-1"))
        self.assertEqual(outcome, "failed")
        self.assertIsNotNone(proc.code, "the child was stopped and reaped")
        self.assertEqual(leases.holder(("local", "fake-1")), "", "ownership was released")
        self.assertEqual(jobs.status()["state"], "error")
        self.assertIsNone(jobs.active_model())

    def test_a_job_whose_reader_cannot_start_ends_its_worker_and_fails(self):
        proc = StubbornProc()
        proc.obeys = True
        leases = lm.ModelLeases()
        with tempfile.TemporaryDirectory() as tmp:
            jobs = tj.TranscriptionJobs(Path(tmp) / "spool", launcher=lambda *a: proc, leases=leases)
            self.addCleanup(jobs.shutdown)
            job = jobs.reserve("local", "base", "auto")
            job.path.write_bytes(b"x")
            jobs.writer_done(job)
            with mock.patch.object(tj.threading, "Thread", self.NoThreads):
                self.assertFalse(jobs.start(job))
            self.assertIsNotNone(proc.code, "the worker was ended")
            status = jobs.status(job.id)
            self.assertEqual((status["state"], status["error"], status["settled"]), ("error", "failed", True))
            self.assertEqual(leases.holder(("local", "base")), "")
            self.assertIsNotNone(jobs.reserve("local", "base", "auto"), "the slot is free again")


# ---------------------------------------------------------------------------------------------------------
# 10  An unexpected failure keeps what finished
# ---------------------------------------------------------------------------------------------------------
class TestUnexpectedFailureKeepsFinishedParts(unittest.TestCase):
    def test_a_surprise_after_a_finished_part_carries_that_part(self):
        calls = []

        def adapter(call):
            calls.append(call)
            if len(calls) == 2:
                raise ValueError("the provider answered something odd")
            return _word_result("first part")

        engine = _engine(adapter)
        env = se.merge_env({"GROQ_API_KEY": KEY})
        with self.assertRaises(EngineError) as raised:
            se.run_engine(engine, "", _tone(25), "auto", env, lambda *a, **k: None, approved="https://api.groq.com")
        error = raised.exception
        self.assertEqual(error.code, "failed")
        self.assertIsNotNone(error.partial)
        self.assertIn("first part", error.partial.plain_text)
        self.assertNotIn("odd", str(error), "the provider's words are never kept")

    def test_a_surprise_in_the_first_part_is_not_an_engine_error_with_a_partial(self):
        engine = _engine(lambda call: (_ for _ in ()).throw(ValueError("x")))
        env = se.merge_env({"GROQ_API_KEY": KEY})
        with self.assertRaises(Exception) as raised:
            se.run_engine(engine, "", _tone(1), "auto", env, lambda *a, **k: None, approved="https://api.groq.com")
        self.assertIsNone(getattr(raised.exception, "partial", None))

    def test_the_worker_sends_the_finished_cues_with_the_error(self):
        calls = []

        def adapter(call):
            calls.append(call)
            if len(calls) == 2:
                raise ValueError("odd")
            return _word_result("first part")

        engine = _engine(adapter)
        out = io.StringIO()
        line = json.dumps({"input": "x", "engine": "groq", "language": "auto", "destination": "https://api.groq.com"})
        with mock.patch.object(ft.speech_engines, "ENGINES", (se.LOCAL, engine)), \
                mock.patch.object(ft, "decode_audio", return_value=ft.Decoded(_tone(25), False)), \
                mock.patch.object(ft.speech_engines, "read_env", return_value=se.merge_env({"GROQ_API_KEY": KEY})), \
                mock.patch.object(ft.threading, "Thread"), mock.patch.object(ft.sys, "stdout", out):
            code = ft.main([], stdin=io.BytesIO(line.encode() + b"\n"))
        events = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual(code, 1)
        error = events[-1]
        self.assertEqual((error["event"], error["code"]), ("error", "failed"))
        self.assertTrue(error.get("partial_cues"), error)


if __name__ == "__main__":
    unittest.main()
