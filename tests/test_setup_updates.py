"""Setup's update check: GET /updates, check_update_status() and the Updates nav dot.

The check reads the managed install's own files first (pending.json, the staged release's
.odicto-ready.json and .odicto-managed.json, as tools/distribution/manager.py writes them)
and only then asks `launcher.py check` for the latest tag. It never writes to disk.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import setup_web
from tests.page_fakes import OFF, needs_node, use_page
from tests.test_setup_structure import PAGE

TOKEN = "test-token-updates"
DIRECTORY = "v1.9.2-" + "a" * 12 + "-" + "b" * 8
DIGEST = "c" * 64
TAKEN_BACK = "Odicto 1.9.2 was tried and then taken back. Odicto 1.9.1 still works."

# What `launcher.py update --stage-only` does, as far as Setup sees it. PLAN is replaced per test.
_FAKE_LAUNCHER = r"""
import json, sys, time
from pathlib import Path
home = Path(__file__).resolve().parent
(home / "asked").write_text(" ".join(sys.argv[1:]), encoding="utf-8")
plan = json.loads((home / "plan.json").read_text(encoding="utf-8"))
for line in plan.get("lines", []):
    print(line, file=sys.stderr, flush=True)
if plan.get("hold"):
    while not (home / "go").exists():
        time.sleep(0.02)
