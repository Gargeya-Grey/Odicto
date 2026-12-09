"""CI re-runs only jobs that GitHub never gave a runner, and never hides a real failure."""
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / "tools" / "ci_rerun_unacquired.py"
spec = importlib.util.spec_from_file_location("ci_rerun_unacquired", path)
retry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retry)

NOT_ACQUIRED = [{"message": "The job was not acquired by Runner of type hosted even after multiple attempts"},
                {"message": "Due to capacity constraints, jobs targeting macOS arm64 runners may "
                            "experience longer queue times."}]


def passed(job_id, name):
    return dict(id=job_id, name=name, status="completed", conclusion="success",
                runner_name="GitHub Actions 1", steps=[{"name": "x"}])


def unacquired(job_id, name="platform-macos-26"):
    return dict(id=job_id, name=name, status="completed", conclusion="cancelled",
                runner_name="", steps=[])


def run(**changes):
    base = dict(id=7, path=retry.CI_WORKFLOW_PATH, status="completed", conclusion="failure",
                run_attempt=1)
    base.update(changes)
    return base


class TestDecide(unittest.TestCase):
    def test_unacquired_job_is_rerun(self):
        jobs = [passed(1, "platform-windows-2025"), unacquired(2)]
        plan = retry.decide(run(), jobs, {2}, 5)
        self.assertEqual(("rerun", ("platform-macos-26",)), (plan.action, plan.jobs))

    def test_nightly_workflow_unacquired_job_is_rerun(self):
        jobs = [passed(1, "platform-ubuntu-26.10-vm"), unacquired(2, "platform-macos-26")]
        plan = retry.decide(run(path=".github/workflows/ci-nightly.yml"), jobs, {2}, 5)
        self.assertEqual(("rerun", ("platform-macos-26",)), (plan.action, plan.jobs))

    def test_two_unacquired_jobs_rerun_together(self):
        jobs = [unacquired(2), unacquired(3, "platform-xcode-27")]
        plan = retry.decide(run(), jobs, {2, 3}, 5)
        self.assertEqual(("platform-macos-26", "platform-xcode-27"), plan.jobs)

    def test_real_failure_is_never_rerun(self):
        failed = dict(passed(1, "platform-windows-2025"), conclusion="failure")
        for jobs in ([failed, unacquired(2)], [failed]):
            with self.subTest(jobs=len(jobs)):
                self.assertEqual("none", retry.decide(run(), jobs, {2}, 5).action)

    def test_skipped_or_neutral_job_blocks_the_rerun(self):
        for conclusion in ("skipped", "neutral"):
            with self.subTest(conclusion=conclusion):
                other = dict(passed(1, "platform-ubuntu-26.04"), conclusion=conclusion)
                self.assertEqual("none", retry.decide(run(), [other, unacquired(2)], {2}, 5).action)

    def test_timed_out_job_with_steps_is_not_unacquired(self):
        timed = dict(passed(1, "platform-macos-26"), conclusion="timed_out")
        self.assertEqual("none", retry.decide(run(), [timed], {1}, 5).action)

    def test_cancel_without_github_annotation_is_a_person_and_not_rerun(self):
        plan = retry.decide(run(conclusion="cancelled"), [unacquired(2)], set(), 5)
        self.assertEqual("none", plan.action)

    def test_cancelled_job_that_started_is_not_unacquired(self):
        started = dict(unacquired(2), runner_name="GitHub Actions 9", steps=[{"name": "x"}])
        self.assertEqual("none", retry.decide(run(), [started], {2}, 5).action)

    def test_attempt_limit_gives_up(self):
        plan = retry.decide(run(run_attempt=5), [unacquired(2)], {2}, 5)
        self.assertEqual("give_up", plan.action)
        self.assertEqual("rerun", retry.decide(run(run_attempt=4), [unacquired(2)], {2}, 5).action)

    def test_other_workflows_are_never_touched(self):
        for workflow in (".github/workflows/release.yml", None):
            with self.subTest(workflow=workflow):
                plan = retry.decide(run(path=workflow), [unacquired(2)], {2}, 5)
                self.assertEqual("none", plan.action)

    def test_passed_or_running_run_needs_nothing(self):
        self.assertEqual("none", retry.decide(run(conclusion="success"), [], set(), 5).action)
        self.assertEqual("wait", retry.decide(run(status="in_progress"), [], set(), 5).action)

    def test_annotation_match(self):
        self.assertTrue(retry.is_unacquired_annotation(NOT_ACQUIRED))
        self.assertFalse(retry.is_unacquired_annotation(NOT_ACQUIRED[1:]))
        self.assertFalse(retry.is_unacquired_annotation([{"message": None}]))


