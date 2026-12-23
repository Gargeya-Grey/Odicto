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
from tests.test_setup_structure import PAGE, SCRIPT, functions, run_node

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
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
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
        self.assertEqual((answer["ok"], answer["restarting"], answer["run"]), (True, True, "run-one"))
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



# Runs the page's real update script against a small DOM stub. ANSWERS maps "METHOD url" to the answers
# in turn (the last one repeats; "throw" is offline, "hold" answers after 20 turns). Time is a counter,
# so the three minutes pass at once. ACT runs after the check the page makes as it opens.
_NODE_HARNESS = r"""
var NOW = 0, TURNS = [], said = [], calls = [], reloaded = 0, views = [];
Date.now = function () { return NOW; };
var realImmediate = setImmediate;
setTimeout = function (f, ms) { realImmediate(function () { NOW += ms || 0; f(); }); };
var timers = {}, nextTimer = 0;
setInterval = function (f) { var id = ++nextTimer; timers[id] = true;
  (function again() { realImmediate(function () { if (!timers[id]) return; f(); realImmediate(again); }); })(); return id; };
clearInterval = function (id) { delete timers[id]; };
var nodes = {};
function node(id, extra) {
  var n = Object.assign({ id: id, hidden: false, disabled: false, listeners: {}, text: '',
    addEventListener: function (e, f) { this.listeners[e] = f; },
    appendChild: function (child) { this.textContent = this.textContent + child.textContent; } }, extra || {});
  Object.defineProperty(n, 'textContent', { get: function () { return this.text; },
    set: function (v) { this.text = String(v); if (id === 'update_status') said.push(this.text); } });
  Object.defineProperty(n, 'innerHTML', { set: function () { this.text = ''; } });
  nodes[id] = n;
  return n;
}
['updates_dot', 'update_status', 'update_note', 'check_updates', 'home_update', 'home_update_title',
 'home_update_button', 'start_button', 'setup_result', 'offline_banner'].forEach(function (id) { node(id); });
node('view-updates', { hidden: VIEW_HIDDEN });
nodes.updates_dot.hidden = nodes.home_update.hidden = nodes.update_note.hidden = true;
nodes.update_status.text = 'Installed version';
nodes.check_updates.text = 'Check for updates';
var document = { createTextNode: function (t) { return { textContent: t }; }, getElementById: function (id) { return nodes[id]; } };
var location = { reload: function () { reloaded += 1; } };
function el(id) { return nodes[id] || null; }
function showView(name) { views.push(name); }
function setStatusText(id, text) { el(id).textContent = text; }
var DIRTY = false;
var SETUP_PERMISSION = null, HERO_VIEW = '';
function setupActionLabel() { return 'Start Odicto'; }
function pollStatus() {}
function fetch(url, options) {
  var key = ((options && options.method) || 'GET') + ' ' + url;
  calls.push(options && options.body && String(options.body) ? key + ' ' + options.body : key);
  var queue = ANSWERS[key] || ['throw'];
  var answer = queue.length > 1 ? queue.shift() : queue[0];
  if (answer === 'throw') return Promise.reject(new Error('offline'));
  var held = answer && answer.hold;
  return new Promise(function (resolve) {
    var wait = held ? 20 : 0;
    (function turn() { if (wait-- > 0) return realImmediate(turn);
      resolve({ ok: true, json: function () { return Promise.resolve(answer); } }); })();
  });
}
SCRIPT
function settle() { return new Promise(function (done) { var n = 2000; (function turn() {
  if (n-- > 0) return realImmediate(turn); done(); })(); }); }
(async function () {
  await settle();
  ACT;
  await settle();
  console.log(JSON.stringify({ calls: calls, said: said, note: nodes.update_note.hidden ? '' : nodes.update_note.text,
    button: nodes.check_updates.textContent, dot: !nodes.updates_dot.hidden, reloaded: reloaded, views: views,
    home: nodes.home_update.hidden ? null : [nodes.home_update_title.text, nodes.home_update_button.text] }));
})();
"""