print(plan.get("answer", ""))
raise SystemExit(plan.get("code", 0))
"""


def _snapshot(root: Path) -> dict:
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


class _ManagedHome(unittest.TestCase):
    """A temporary managed home with ODICTO_MANAGED_HOME pointing at it and VERSION pinned to 1.9.1."""

    def setUp(self) -> None:
        setup_web.reset_update_check_cache()
        self.addCleanup(setup_web.reset_update_check_cache)
        self.home = Path(tempfile.mkdtemp(prefix="odicto-updates-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.launcher = str(self.home / "launcher.py")
        patches = [mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": str(self.home)}),
                   mock.patch.object(setup_web, "app_version", lambda: "1.9.1")]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def stage(self, version: str = "v1.9.2", *, marker: dict | None = None, ready: bool = True) -> None:
        directory = version + DIRECTORY[len("v1.9.2"):]
        record = {"version": version, "directory": directory, "archive_sha256": DIGEST}
        (self.home / "pending.json").write_text(json.dumps(record), encoding="utf-8")
        release = self.home / "releases" / directory
        release.mkdir(parents=True)
        if ready:
            (release / ".odicto-ready.json").write_text(json.dumps(record), encoding="utf-8")
        marker = {"schema": 1, "home": str(self.home), "automatic_updates": True} if marker is None else marker
        (self.home / ".odicto-managed.json").write_text(json.dumps(marker), encoding="utf-8")

    def check(self, stdout: str | None = "v1.9.1\n"):
        """check_update_status() with `launcher.py check` printing stdout, or failing when it is None."""
        completed = subprocess.CompletedProcess([], 0, stdout=stdout or "", stderr="")
        failure = None if stdout is not None else subprocess.CalledProcessError(1, ["check"])
        with mock.patch.object(setup_web.subprocess, "run", return_value=completed, side_effect=failure) as run:
            return setup_web.check_update_status(), run


class CheckUpdateStatusTests(_ManagedHome):
    def reply(self, state: str, latest: str, message: str) -> dict:
        return {"ok": True, "state": state, "available": state in ("ready", "available"), "current": "1.9.1",
                "latest": latest, "message": message}

    def test_unmanaged_install_reports_unmanaged_without_running_anything(self) -> None:
        with mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": ""}), \
                mock.patch.object(setup_web.subprocess, "run") as run:
            result = setup_web.check_update_status()
        run.assert_not_called()
        self.assertEqual(result, {"ok": False, "state": "unmanaged", "available": False, "current": "1.9.1",
                                  "latest": "", "message": "Updates in Setup require a managed install."})

    def test_a_downloaded_release_is_ready(self) -> None:
        self.stage()
        before = _snapshot(self.home)
        result, _ = self.check("v1.9.2\n")
        self.assertEqual(result, self.reply("ready", "1.9.2", "Odicto 1.9.2 is ready."))
        self.assertEqual(_snapshot(self.home), before)  # read-only

    def test_a_downloaded_release_is_ready_without_a_connection(self) -> None:
        self.stage()
        result, _ = self.check(None)
        self.assertEqual(result, self.reply("ready", "1.9.2", "Odicto 1.9.2 is ready."))

    def test_a_newer_published_release_wins_over_a_downloaded_one(self) -> None:
        self.stage()
        result, _ = self.check("v1.10.0\n")
        self.assertEqual(result, self.reply("available", "1.10.0", "Odicto 1.10.0 is available."))

    def test_a_release_that_was_rolled_back_says_so_and_offers_no_dot(self) -> None:
        # Bug 28: the page said "is ready" about a version that had been tried and taken back.
        self.stage(marker={"schema": 1, "automatic_updates": True, "blocked_version": "v1.9.2"})
        for stdout in ("v1.9.2\n", None):
            with self.subTest(stdout=stdout):
                setup_web.reset_update_check_cache()
                result, _ = self.check(stdout)
                self.assertEqual(result, self.reply("blocked", "1.9.2", TAKEN_BACK))

    def test_a_release_newer_than_the_rolled_back_one_is_offered(self) -> None:
        self.stage(marker={"schema": 1, "blocked_version": "v1.9.2"})
        result, _ = self.check("v1.10.0\n")
        self.assertEqual(result["state"], "available")

    def test_published_release_that_was_rolled_back_says_blocked(self) -> None:
        (self.home / ".odicto-managed.json").write_text(
            json.dumps({"schema": 1, "blocked_version": "v1.9.2"}), encoding="utf-8")
        result, _ = self.check("v1.9.2\n")
        self.assertEqual(result, self.reply("blocked", "1.9.2", TAKEN_BACK))

    def test_check_update_status_asks_the_network_once_within_ttl(self) -> None:
        completed = subprocess.CompletedProcess([], 0, stdout="v1.10.0\n", stderr="")
        with mock.patch.object(setup_web.subprocess, "run", return_value=completed) as run:
            first = setup_web.check_update_status()
            second = setup_web.check_update_status()
        self.assertEqual(first, second)
        run.assert_called_once()

    def test_staged_release_without_a_ready_record_is_ignored(self) -> None:
        self.stage(ready=False)
        result, _ = self.check("v1.9.1\n")
        self.assertEqual(result["state"], "current")

    def test_staged_release_that_is_not_newer_is_ignored(self) -> None:
        self.stage("v1.9.1")
        result, _ = self.check("v1.9.1\n")
        self.assertEqual(result["state"], "current")

    def test_newer_published_release_is_available(self) -> None:
        result, run = self.check("  v1.10.0\n")
        self.assertEqual(result, self.reply("available", "1.10.0", "Odicto 1.10.0 is available."))
        args, kwargs = run.call_args
        self.assertEqual(args[0], [sys.executable, self.launcher, "check"])
        self.assertEqual(kwargs["timeout"], 12)
        self.assertTrue(kwargs["capture_output"])
        self.assertEqual(kwargs["encoding"], "utf-8")
        self.assertEqual(kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_same_or_older_published_release_is_current(self) -> None:
        for tag in ("v1.9.1", "v1.8.9"):
            with self.subTest(tag=tag):
                setup_web.reset_update_check_cache()
                result, _ = self.check(tag + "\n")
                self.assertEqual(result, {"ok": True, "state": "current", "available": False, "current": "1.9.1",
                                          "latest": tag[1:], "message": "Odicto 1.9.1 is up to date."})

    def test_timeout_failure_or_garbage_is_a_quiet_error(self) -> None:
        error = {"ok": False, "state": "error", "available": False, "current": "1.9.1", "latest": "",
                 "message": "Could not check for updates right now."}
        failures = (subprocess.TimeoutExpired(["check"], 12), subprocess.CalledProcessError(1, ["check"]),
                    OSError("no python"))
        for failure in failures:
            with self.subTest(failure=type(failure).__name__), \
                    mock.patch.object(setup_web.subprocess, "run", side_effect=failure):
                self.assertEqual(setup_web.check_update_status(), error)
        result, _ = self.check("Traceback: offline\n")
        self.assertEqual(result, error)


class PrepareUpdateTests(_ManagedHome):
    def setUp(self) -> None:
        super().setUp()
        (self.home / "launcher.py").write_text(_FAKE_LAUNCHER, encoding="utf-8")

    def plan(self, **plan) -> None:
        (self.home / "plan.json").write_text(json.dumps(plan), encoding="utf-8")

    def test_it_downloads_with_the_managers_command_and_says_the_release_is_ready(self) -> None:
        self.plan(answer=json.dumps({"version": "1.9.2", "ready": True, "automatic": True, "blocked": False}))
        self.assertEqual(setup_web.prepare_update(),
                         {"ok": True, "state": "ready", "latest": "1.9.2", "message": "Odicto 1.9.2 is ready."})
        self.assertEqual((self.home / "asked").read_text(encoding="utf-8"), "update --stage-only")

    def test_with_nothing_newer_it_says_up_to_date(self) -> None:
        self.plan(answer=json.dumps({"version": "1.9.1", "ready": False, "automatic": True, "blocked": False}))
        self.assertEqual(setup_web.prepare_update(),
                         {"ok": True, "state": "current", "latest": "1.9.1", "message": "Odicto 1.9.1 is up to date."})

    def test_the_step_it_is_on_can_be_asked_while_it_runs(self) -> None:
        # Bug 30: the button said nothing for minutes.
        self.plan(lines=["ODICTO-STEP check", "ODICTO-STEP download"], hold=True,
                  answer=json.dumps({"version": "1.9.2", "ready": True}))
        done = []
        worker = threading.Thread(target=lambda: done.append(setup_web.prepare_update()))
        worker.start()
        try:
            deadline = time.monotonic() + 30
            while setup_web.update_step() != "download" and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(setup_web.update_step(), "download")
        finally:
            (self.home / "go").touch()
            worker.join(30)
        self.assertTrue(done and done[0]["ok"], done)
        self.assertEqual(setup_web.update_step(), "")

    def test_a_failure_says_why_in_one_sentence_and_names_the_log(self) -> None:
        log = " Details are in this file: " + os.path.join(str(setup_web.DATA_ROOT), "update.log")
        cases = {
            "offline": "Odicto could not reach GitHub. Check your internet connection, then try again." + log,
            "space": "There is not enough free space on this computer. Free some space, then try again." + log,
            "prepare": "The new version could not be prepared. Odicto 1.9.1 still works." + log,
            "busy": "Odicto is already preparing an update. Try again in a few minutes.",
            None: "The new version could not be prepared. Odicto 1.9.1 still works." + log,
        }
        for reason, message in cases.items():
            with self.subTest(reason=reason):
                self.plan(lines=[f"ODICTO-FAIL {reason}"] if reason else ["Traceback"], code=1)
                self.assertEqual(setup_web.prepare_update(),
                                 {"ok": False, "state": "error", "message": message})

    def test_a_launcher_that_cannot_run_is_a_failure(self) -> None:
        with mock.patch.object(setup_web.subprocess, "Popen", side_effect=OSError("no python")):
            self.assertFalse(setup_web.prepare_update()["ok"])


class _Server(unittest.TestCase):
    def serve(self) -> None:
        self.server = setup_web._SetupServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = TOKEN
        self.server.odicto_run = "run-one"
        self.server.odicto_last_request = time.monotonic()
        self.server.odicto_bye_at = None
        self.server.odicto_clients = {}
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()
        self.addCleanup(self._close)

    def _close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _req(self, method, path, body=b"", headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host or f"127.0.0.1:{self.port}")
            for key, value in (headers or {}).items():
                conn.putheader(key, value)
            if method == "POST":
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            if body:
                conn.send(body)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def get(self, path):
        status, headers, body = self._req("GET", path, headers={"X-Odicto-Token": TOKEN})
        self.assertEqual(status, 200)
        return json.loads(body)

    def post(self, path, body=b""):
        status, headers, answer = self._req(
            "POST", path, body, {"X-Odicto-Token": TOKEN, "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 200)
        return json.loads(answer)


class UpdatesRouteTests(_Server):
    def setUp(self) -> None:
        self.serve()

    def test_get_updates_returns_the_status_as_uncached_json(self) -> None:
        payload = {"ok": True, "state": "available", "available": True, "current": "1.9.1", "latest": "1.9.2",
                   "message": "Odicto 1.9.2 is available."}
        with mock.patch.object(setup_web, "check_update_status", return_value=dict(payload)) as check:
            status, headers, body = self._req("GET", "/updates", headers={"X-Odicto-Token": TOKEN})
        check.assert_called_once_with()
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertTrue(headers.get("Content-Type", "").startswith("application/json"))
        self.assertEqual(json.loads(body), payload)

    def test_get_updates_requires_token_header(self) -> None:
        with mock.patch.object(setup_web, "check_update_status") as check:
            for path in ("/updates", "/updates/progress"):
                status, _, _ = self._req("GET", path)
                self.assertEqual(status, 403)
                status, _, _ = self._req("GET", path, headers={"X-Odicto-Token": "wrong"})
                self.assertEqual(status, 403)
        check.assert_not_called()

    def test_get_updates_rejects_foreign_hosts_and_origins(self) -> None:
        with mock.patch.object(setup_web, "check_update_status") as check:
            status, _, _ = self._req("GET", "/updates", host="evil.example:80")
            self.assertEqual(status, 403)
            status, _, _ = self._req("GET", "/updates", headers={"Origin": "https://evil.example"})
            self.assertEqual(status, 403)
        check.assert_not_called()

    def test_checking_again_asks_the_network_again(self) -> None:
        with mock.patch.object(setup_web, "reset_update_check_cache") as reset, \
                mock.patch.object(setup_web, "check_update_status", return_value={"state": "current"}):
            self.get("/updates")
            reset.assert_not_called()
            self.get("/updates?again=1")
            reset.assert_called_once_with()

    def test_progress_names_the_step(self) -> None:
        with mock.patch.object(setup_web, "update_step", return_value="install"):
            self.assertEqual(self.get("/updates/progress"), {"step": "install"})

    def test_post_updates_still_prepares_the_update(self) -> None:
        with mock.patch.object(setup_web, "prepare_update", return_value={"ok": True, "message": "m"}) as prepare, \
                mock.patch.object(setup_web, "check_update_status") as check:
            status, headers, body = self._req(
                "POST", "/updates", b"_odicto_token=" + TOKEN.encode(),
                {"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(json.loads(body), {"ok": True, "message": "m"})
        prepare.assert_called_once_with()
        check.assert_not_called()


class InstallAndRestartTests(_ManagedHome, _Server):
    """One click in Setup: POST /updates/install, and Start while a release waits."""

    def setUp(self) -> None:
        super().setUp()
        (self.home / "launcher.py").write_text("# stand-in", encoding="utf-8")
        self.installed = mock.patch.object(setup_web.managed_updates, "install")
        self.install = self.installed.start()
        self.addCleanup(self.installed.stop)
        preflight = mock.patch("platforms.preflight.environment_problems", return_value=[])
        preflight.start()
        self.addCleanup(preflight.stop)
        self.serve()

    def closed(self) -> bool:
        self.thread.join(timeout=10)
        return not self.thread.is_alive()

    def start(self, body=b""):
        """POST /start with the stable launcher stood in; returns the answer and what it was run with."""
        with mock.patch.object(setup_web.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0)) as run:
            answer = self.post("/start", body)
        return answer, [call.args[0][2:] for call in run.call_args_list]

    def test_install_starts_the_operation_and_closes_setup(self) -> None:
        self.stage()
        answer = self.post("/updates/install")
        self.install.assert_called_once_with(str(self.home), self.port)
        self.assertEqual((answer["ok"], answer["restarting"], answer["run"], answer["version"]), (True, True, "run-one", "1.9.2"))
        self.assertIn("Odicto", answer["hint"])
        self.assertTrue(self.closed(), "Setup stayed open, so nothing could be installed")

    def test_with_nothing_waiting_nothing_is_closed(self) -> None:
        answer = self.post("/updates/install")
        self.assertEqual(answer, {"ok": False, "message": "Odicto 1.9.1 is up to date."})
        self.install.assert_not_called()
        self.assertFalse(self.server_stopped())

    def server_stopped(self) -> bool:
        self.thread.join(timeout=0.3)
        return not self.thread.is_alive()

    def test_running_subtitles_or_a_model_download_are_not_cut_off(self) -> None:
        self.stage()
        jobs = mock.Mock()
        jobs.active_target.return_value = ("whisper", "tiny.en")
        with mock.patch.object(setup_web, "_TRANSCRIPTIONS", jobs):
            answer = self.post("/updates/install")
        self.assertEqual(answer, {"ok": False, "message": "Wait for the subtitles or the model download to "
                                                          "finish, then try again."})
        self.install.assert_not_called()
        self.assertFalse(self.server_stopped())

    def test_an_operation_that_cannot_be_started_keeps_setup_open(self) -> None:
        self.stage()
        self.install.side_effect = RuntimeError("no launcher")
        answer = self.post("/updates/install")
        self.assertEqual(answer, {"ok": False, "message": "Odicto could not start the update. Try again."})
        self.assertFalse(self.server_stopped())

    def test_start_installs_a_waiting_release_on_the_way(self) -> None:
        # Bug 22: Start in Setup passed --no-auto-updates, so this way of starting never updated.
        self.stage()
        answer, ran = self.start()
        self.assertEqual((answer["ok"], answer["restarting"]), (True, True))
        self.install.assert_called_once_with(str(self.home), self.port)
        self.assertEqual(ran, [])
        self.assertTrue(self.closed())

    def test_start_is_an_ordinary_start_otherwise(self) -> None:
        cases = {"nothing waiting": (None, b""),
                 "a rolled back release": ({"schema": 1, "blocked_version": "v1.9.2"}, b""),
                 "automatic updates off": ({"schema": 1, "automatic_updates": False}, b""),
                 "changes not saved on the page": ({"schema": 1}, b"unsaved=1")}
        for name, (marker, body) in cases.items():
            with self.subTest(name):
                if marker is not None:
                    shutil.rmtree(self.home / "releases", True)
                    self.stage(marker=marker)
                answer, ran = self.start(body)
                self.assertEqual(answer, {"ok": True, "message": "Odicto is starting."})
                self.assertEqual(ran, [["run", "start"]])
                self.install.assert_not_called()

    def test_status_says_which_setup_answers(self) -> None:
        # The page reloads when this changes: the Setup after an update has a new token.
        self.assertEqual(self.get("/status")["run"], "run-one")

    def test_status_names_the_release_that_waits(self) -> None:
        self.assertIsNone(self.get("/status")["update"])
        self.stage()
        self.assertEqual(self.get("/status")["update"], {"version": "1.9.2", "state": "ready"})
        (self.home / ".odicto-managed.json").write_text(
            json.dumps({"schema": 1, "blocked_version": "v1.9.2"}), encoding="utf-8")
        self.assertEqual(self.get("/status")["update"], {"version": "1.9.2", "state": "blocked"})

    def test_the_result_of_the_last_install_is_shown_once(self) -> None:
        result = {"version": "1.9.2", "ok": False, "message": "Odicto 1.9.2 did not start.", "time": 5.0}
        (self.home / "update-result.json").write_text(json.dumps(result), encoding="utf-8")
        with mock.patch.object(setup_web, "check_update_status", side_effect=lambda: {"state": "blocked"}):
            first = self.get("/updates")
            second = self.get("/updates")
        self.assertEqual(first["result"], result | {"log": os.path.join(str(setup_web.DATA_ROOT), "update.log")})
        self.assertEqual(second, {"state": "blocked"})



_AVAILABLE = {"ok": True, "state": "available", "latest": "1.9.2", "message": "Odicto 1.9.2 is available."}
_PREPARED = {"ok": True, "state": "ready", "latest": "1.9.2", "message": "Odicto 1.9.2 is ready.", "$after": 3600}
_RESTARTING = {"ok": True, "restarting": True, "run": "old", "version": "1.9.2", "hint": "This page did not come back."}

# Setup as the page sees it during an install: it answers, it is away for a while, and then another one answers.
_SETUP = """(function (comesBack, answer) {
  var run = 'old', status = ANSWERS['/status'];
  ANSWERS['/status'] = function () { return run ? Object.assign({}, status, { run: run }) : null; };
  ANSWERS['POST /updates/install'] = function () {
    setTimeout(function () { run = ''; }, 1000); setTimeout(function () { run = comesBack ? 'new' : ''; }, 20000);
    return answer;
  };
})(%s, %s)"""
_STEPS = """
var said = [];
async function watch(ms) {
  for (; ms > 0; ms -= 200) { var now = text('#update_status'); if (now !== said[said.length - 1]) said.push(now); await wait(200); }
}
function posts() { return CALLS.filter(function (call) { return call[2] === 'POST'; }).map(function (call) { return call[0]; }); }
function reloads() { return CALLS.filter(function (call) { return call[0] === 'reload'; }).length; }
function card() {
  return [text('#update_status'), shows(el('update_note')) ? text('#update_note') : '', text('#check_updates'), !el('updates_dot').hidden];
}
showView('updates');
"""


@needs_node
class UpdatesPageTests(unittest.TestCase):
    """The page of a managed install, on its own markup and script (tests/page_fakes.py)."""

    def page(self, steps: str, answers=None, comes_back: bool = True, **more):
        return use_page(_STEPS + steps, page={"managed": True}, answers=answers,
                        answers_code=_SETUP % (json.dumps(comes_back), json.dumps(_RESTARTING)), **more)

    def install(self, steps: str, answers=None, **more):
        return self.page(steps, {"GET /updates": _AVAILABLE, "POST /updates": _PREPARED,
                                 "/updates/progress": [{"step": "download"}, {"step": "install"}, {"step": "verify"}],
                                 **(answers or {})}, **more)

    def test_updates_nav_item_carries_a_hidden_info_dot(self) -> None:
        button = re.search(r'<button type="button" class="nav-item" data-view="updates".*?</button>', PAGE, re.S)
        self.assertIsNotNone(button)
        self.assertIn('<span class="nav-dot" id="updates_dot" hidden aria-hidden="true"></span>', button.group(0))
        # An update is information, not something missing: its dot is blue, here and on Settings.
        self.assertRegex(PAGE, r"\n\.nav-dot\.news, #updates_dot \{[^}]* background: var\(--moon\); \}")

    def test_the_script_passes_node_check(self) -> None:
        script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
            handle.write(script)
        self.addCleanup(os.remove, handle.name)
        result = subprocess.run([shutil.which("node"), "--check", handle.name], capture_output=True, text=True,
                                timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_opening_the_page_offers_the_install(self) -> None:
        shown = self.page("out = [card(), el('nav_dot_settings').className];", {"/updates": _AVAILABLE})
        self.assertEqual(shown, [["Odicto 1.9.2 is available.", "Odicto closes and opens again.",
                                  "Install 1.9.2 and restart", True], "nav-dot news"])

    def test_opening_the_page_is_quiet_offline_and_without_a_managed_install(self) -> None:
        self.assertEqual(self.page("out = [card(), text('#toast_region')];"),
                         [["Installed version", "", "Check for updates", False], ""])
        calls = use_page("out = CALLS.filter(function (call) { return call[0].indexOf('/updates') === 0; });")
        self.assertEqual(calls, [])

    def test_one_click_installs_restarts_and_brings_the_page_back(self) -> None:
        # Bugs 25 and 30: no install button, and no sign of what was happening.
        said, posts, early, late, note = self.install("""