class FakeGitHub:
    """Plays a run whose macOS job is unacquired for `misses` attempts, then passes."""

    def __init__(self, misses, path=retry.CI_WORKFLOW_PATH):
        self.attempt, self.misses, self.path = 1, misses, path
        self.reruns, self.polls_while_running, self.running = 0, 0, False

    def run(self, run_id):
        if self.running:
            self.polls_while_running += 1
            if self.polls_while_running >= 2:
                self.running = False
        status = "in_progress" if self.running else "completed"
        ok = self.attempt > self.misses
        return run(path=self.path, status=status, run_attempt=self.attempt,
                   conclusion=None if self.running else ("success" if ok else "failure"))

    def jobs(self, run_id):
        ok = self.attempt > self.misses
        mac = 100 + self.attempt  # GitHub gives a re-run job a new id
        return [passed(1, "platform-windows-2025"), passed(mac, "platform-macos-26") if ok else unacquired(mac)]

    def annotations(self, job_id):
        return NOT_ACQUIRED if job_id >= 100 else []

    def rerun_failed_jobs(self, run_id):
        self.reruns += 1
        self.attempt += 1
        self.running, self.polls_while_running = True, 0


class TestDrive(unittest.TestCase):
    def drive(self, api, max_attempts=5, dry_run=False, deadline=10_000):
        now = [0.0]
        def sleep(seconds):
            now[0] += seconds
        return retry.drive(api, 7, max_attempts, dry_run, 30, deadline, log=lambda *_: None,
                           clock=lambda: now[0], sleep=sleep)

    def test_reruns_until_a_runner_takes_the_job(self):
        api = FakeGitHub(misses=2)
        plan = self.drive(api)
        self.assertEqual(("none", 2), (plan.action, api.reruns))
        self.assertIn("passed", plan.reason)

    def test_gives_up_at_the_attempt_limit(self):
        api = FakeGitHub(misses=99)
        plan = self.drive(api, max_attempts=3)
        self.assertEqual(("give_up", 2), (plan.action, api.reruns))

    def test_dry_run_changes_nothing(self):
        api = FakeGitHub(misses=1)
        self.assertEqual(("rerun", 0), (self.drive(api, dry_run=True).action, api.reruns))

    def test_deadline_stops_the_wait(self):
        api = FakeGitHub(misses=99)
        api.rerun_failed_jobs = lambda run_id: setattr(api, "running", True) or setattr(
            api, "attempt", api.attempt + 1)
        api.polls_while_running = -10**9  # never finishes
        plan = self.drive(api, deadline=120)
        self.assertEqual("give_up", plan.action)

    def test_lost_reply_after_an_accepted_rerun_is_not_sent_again(self):
        api = FakeGitHub(misses=1)
        accept = api.rerun_failed_jobs
        def lost_reply(run_id):
            accept(run_id)
            raise TimeoutError("reply lost")
        api.rerun_failed_jobs = lost_reply
        self.assertEqual(("none", 1), (self.drive(api).action, api.reruns))

    def test_refused_rerun_raises(self):
        api = FakeGitHub(misses=1)
        def refused(run_id):
            raise RuntimeError("403 no failed jobs")
        api.rerun_failed_jobs = refused
        with self.assertRaises(RuntimeError):
            self.drive(api)

    def test_job_that_github_did_not_rerun_gives_up(self):
        api = FakeGitHub(misses=99)
        api.jobs = lambda run_id: [unacquired(100)]  # same id after the re-run
        plan = self.drive(api)
        self.assertEqual(("give_up", 1), (plan.action, api.reruns))
        self.assertIn("did not re-run", plan.reason)

    def test_accepted_rerun_that_starts_no_attempt_gives_up_quickly(self):
        api = FakeGitHub(misses=99)
        api.rerun_failed_jobs = lambda run_id: setattr(api, "reruns", api.reruns + 1)
        plan = self.drive(api)
        self.assertEqual(("give_up", 1), (plan.action, api.reruns))
        self.assertIn("no new attempt", plan.reason)

    def test_run_rerun_by_a_person_before_the_post_is_decided_again(self):
        api = FakeGitHub(misses=1)
        real_jobs, calls = api.jobs, [0]
        def jobs(run_id):
            calls[0] += 1
            if calls[0] == 2:  # the re-read just before the POST: a person re-ran it, and it passed
                api.attempt += 1
            return real_jobs(run_id)
        api.jobs = jobs
        self.assertEqual(("none", 0), (self.drive(api).action, api.reruns))

    def test_release_run_is_never_rerun(self):
        api = FakeGitHub(misses=1, path=".github/workflows/release.yml")
        self.assertEqual(("none", 0), (self.drive(api).action, api.reruns))