_AVAILABLE = {"ok": True, "state": "available", "latest": "1.9.2", "message": "Odicto 1.9.2 is available."}
_PREPARED = {"ok": True, "state": "ready", "latest": "1.9.2", "message": "Odicto 1.9.2 is ready.", "hold": True}
_RESTARTING = {"ok": True, "restarting": True, "run": "old", "hint": "This page did not come back."}


class UpdatesPageTests(unittest.TestCase):
    def setUp(self) -> None:
        if not shutil.which("node"):
            self.skipTest("node not available for the JS checks")

    def page(self, answers: dict, act: str = "", view_hidden: bool = False) -> dict:
        start = SCRIPT.index("var updateClicked = false;")
        end = SCRIPT.index("autoCheckUpdates();\n", start) + len("autoCheckUpdates();\n")
        script = SCRIPT[start:end] + functions("startOdicto")
        source = ("var ANSWERS = %s, VIEW_HIDDEN = %s;\n" % (json.dumps(answers), json.dumps(view_hidden))
                  + _NODE_HARNESS.replace("SCRIPT", script).replace("ACT", act))
        return run_node(source)

    def clicking(self, answers: dict, before: str = "") -> dict:
        return self.page(answers, before + "nodes.check_updates.listeners.click()")

    def install_answers(self, **change) -> dict:
        answers = {"GET /updates": [_AVAILABLE], "POST /updates": [_PREPARED],
                   "GET /updates/progress": [{"step": "download"}, {"step": "install"}, {"step": "verify"}],
                   "POST /updates/install": [_RESTARTING],
                   "GET /status": [{"run": "old"}, "throw", {"run": "new"}]}
        return answers | change

    def test_updates_nav_item_carries_a_hidden_info_dot(self) -> None:
        button = re.search(r'<button type="button" class="nav-item" data-view="updates".*?</button>', PAGE)
        self.assertIsNotNone(button)
        self.assertIn('<span class="nav-dot" id="updates_dot" hidden aria-hidden="true"></span>', button.group(0))
        self.assertIn("#updates_dot { background: var(--moon); }", PAGE)  # an update is information, not the chosen page

    def test_the_script_passes_node_check(self) -> None:
        script = re.search(r"<script>(.*?)</script>", PAGE, re.S).group(1)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
            handle.write(script)
        self.addCleanup(os.remove, handle.name)
        result = subprocess.run([shutil.which("node"), "--check", handle.name], capture_output=True, text=True,
                                timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_opening_the_page_offers_the_install(self) -> None:
        shown = self.page({"GET /updates": [_AVAILABLE]})
        self.assertEqual((shown["said"], shown["button"], shown["dot"], shown["note"]),
                         (["Odicto 1.9.2 is available."], "Install 1.9.2 and restart", True,
                          "Odicto closes and opens again."))

    def test_opening_the_page_is_quiet_offline_and_without_a_managed_install(self) -> None:
        offline = self.page({})
        self.assertEqual((offline["said"], offline["button"], offline["dot"]), ([], "Check for updates", False))
        self.assertEqual(self.page({}, view_hidden=True)["calls"], [])

    def test_one_click_installs_restarts_and_brings_the_page_back(self) -> None:
        # Bugs 25 and 30: no install button, and no sign of what was happening.
        shown = self.clicking(self.install_answers())
        steps = [words for index, words in enumerate(shown["said"]) if words != shown["said"][index - 1]]
        self.assertEqual(steps, ["Odicto 1.9.2 is available.", "Downloading", "Installing",
                                 "Checking the new version", "Restarting Odicto"])
        posts = [call for call in shown["calls"] if call.startswith("POST")]
        self.assertEqual(posts, ["POST /updates", "POST /updates/install"])
        self.assertEqual(shown["calls"].count("GET /status"), 3)
        self.assertEqual(shown["reloaded"], 1)  # the new Setup has a new token

    def test_a_page_that_does_not_come_back_says_how_to_open_setup(self) -> None:
        shown = self.clicking(self.install_answers(**{"GET /status": ["throw"]}))
        self.assertEqual((shown["said"][-1], shown["reloaded"]), ("This page did not come back.", 0))
        self.assertEqual(shown["calls"].count("GET /status"), 90)  # every two seconds for three minutes

    def test_changes_that_are_not_saved_are_never_thrown_away(self) -> None:
        shown = self.clicking(self.install_answers(), before="DIRTY = true; ")
        self.assertEqual(shown["said"][-1], "Save or discard your changes first, then install.")
        self.assertEqual([call for call in shown["calls"] if call.startswith("POST")], [])

    def test_a_download_that_fails_says_why_and_offers_it_again(self) -> None:
        failed = {"ok": False, "state": "error", "message": "Odicto could not reach GitHub."}
        shown = self.clicking(self.install_answers(**{"POST /updates": [failed]}))
        self.assertEqual((shown["said"][-1], shown["button"], shown["reloaded"]),
                         ("Odicto could not reach GitHub.", "Install 1.9.2 and restart", 0))
        self.assertNotIn("POST /updates/install", shown["calls"])

    def test_the_last_install_is_named_and_can_be_tried_again(self) -> None:
        # Bug 28: a rolled back version showed as "is ready" with nothing to press.
        blocked = {"ok": True, "state": "blocked", "latest": "1.9.2", "message": "taken back",
                   "result": {"ok": False, "message": "Odicto 1.9.2 did not start. Odicto 1.9.1 still works.",
                              "log": "/home/x/data/update.log"}}
        shown = self.page({"GET /updates": [blocked]})
        self.assertEqual((shown["said"], shown["button"], shown["dot"], shown["note"]),
                         (["Odicto 1.9.2 did not start. Odicto 1.9.1 still works."], "Try again", False,
                          "Details are in this file: /home/x/data/update.log"))
        again = self.clicking(self.install_answers(**{"GET /updates": [blocked]}))
        self.assertIn("POST /updates/install", again["calls"])

    def test_check_for_updates_asks_again(self) -> None:
        current = {"ok": True, "state": "current", "latest": "1.9.1", "message": "Odicto 1.9.1 is up to date."}
        shown = self.clicking({"GET /updates": [current], "GET /updates?again=1": [current]})
        self.assertEqual(shown["calls"], ["GET /updates", "GET /updates?again=1"])
        self.assertEqual((shown["said"][-1], shown["button"], shown["dot"]),
                         ("Odicto 1.9.1 is up to date.", "Check for updates", False))

    def test_home_says_when_a_release_waits(self) -> None:
        # Bug 31: an open Setup tab held the update back in silence.
        ready = self.page({}, "followUpdate({version: '1.9.2', state: 'ready'})")
        self.assertEqual(ready["home"], ["Odicto 1.9.2 is ready.", "Install 1.9.2 and restart"])
        for update in ("null", "{version: '1.9.2', state: 'blocked'}"):
            self.assertIsNone(self.page({}, "followUpdate(%s)" % update)["home"])
        self.assertIn("renderStatus(s);\n    followUpdate(s.update);\n", SCRIPT)

    def test_start_that_installs_waits_for_setup_to_come_back(self) -> None:
        answers = {"POST /start": [_RESTARTING], "GET /status": [{"run": "new"}]}
        shown = self.page(answers, "startOdicto()")
        self.assertEqual((shown["views"], shown["reloaded"]), (["updates"], 1))
        dirty = self.page({"POST /start": [{"ok": True, "message": "Odicto is starting."}]},
                          "DIRTY = true; startOdicto()")
        self.assertIn("POST /start unsaved=1", dirty["calls"])


if __name__ == "__main__":
    unittest.main()
