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

TOKEN = "test-token-updates"
DIRECTORY = "v1.9.2-" + "a" * 12 + "-" + "b" * 8
DIGEST = "c" * 64
AUTOMATIC_NEXT = "Close Setup and quit Odicto. The update will install when you start Odicto from its usual launcher."
MANUAL_NEXT = "Automatic updates are off. Close Setup and quit Odicto, then run odicto update."
BLOCKED_NEXT = "This version was rolled back. To retry it, close Setup, quit Odicto, and run odicto update."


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

    def check(self, stdout: str = "v1.9.1\n"):
        """check_update_status() with `launcher.py check` printing stdout; returns (result, run mock)."""
        completed = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
        with mock.patch.object(setup_web.subprocess, "run", return_value=completed) as run:
            return setup_web.check_update_status(), run


class CheckUpdateStatusTests(_ManagedHome):
    def test_unmanaged_install_reports_unmanaged_without_running_anything(self) -> None:
        with mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": ""}), \
                mock.patch.object(setup_web.subprocess, "run") as run:
            result = setup_web.check_update_status()
        run.assert_not_called()
        self.assertEqual(result, {"ok": False, "state": "unmanaged", "available": False, "current": "1.9.1",
                                  "latest": "", "message": "Updates in Setup require a managed install."})

    def test_staged_newer_release_is_ready_with_automatic_updates_on(self) -> None:
        self.stage()
        before = _snapshot(self.home)
        result, run = self.check()
        run.assert_not_called()  # a staged release answers without the network
        self.assertEqual(result, {"ok": True, "state": "ready", "available": True, "current": "1.9.1",
                                  "latest": "1.9.2", "message": "Odicto 1.9.2 is ready. " + AUTOMATIC_NEXT})
        self.assertEqual(_snapshot(self.home), before)  # read-only

    def test_staged_newer_release_with_automatic_updates_off(self) -> None:
        self.stage(marker={"schema": 1, "automatic_updates": False})
        result, run = self.check()
        run.assert_not_called()
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["message"], "Odicto 1.9.2 is ready. " + MANUAL_NEXT)

    def test_staged_release_that_was_rolled_back_says_blocked(self) -> None:
        self.stage(marker={"schema": 1, "automatic_updates": True, "blocked_version": "v1.9.2"})
        result, run = self.check()
        run.assert_not_called()
        self.assertEqual(result["state"], "blocked")
        self.assertFalse(result["available"])
        self.assertEqual(result["message"], "Odicto 1.9.2 is ready. " + BLOCKED_NEXT)

    def test_published_release_that_was_rolled_back_says_blocked(self) -> None:
        (self.home / ".odicto-managed.json").write_text(
            json.dumps({"schema": 1, "blocked_version": "v1.10.0"}), encoding="utf-8")
        result, _ = self.check("v1.10.0\n")
        self.assertEqual(result["state"], "blocked")
        self.assertFalse(result["available"])
        self.assertIn("rolled back", result["message"])

    def test_check_update_status_caches_within_ttl(self) -> None:
        completed = subprocess.CompletedProcess([], 0, stdout="v1.10.0\n", stderr="")
        with mock.patch.object(setup_web.subprocess, "run", return_value=completed) as run:
            first = setup_web.check_update_status()
            second = setup_web.check_update_status()
        self.assertEqual(first, second)
        run.assert_called_once()

    def test_staged_release_without_a_ready_record_is_ignored(self) -> None:
        self.stage(ready=False)
        result, run = self.check("v1.9.1\n")
        run.assert_called_once()
        self.assertEqual(result["state"], "current")

    def test_staged_release_that_is_not_newer_falls_through_to_the_check(self) -> None:
        self.stage("v1.9.1")
        result, run = self.check("v1.9.1\n")
        run.assert_called_once()
        self.assertEqual(result["state"], "current")

    def test_newer_published_release_is_available(self) -> None:
        result, run = self.check("  v1.10.0\n")
        self.assertEqual(result, {
            "ok": True, "state": "available", "available": True, "current": "1.9.1", "latest": "1.10.0",
            "message": "Odicto 1.10.0 is available. Click Download update to prepare it without interrupting dictation."})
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

    def test_prepare_update_keeps_its_three_next_steps(self) -> None:
        cases = (({"blocked": True, "automatic": True}, BLOCKED_NEXT),
                 ({"blocked": False, "automatic": True}, AUTOMATIC_NEXT),
                 ({"blocked": False, "automatic": False}, MANUAL_NEXT))
        for flags, next_step in cases:
            stdout = json.dumps({"version": "1.9.2", "ready": True, **flags})
            completed = subprocess.CompletedProcess([], 0, stdout=stdout, stderr="")
            with self.subTest(**flags), mock.patch.object(setup_web.subprocess, "run", return_value=completed):
                self.assertEqual(setup_web.prepare_update(),
                                 {"ok": True, "message": "Odicto 1.9.2 is ready. " + next_step})


class UpdatesRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = setup_web._SetupServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = TOKEN
        self.server.odicto_last_request = time.monotonic()
        self.server.odicto_bye_at = None
        self.server.odicto_clients = {}
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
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

    def test_get_updates_returns_the_status_as_uncached_json(self) -> None:
        payload = {"ok": True, "state": "available", "available": True, "current": "1.9.1", "latest": "1.9.2",
                   "message": "Odicto 1.9.2 is available."}
        with mock.patch.object(setup_web, "check_update_status", return_value=payload) as check:
            status, headers, body = self._req("GET", "/updates", headers={"X-Odicto-Token": TOKEN})
        check.assert_called_once_with()
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertTrue(headers.get("Content-Type", "").startswith("application/json"))
        self.assertEqual(json.loads(body), payload)

    def test_get_updates_requires_token_header(self) -> None:
        with mock.patch.object(setup_web, "check_update_status") as check:
            status, _, _ = self._req("GET", "/updates")
            self.assertEqual(status, 403)
            status, _, _ = self._req("GET", "/updates", headers={"X-Odicto-Token": "wrong"})
            self.assertEqual(status, 403)
        check.assert_not_called()

    def test_get_updates_rejects_foreign_hosts_and_origins(self) -> None:
        with mock.patch.object(setup_web, "check_update_status") as check:
            status, _, _ = self._req("GET", "/updates", host="evil.example:80")
            self.assertEqual(status, 403)
            status, _, _ = self._req("GET", "/updates", headers={"Origin": "https://evil.example"})
            self.assertEqual(status, 403)
        check.assert_not_called()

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


# Runs the page's real update script against a small DOM stub. The prefix defines FETCH_RESULT (the
# answer to every fetch, or "throw" for offline), VIEW_HIDDEN (Setup renders no Updates view) and
# CLICK (press Check for updates once after the script loads).
_NODE_HARNESS = r"""
var nodes = {};
function node(id, extra) { nodes[id] = Object.assign({ id: id, hidden: false, textContent: '', disabled: false,
  listeners: {}, addEventListener: function (n, f) { this.listeners[n] = f; } }, extra || {}); }
node('view-updates', { hidden: VIEW_HIDDEN });
node('updates_dot', { hidden: true });
node('update_status', { textContent: 'Installed version' });
node('check_updates', { textContent: 'Check for updates' });
function el(id) { return nodes[id] || null; }
var calls = [];
function fetch(url, options) {
  calls.push([url, (options && options.method) || 'GET']);
  if (FETCH_RESULT === 'throw') return Promise.reject(new Error('offline'));
  return Promise.resolve({ ok: true, json: function () { return Promise.resolve(FETCH_RESULT); } });
}
SCRIPT
if (CLICK) nodes.check_updates.listeners.click({ currentTarget: nodes.check_updates });
setTimeout(function () {
  console.log(JSON.stringify({ calls: calls, dot: nodes.updates_dot.hidden, status: nodes.update_status.textContent,
                               label: nodes.check_updates.textContent }));
}, 20);
"""


class UpdatesPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from tests import test_equivalence
        cls.page = test_equivalence._render_page(test_equivalence._PAGE_STATES["fresh_empty_env"])
        cls.js = re.search(r"<script>(.*?)</script>", cls.page, re.S).group(1)
        start = cls.js.index("var updateClicked = false;")
        end = cls.js.index("autoCheckUpdates();\n", start) + len("autoCheckUpdates();\n")
        cls.update_script = cls.js[start:end]

    def _node(self, source: str, *args: str) -> subprocess.CompletedProcess:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available for the JS checks")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
            handle.write(source)
            path = handle.name
        self.addCleanup(os.remove, path)
        return subprocess.run([node, *args, path], capture_output=True, text=True, timeout=30)

    def test_updates_nav_item_carries_a_hidden_info_dot(self) -> None:
        button = re.search(r'<button type="button" class="nav-item" data-view="updates".*?</button>', self.page)
        self.assertIsNotNone(button)
        self.assertIn('<span class="nav-dot" id="updates_dot" hidden aria-hidden="true"></span>', button.group(0))
        self.assertIn("#updates_dot { background: var(--moon); }", self.page)  # an update is information, not the chosen page

    def test_page_script_checks_updates_on_open_and_passes_node_check(self) -> None:
        self.assertIn("fetch('/updates', { cache: 'no-store' })", self.js)
        self.assertIn("\nautoCheckUpdates();\n", self.js)
        result = self._node(self.js, "--check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def _run(self, fetch_result, view_hidden: bool = False, click: bool = False) -> dict:
        prefix = "var FETCH_RESULT = %s, VIEW_HIDDEN = %s, CLICK = %s;\n" % (
            json.dumps(fetch_result), json.dumps(view_hidden), json.dumps(click))
        source = prefix + _NODE_HARNESS.replace("SCRIPT", self.update_script)
        result = self._node(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_auto_check_shows_each_state_on_the_updates_view(self) -> None:
        cases = {
            "available": (False, "Odicto 1.9.2 is available. x", "Download update"),
            "ready": (False, "Odicto 1.9.2 is ready. x", "Check again"),
            "current": (True, "Odicto 1.9.1 is up to date.", "Check for updates"),
            "error": (True, "Installed version", "Check for updates"),
        }
        for state, (dot_hidden, status, label) in cases.items():
            message = status if state != "error" else "Could not check for updates right now."
            with self.subTest(state=state):
                shown = self._run({"state": state, "message": message})
                self.assertEqual(shown["calls"], [["/updates", "GET"]])
                self.assertEqual((shown["dot"], shown["status"], shown["label"]), (dot_hidden, status, label))

    def test_auto_check_is_quiet_offline_and_skipped_without_a_managed_install(self) -> None:
        offline = self._run("throw")
        self.assertEqual((offline["dot"], offline["status"], offline["label"]),
                         (True, "Installed version", "Check for updates"))
        unmanaged = self._run({"state": "available", "message": "m"}, view_hidden=True)
        self.assertEqual(unmanaged["calls"], [])
        self.assertTrue(unmanaged["dot"])

    def test_check_button_result_sets_the_dot_and_label(self) -> None:
        ready = self._run({"ok": True, "message": "Odicto 1.9.2 is ready. Close Setup."}, view_hidden=True, click=True)
        self.assertEqual(ready["calls"], [["/updates", "POST"]])
        self.assertEqual((ready["dot"], ready["status"], ready["label"]),
                         (False, "Odicto 1.9.2 is ready. Close Setup.", "Check again"))
        current = self._run({"ok": True, "message": "Odicto 1.9.1 is up to date."}, view_hidden=True, click=True)
        self.assertEqual((current["dot"], current["label"]), (True, "Check for updates"))


if __name__ == "__main__":
    unittest.main()
