"""Engines review round 3: nine findings in three classes that had each come back a third time.

The old premise of each class was replaced by one choke point, and these tests exercise the choke point:

A  destination   ``speech_engines.guarded_client`` is the only HTTP any cloud request uses: no redirects, one origin
B  ownership     ``supervised_child.SupervisedChild`` owns every child; only its ``on_exit_observed`` releases
C  word coverage ``subtitles.build_cues`` uses a segment's words only when they spell its text exactly
D/E  see the end of the file (an unreadable folder is not "deleted"; the result screen's cleanup line is in the page tests)
"""

from __future__ import annotations

import io
import os
import re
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

import local_models as lm
import model_jobs as mj
import speech_engines as se
import subtitles
import supervised_child as sc
import transcription_jobs as tj
from subtitles import (EngineError, Segment, TranscribeResult, Word, build_cues, merge_results, spells,
                       usable_words)
from tests import speech_fakes as fakes
from tests.test_engines_round2 import StubbornProc, _wait
from tests.test_local_models import FW
from tests.test_speech_engines import KEY, _tone

EVIL = "http://evil.example/steal"


def _redirecting(location=EVIL, status=302):
    """A transport whose every answer is a redirect, and the list of requests it was given."""
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, headers={"location": location})

    return httpx.MockTransport(handler), seen


class _Network(unittest.TestCase):
    def use_transport(self, transport):
        patcher = mock.patch.object(se, "_transport", lambda: transport)
        patcher.start()
        self.addCleanup(patcher.stop)
        se._GUARDED.clear()
        se._GEMINI_CLIENTS.clear()
        self.addCleanup(se._GUARDED.clear)
        self.addCleanup(se._GEMINI_CLIENTS.clear)


