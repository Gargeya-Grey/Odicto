"""The setup page's file transcription slot: ownership of each upload folder, the worker, cleanup."""

from __future__ import annotations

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
from unittest import mock

import supervised_child as sc
import transcription_jobs as tj
from local_models import ModelLeases


def _script_launcher(*events, sleep_s: float = 0.0, exit_code: int = 0):
    lines = "".join(json.dumps(e) + "\n" for e in events)
    code = ("import sys, time\nsys.stdout.write(%r)\nsys.stdout.flush()\ntime.sleep(%r)\nsys.exit(%d)\n"
            % (lines, sleep_s, exit_code))
    started = []

    def launch(path, engine, model, language, destination=""):
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        started.append((proc, Path(path), engine, model, language))
        return proc

    launch.started = started
    return launch


def _wait(predicate, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


DONE = {"event": "done", "language": "en", "duration": 2.5,
        "cues": [{"start_ms": 0, "end_ms": 1200, "text": "Hello there."}]}
UPLOAD_ID = "0123456789abcdef0123456789abcdef"


class TestTranscriptionJobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.spool = Path(self.tmp.name) / "spool"

    def _jobs(self, launcher):
        jobs = tj.TranscriptionJobs(self.spool, launcher=launcher)
        self.addCleanup(jobs.shutdown)
        return jobs

    def _uploaded(self, jobs, model="base", language="auto", upload_id=""):
        job = jobs.reserve("local", model, language, upload_id)
        job.path.write_bytes(b"audio bytes")
        jobs.writer_done(job)
        return job

    def _state(self, jobs, job):
        return jobs.status(job.id)["state"]

    def test_a_finished_job_returns_cues_and_files_after_its_upload_is_gone(self):
        launcher = _script_launcher({"event": "stage", "stage": "transcribing", "progress": 0.5}, DONE)
        jobs = self._jobs(launcher)
        job = self._uploaded(jobs, "small", "hi")
        self.assertTrue(jobs.start(job))
        self.assertTrue(_wait(lambda: self._state(jobs, job) == "done"))
        self.assertFalse(job.folder.exists(), "done is published only after the folder is deleted")
        status = jobs.status(job.id)
        self.assertEqual(status["cues"], DONE["cues"])
        self.assertFalse(status["cleanup_pending"])
        self.assertIn("00:00:00,000 --> 00:00:01,200", status["files"]["srt"])
        self.assertTrue(status["files"]["vtt"].startswith("WEBVTT"))
        self.assertEqual(status["files"]["txt"], "Hello there.\n")
        self.assertEqual(launcher.started[0][2:], ("local", "small", "hi"))

    def test_the_worker_command_line_does_not_carry_the_job_id(self):
        launcher = _script_launcher(DONE)
        jobs = self._jobs(launcher)
        job = self._uploaded(jobs)
        jobs.start(job)
        self.assertNotIn(job.id, str(launcher.started[0][1]))

    def test_only_one_job_runs_at_a_time(self):
        jobs = self._jobs(_script_launcher(DONE, sleep_s=30))
        job = jobs.reserve("local", "base", "auto")
        self.assertIsNone(jobs.reserve("local", "base", "auto"), "busy while uploading")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        jobs.start(job)
        self.assertIsNone(jobs.reserve("local", "base", "auto"), "busy while the worker runs")
        jobs.cancel(job.id)
        self.assertIsNotNone(jobs.reserve("local", "base", "auto"), "free after a cancel")

    def test_a_cancelled_job_holds_its_slot_and_its_model_until_the_worker_has_exited(self):
        leases = ModelLeases()
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(DONE, sleep_s=30), leases=leases)
        self.addCleanup(jobs.shutdown)
        job = self._uploaded(jobs, "base")
        jobs.start(job)
        gate = threading.Event()
        real_stop = sc.stop_process

        def slow_stop(proc):
            gate.wait(10)
            return real_stop(proc)

        with mock.patch.object(sc, "stop_process", slow_stop):
            canceller = threading.Thread(target=jobs.cancel, args=(job.id,), daemon=True)
            canceller.start()
            self.assertTrue(_wait(lambda: self._state(jobs, job) == "cancelled"))
            self.assertEqual(jobs.active_target(), ("local", "base"), "the worker is still alive")
            self.assertEqual(leases.holder(("local", "base")), "job:" + job.id)
            self.assertIsNone(jobs.reserve("local", "tiny", "auto"), "no second worker starts beside it")
            with self.assertRaises(tj.ModelInUse):
                tj.TranscriptionJobs(self.spool, launcher=jobs._launcher, leases=leases).reserve(
                    "local", "base", "auto")
            gate.set()
            canceller.join(15)
        self.assertIsNone(jobs.active_target())
        self.assertEqual(leases.holder(("local", "base")), "")
        self.assertIsNotNone(jobs.reserve("local", "base", "auto"), "free once the worker is gone")

    def test_a_model_another_owner_holds_cannot_be_reserved_and_the_slot_stays_free(self):
        leases = ModelLeases()
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(DONE), leases=leases)
        self.addCleanup(jobs.shutdown)
        self.assertTrue(leases.acquire(("local", "base"), "download"))
        with self.assertRaises(tj.ModelInUse):
            jobs.reserve("local", "base", "auto")
        self.assertIsNotNone(jobs.reserve("local", "tiny", "auto"), "a refused model does not take the slot")

    def test_a_job_gives_its_model_back_when_it_finishes_fails_or_never_gets_a_folder(self):
        leases = ModelLeases()
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(DONE), leases=leases)
        self.addCleanup(jobs.shutdown)
        job = self._uploaded(jobs, "base")
        self.assertEqual(leases.holder(("local", "base")), "job:" + job.id, "held from reservation")
        jobs.start(job)
        self.assertTrue(_wait(lambda: self._state(jobs, job) == "done"))
        self.assertEqual(leases.holder(("local", "base")), "")
        broken = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(DONE), leases=leases,
                                      make_private=mock.Mock(side_effect=OSError("full")))
        with self.assertRaises(OSError):
            broken.reserve("local", "base", "auto")
        self.assertEqual(leases.holder(("local", "base")), "")
        failing = tj.TranscriptionJobs(self.spool, launcher=mock.Mock(side_effect=OSError("no")), leases=leases)
        self.addCleanup(failing.shutdown)
        job2 = failing.reserve("local", "base", "auto")
        job2.path.write_bytes(b"x")
        failing.writer_done(job2)
        self.assertFalse(failing.start(job2))
        self.assertEqual(leases.holder(("local", "base")), "")

    def test_a_worker_that_dies_without_an_answer_is_an_error(self):
        jobs = self._jobs(_script_launcher(exit_code=1))
        job = self._uploaded(jobs)
        jobs.start(job)
        self.assertTrue(_wait(lambda: self._state(jobs, job) == "error"))
        self.assertEqual(jobs.status(job.id)["error"], "failed")
        self.assertNotIn("cues", jobs.status(job.id))

    def test_error_codes_pass_through_and_unknown_ones_become_failed(self):
        for code, expected in (("too_long", "too_long"), ("<script>", "failed")):
            jobs = self._jobs(_script_launcher({"event": "error", "code": code}, exit_code=1))
            job = self._uploaded(jobs)
            jobs.start(job)
            self.assertTrue(_wait(lambda: self._state(jobs, job) == "error"))
            self.assertEqual(jobs.status(job.id)["error"], expected)

    def test_a_provider_wait_is_shown_with_its_seconds(self):
        jobs = self._jobs(_script_launcher({"event": "stage", "stage": "waiting", "progress": 0.5,
                                            "part": 2, "parts": 4, "retry_in": 21.0}, sleep_s=30))
        job = self._uploaded(jobs)
        jobs.start(job)
        self.assertTrue(_wait(lambda: self._state(jobs, job) == "waiting"))
        status = jobs.status(job.id)
        self.assertEqual((status["retry_in"], status["part"], status["parts"]), (21.0, 2, 4))

    def test_a_partial_result_says_so(self):
        jobs = self._jobs(_script_launcher(dict(DONE, partial=True)))
        job = self._uploaded(jobs)
        jobs.start(job)
        self.assertTrue(_wait(lambda: self._state(jobs, job) == "done"))
        self.assertTrue(jobs.status(job.id)["partial"])

    def test_cancel_stops_the_worker_and_clears_the_upload(self):
        launcher = _script_launcher({"event": "stage", "stage": "transcribing", "progress": 0.1}, sleep_s=60)
        jobs = self._jobs(launcher)
        job = self._uploaded(jobs)
        jobs.start(job)
        self.assertTrue(_wait(lambda: self._state(jobs, job) == "transcribing"))
        started = time.monotonic()
        self.assertTrue(jobs.cancel(job.id))
        self.assertIsNotNone(launcher.started[0][0].poll(), "the worker is gone")
        self.assertLess(time.monotonic() - started, tj.STOP_WAIT_S * 2 + 1)
        self.assertEqual(self._state(jobs, job), "cancelled")
        self.assertTrue(_wait(lambda: not job.folder.exists()))

    def test_a_late_event_after_cancel_changes_nothing(self):
        jobs = self._jobs(_script_launcher(sleep_s=60))
        job = self._uploaded(jobs)
        jobs.start(job)
        jobs.cancel(job.id)
        jobs._apply(job, DONE)
        self.assertEqual(self._state(jobs, job), "cancelled")
        self.assertNotIn("cues", jobs.status(job.id))

    def test_a_failed_upload_frees_the_slot_and_deletes_the_partial_file(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = jobs.reserve("local", "base", "auto")
        job.path.write_bytes(b"part")
        jobs.writer_done(job, "interrupted")
        self.assertFalse(job.folder.exists())
        self.assertEqual(self._state(jobs, job), "error")
        self.assertIsNotNone(jobs.reserve("local", "base", "auto"))

    def test_a_cancelled_upload_replaced_by_a_new_one_still_deletes_its_own_file(self):
        jobs = self._jobs(_script_launcher(DONE))
        first = jobs.reserve("local", "base", "auto")
        first.path.write_bytes(b"first part")
        jobs.cancel(first.id)
        self.assertTrue(first.folder.exists(), "the writer still holds it")
        second = jobs.reserve("local", "base", "auto")
        self.assertIsNotNone(second, "the slot is free once the first is cancelled")
        with first.path.open("ab") as handle:  # the first handler finishes its chunk
            handle.write(b" more")
        jobs.writer_done(first, "cancelled")
        self.assertFalse(first.folder.exists())
        self.assertTrue(second.folder.exists())

    def test_shutdown_during_an_upload_deletes_it_when_the_writer_closes(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = jobs.reserve("local", "base", "auto")
        job.path.write_bytes(b"part")
        jobs.shutdown()
        self.assertTrue(jobs.is_cancelled(job))
        jobs.writer_done(job, "cancelled")
        self.assertFalse(job.folder.exists())

    def test_cancel_before_the_upload_arrives_refuses_it(self):
        jobs = self._jobs(_script_launcher(DONE))
        self.assertEqual(jobs.cancel(upload_id=UPLOAD_ID), "", "remembered, no job yet")
        with self.assertRaises(tj.UploadCancelled):
            jobs.reserve("local", "base", "auto", UPLOAD_ID)
        self.assertIsNotNone(jobs.reserve("local", "base", "auto", UPLOAD_ID), "only once")
        self.assertEqual(list(self.spool.iterdir())[0].parent, self.spool)

    def test_cancel_by_the_pages_upload_id(self):
        jobs = self._jobs(_script_launcher(sleep_s=60))
        job = self._uploaded(jobs, upload_id=UPLOAD_ID)
        jobs.start(job)
        self.assertEqual(jobs.cancel(upload_id=UPLOAD_ID), job.id, "the id comes back with the cancel")
        self.assertEqual(self._state(jobs, job), "cancelled")

    def test_a_malformed_upload_id_never_matches_or_is_remembered(self):
        jobs = self._jobs(_script_launcher(sleep_s=60))
        jobs.reserve("local", "base", "auto", "../../x")
        self.assertIsNone(jobs.cancel(upload_id="../../x"))
        self.assertIsNone(jobs.cancel(upload_id=""))
        self.assertEqual(jobs._early_cancels, {})

    def test_early_cancels_are_bounded(self):
        jobs = self._jobs(_script_launcher(DONE))
        for i in range(tj.EARLY_CANCEL_MAX + 10):
            jobs.cancel(upload_id="%032x" % i)
        self.assertEqual(len(jobs._early_cancels), tj.EARLY_CANCEL_MAX)

    def test_a_failed_delete_is_reported_with_the_result_and_retried(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = self._uploaded(jobs)
        with mock.patch.object(tj.shutil, "rmtree", side_effect=PermissionError("locked by a scanner")), \
                mock.patch.object(tj, "DELETE_PAUSE_S", 0), mock.patch.object(tj.sys, "stderr", io.StringIO()) as err:
            jobs.start(job)
            self.assertTrue(_wait(lambda: job.state == "done"))
            status = jobs.status(job.id)
            self.assertTrue(status["cleanup_pending"], "the page learns it with the result")
            self.assertTrue(job.folder.exists())
        self.assertIn(job.folder.name, err.getvalue())
        self.assertNotIn("audio bytes", err.getvalue())
        self.assertFalse(jobs.status(job.id)["cleanup_pending"], "the next poll deletes it")
        self.assertFalse(job.folder.exists())

    def test_shutdown_stops_the_worker_and_sweeps_unowned_folders_only(self):
        launcher = _script_launcher(sleep_s=60)
        jobs = self._jobs(launcher)
        job = self._uploaded(jobs)
        jobs.start(job)
        stale = self.spool / ("ab" * 12)
        stale.mkdir()
        (stale / "upload").write_bytes(b"left by a crash")
        keep = self.spool / "notes.txt"
        keep.write_text("not ours")
        jobs.shutdown()
        self.assertIsNotNone(launcher.started[0][0].poll())
        self.assertFalse(stale.exists())
        self.assertFalse(job.folder.exists())
        self.assertTrue(keep.exists())

    def test_a_sweep_never_takes_a_folder_a_job_owns(self):
        jobs = self._jobs(_script_launcher(DONE))
        stop = threading.Event()
        lost = []

        def sweeping():
            while not stop.is_set():
                jobs.sweep()
                time.sleep(0)  # yield, so reserve is not starved of the lock

        sweeper = threading.Thread(target=sweeping)
        sweeper.start()
        try:
            for _ in range(60):
                job = jobs.reserve("local", "base", "auto")
                if not job.folder.exists():
                    lost.append(job.folder)
                jobs.writer_done(job, "interrupted")
        finally:
            stop.set()
            sweeper.join()
        self.assertEqual(lost, [])

    @unittest.skipIf(sys.platform == "win32", "POSIX permission bits")
    def test_each_upload_gets_a_new_private_folder(self):
        jobs = self._jobs(_script_launcher(DONE))
        first = jobs.reserve("local", "base", "auto")
        self.assertEqual(os.stat(first.folder).st_mode & 0o777, 0o700)
        jobs.writer_done(first, "interrupted")
        second = jobs.reserve("local", "base", "auto")
        self.assertNotEqual(first.folder, second.folder)

    def test_the_folder_is_made_by_the_private_folder_maker(self):
        made = []
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(DONE),
                                    make_private=lambda path: (made.append(path), path.mkdir()))
        self.addCleanup(jobs.shutdown)
        job = jobs.reserve("local", "base", "auto")
        self.assertEqual(made, [job.folder])

    def test_a_folder_that_cannot_be_made_is_an_error_not_a_job(self):
        def refuse(path):
            raise OSError(28, "No space left on device")
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(DONE), make_private=refuse)
        with self.assertRaises(OSError):
            jobs.reserve("local", "base", "auto")
        jobs._make_private = lambda path: path.mkdir()
        self.assertIsNotNone(jobs.reserve("local", "base", "auto"), "the slot was never taken")

    def test_nothing_deletes_an_upload_between_its_end_and_its_worker_launch(self):
        launcher = _script_launcher(DONE)
        jobs = self._jobs(launcher)
        job = self._uploaded(jobs)
        jobs.sweep()
        jobs.status("some-other-job")
        jobs.status(job.id)
        self.assertTrue(job.path.exists(), "held from the upload's end to the launch")
        self.assertTrue(jobs.start(job))
        self.assertTrue(launcher.started)

    def test_after_shutdown_no_upload_is_admitted(self):
        jobs = self._jobs(_script_launcher(DONE))
        jobs.shutdown()
        with self.assertRaises(tj.JobsClosed):
            jobs.reserve("local", "base", "auto")

    def test_the_final_shutdown_deletes_an_upload_whose_launch_never_came(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = self._uploaded(jobs)  # its handler died before start
        jobs.shutdown()
        self.assertTrue(job.folder.exists(), "a writer might still hold it")
        jobs.shutdown(final=True)
        self.assertFalse(job.folder.exists())

    def test_a_result_waits_for_its_own_page(self):
        jobs = self._jobs(_script_launcher(DONE))
        first = self._uploaded(jobs)
        jobs.start(first)
        self.assertTrue(_wait(lambda: first.state == "done" and first.cleaned))
        second = jobs.reserve("local", "base", "auto")  # another tab, before the first tab polled
        self.assertIsNotNone(second)
        self.assertEqual(jobs.status(first.id)["state"], "done", "the first tab still gets its subtitles")
        jobs.writer_done(second, "interrupted")
        jobs.reserve("local", "base", "auto")
        self.assertIsNotNone(jobs.status(first.id), "a read whose answer may have been lost is kept")
        jobs.acknowledge(first.id)
        jobs.writer_done(jobs._slot, "interrupted")
        jobs.reserve("local", "base", "auto")
        self.assertIsNone(jobs.status(first.id), "an acknowledged result is dropped later")

    def test_unread_results_are_bounded(self):
        jobs = self._jobs(_script_launcher(DONE))
        for _ in range(tj.RESULT_KEEP_MAX + 4):
            job = jobs.reserve("local", "base", "auto")
            jobs.writer_done(job, "interrupted")
        jobs.reserve("local", "base", "auto")
        self.assertLessEqual(len(jobs._jobs), tj.RESULT_KEEP_MAX + 1)

    def test_status_says_when_a_cancelled_upload_has_settled(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = jobs.reserve("local", "base", "auto")
        jobs.cancel(job.id)
        self.assertFalse(jobs.status(job.id)["settled"], "the writer still holds it")
        jobs.writer_done(job, "cancelled")
        status = jobs.status(job.id)
        self.assertTrue(status["settled"])
        self.assertFalse(status["cleanup_pending"])

    def test_a_delete_in_progress_is_not_reported_as_failed(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = jobs.reserve("local", "base", "auto")
        seen = []
        real_delete = tj._delete

        def slow_delete(folder, tries):
            seen.append((jobs.cleanup_pending(), jobs.status(job.id)["settled"]))
            return real_delete(folder, tries)

        with mock.patch.object(tj, "_delete", slow_delete):
            jobs.writer_done(job, "interrupted")
        self.assertEqual(seen, [(False, False)], "mid-delete: not failed, not settled yet")
        self.assertEqual((jobs.cleanup_pending(), jobs.status(job.id)["settled"]), (False, True))

    def test_a_crash_leftover_that_cannot_be_deleted_is_reported_and_retried(self):
        jobs = self._jobs(_script_launcher(DONE))
        self.spool.mkdir(parents=True)
        orphan = self.spool / ("cd" * 12)
        orphan.mkdir()
        (orphan / "upload").write_bytes(b"left by a crash")
        job = self._uploaded(jobs)
        with mock.patch.object(tj.shutil, "rmtree", side_effect=PermissionError("locked")):
            jobs.sweep()
            self.assertTrue(orphan.exists())
            self.assertTrue(jobs.status(job.id)["cleanup_pending"], "the page hears about it while it fails")
        self.assertFalse(jobs.status(job.id)["cleanup_pending"], "the next poll retried it")
        self.assertFalse(orphan.exists())

    def test_status_needs_the_right_job_id(self):
        jobs = self._jobs(_script_launcher(DONE))
        self._uploaded(jobs)
        self.assertIsNone(jobs.status("not-this-one"))
        self.assertIsNone(jobs.cancel("not-this-one"))


class TestEngineFieldsAndWorkerStart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.spool = Path(self.tmp.name) / "spool"

    def _finished(self, *events, exit_code=0, engine="local", model="base"):
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(*events, exit_code=exit_code))
        self.addCleanup(jobs.shutdown)
        job = jobs.reserve(engine, model, "auto")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        jobs.start(job)
        self.assertTrue(_wait(lambda: jobs.status(job.id)["state"] in ("done", "error")))
        return jobs, jobs.status(job.id)

    def test_the_status_names_the_engine_model_and_the_part_it_is_on(self):
        jobs = tj.TranscriptionJobs(self.spool, launcher=_script_launcher(
            {"event": "stage", "stage": "transcribing", "progress": 0.4, "engine": "groq", "model": "whisper-x",
             "part": 2, "parts": 4}, sleep_s=60))
        self.addCleanup(jobs.shutdown)
        job = jobs.reserve("groq", "", "auto")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        jobs.start(job)
        self.assertTrue(_wait(lambda: jobs.status(job.id)["state"] == "transcribing"))
        status = jobs.status(job.id)
        self.assertEqual((status["engine"], status["model"], status["part"], status["parts"]),
                         ("groq", "whisper-x", 2, 4))
        self.assertEqual(jobs.active_target(), ("groq", "whisper-x"))
        jobs.cancel(job.id)
        self.assertIsNone(jobs.active_target(), "nothing is active after a cancel")

    def test_a_finished_job_reports_how_it_was_made(self):
        _jobs, status = self._finished(dict(DONE, engine="groq", model="whisper-x", parts=4, timing="word"))
        self.assertEqual((status["engine"], status["model"], status["parts"], status["timing"]),
                         ("groq", "whisper-x", 4, "word"))
        self.assertEqual(status["text"], "")

    def test_a_text_only_result_has_its_text_and_only_a_text_file(self):
        done = {"event": "done", "engine": "openrouter", "model": "m", "language": "en", "duration": 5.0, "parts": 1,
                "timing": "none", "cues": [], "text": "Plain words."}
        _jobs, status = self._finished(done)
        self.assertEqual((status["timing"], status["text"], status["cues"]), ("none", "Plain words.", []))
        self.assertEqual(status["files"], {"srt": "", "vtt": "", "txt": "Plain words.\n"})

    def test_text_is_kept_only_for_a_text_only_result(self):
        _jobs, status = self._finished(dict(DONE, timing="word", text="sneaky"))
        self.assertEqual(status["text"], "")

    def test_an_unknown_timing_is_treated_as_word_timing(self):
        _jobs, status = self._finished(dict(DONE, timing="<b>"))
        self.assertEqual(status["timing"], "word")

    def test_a_rate_limit_carries_its_wait_and_the_parts_that_finished(self):
        error = {"event": "error", "code": "rate_limited", "retry_after": 90.0,
                 "partial_cues": [{"start_ms": 0, "end_ms": 900, "text": "Part one."}]}
        _jobs, status = self._finished(error, exit_code=1, engine="groq")
        self.assertEqual((status["error"], status["retry_after"]), ("rate_limited", 90.0))
        self.assertEqual(status["partial_cues"], [{"start_ms": 0, "end_ms": 900, "text": "Part one."}])
        self.assertIn("00:00:00,000 --> 00:00:00,900", status["partial_files"]["srt"])
        self.assertNotIn("cues", status)

    def test_a_failed_job_keeps_the_text_of_parts_that_came_back_without_timings(self):
        error = {"event": "error", "code": "network", "partial_text": "Part one said this. Part two too."}
        _jobs, status = self._finished(error, exit_code=1, engine="openrouter")
        self.assertTrue(status["partial_text"])
        self.assertEqual(status["partial_files"], {"srt": "", "vtt": "", "txt": "Part one said this. Part two too.\n"})
        self.assertNotIn("partial_cues", status)

    def test_partial_text_is_ignored_when_cues_exist_and_is_bounded(self):
        both = dict({"event": "error", "code": "network", "partial_text": "ignored words"},
                    partial_cues=[{"start_ms": 0, "end_ms": 900, "text": "Kept."}])
        status = self._finished(both, exit_code=1)[1]
        self.assertNotIn("partial_text", status)
        self.assertEqual(status["partial_files"]["txt"], "Kept.\n")
        big = {"event": "error", "code": "network", "partial_text": "x" * 100}
        with mock.patch.object(tj, "MAX_TEXT_CHARS", 20):
            text = self._finished(big, exit_code=1)[1]["partial_files"]["txt"]
        self.assertEqual(text, "x" * 20 + "\n")
        self.assertNotIn("partial_text", self._finished({"event": "error", "code": "network", "partial_text": 5},
                                                         exit_code=1)[1])

    def test_an_error_without_partial_cues_has_none(self):
        _jobs, status = self._finished({"event": "error", "code": "network"}, exit_code=1)
        self.assertNotIn("partial_cues", status)
        self.assertNotIn("retry_after", status)

    def test_every_engine_error_code_passes_through(self):
        from subtitles import ENGINE_ERROR_CODES

        for code in sorted(ENGINE_ERROR_CODES):
            _jobs, status = self._finished({"event": "error", "code": code}, exit_code=1)
            self.assertEqual(status["error"], code)

    def test_labels_from_the_worker_are_bounded_and_plain(self):
        _jobs, status = self._finished(dict(DONE, engine="<script>alert(1)</script>", model="x" * 500),
                                       engine="local", model="base")
        self.assertEqual((status["engine"], status["model"]), ("local", "base"), "kept the registry values")

    def test_the_language_name_a_cloud_engine_returns_is_not_cut_short(self):
        _jobs, status = self._finished(dict(DONE, language="Mandarin Chinese"))
        self.assertEqual(status["language"], "Mandarin Chinese")

    def test_the_worker_gets_its_job_as_one_json_line_on_stdin_and_nothing_on_the_command_line(self):
        written = []

        class Pipe:
            def write(self, data):
                written.append(data)

            def flush(self):
                pass

        proc = mock.Mock(stdin=Pipe())
        with mock.patch.object(tj.subprocess, "Popen", return_value=proc) as popen:
            tj.start_worker(Path("/spool/abc/upload"), "groq", "", "hi", "https://api.groq.com")
        argv = popen.call_args.args[0]
        self.assertEqual(argv[1:], [str(tj.WORKER)], "no engine, model, language or key on the command line")
        self.assertEqual(popen.call_args.kwargs["stdin"], tj.subprocess.PIPE)
        line = b"".join(written)
        self.assertTrue(line.endswith(b"\n"))
        self.assertEqual(json.loads(line), {"input": str(Path("/spool/abc/upload")), "engine": "groq", "model": "", "language": "hi",
                          "destination": "https://api.groq.com"})

    def test_a_worker_that_cannot_take_its_job_hands_its_process_back_for_the_owner_to_end(self):
        class Broken:
            def write(self, data):
                raise BrokenPipeError

            def close(self):
                pass

        proc = mock.Mock(stdin=Broken(), stdout=mock.Mock())
        proc.poll.return_value = None
        with mock.patch.object(tj.subprocess, "Popen", return_value=proc):
            with self.assertRaises(tj.ChildStartError) as caught:
                tj.start_worker(Path("/spool/abc/upload"), "local", "base", "auto")
        self.assertIs(caught.exception.proc, proc, "the running process is handed back, not dropped")
        self.assertIsInstance(caught.exception, OSError)
        proc.terminate.assert_not_called()  # ending it is the owner's job


class TestMaintenance(unittest.TestCase):
    """Round 4, finding 1: Setup's own once-a-second tick keeps ownership correct when no page polls."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.spool = Path(self.tmp.name) / "spool"

    def _jobs(self, launcher):
        jobs = tj.TranscriptionJobs(self.spool, launcher=launcher)
        self.addCleanup(jobs.shutdown)
        return jobs

    def _uploaded(self, jobs):
        job = jobs.reserve("local", "base", "auto")
        job.path.write_bytes(b"audio bytes")
        jobs.writer_done(job)
        return job

    def test_a_worker_exit_nobody_looked_for_is_seen_by_the_tick(self):
        launcher = _script_launcher(DONE)
        jobs = self._jobs(launcher)
        job = self._uploaded(jobs)
        with mock.patch.object(sc.SupervisedChild, "_watch", lambda child: None):  # the observer thread never looks
            self.assertTrue(jobs.start(job))
            proc = launcher.started[0][0]
            self.assertTrue(_wait(lambda: proc.poll() is not None))
            time.sleep(0.2)
            self.assertTrue(job.running, "no thread and no page has looked yet")
            done = threading.Thread(target=jobs.maintain, daemon=True)
            done.start()
            done.join(10)
            self.assertFalse(done.is_alive(), "the tick never holds the lock while a child reports its exit")
        self.assertFalse(job.running)
        self.assertEqual(job.state, "done")
        self.assertFalse(job.folder.exists())
        self.assertIsNone(jobs._slot and jobs._holds(jobs._slot) or None, "the slot is free again")

    def test_a_failed_delete_is_retried_by_the_tick_but_not_more_often_than_every_five_seconds(self):
        jobs = self._jobs(_script_launcher(DONE))
        job = self._uploaded(jobs)
        calls = []

        def locked(path, *args, **kwargs):
            calls.append(path)
            raise PermissionError("locked by a scanner")

        with mock.patch.object(tj.shutil, "rmtree", side_effect=locked), mock.patch.object(tj, "DELETE_PAUSE_S", 0), \
                mock.patch.object(tj.sys, "stderr", io.StringIO()):
            jobs.start(job)
            self.assertTrue(_wait(lambda: job.state == "done" and job.delete_failed))
            before = len(calls)
            jobs.maintain(now=1000.0)
            self.assertEqual(len(calls) - before, 1, "the first tick retries")
            jobs.maintain(now=1002.0)
            jobs.maintain(now=1004.9)
            self.assertEqual(len(calls) - before, 1, "no sooner than five seconds later")
            jobs.maintain(now=1005.1)
            self.assertEqual(len(calls) - before, 2)
        self.assertTrue(job.folder.exists())
        jobs.maintain(now=2000.0)  # the scanner let go
        self.assertFalse(job.folder.exists())
        self.assertTrue(job.cleaned)
        self.assertFalse(jobs.cleanup_pending())

    def test_a_crash_leftover_that_could_not_be_deleted_is_retried_by_the_tick(self):
        jobs = self._jobs(_script_launcher(DONE))
        self.spool.mkdir(parents=True)
        stale = self.spool / ("cd" * 12)
        stale.mkdir()
        (stale / "upload").write_bytes(b"left by a crash")
        with mock.patch.object(tj.shutil, "rmtree", side_effect=PermissionError("locked")):
            jobs.sweep()
        self.assertTrue(jobs.cleanup_pending())
        jobs.maintain(now=500.0)
        self.assertFalse(stale.exists())
        self.assertFalse(jobs.cleanup_pending())

    def test_the_tick_does_nothing_when_nothing_is_pending(self):
        jobs = self._jobs(_script_launcher(DONE))
        with mock.patch.object(tj.shutil, "rmtree") as rmtree:
            jobs.maintain(now=10.0)
            jobs.maintain(now=20.0)
        rmtree.assert_not_called()

    def test_the_tick_keeps_asking_a_stubborn_child_to_stop(self):
        jobs = self._jobs(_script_launcher(DONE, sleep_s=60))
        job = self._uploaded(jobs)
        self.assertTrue(jobs.start(job))
        child = job.child
        with mock.patch.object(child, "poll", wraps=child.poll) as polled:
            jobs.maintain(now=1.0)
        polled.assert_called()


if __name__ == "__main__":
    unittest.main()