class TestGitHubClient(unittest.TestCase):
    def client(self, pages):
        api = retry.GitHub("owner/repo", "synthetic-token", deadline=10**9)
        api.request = lambda method, path: pages[int(path.rsplit("page=", 1)[1]) - 1]
        return api

    def test_jobs_reads_every_page(self):
        first = [passed(i, f"job-{i}") for i in range(100)]
        api = self.client([{"jobs": first, "total_count": 101}, {"jobs": [passed(101, "late")], "total_count": 101}])
        self.assertEqual(101, len(api.jobs(7)))

    def test_incomplete_job_list_refuses(self):
        api = self.client([{"jobs": [passed(1, "a")], "total_count": 2}, {"jobs": [], "total_count": 2}])
        with self.assertRaises(ValueError):
            api.jobs(7)

    def test_annotations_read_every_page(self):
        notices = [{"message": "notice"}] * 100
        api = self.client([notices, NOT_ACQUIRED])
        self.assertTrue(retry.is_unacquired_annotation(api.annotations(2)))

    def test_request_stops_at_the_deadline(self):
        api = retry.GitHub("owner/repo", "synthetic-token", deadline=0, clock=lambda: 5)
        with self.assertRaises(retry.DeadlineReached):
            api.request("GET", "repos/owner/repo/actions/runs/7")


class TestMain(unittest.TestCase):
    def test_run_id_must_be_canonical(self):
        for value in ("041883798347", "1e5", "-3", "12 ", ""):
            with self.subTest(value=value), self.assertRaises(SystemExit),                     patch.dict(os.environ, {"GH_TOKEN": "synthetic-token"}),                     patch("sys.stderr", io.StringIO()):
                retry.main(["--repository", "o/r", "--run-id", value])

    def test_any_error_gives_up_with_a_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            summary = Path(folder) / "summary.md"
            env = {"GH_TOKEN": "synthetic-token", "GITHUB_STEP_SUMMARY": str(summary)}
            with patch.dict(os.environ, env), patch.object(retry, "drive", side_effect=OSError("down")),                     patch("sys.stderr", io.StringIO()):
                self.assertEqual(1, retry.main(["--repository", "o/r", "--run-id", "7"]))
            self.assertIn("give_up", summary.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
