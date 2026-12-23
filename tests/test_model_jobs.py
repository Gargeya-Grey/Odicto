"""One local-model download at a time, in a child process the page can cancel."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import local_models
import model_jobs as mj
import supervised_child
from tests import speech_fakes as fakes
from tests.test_engines_round2 import StubbornProc


def _wait(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _launcher(code: str):
    procs = []

    def launch(model_id):
        proc = subprocess.Popen([sys.executable, "-c", code, model_id], stdin=subprocess.PIPE)
        procs.append(proc)
        return proc

    launch.procs = procs
    return launch


SLEEP = "import time; time.sleep(60)"
OK = "pass"
FAIL = "import sys; sys.exit(1)"


class TestModelJobs(unittest.TestCase):
    def setUp(self):
        registry = fakes.registered()
        self.family = registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        self.one = local_models.get_model("fake-1")

    def jobs(self, code):
        launcher = _launcher(code)
        jobs = mj.ModelJobs(launcher)
        self.addCleanup(jobs.shutdown)
        jobs.launcher = launcher
        return jobs

    def test_idle_by_default(self):
        self.assertEqual(self.jobs(SLEEP).status(), {"state": "idle", "model": "", "bytes": 0, "total": 0, "error": ""})

    def test_a_download_reports_the_bytes_on_disk_against_the_expected_size(self):
        jobs = self.jobs(SLEEP)
        self.assertEqual(jobs.start(self.one), "started")
        self.family.on_disk["fake-1"] = 41_000_000
        status = jobs.status()
        self.assertEqual((status["state"], status["model"], status["bytes"], status["total"]),
                         ("downloading", "fake-1", 41_000_000, 123_000_000))
        self.assertEqual(jobs.active_model(), "fake-1")

    def test_only_one_download_runs_at_a_time(self):
        jobs = self.jobs(SLEEP)
        self.assertEqual(jobs.start(self.one), "started")
        self.assertEqual(jobs.start(self.one), "running", "the same download again is no second one")
        self.assertEqual(jobs.start(local_models.get_model("fake-2")), "busy")
        self.assertEqual(len(jobs.launcher.procs), 1)

    def test_a_cancel_that_names_a_model_leaves_the_download_of_another_one(self):
        jobs = self.jobs(SLEEP)
        jobs.start(self.one)
        self.assertFalse(jobs.cancel("fake-2"))
        self.assertEqual(jobs.active_model(), "fake-1")
        self.assertTrue(jobs.cancel("fake-1"))
        self.assertIsNone(jobs.active_model())
        self.assertFalse(jobs.cancel("fake-1"), "it is gone already")

    def test_a_download_that_was_stopped_and_still_lives_is_not_taken_for_a_new_one(self):
        proc = StubbornProc()
        jobs = mj.ModelJobs(lambda _model: proc)
        self.assertEqual(jobs.start(self.one), "started")
        with mock.patch.object(supervised_child, "STOP_WAIT_S", 0.01):
            jobs.cancel()
            self.assertEqual(jobs.start(self.one), "stopping")
        proc.die()
        self.assertTrue(_wait(lambda: jobs.active_model() is None))

    def test_a_finished_download_returns_to_idle_when_the_model_is_there(self):
        jobs = self.jobs(OK)
        self.family.complete.add("fake-1")  # what the child's download leaves behind
        jobs.start(self.one)
        self.assertTrue(_wait(lambda: jobs.status()["state"] == "idle"))
        self.assertIsNone(jobs.active_model())

    def test_a_download_that_exits_cleanly_but_leaves_no_model_is_a_failure(self):
        jobs = self.jobs(OK)
        jobs.start(self.one)
        self.assertTrue(_wait(lambda: jobs.status()["state"] == "error"))
        self.assertEqual(jobs.status()["error"], "download_failed")

    def test_a_failed_download_shows_its_error_until_it_is_cleared_or_retried(self):
        jobs = self.jobs(FAIL)
        jobs.start(self.one)
        self.assertTrue(_wait(lambda: jobs.status()["state"] == "error"))
        self.assertEqual(jobs.status()["model"], "fake-1")
        self.assertTrue(jobs.cancel(), "clearing the error counts as something done")
        self.assertEqual(jobs.status()["state"], "idle")
        self.assertFalse(jobs.cancel(), "nothing left to clear")
        self.assertEqual(jobs.start(self.one), "started", "a retry is allowed")

    def test_cancel_ends_the_process_and_leaves_no_error(self):
        jobs = self.jobs(SLEEP)
        jobs.start(self.one)
        proc = jobs.launcher.procs[0]
        started = time.monotonic()
        self.assertTrue(jobs.cancel())
        self.assertIsNotNone(proc.poll(), "the download process is gone")
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(_wait(lambda: jobs.status()["state"] == "idle"))
        self.assertEqual(jobs.status()["error"], "")
        self.assertEqual(jobs.start(self.one), "started", "the slot is free again")

    def test_a_stop_takes_all_of_it_away_and_a_failure_keeps_the_files_that_are_complete(self):
        """"Try again" uses a complete file. A part is only lost space, because the hub library starts it again from
        nothing. Whoever cleans up holds the model until that is done."""
        for code, end, cleans, other in ((SLEEP, lambda jobs: jobs.cancel(), "delete_unfinished", "delete_parts"),
                                         (FAIL, lambda jobs: None, "delete_parts", "delete_unfinished")):
            with self.subTest(cleans):
                jobs, held = self.jobs(code), []
                with mock.patch.object(self.family, cleans, lambda model: held.append(jobs.leases.holder(mj._lease_key(model)))), \
                        mock.patch.object(self.family, other) as not_this:
                    jobs.start(self.one)
                    end(jobs)
                    self.assertTrue(_wait(lambda: held and jobs.leases.holder(mj._lease_key(self.one)) == ""))
                self.assertEqual(len(held), 1)
                self.assertTrue(held[0], "nobody else could take the model at that moment")
                not_this.assert_not_called()
                jobs.cancel()

    def test_a_stop_in_the_last_moment_keeps_a_model_that_is_complete(self):
        jobs = self.jobs(SLEEP)
        jobs.start(self.one)
        self.family.complete.add("fake-1")
        jobs.cancel()
        self.assertTrue(_wait(lambda: jobs.status()["state"] == "idle"))
        self.assertEqual((self.family.deleted, self.family.parts_deleted), ([], []))

    def test_a_complete_download_has_no_parts_to_delete(self):
        jobs = self.jobs(OK)
        self.family.complete.add("fake-1")
        jobs.start(self.one)
        self.assertTrue(_wait(lambda: jobs.status()["state"] == "idle"))
        self.assertEqual(self.family.parts_deleted, [])

    def test_a_process_that_will_not_start_is_reported_and_the_slot_stays_free(self):
        jobs = mj.ModelJobs(mock.Mock(side_effect=OSError("no process")))
        self.assertEqual(jobs.start(self.one), "failed")
        self.assertEqual(jobs.status()["state"], "error")
        jobs.cancel()
        self.assertEqual(jobs.status()["state"], "idle")

    def test_shutdown_ends_a_running_download_and_refuses_new_ones(self):
        jobs = self.jobs(SLEEP)
        jobs.start(self.one)
        proc = jobs.launcher.procs[0]
        jobs.shutdown()
        self.assertIsNotNone(proc.poll())
        self.assertEqual(jobs.start(self.one), "busy")

    def test_the_child_command_names_only_the_model_id_and_keeps_stdin_open(self):
        with mock.patch.object(mj.subprocess, "Popen") as popen:
            mj.start_download("fake-1")
        self.assertEqual(popen.call_args.args[0], [sys.executable, str(mj.CHILD), "download", "fake-1"])
        self.assertEqual(popen.call_args.kwargs["stdin"], mj.subprocess.PIPE)
        self.assertEqual(Path(mj.CHILD).name, "local_models.py")

    def test_the_tick_sees_a_download_exit_nobody_looked_for_and_gives_the_model_back(self):
        import supervised_child as sc

        jobs = self.jobs(OK)
        key = mj._lease_key(self.one)
        with mock.patch.object(sc.SupervisedChild, "_watch", lambda child: None):  # the observer thread never looks
            self.assertEqual(jobs.start(self.one), "started")
            proc = jobs.launcher.procs[0]
            self.assertTrue(_wait(lambda: proc.poll() is not None))
            time.sleep(0.2)
            self.assertFalse(jobs.leases.acquire(key, "probe"), "still held: its exit was never seen")
            jobs.maintain()
        self.assertTrue(jobs.leases.acquire(key, "probe"), "the tick released it")

    def test_the_tick_with_nothing_running_does_nothing(self):
        jobs = self.jobs(SLEEP)
        jobs.maintain()
        self.assertEqual(jobs.status()["state"], "idle")


class TestDownloadChild(unittest.TestCase):
    def setUp(self):
        registry = fakes.registered()
        self.family = registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        patcher = mock.patch.object(local_models.threading, "Thread")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_it_downloads_the_named_model_through_its_family(self):
        self.assertEqual(local_models._download_main(["download", "fake-1"]), 0)
        self.assertEqual(self.family.fetched, ["fake-1"])

    def test_it_starts_without_the_part_of_a_download_that_was_killed(self):
        with mock.patch.object(self.family, "download",
                               lambda *_: self.assertEqual(self.family.parts_deleted, ["fake-1"])):
            self.assertEqual(local_models._download_main(["download", "fake-1"]), 0)

    def test_the_library_writes_a_large_file_piece_by_piece(self):
        """Its faster way writes a large file only when it has all of it, and the page would show no progress. The
        library reads the choice once, when it is loaded, so this asks a new process."""
        code = ("import sys; import local_models as lm; from types import SimpleNamespace as N\n"
                "def load(*_):\n"
                "    from huggingface_hub import constants; print(constants.HF_HUB_DISABLE_XET)\n"
                "lm.get_model = lambda _: N(family='x'); lm.family_of = lambda _: N(delete_parts=lambda _: None, download=load)\n"
                "lm._download_main(['download', 'any']); sys.stdout.flush(); import os; os._exit(0)")
        env = {name: value for name, value in os.environ.items() if name != "HF_HUB_DISABLE_XET"}
        done = subprocess.Popen([sys.executable, "-c", code], cwd=str(Path(mj.CHILD).parent), env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        with done:
            self.assertEqual(done.stdout.read().strip(), b"True")

    def test_bad_arguments_and_unknown_models_are_refused(self):
        with redirect_stderr(io.StringIO()):
            for argv in ([], ["download"], ["delete", "fake-1"], ["download", "nope"], ["download", "a", "b"]):
                self.assertEqual(local_models._download_main(argv), 2, argv)
        self.assertEqual(self.family.fetched, [])

    def test_a_failure_exits_non_zero_and_prints_only_the_error_type(self):
        err = io.StringIO()
        with mock.patch.object(self.family, "download", side_effect=RuntimeError("secret path /Users/x")), \
                redirect_stderr(err):
            self.assertEqual(local_models._download_main(["download", "fake-1"]), 1)
        self.assertIn("RuntimeError", err.getvalue())
        self.assertNotIn("secret", err.getvalue())

    def test_the_child_watches_its_parent_through_stdin(self):
        with mock.patch.object(local_models.threading, "Thread") as thread:
            local_models._download_main(["download", "fake-1"])
        self.assertEqual(thread.call_args.kwargs["name"], "odicto-model-parent")
        self.assertTrue(thread.call_args.kwargs["daemon"])


if __name__ == "__main__":
    unittest.main()