# ---------------------------------------------------------------------------------------------------------
# A  One guarded transport for every cloud request (findings 1)
# ---------------------------------------------------------------------------------------------------------
class TestEveryCloudRequestIsGuarded(_Network):
    ENGINES = (("groq", se.GROQ), ("openrouter", se.OPENROUTER), ("gemini", se.GEMINI))

    def run_engine(self, engine):
        env = se.merge_env({engine.key_setting: KEY})
        approved = se.destination(engine, env)[0]
        with self.assertRaises(EngineError) as raised:
            se.run_engine(engine, "", _tone(2), "auto", env, lambda *a, **k: None, approved=approved)
        return raised.exception, approved

    def test_a_redirect_from_the_approved_host_is_an_error_and_nothing_goes_to_its_target(self):
        for name, engine in self.ENGINES:
            with self.subTest(engine=name):
                transport, seen = _redirecting()
                self.use_transport(transport)
                error, approved = self.run_engine(engine)
                self.assertEqual(error.code, "redirected")
                self.assertEqual(len(seen), 1, "the one request to the approved host, and no second hop")
                self.assertTrue(str(seen[0].url).startswith(approved + "/"), seen[0].url)
                self.assertFalse([r for r in seen if r.url.host == "evil.example"])

    def test_every_kind_of_redirect_status_is_refused(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                transport, seen = _redirecting(status=status)
                self.use_transport(transport)
                error, _ = self.run_engine(se.GROQ)
                self.assertEqual((error.code, len(seen)), ("redirected", 1))

    def test_a_redirect_to_another_https_origin_is_refused_too(self):
        transport, seen = _redirecting("https://other.example/v1/audio")
        self.use_transport(transport)
        self.assertEqual(self.run_engine(se.OPENROUTER)[0].code, "redirected")
        self.assertEqual(len(seen), 1)

    def test_the_guard_refuses_a_request_to_any_origin_but_the_approved_one_before_sending_it(self):
        transport, seen = _redirecting()
        self.use_transport(transport)
        client = se.guarded_client("https://api.example.com")
        for url in ("https://api.example.com.evil.example/x", "https://other.example/x", "http://api.example.com/x",
                    "https://api.example.com:8443/x"):
            with self.subTest(url=url), self.assertRaises(se.DestinationRefused) as raised:
                client.post(url, content=b"audio")
            self.assertEqual(raised.exception.code, "destination_changed")
        self.assertEqual(seen, [], "nothing reached the transport")

    def test_an_http_origin_is_never_approved_even_when_the_caller_asks_for_it(self):
        transport, seen = _redirecting()
        self.use_transport(transport)
        with self.assertRaises(se.DestinationRefused):
            se.guarded_client("http://api.example.com").post("http://api.example.com/x", content=b"audio")
        self.assertEqual(seen, [])

    def test_the_key_never_reaches_a_redirect_target(self):
        transport, seen = _redirecting()
        self.use_transport(transport)
        self.run_engine(se.GROQ)
        self.assertEqual({r.url.host for r in seen}, {"api.groq.com"})

    def test_the_gemini_sdk_client_uses_the_guarded_client(self):
        self.use_transport(httpx.MockTransport(lambda request: httpx.Response(200, json={})))
        client = se._gemini_client("k", "https://generativelanguage.googleapis.com", "https://generativelanguage.googleapis.com")
        self.assertIs(client._api_client._httpx_client, se.guarded_client("https://generativelanguage.googleapis.com"))
        self.assertFalse(client._api_client._httpx_client.follow_redirects)

    def test_an_answer_that_is_not_a_redirect_still_works_through_the_guard(self):
        body = {"text": "Hello world", "language": "en", "segments": [], "words": []}
        self.use_transport(httpx.MockTransport(lambda request: httpx.Response(200, json=body)))
        result = se.run_engine(se.GROQ, "", _tone(2), "auto", se.merge_env({"GROQ_API_KEY": KEY}),
                               lambda *a, **k: None, approved="https://api.groq.com")
        self.assertEqual(result.plain_text, "Hello world")

    def test_no_adapter_reaches_the_network_except_through_the_guard(self):
        """The class check: speech_engines names no other HTTP client or sender."""
        source = Path(se.__file__).read_text(encoding="utf-8")
        for forbidden in ("shared_httpx_client", "shared_requests_session", "requests.", "urllib.request",
                          "httpx.post", "httpx.get", "httpx.request", "follow_redirects=True"):
            self.assertNotIn(forbidden, source, forbidden)
        self.assertEqual(len(re.findall(r"httpx\.Client\(", source)), 1, "one client factory")


# ---------------------------------------------------------------------------------------------------------
# B  One supervised child (findings 3 (server side), 6, 7)
# ---------------------------------------------------------------------------------------------------------
class BlockedOutputProc(StubbornProc):
    """A child whose output pipe stays open (nothing writes or closes it) and that ignores terminate and kill
    until ``die``: the reader of its output can never finish."""

    def __init__(self):
        super().__init__()
        read, self._write = os.pipe()
        self.stdout = os.fdopen(read, "rb")

    def release_output(self):
        try:
            os.close(self._write)
        except OSError:
            pass
        time.sleep(0.05)  # the pump sees end of file
        try:
            self.stdout.close()
        except (OSError, ValueError):
            pass


class NoThreads:
    def __init__(self, *a, **k):
        pass

    def start(self):
        raise RuntimeError("can't start new thread")


class TestSupervisedChild(unittest.TestCase):
    def setUp(self):
        for name, value in (("STOP_RETRY_S", 0.02), ("STOP_WAIT_S", 0.02), ("PUMP_JOIN_S", 0.1)):
            patcher = mock.patch.object(sc, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_exit_is_released_exactly_once_however_many_callers_poll(self):
        proc = StubbornProc()
        calls = []
        child = sc.SupervisedChild(proc, lambda c: calls.append(1) or time.sleep(0.05))
        child.start()
        proc.die()
        threads = [threading.Thread(target=child.poll) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertTrue(child.wait_observed(2))
        time.sleep(0.1)
        self.assertEqual(calls, [1])

    def test_a_poll_alone_sees_the_exit_when_no_thread_could_start(self):
        proc = StubbornProc()
        proc.obeys = True
        calls = []
        child = sc.SupervisedChild(proc, lambda c: calls.append("released"))
        with mock.patch.object(sc.threading, "Thread", NoThreads):
            self.assertFalse(child.start(), "it says a thread did not start")
        self.assertIsNotNone(proc.poll(), "and it ended the child, which nothing would watch")
        self.assertEqual(calls, [], "released only when the exit is seen, and nobody has looked yet")
        self.assertTrue(child.poll())
        self.assertEqual(calls, ["released"])

    def test_a_stop_is_retried_by_the_timer_while_the_childs_output_stays_open(self):
        proc = BlockedOutputProc()
        self.addCleanup(proc.release_output)
        child = sc.SupervisedChild(proc, lambda c: None, on_line=lambda raw: None, stop_when_output_ends=True)
        child.start()
        child.stop(wait=False)
        self.assertTrue(_wait(lambda: proc.killed >= 3), "terminate, then kill again and again, with stdout still open")
        proc.die()
        self.assertTrue(child.wait_observed(5), "and the exit is seen although the output never ended")

    def test_a_poll_retries_the_stop_with_no_observer_thread(self):
        proc = StubbornProc()
        child = sc.SupervisedChild(proc, lambda c: None)  # never started: no thread at all
        child.stop(wait=False)
        for _ in range(3):
            time.sleep(0.03)
            child.poll()
        self.assertGreaterEqual(proc.killed, 2)

    def test_every_line_the_child_wrote_is_applied_before_the_owner_is_told(self):
        lines, order = [], []
        proc = StubbornProc(b"one\ntwo\nthree\n")
        proc.obeys = True
        child = sc.SupervisedChild(proc, lambda c: order.append(("exit", list(lines))), on_line=lines.append)
        child.start()
        proc.die()
        self.assertTrue(child.wait_observed(5))
        self.assertEqual(order, [("exit", [b"one\n", b"two\n", b"three\n"])])

    def test_poll_does_not_retry_kill_while_a_blocking_stop_is_in_flight(self):
        proc = StubbornProc()
        child = sc.SupervisedChild(proc, lambda c: None)
        entered, release = threading.Event(), threading.Event()

        def slow_stop(p):
            entered.set()
            release.wait(5)
            return False

        with mock.patch.object(sc, "stop_process", slow_stop):
            stopper = threading.Thread(target=child.stop, daemon=True)
            stopper.start()
            self.assertTrue(entered.wait(2))
            child.poll()
            time.sleep(0.05)  # past STOP_RETRY_S while stop_process is still running
            child.poll()
            self.assertEqual((proc.terminated, proc.killed), (0, 0),
                             "poll must not bypass an active stop_process with a premature kill")
            release.set()
            stopper.join(2)
        time.sleep(0.05)
        child.poll()
        self.assertEqual(proc.killed, 1, "once stop_process returns, retries resume if still alive")


class TestAJobKeepsItsWorkerUntilTheExitIsSeen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name, value in (("STOP_RETRY_S", 0.02), ("STOP_WAIT_S", 0.02), ("PUMP_JOIN_S", 0.1)):
            patcher = mock.patch.object(sc, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def jobs(self, launcher):
        leases = lm.ModelLeases()
        jobs = tj.TranscriptionJobs(Path(self.tmp.name) / "spool", launcher=launcher, leases=leases)
        return jobs, leases

    def uploaded(self, jobs):
        job = jobs.reserve("local", "base", "auto")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        return job

    def test_a_failed_job_line_does_not_release_a_worker_that_is_still_running(self):
        proc = StubbornProc()

        def launcher(*args):
            raise tj.ChildStartError(proc)

        jobs, leases = self.jobs(launcher)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        job = self.uploaded(jobs)
        self.assertFalse(jobs.start(job))
        status = jobs.status(job.id)
        self.assertEqual((status["state"], status["error"], status["settled"]), ("error", "failed", False))
        self.assertTrue(job.running, "the child is still owned")
        self.assertEqual(leases.holder(("local", "base")), "job:" + job.id, "and so is its model")
        self.assertIsNone(jobs.reserve("local", "base", "auto"), "and its slot")
        self.assertTrue(job.folder.exists(), "and its folder")
        self.assertTrue(_wait(lambda: proc.killed >= 2), "it keeps trying to end it")
        proc.die()
        self.assertTrue(_wait(lambda: jobs.status(job.id)["settled"]))
        self.assertEqual(leases.holder(("local", "base")), "")
        self.assertFalse(job.folder.exists())
        self.assertIsNotNone(jobs.reserve("local", "base", "auto"))

    def test_a_worker_whose_threads_cannot_start_stays_owned_until_a_status_poll_sees_it_gone(self):
        proc = StubbornProc()
        jobs, leases = self.jobs(lambda *a: proc)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        job = self.uploaded(jobs)
        with mock.patch.object(sc.threading, "Thread", NoThreads):
            self.assertFalse(jobs.start(job))
        self.assertEqual(jobs.status(job.id)["settled"], False, "the worker ignored terminate")
        self.assertEqual(leases.holder(("local", "base")), "job:" + job.id)
        proc.die()  # no thread is watching: only the next poll can see it
        self.assertTrue(jobs.status(job.id)["settled"], "the status poll itself observed the exit")
        self.assertEqual(leases.holder(("local", "base")), "")
        self.assertEqual(jobs.status(job.id)["state"], "error")

    def test_cancel_keeps_retrying_while_the_workers_output_stays_open(self):
        proc = BlockedOutputProc()
        self.addCleanup(proc.release_output)
        jobs, leases = self.jobs(lambda *a: proc)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        job = self.uploaded(jobs)
        jobs.start(job)
        jobs.cancel(job.id)
        self.assertTrue(_wait(lambda: proc.killed >= 3), "the retries do not wait for stdout")
        self.assertFalse(jobs.status(job.id)["settled"])
        self.assertEqual(leases.holder(("local", "base")), "job:" + job.id)
        proc.die()
        self.assertTrue(_wait(lambda: jobs.status(job.id)["settled"], 5), "settled by the exit, not by the output")
        self.assertEqual(leases.holder(("local", "base")), "")

    def test_a_worker_that_closes_its_output_but_will_not_exit_is_still_ended(self):
        proc = StubbornProc(b'{"event": "done", "language": "en", "duration": 1, "cues": []}\n')
        jobs, leases = self.jobs(lambda *a: proc)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        job = self.uploaded(jobs)
        jobs.start(job)
        self.assertTrue(_wait(lambda: proc.killed >= 2))
        proc.die()
        self.assertTrue(_wait(lambda: jobs.status(job.id)["state"] == "done"))


class TestADownloadKeepsItsChildUntilTheExitIsSeen(unittest.TestCase):
    def setUp(self):
        registry = fakes.registered()
        registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        for name, value in (("STOP_RETRY_S", 0.02), ("STOP_WAIT_S", 0.02)):
            patcher = mock.patch.object(sc, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.model = lm.get_model("fake-1")

    def test_a_download_whose_waiter_cannot_start_stays_owned_until_the_exit_is_seen(self):
        leases = lm.ModelLeases()
        proc = StubbornProc()
        jobs = mj.ModelJobs(lambda model_id: proc, leases=leases)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        with mock.patch.object(sc.threading, "Thread", NoThreads):
            self.assertEqual(jobs.start(self.model), "failed")
        self.assertIsNone(proc.code, "the child ignored terminate and kill")
        self.assertNotEqual(leases.holder(("local", "fake-1")), "", "so the model is still owned")
        self.assertEqual(jobs.start(lm.get_model("fake-2")), "stopping", "and so is the single download slot")
        proc.die()
        self.assertEqual(jobs.status()["state"], "error", "the next poll saw the exit")
        self.assertEqual(jobs.status()["error"], "failed")
        self.assertEqual(leases.holder(("local", "fake-1")), "")
        self.assertEqual(jobs.start(self.model), "started", "the slot is free once the exit was seen")

    def test_a_cancelled_download_that_ignores_terminate_keeps_its_model_and_is_retried(self):
        leases = lm.ModelLeases()
        proc = StubbornProc()
        jobs = mj.ModelJobs(lambda model_id: proc, leases=leases)
        self.addCleanup(lambda: (setattr(proc, "obeys", True), proc.die(), jobs.shutdown()))
        self.assertEqual(jobs.start(self.model), "started")
        jobs.cancel()
        self.assertTrue(_wait(lambda: proc.killed >= 3), "the retries run on the timer")
        self.assertNotEqual(leases.holder(("local", "fake-1")), "")
        proc.die()
        self.assertTrue(_wait(lambda: leases.holder(("local", "fake-1")) == ""))
        self.assertEqual(jobs.status()["state"], "idle")


# ---------------------------------------------------------------------------------------------------------
# C  One word rule, in build_cues, for every engine (findings 4, 5)
# ---------------------------------------------------------------------------------------------------------
def _words(*items):
    return tuple(Word(i * 0.5, i * 0.5 + 0.4, text) for i, text in enumerate(items))


def _cue_text(*segments):
    return " ".join(c.text for c in build_cues(list(segments)))


class TestWordsTimeASegmentOnlyWhenTheySpellIt(unittest.TestCase):
    def test_an_incomplete_word_list_never_costs_speech(self):
        segment = Segment(0.0, 3.0, " we cannot send it", _words(" we", " send", " it"))
        self.assertEqual(_cue_text(segment), "we cannot send it")

    def test_a_symbol_or_a_number_the_words_leave_out_is_not_lost(self):
        segment = Segment(0.0, 3.0, " The charge is $10.50.", _words(" The", " charge", " is", " 1050"))
        self.assertEqual(_cue_text(segment), "The charge is $10.50.")

    def test_words_that_differ_only_in_punctuation_or_case_do_not_pass(self):
        for text, words in (("Hello, World!", (" hello", " world")), ("Dr. Smith", (" Dr", " Smith")),
                            ("50% off", (" 50", " off")), ("don't", (" dont",))):
            with self.subTest(text=text):
                self.assertFalse(spells(text, _words(*words)))
                self.assertEqual(usable_words(Segment(0, 1, text, _words(*words))), ())

    def test_words_that_spell_it_exactly_are_used_and_white_space_does_not_matter(self):
        segment = Segment(0.0, 3.0, " The charge is $10.50.", _words(" The", "  charge", " is", " $10.50."))
        self.assertEqual(len(usable_words(segment)), 4)
        self.assertEqual(_cue_text(segment), "The charge is $10.50.")
        self.assertTrue(spells("a b", _words("a", "b")))
        self.assertTrue(spells("é", _words("é")), "composed and decomposed forms are one letter")

    def test_a_segment_with_no_text_of_its_own_is_its_words(self):
        self.assertEqual(len(usable_words(Segment(0, 1, "", _words(" hi", " there")))), 2)

    def test_the_fallback_keeps_the_segments_own_timing(self):
        segment = Segment(10.0, 14.0, " we cannot send it", _words(" we", " send"))
        cues = build_cues([segment])
        self.assertEqual((cues[0].start_ms, cues[-1].end_ms), (10000, 14000))

    def test_the_timing_label_is_honest_when_no_segment_has_usable_words(self):
        merged = merge_results([(0.0, TranscribeResult([Segment(0, 2, " one two", _words(" one"))], "one two", "word"))])
        self.assertEqual(merged.timing, "segment")
        good = merge_results([(0.0, TranscribeResult([Segment(0, 2, " one two", _words(" one", " two"))], "one two", "word"))])
        self.assertEqual(good.timing, "word")

    def test_the_local_family_goes_through_the_same_rule(self):
        words = [SimpleNamespace(start=0.0, end=0.3, word=" we"), SimpleNamespace(start=1.0, end=1.3, word=" send")]
        seg = SimpleNamespace(start=0.0, end=2.0, text=" we cannot send it", words=words, no_speech_prob=0.0,
                              avg_logprob=-0.1)
        model = SimpleNamespace(transcribe=lambda *a, **k: (iter([seg]), SimpleNamespace(language="en")))
        with mock.patch.object(FW, "model_factory", mock.Mock(return_value=model)), \
                mock.patch("transcriber.whisper_weights_cached", return_value=True):
            result = se.run_engine(se.LOCAL, "base", np.zeros(32000, dtype=np.float32), "auto", {},
                                   lambda *a, **k: None)
        self.assertEqual(result.timing, "segment")
        self.assertEqual(_cue_text(*result.segments), "we cannot send it")

    def test_every_cloud_parser_goes_through_the_same_rule(self):
        groq = se._verbose_json_result(
            {"text": "The charge is $10.50.", "segments": [{"start": 0, "end": 2, "text": " The charge is $10.50."}],
             "words": [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3}
                       for i, w in enumerate(["The", "charge", "is", "1050"])]}, 10.0, "")
        self.assertEqual(_cue_text(*groq.segments), "The charge is $10.50.")
        response = SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(
            audio_transcription=SimpleNamespace(
                text="we cannot send it", start_offset=None, end_offset=None,
                words=[SimpleNamespace(word=w, start_offset="%ss" % (i * 0.5), end_offset="%ss" % (i * 0.5 + 0.3))
                       for i, w in enumerate(["we", "send", "it"])]))]))])
        gemini = se._gemini_result(response, 10.0, "")
        self.assertEqual(_cue_text(*gemini.segments), "we cannot send it")

    def test_no_adapter_has_its_own_coverage_test(self):
        source = Path(se.__file__).read_text(encoding="utf-8")
        self.assertNotIn("words_cover", source)
        self.assertNotIn("_letters", Path(sys.modules["subtitles"].__file__).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------------------------------------
# D  An unreadable model folder is not a deleted one (finding 8)
# ---------------------------------------------------------------------------------------------------------
class TestAnUnreadableFolderIsNotDeleted(unittest.TestCase):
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
        self.folder = Path(FW._repo_folder(self.tiny.spec))

    def refuse_access(self):
        real = os.lstat

        def lstat(path, *args, **kwargs):
            if os.path.abspath(str(path)) == str(self.folder):
                raise PermissionError(13, "denied")
            return real(path, *args, **kwargs)

        return mock.patch("os.lstat", lstat)

    def test_absent_and_inaccessible_are_different_answers(self):
        self.assertFalse(lm._present(self.folder))
        self.folder.mkdir()
        self.assertTrue(lm._present(self.folder))
        with self.refuse_access(), self.assertRaises(PermissionError):
            lm._present(self.folder)

    def test_the_read_back_of_a_folder_that_cannot_be_examined_raises_and_does_not_say_clean(self):
        with self.refuse_access(), self.assertRaises(OSError):
            FW._files_remain(self.folder)

    def test_a_delete_that_cannot_examine_the_folder_fails_closed(self):
        with mock.patch("huggingface_hub.scan_cache_dir", side_effect=ValueError("corrupt")), self.refuse_access():
            with self.assertRaises(lm.ModelDeleteRefused):
                FW.delete(self.tiny)
        with self.blind(), self.refuse_access():
            with self.assertRaises(lm.ModelDeleteRefused):
                FW.delete(self.tiny)

    def blind(self):
        from huggingface_hub import scan_cache_dir as real
        import dataclasses

        return mock.patch("huggingface_hub.scan_cache_dir",
                          side_effect=lambda *a, **k: dataclasses.replace(real(*a, **k), repos=frozenset()))

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX permissions")
    def test_a_real_folder_behind_a_directory_that_cannot_be_entered_is_not_reported_deleted(self):
        parent = Path(self.cache)
        self.folder.mkdir()
        (self.folder / "blob").write_bytes(b"x")
        os.chmod(parent, 0)
        self.addCleanup(os.chmod, parent, 0o700)
        with self.assertRaises(OSError):
            FW._files_remain(self.folder)
        with self.assertRaises(Exception):
            FW.delete(self.tiny)
        os.chmod(parent, 0o700)
        self.assertTrue((self.folder / "blob").exists())

    def test_an_absent_folder_is_still_a_quiet_delete(self):
        FW.delete(self.tiny)


if __name__ == "__main__":
    unittest.main()


class TestProviderWordsAreMatchedToSegmentsByText(unittest.TestCase):
    """Groq and OpenRouter send one flat word list; a boundary word often carries a time inside the previous
    segment. Matching by time cost both segments their word timing (measured live: 4 of 23 Groq segments)."""

    def payload(self):
        return {"text": "Windows is free. No account is needed.", "language": "en",
                "segments": [{"start": 0.0, "end": 2.0, "text": " Windows is free."},
                             {"start": 2.0, "end": 4.0, "text": " No account is needed."}],
                # "No" is timed inside the first segment, as Groq does at boundaries.
                "words": [{"start": 0.0, "end": 0.5, "word": "Windows"}, {"start": 0.5, "end": 0.8, "word": "is"},
                          {"start": 0.8, "end": 1.6, "word": "free."}, {"start": 1.7, "end": 1.95, "word": "No"},
                          {"start": 2.1, "end": 2.6, "word": "account"}, {"start": 2.6, "end": 2.8, "word": "is"},
                          {"start": 2.8, "end": 3.5, "word": "needed."}]}

    def test_a_boundary_word_timed_in_the_previous_segment_still_times_its_own_segment(self):
        result = se._verbose_json_result(self.payload(), 4.0, "en")
        self.assertEqual([len(s.words) for s in result.segments], [3, 4])
        self.assertTrue(all(subtitles.usable_words(s) for s in result.segments))
        self.assertEqual(result.timing, "word")

    def test_a_segment_whose_words_cannot_be_found_does_not_spoil_the_next(self):
        payload = self.payload()
        payload["segments"][0]["text"] = " Windows is very free."  # words do not spell this one
        payload["text"] = "Windows is very free. No account is needed."
        result = se._verbose_json_result(payload, 4.0, "en")
        self.assertEqual(result.segments[0].words, ())
        self.assertEqual(len(result.segments[1].words), 4)
        cues_text = " ".join(c.text for c in subtitles.build_cues(result.segments))
        self.assertIn("very free.", cues_text, "the text always comes from the segment")

    def test_symbols_stay_in_the_text_when_the_words_drop_them(self):
        payload = {"text": "The charge is $10.50.", "language": "en",
                   "segments": [{"start": 0.0, "end": 2.0, "text": " The charge is $10.50."}],
                   "words": [{"start": 0.0, "end": 0.3, "word": "The"}, {"start": 0.3, "end": 0.7, "word": "charge"},
                             {"start": 0.7, "end": 0.9, "word": "is"}, {"start": 0.9, "end": 2.0, "word": "10.50"}]}
        result = se._verbose_json_result(payload, 2.0, "en")
        self.assertIn("$10.50.", " ".join(c.text for c in subtitles.build_cues(result.segments)))