await press('#check_updates'); await watch(18000); var early = reloads(); note = text('#update_note'); await watch(8000);
out = [said, posts(), early, reloads(), note];""")
        self.assertEqual(said, ["Downloading", "Installing", "Checking the new version", "Restarting Odicto"])
        self.assertEqual(posts, ["/updates", "/updates/install"])
        self.assertEqual((early, late), (0, 1))  # not before the new Setup answers: it has a new token
        self.assertEqual(note, "This page comes back by itself.")

    def test_a_page_that_does_not_come_back_says_how_to_open_setup(self) -> None:
        shown = self.install("""
await press('#check_updates'); await watch(170000); out = [text('#update_status')]; await wait(20000);
out.push(text('#update_status'), reloads());""", comes_back=False)
        self.assertEqual(shown, ["Restarting Odicto", "This page did not come back.", 0])  # after three minutes

    def test_changes_that_are_not_saved_are_never_thrown_away(self) -> None:
        shown = self.install("el('POLISH_HOTKEY').value = ''; markDirty(); await press('#check_updates'); out = [text('#update_status'), posts()];")
        self.assertEqual(shown, ["Save or discard your changes first, then install.", []])

    def test_a_change_during_the_download_is_not_thrown_away_either(self) -> None:
        shown = self.install("await press('#check_updates'); el('POLISH_HOTKEY').value = ''; markDirty(); await wait(4000); out = [card(), posts()];")
        self.assertEqual(shown, [["Save or discard your changes first, then install.", "", "Install 1.9.2 and restart", True],
                                 ["/updates"]])

    def test_a_download_that_fails_says_why_and_offers_it_again(self) -> None:
        failed = {"ok": False, "state": "error", "message": "Odicto could not reach GitHub."}
        shown = self.install("await press('#check_updates'); out = [card(), posts(), el('check_updates').getAttribute('aria-disabled')];",
                             {"POST /updates": failed})
        self.assertEqual(shown, [["Odicto could not reach GitHub.", "", "Install 1.9.2 and restart", True], ["/updates"], None])

    def test_the_last_install_is_named_and_can_be_tried_again(self) -> None:
        # Bug 28: a rolled back version showed as "is ready" with nothing to press.
        blocked = {"ok": True, "state": "blocked", "latest": "1.9.2", "message": "taken back",
                   "result": {"ok": False, "message": "Odicto 1.9.2 did not start. Odicto 1.9.1 still works.",
                              "log": "/home/x/data/update.log"}}
        shown = self.install("out = [card()]; await press('#check_updates'); await wait(4000); out.push(posts());",
                             {"GET /updates": blocked})
        self.assertEqual(shown, [["Odicto 1.9.2 did not start. Odicto 1.9.1 still works.",
                                  "Details are in this file: /home/x/data/update.log", "Try again", False],
                                 ["/updates", "/updates/install"]])

    def test_check_for_updates_asks_again(self) -> None:
        current = {"ok": True, "state": "current", "latest": "1.9.1", "message": "Odicto 1.9.1 is up to date."}
        shown = self.page("await press('#check_updates'); out = [CALLS.filter(function (call) { return call[0] === '/updates'; }), card()];",
                          {"/updates": current})
        self.assertEqual(shown, [[["/updates", {}, "GET"], ["/updates", {"again": "1"}, "GET"]],
                                 ["Odicto 1.9.1 is up to date.", "", "Check for updates", False]])

    def test_home_says_when_a_release_waits(self) -> None:
        # Bug 31: an open Setup tab held the update back in silence.
        home = "showView('overview'); out = shows(el('home_update')) ? text('#home_update') : null;"
        ready = {**OFF, "update": {"version": "1.9.2", "state": "ready"}}
        self.assertEqual(self.page(home, status=ready),
                         "Odicto 1.9.2 is ready. Odicto closes and opens again. Install 1.9.2 and restart")
        for update in (None, {"version": "1.9.2", "state": "blocked"}):
            self.assertIsNone(self.page(home, status={**OFF, "update": update}))
        pressed = self.install("showView('overview'); await press('#home_update_button'); out = [CURRENT_VIEW, text('#update_status'), focused()];",
                               status=ready)
        self.assertEqual(pressed, ["updates", "Downloading", "h_updates"])

    def test_a_setup_that_does_not_come_back_leaves_no_dead_button(self) -> None:
        """The wait ended, and "Install" and "Start" took no press for as long as the page was open."""
        install = self.install("await press('#check_updates'); await wait(200000); var before = posts().length; ANSWERS['POST /updates'] = null; await press('#check_updates');"
                               "await wait(100); out = [text('#check_updates'), text('#update_status'), posts().slice(before)];", comes_back=False)
        self.assertEqual(install, ["Install 1.9.2 and restart", "Could not reach Setup. Reopen Setup and try again.", ["/updates"]])
        start = self.page("ANSWERS['/start'] = ANSWERS['POST /updates/install']; showView('overview'); await press('#start_button');"
                          "ANSWERS['/start'] = null; await wait(200000); showView('overview'); await press('#start_button'); await wait(100);"
                          "out = [text('#start_button'), text('#setup_result'), posts().filter(function (path) { return path === '/start'; }).length];"
                          "showView('updates'); out.push(text('#check_updates')); await press('#check_updates'); await wait(100); out.push(posts().pop());", comes_back=False)
        self.assertEqual(start, ["Start Odicto", "Could not reach Setup.", 2, "Install 1.9.2 and restart", "/updates"])

    def test_a_setup_that_comes_back_late_brings_the_page_back_too(self) -> None:
        """The person opened Setup by hand, as the page told them, and the first page took no press any more."""
        late = "ANSWERS['/status'] = Object.assign({}, %s, { run: 'new' }); await wait(6000);" % json.dumps(OFF)
        shown = self.install("await press('#check_updates'); await wait(200000);" + late + "out = [reloads(), shows(el('renewed_banner'))];", comes_back=False)
        self.assertEqual(shown[0], 1)
        typed = self.install("await press('#check_updates'); await wait(200000); el('POLISH_HOTKEY').value = ''; markDirty();" + late +
                             "out = [reloads(), text('#renewed_banner'), shows(el('savebar'))]; await press('#renewed_reload'); out.push(reloads());", comes_back=False)
        self.assertEqual(typed, [0, "Setup was opened again, so this page is out of date. Copy what you typed first. Reload the page", False, 1])

    def test_a_page_that_waits_for_nothing_is_never_loaded_again_by_itself(self) -> None:
        """A transcript or a text can stand on it."""
        shown = self.page("ANSWERS['/status'] = Object.assign({}, %s, { run: 'new' }); await wait(6000); out = [reloads(), text('#renewed_banner'), shows(el('renewed_banner'))];"
                          "el('POLISH_HOTKEY').value = ''; markDirty(); await wait(5000); out.push(shows(el('savebar')), text('#renewed_copy'));" % json.dumps(OFF))
        self.assertEqual(shown, [0, "Setup was opened again, so this page is out of date. Reload the page", True, False, "Copy what you typed first."])

    def test_start_that_installs_waits_for_setup_to_come_back(self) -> None:
        shown = self.page("ANSWERS['/start'] = ANSWERS['POST /updates/install']; showView('overview'); await press('#start_button');"
                          "out = [CURRENT_VIEW, text('#update_status'), reloads()]; await wait(26000); out.push(reloads());")
        self.assertEqual(shown, ["updates", "Restarting Odicto", 0, 1])
        dirty = self.page("showView('overview'); el('POLISH_HOTKEY').value = ''; markDirty(); await press('#start_button');"
                          "out = CALLS.filter(function (call) { return call[0] === '/start'; });",
                          {"/start": {"ok": True, "message": "Odicto is starting."}})
        self.assertEqual(dirty, [["/start", {"unsaved": "1"}, "POST"]])


if __name__ == "__main__":
    unittest.main()
