"""Lifetime and status routes of the local setup server.

The server lives only while a setup page is open: the page polls /status with its own
client id and says goodbye on close. One setup server per computer: a second launch
shows the open page instead of starting another.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import re
import tempfile
import threading
import time
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import setup_web
from tests.page_fakes import OFF, needs_node, use_page

TOKEN = "test-token-lifecycle"


def _serve(server) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    return thread


class _ServerCase(unittest.TestCase):
    """A real loopback _SetupServer with the lifetime attributes run_server sets."""

    def setUp(self) -> None:
        self.server = setup_web._SetupServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = TOKEN
        self.server.odicto_last_request = time.monotonic()
        self.server.odicto_bye_at = None
        self.server.odicto_clients = {}
        self.port = self.server.server_address[1]
        self.thread = _serve(self.server)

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

    def _post(self, path, body=b"", token=TOKEN):
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token is not None:
            body = (body + b"&" if body else b"") + b"_odicto_token=" + token.encode()
        return self._req("POST", path, body, headers)


class StatusRouteTests(_ServerCase):
    def test_status_is_json_names_the_service_and_is_not_cached(self) -> None:
        with mock.patch.object(setup_web, "app_version", lambda: "9.9.9"):
            status, headers, body = self._req("GET", "/status")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        payload = json.loads(body)
        self.assertEqual(payload["service"], "odicto-setup")
        self.assertEqual(payload["version"], "9.9.9")
        self.assertEqual(
            set(payload), {"service", "version", "running", "ready", "state", "microphone", "admin",
                           "install_id", "waiting_for", "waiting_detail", "permission",
                           "mac_permissions_ready", "retiring", "speech_engine", "graphics_card", "notices",
                           "crashed_at", "run", "update", "settings"}
        )
        self.assertEqual(payload["install_id"], setup_web._install_id())

    def test_every_write_of_the_settings_changes_the_status(self) -> None:
        """So an open page notices that another window, the tray or Odicto saved something."""
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(setup_web, "ENV_PATH", os.path.join(folder, ".env")):
            stamps = [json.loads(self._req("GET", "/status")[2])["settings"]]
            for scheme in ("dark", "light"):
                setup_web.set_env_key("SETUP_SCHEME", scheme)
                time.sleep(0.02)  # the clock of a file system has steps
                stamps.append(json.loads(self._req("GET", "/status")[2])["settings"])
        self.assertEqual((stamps[0], len(set(stamps))), ("", 3), stamps)

    def test_reads_check_the_host_header(self) -> None:
        for path in ("/status", "/", "/assets/fonts/InstrumentSans-VF.ttf"):
            status, _, _ = self._req("GET", path, host="evil.example:80")
            self.assertEqual(status, 403, path)

    def test_status_with_a_client_id_registers_that_page(self) -> None:
        self._req("GET", "/status?c=abcdef0123456789")
        self.assertIn("abcdef0123456789", self.server.odicto_clients)

    def test_malformed_client_ids_are_ignored(self) -> None:
        for bad in ("short", "x" * 41, "%3Cscript%3E00000", ""):
            self._req("GET", "/status?c=" + bad)
        self.assertEqual(self.server.odicto_clients, {})

    def test_client_map_is_capped(self) -> None:
        for n in range(setup_web._MAX_CLIENTS + 5):
            self._req("GET", "/status?c=client%08d" % n)
        self.assertEqual(len(self.server.odicto_clients), setup_web._MAX_CLIENTS)
        self.assertIn("client%08d" % (setup_web._MAX_CLIENTS + 4), self.server.odicto_clients)

    def test_font_is_served_and_other_asset_paths_are_not(self) -> None:
        status, headers, body = self._req("GET", "/assets/fonts/InstrumentSans-VF.ttf")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "font/ttf")
        self.assertGreater(len(body), 10_000)
        for path in ("/assets/fonts/../../.env", "/assets/fonts/other.ttf", "/assets/odicto.ico"):
            status, _, _ = self._req("GET", path)
            self.assertEqual(status, 404, path)

    def test_page_refuses_to_be_framed(self) -> None:
        """A framed page carries its own token, so a disguised click would be accepted."""
        status, headers, _ = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy", ""))

    def test_page_has_no_leftover_template_tokens(self) -> None:
        status, _, body = self._req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"/assets/fonts/InstrumentSans-VF.ttf", body)
        self.assertEqual(re.findall(rb"__[A-Z][A-Z0-9_]+__", body), [])


class GoodbyeRouteTests(_ServerCase):
    def test_goodbye_marks_the_time_and_forgets_that_page(self) -> None:
        self._req("GET", "/status?c=pageAAAA1111")
        self._req("GET", "/status?c=pageBBBB2222")
        status, _, _ = self._post("/bye", b"_odicto_client=pageAAAA1111")
        self.assertEqual(status, 204)
        self.assertIsNotNone(self.server.odicto_bye_at)
        self.assertNotIn("pageAAAA1111", self.server.odicto_clients)
        self.assertIn("pageBBBB2222", self.server.odicto_clients)

    def test_goodbye_does_not_count_as_a_request(self) -> None:
        before = self.server.odicto_last_request
        self._post("/bye", b"_odicto_client=pageAAAA1111")
        self.assertEqual(self.server.odicto_last_request, before)
        self.assertGreaterEqual(self.server.odicto_bye_at, before)

    def test_goodbye_needs_the_token(self) -> None:
        for token in (None, "wrong"):
            status, _, _ = self._post("/bye", token=token)
            self.assertEqual(status, 403)
        self.assertIsNone(self.server.odicto_bye_at)


class StartAndAdminRouteTests(_ServerCase):
    def test_start_and_admin_mode_return_json_with_the_token(self) -> None:
        start = mock.Mock(return_value={"ok": True, "message": "Odicto is starting."})
        admin = mock.Mock(return_value={"ok": True, "enabled": True, "message": "on"})
        with mock.patch.object(setup_web, "start_odicto", start), mock.patch.object(
            setup_web, "set_admin_mode", admin
        ):
            status, _, body = self._post("/start")
            self.assertEqual((status, json.loads(body)["ok"]), (200, True))
            status, _, body = self._post("/admin-mode", b"enabled=true")
            self.assertEqual((status, json.loads(body)["enabled"]), (200, True))
        start.assert_called_once_with(self.server.server_address[1])
        admin.assert_called_once_with(True)

    def test_restart_answers_like_start_and_needs_the_token(self) -> None:
        restart = mock.Mock(return_value={"ok": True, "message": "Odicto restarted."})
        with mock.patch.object(setup_web, "restart_now", restart):
            self.assertEqual(self._post("/restart", token="wrong")[0], 403)
            restart.assert_not_called()
            status, _, body = self._post("/restart")
        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "message": "Odicto restarted."}))
        restart.assert_called_once_with()

    def test_start_and_admin_mode_refuse_without_the_token(self) -> None:
        start, admin = mock.Mock(), mock.Mock()
        with mock.patch.object(setup_web, "start_odicto", start), mock.patch.object(
            setup_web, "set_admin_mode", admin
        ):
            for path in ("/start", "/admin-mode"):
                status, _, _ = self._post(path, b"enabled=true", token="wrong")
                self.assertEqual(status, 403, path)
        start.assert_not_called()
        admin.assert_not_called()

    def test_permission_route_has_the_same_host_origin_and_token_checks(self) -> None:
        action = mock.Mock(return_value={"ok": True, "message": "Opened."})
        with mock.patch.object(setup_web, "open_setup_permission", action):
            self.assertEqual(self._post("/permission", b"code=macos_accessibility", token=None)[0], 403)
            headers = {"Origin": "https://other.invalid", "X-Odicto-Token": TOKEN}
            self.assertEqual(self._req("POST", "/permission", b"", headers)[0], 403)
            self.assertEqual(self._req("POST", "/permission", b"", {}, host="other.invalid")[0], 403)
            action.assert_not_called()
            status, _, body = self._post("/permission", b"code=macos_accessibility")
        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "message": "Opened."}))
        action.assert_called_once_with("macos_accessibility")


class StartOdictoTests(unittest.TestCase):
    def setUp(self) -> None:
        import windows_admin

        patcher = mock.patch.object(windows_admin, "run_if_needed", return_value=None)
        self.admin = patcher.start()
        self.addCleanup(patcher.stop)

    def test_managed_supervisor_success_is_a_successful_start(self) -> None:
        with mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": "/fake-managed"}), \
             mock.patch.object(setup_web.os.path, "isfile", return_value=True), \
             mock.patch.object(setup_web.subprocess, "run", return_value=types.SimpleNamespace(returncode=0)) as run, \
             mock.patch("platforms.preflight.environment_problems", return_value=[]):
            result = setup_web.start_odicto()
        self.assertTrue(result["ok"], result)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][-2:], ["run", "start"])

    def managed_start(self, code, printed=""):
        def run(command, **kwargs):
            kwargs["stderr"].write(printed.encode("utf-8"))
            return types.SimpleNamespace(returncode=code)
        with mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": "/fake-managed"}), \
             mock.patch.object(setup_web.os.path, "isfile", return_value=True), \
             mock.patch.object(setup_web.subprocess, "run", side_effect=run), \
             mock.patch.object(setup_web.sys, "stderr", io.StringIO()), \
             mock.patch("platforms.preflight.environment_problems", return_value=[]):
            return setup_web.start_odicto()

    def test_a_start_that_another_program_prevents_says_which(self) -> None:
        for code, words in ((75, "Another copy of Odicto is running. Quit that copy and try again."),
                            (76, "Another Odicto command is still running, for example an update. "
                                 "Try again in a few minutes.")):
            with self.subTest(code):
                self.assertEqual(self.managed_start(code), {"ok": False, "message": words})

    def test_a_refused_start_shows_the_sentence_of_the_launcher(self) -> None:
        printed = ("Cannot start Odicto [config]: Odicto cannot read one of the AI settings. "
                   "Open Odicto Setup and check the AI page.\n"
                   "Odicto exited during startup (code 2); see dictation.log.\n")
        self.assertEqual(self.managed_start(2, printed), {
            "ok": False, "message": "Odicto cannot read one of the AI settings. "
                                    "Open Odicto Setup and check the AI page."})

    def test_a_failed_start_without_a_reason_names_no_exit_code(self) -> None:
        self.assertEqual(self.managed_start(1, "Odicto exited during startup (code 1).\n"),
                         {"ok": False, "message": "Odicto did not start. Try again."})

    def test_restart_says_what_happened_without_the_words_of_save(self) -> None:
        saved = setup_web.RestartMessage
        cases = (
            (saved("Settings saved. Odicto is ready with the new settings.", started=True),
             (True, "Odicto restarted.")),
            (saved("Settings saved. Odicto is running and still downloads its speech model.", started=True),
             (True, "Odicto is running and still downloads its speech model.")),
            (saved("Settings saved. Odicto restarted, but it is not ready yet. "
                   "Home shows when it is.", started=True),
             (True, "Odicto restarted, but it is not ready yet. Home shows when it is.")),
            (saved("Settings saved. Start Odicto with start_dictation.bat to apply them.", started=False),
             (False, "This setup page runs as administrator. Start Odicto with start_dictation.bat.")),
            (RuntimeError("the new start failed, so restart your computer"),
             (False, "Odicto did not restart: the new start failed, so restart your computer.")),
        )
        for outcome, expected in cases:
            with self.subTest(outcome=str(outcome)), \
                    mock.patch.object(setup_web, "restart_odicto", side_effect=[outcome]):
                answer = setup_web.restart_now()
            self.assertEqual((answer["ok"], answer["message"]), expected)

    def test_start_result_does_not_depend_on_banner_wording(self) -> None:
        for started in (True, False):
            message = setup_web.RestartMessage("A changed banner.", started=started)
            with mock.patch.object(setup_web, "restart_odicto", return_value=message):
                self.assertEqual(setup_web.start_odicto()["ok"], started)

    def test_legacy_source_restart_fixture_cannot_use_an_inherited_managed_launcher(self) -> None:
        from tests.test_units import TestCrossPlatform
        with mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": "/synthetic-managed-home"}), \
             mock.patch("platforms.preflight.environment_problems", return_value=[]), \
             mock.patch.object(setup_web.subprocess, "run", side_effect=AssertionError("A test reached a real launcher")) as run:
            TestCrossPlatform("test_restart_odicto_stops_then_starts").test_restart_odicto_stops_then_starts()
        run.assert_not_called()

    def test_admin_mode_ensures_through_the_task_and_never_restarts(self) -> None:
        restart = mock.Mock()
        with mock.patch.object(setup_web, "restart_odicto", restart):
            for code, ok in ((0, True), (3, False)):
                self.admin.return_value = code
                result = setup_web.start_odicto()
                self.assertEqual(result["ok"], ok, code)
        self.admin.assert_called_with(str(setup_web.ROOT), "Ensure")
        restart.assert_not_called()

    def test_messages_drop_the_settings_prefix(self) -> None:
        cases = {
            "Settings saved. Odicto is restarting with the new settings.": (True, "Odicto is starting."),
            "Settings saved, but Odicto did not start (boom).": (False, "Odicto did not start (boom)."),
            "Settings saved. Start Odicto yourself to apply them.": (False, "Start Odicto yourself to apply them."),
        }
        for message, expected in cases.items():
            with mock.patch.object(setup_web, "restart_odicto", lambda m=message: m):
                result = setup_web.start_odicto()
            self.assertEqual((result["ok"], result["message"]), expected, message)

    def test_a_raised_restart_failure_becomes_a_message(self) -> None:
        def boom():
            raise RuntimeError("the administrator setup is damaged, so install Odicto again")

        with mock.patch.object(setup_web, "restart_odicto", boom):
            result = setup_web.start_odicto()
        self.assertEqual(result, {"ok": False, "message": "Odicto did not start: the administrator setup "
                                                          "is damaged, so install Odicto again."})


class AdminModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(setup_web._SPAWN_BLOCKED.clear)

    def test_unavailable_off_windows(self) -> None:
        with mock.patch.object(setup_web, "_admin_mode_state", lambda: (False, False)):
            result = setup_web.set_admin_mode(True)
        self.assertEqual((result["ok"], result["enabled"]), (False, False))

    def test_same_state_is_a_no_op(self) -> None:
        helper = types.SimpleNamespace(set_admin_mode=mock.Mock())
        with mock.patch.object(setup_web, "_admin_mode_state", lambda: (True, True)), mock.patch.dict(
            "sys.modules", {"windows_admin": helper}
        ):
            result = setup_web.set_admin_mode(True)
        self.assertTrue(result["ok"])
        helper.set_admin_mode.assert_not_called()

    def test_change_calls_the_helper_and_reports_the_new_state(self) -> None:
        helper = types.SimpleNamespace(
            set_admin_mode=mock.Mock(return_value=(True, "Admin windows mode is on.")),
            caller_is_elevated=lambda: True,
        )
        states = iter([(True, False), (True, True)])
        with mock.patch.object(setup_web, "_admin_mode_state", lambda: next(states)), mock.patch.dict(
            "sys.modules", {"windows_admin": helper}
        ):
            result = setup_web.set_admin_mode(True)
        self.assertEqual((result["ok"], result["enabled"]), (True, True))
        helper.set_admin_mode.assert_called_once_with(str(setup_web.ROOT), True)
        self.assertFalse(setup_web._SPAWN_BLOCKED.is_set())

    def _turn_off(self, elevated: bool) -> dict:
        helper = types.SimpleNamespace(
            set_admin_mode=mock.Mock(return_value=(True, "Admin mode is off.")),
            caller_is_elevated=lambda: elevated,
        )
        states = iter([(True, True), (True, False)])
        with mock.patch.object(setup_web, "_admin_mode_state", lambda: next(states)), mock.patch.dict(
            "sys.modules", {"windows_admin": helper}
        ):
            return setup_web.set_admin_mode(False)

    def test_an_elevated_page_that_turned_admin_off_starts_no_odicto(self) -> None:
        """The tray opens this page from the elevated owner; its children are elevated."""
        self.assertTrue(self._turn_off(elevated=True)["ok"])
        self.assertTrue(setup_web._SPAWN_BLOCKED.is_set())
        import platforms
        import windows_admin

        with mock.patch.object(windows_admin, "run_if_needed", return_value=None), mock.patch.object(
            platforms, "spawn_detached"
        ) as spawn, mock.patch.object(platforms, "kill_other_odicto_processes") as kill:
            started = setup_web.start_odicto()
            saved = setup_web.restart_odicto()
        self.assertFalse(started["ok"])
        self.assertIn("start_dictation.bat", started["message"])
        self.assertIn("start_dictation.bat", saved)
        spawn.assert_not_called()
        kill.assert_not_called()

    def test_a_normal_page_that_turned_admin_off_still_starts_odicto(self) -> None:
        self.assertTrue(self._turn_off(elevated=False)["ok"])
        self.assertFalse(setup_web._SPAWN_BLOCKED.is_set())


class RuntimeStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(setup_web, "ROOT", Path(self.tmp.name)),
            mock.patch.object(setup_web, "DATA_ROOT", Path(self.tmp.name)),
            mock.patch.object(setup_web, "_admin_mode_state", lambda: (True, False)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _write(self, **fields) -> None:
        data = {"pid": os.getpid(), "updated_at": time.time(), "ready": True, "state": "idle"}
        data.update(fields)
        with open(os.path.join(self.tmp.name, "dictation-health.json"), "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def test_missing_health_file_reads_as_not_running(self) -> None:
        self.assertFalse(setup_web.runtime_status()["running"])

    def test_fresh_file_with_a_live_pid_reads_as_running(self) -> None:
        self._write(microphone={"device": {"name": "M" * 200}})
        status = setup_web.runtime_status()
        self.assertTrue(status["running"])
        self.assertTrue(status["ready"])
        self.assertEqual(status["state"], "idle")
        self.assertEqual(len(status["microphone"]), 80)

    def test_stale_file_or_dead_pid_reads_as_not_running(self) -> None:
        self._write(updated_at=time.time() - setup_web._HEALTH_FRESH_S - 5)
        self.assertFalse(setup_web.runtime_status()["running"])
        self._write()
        with mock.patch.object(setup_web, "_pid_alive", lambda pid: False):
            self.assertFalse(setup_web.runtime_status()["running"])

    def test_only_an_owner_that_died_by_itself_reads_as_a_crash(self) -> None:
        pid_file = Path(self.tmp.name, "dictation.pid")
        cases = (
            ("a crash leaves its pid file behind", "4321", 100.0, False, True),
            ("a quit and a stop remove it", None, 100.0, False, False),
            ("another start that never got ready", "4322", 100.0, False, False),
            ("the computer restarted since", "4321", 300.0, False, False),
            ("it hangs, but it lives", "4321", 100.0, True, False),
        )
        for name, pid, booted, alive, crashed in cases:
            with self.subTest(name), mock.patch.object(setup_web, "_pid_alive", lambda pid: alive), \
                    mock.patch("psutil.boot_time", return_value=booted):
                pid_file.unlink(missing_ok=True)
                if pid:
                    pid_file.write_text(pid, encoding="ascii")
                self._write(pid=4321, updated_at=200.0)
                self.assertEqual(setup_web.runtime_status()["crashed_at"], 200.0 if crashed else None)

    def test_an_odicto_that_came_back_says_when_the_last_one_crashed(self) -> None:
        now = time.time()
        for name, note, said in (
            ("it runs", {"pid": os.getpid(), "crashed_at": now - 60}, True),
            ("a later start by a person", {"pid": os.getpid() + 1, "crashed_at": now - 60}, False),
            ("yesterday is over", {"pid": os.getpid(), "crashed_at": now - 25 * 3600}, False),
            ("it did not come back", {"times": [now]}, False),
        ):
            with self.subTest(name):
                Path(self.tmp.name, "restarted.json").write_text(json.dumps(note), encoding="utf-8")
                self._write()
                self.assertEqual(setup_web.runtime_status()["crashed_at"], now - 60 if said else None)

    def test_a_running_owner_says_what_the_user_should_know(self) -> None:
        said = [{"code": "shortcut", "message": "Polish is off.", "view": "controls"}]
        self._write(notices=said)
        self.assertEqual(setup_web.runtime_status()["notices"], said)
        self._write()
        self.assertEqual(setup_web.runtime_status()["notices"], [])

    def test_malformed_files_never_raise(self) -> None:
        path = os.path.join(self.tmp.name, "dictation-health.json")
        for text in ("not json", "[]", '{"pid": "1", "updated_at": "x"}', '{"pid": true, "updated_at": true}'):
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertFalse(setup_web.runtime_status()["running"], text)

    def test_a_shortcut_wait_carries_the_sentence_of_the_owner(self) -> None:
        self._write(init={"reason": "hotkeys", "detail": "Another app already uses F7."}, ready=False)
        status = setup_web.runtime_status()
        self.assertEqual((status["waiting_for"], status["waiting_detail"]),
                         ("hotkeys", "Another app already uses F7."))
        self._write(init={"reason": "mic", "detail": "Another app already uses F7."}, ready=False)
        self.assertEqual(setup_web.runtime_status()["waiting_detail"], "")
        self._write(init={"reason": "hotkeys", "detail": "x" * 500}, ready=False)
        self.assertEqual(len(setup_web.runtime_status()["waiting_detail"]), 200)

    def test_status_reports_only_named_waits_from_a_fresh_owner(self) -> None:
        cases = (
            ({"stage": "speech-download"}, False, "speech-download"),
            ({"stage": "speech-download", "reason": "speech"}, False, "speech-download"),
            ({"stage": "speech-download", "reason": "mic"}, False, "speech-download"),
            ({"reason": "speech"}, False, "speech"),
            ({"reason": "mic"}, False, "mic"),
            ({"reason": "input with private detail"}, False, ""),
            ({"stage": "speech-download"}, True, ""),
        )
        for init, ready, waiting in cases:
            with self.subTest(init=init, ready=ready):
                self._write(init=init, ready=ready)
                self.assertEqual(setup_web.runtime_status()["waiting_for"], waiting)
        self._write(init={"reason": "mic"}, ready=False, updated_at=0)
        self.assertEqual(setup_web.runtime_status()["waiting_for"], "")

    def test_first_missing_mac_permission_changes_after_grant(self) -> None:
        from platforms.preflight import Problem

        accessibility = Problem("error", "macos_accessibility", "Enable Accessibility.")
        keyboard = Problem("error", "macos_input_monitoring", "Enable Input Monitoring.")
        microphone = Problem("warning", "macos_microphone", "Enable Microphone.")
        with mock.patch.object(setup_web, "sys", types.SimpleNamespace(platform="darwin")), \
             mock.patch("platforms.preflight.environment_problems", return_value=[accessibility, keyboard, microphone]) as checks, \
             mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": "/Users/local/Application Support/Odicto"}):
            permission = setup_web.runtime_status()["permission"]
            self.assertEqual(permission["code"], "macos_accessibility")
            self.assertEqual(permission["message"], "Odicto needs this permission to insert text.")
            self.assertEqual(permission["reopen"], "'/Users/local/Application Support/Odicto/bin/odicto' setup")
            checks.return_value = [keyboard, microphone]
            self.assertEqual(setup_web.runtime_status()["permission"]["code"], "macos_input_monitoring")
            checks.return_value = [microphone]
            self.assertEqual(setup_web.runtime_status()["permission"]["code"], "macos_microphone")
            self.assertEqual(setup_web.runtime_status()["permission"]["message"], microphone.message)
            checks.return_value = []
            self.assertIsNone(setup_web.runtime_status()["permission"])

    def _mac_setup(self, app: str, problems=()):
        """A managed Setup on a Mac: started by a terminal (""), by the open Odicto app, or by one that has closed."""
        from tools.distribution import mac_app

        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for patcher in (mock.patch.object(setup_web.sys, "platform", "darwin"),
                        mock.patch("platforms.preflight.environment_problems", return_value=list(problems)),
                        mock.patch("platforms.preflight.macos_program", return_value="Odicto" if app else "Terminal"),
                        mock.patch.object(mac_app, "inside", return_value=app == "inside"),
                        mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": self.tmp.name,
                                                     "ODICTO_MAC_APP": "4711" if app else ""})):
            stack.enter_context(patcher)

    def test_the_guide_names_the_entry_and_offers_a_command_only_to_a_terminal(self) -> None:
        from platforms.preflight import Problem

        missing = [Problem("error", "macos_input_monitoring", "Enable Input Monitoring.")]
        for app, program, command, quit_and_reopen in (("", "Terminal", True, False), ("inside", "Odicto", False, True)):
            with self.subTest(app=app):
                self._mac_setup(app, missing)
                permission = setup_web.runtime_status()["permission"]
                self.assertEqual((permission["program"], "reopen" in permission, permission["quit_and_reopen"]),
                                 (program, command, quit_and_reopen))

    def test_a_setup_whose_app_has_closed_asks_for_nothing_and_still_starts_odicto(self) -> None:
        """macOS closes the app for "Quit & Reopen". This Setup stays open, but macOS answers it for another program."""
        from platforms.preflight import Problem

        self._mac_setup("closed", [Problem("error", "macos_accessibility", "Enable Accessibility.")])
        status = setup_web.runtime_status()
        self.assertIsNone(status["permission"])
        self.assertFalse(status["mac_permissions_ready"])
        Path(self.tmp.name, "launcher.py").write_text("", encoding="utf-8")
        for act, command in ((setup_web.start_odicto, "start"), (setup_web.restart_odicto, "restart")):
            with self.subTest(command=command), mock.patch.object(
                    setup_web.subprocess, "run", return_value=types.SimpleNamespace(returncode=0)) as run:
                act()
                self.assertEqual(run.call_args_list[0].args[0][-1], command)

    @needs_node
    def test_the_page_says_which_switch_to_turn_on(self) -> None:
        for more, program, quit_line, command in (
                ({"program": "Odicto", "quit_and_reopen": True}, "Odicto", True, None),
                ({"program": "Terminal", "quit_and_reopen": False, "reopen": "odicto setup"}, "Terminal", False, "odicto setup")):
            ask = {"code": "macos_input_monitoring", "label": "Input Monitoring", "message": "", **more}
            shown = use_page("""
var quit = shows(el('permission_quit')), more = shows(el('permission_reopen')); el('permission_reopen').open = true;
out = [text('#hero_title'), text('#permission_pane'), text('#permission_program'), quit, more ? text('#permission_command') : null];""",
                             platform="MacIntel", status={**OFF, "permission": ask})
            self.assertEqual(shown, ["Allow Input Monitoring.", "Input Monitoring", program, quit_line, command])

    def test_accessibility_grant_reaches_setup_without_restarting_the_server(self) -> None:
        from platforms import preflight

        denied = types.SimpleNamespace(returncode=3)
        allowed = types.SimpleNamespace(returncode=0)
        unavailable = types.SimpleNamespace(returncode=1)
        with mock.patch.object(setup_web.sys, "platform", "darwin"), \
             mock.patch.object(preflight, "_MACOS_PROBES", (preflight._macos_accessibility,)), \
             mock.patch("ctypes.cdll.LoadLibrary", return_value=types.SimpleNamespace(
                 AXIsProcessTrusted=mock.Mock(return_value=False))), \
             mock.patch("subprocess.run", side_effect=[denied, allowed, unavailable, denied]) as probe:
            before = setup_web.runtime_status()
            after = setup_web.runtime_status()
            unknown = setup_web.runtime_status()
            revoked = setup_web.runtime_status()

        self.assertEqual(before["permission"]["code"], "macos_accessibility")
        self.assertIsNone(after["permission"])
        self.assertFalse(before["mac_permissions_ready"])
        self.assertTrue(after["mac_permissions_ready"])
        self.assertEqual(unknown["permission"]["code"], "macos_accessibility_unavailable")
        self.assertFalse(unknown["mac_permissions_ready"])
        self.assertEqual(revoked["permission"]["code"], "macos_accessibility")
        self.assertFalse(revoked["mac_permissions_ready"])
        self.assertEqual(probe.call_count, 4)
        self.assertEqual(probe.call_args.kwargs["timeout"], 0.5)


class PermissionActionTests(unittest.TestCase):
    def test_mac_action_uses_only_the_currently_missing_permission(self) -> None:
        import platforms

        backend = types.SimpleNamespace(open_privacy_pane=mock.Mock(return_value=True))
        guide = mock.Mock(side_effect=lambda problems, out, after_grant: out("Open Accessibility, " + after_grant))
        current = {"code": "macos_accessibility", "label": "Accessibility", "message": "Allow it."}
        with mock.patch.object(setup_web, "runtime_status", return_value={"permission": current}), \
             mock.patch.object(platforms, "macos", backend, create=True), \
             mock.patch("platforms.preflight.guide_to_consent", guide), \
             mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": "/Users/local/Application Support/Odicto"}):
            self.assertFalse(setup_web.open_setup_permission("macos_input_monitoring")["ok"])
            guide.assert_not_called()
            backend.open_privacy_pane.assert_not_called()
            result = setup_web.open_setup_permission("macos_accessibility")
            self.assertTrue(result["ok"])
            self.assertIn("return to this Setup tab", result["message"])
            self.assertNotIn("Application Support", result["message"])
        guide.assert_called_once()
        self.assertEqual(guide.call_args.args[0][0].code, "macos_accessibility")

    def test_windows_action_opens_only_the_microphone_settings(self) -> None:
        current = {"code": "windows_microphone", "label": "Microphone settings", "message": "Check the microphone."}
        with mock.patch.object(setup_web, "runtime_status", return_value={"permission": current}), \
             mock.patch.object(setup_web.os, "startfile", create=True) as open_settings:
            self.assertFalse(setup_web.open_setup_permission("https://elsewhere.invalid")["ok"])
            self.assertTrue(setup_web.open_setup_permission("windows_microphone")["ok"])
        open_settings.assert_called_once_with("ms-settings:privacy-microphone")


class WatchLifetimeTests(unittest.TestCase):
    def _server(self, last_ago=0.0, bye_ago=None, clients_ago=()):
        now = time.monotonic()
        return types.SimpleNamespace(
            odicto_last_request=now - last_ago,
            odicto_bye_at=None if bye_ago is None else now - bye_ago,
            odicto_clients={"client%04d" % i: now - ago for i, ago in enumerate(clients_ago)},
            shutdown=mock.Mock(),
        )

    def _watch(self, server, wait_s=0.3, **extra) -> None:
        stop = threading.Event()
        thread = threading.Thread(
            target=setup_web._watch_lifetime,
            args=(server, stop, 60.0, 1.0),
            kwargs={"live_s": 30.0, "poll_s": 0.01, **extra},
            daemon=True,
        )
        thread.start()
        thread.join(timeout=wait_s)
        stop.set()
        thread.join(timeout=2)

    def test_an_elevated_refusal_closes_the_server_even_while_pages_poll(self) -> None:
        # A Start menu Setup must not reuse a server that refuses model files and uploads.
        server = self._server(last_ago=0.0, clients_ago=(0.0,))
        server.odicto_elevated_refused_at = time.monotonic() - setup_web.ELEVATED_CLOSE_S
        self._watch(server)
        server.shutdown.assert_called_once()

    def test_a_recent_elevated_refusal_waits_for_its_reply_to_arrive(self) -> None:
        server = self._server(last_ago=0.0, clients_ago=(0.0,))
        server.odicto_elevated_refused_at = time.monotonic()
        self._watch(server, wait_s=0.2)
        server.shutdown.assert_not_called()

    def test_every_tick_runs_the_maintenance_and_one_that_fails_does_not_end_the_watch(self) -> None:
        enough = threading.Event()
        calls = 0

        def boom_then_count() -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("boom")
            if calls >= 4:
                enough.set()

        server = self._server(last_ago=0.0)
        stop = threading.Event()
        thread = threading.Thread(
            target=setup_web._watch_lifetime,
            args=(server, stop, 60.0, 1.0),
            kwargs={"live_s": 30.0, "poll_s": 0.01, "tick": boom_then_count},
            daemon=True,
        )
        thread.start()
        try:
            self.assertTrue(enough.wait(timeout=2.0), "the loop kept going after the first tick raised")
        finally:
            stop.set()
            thread.join(timeout=2)
        self.assertGreater(calls, 3, "the loop kept going after the first tick raised")
        server.shutdown.assert_not_called()

    def test_the_server_starts_its_watch_with_the_job_maintenance(self) -> None:
        server = self._server(last_ago=0.0)
        stop = threading.Event()
        enough = threading.Event()
        calls = 0

        def count() -> None:
            nonlocal calls
            calls += 1
            if calls >= 4:
                enough.set()

        with mock.patch.object(setup_web, "_maintain_jobs", side_effect=count) as maintain:
            thread = setup_web._lifetime_thread(server, stop, poll_s=0.01)
            thread.start()
            try:
                self.assertTrue(enough.wait(timeout=2.0), "lifetime thread ran job maintenance repeatedly")
            finally:
                stop.set()
                thread.join(timeout=2)
        self.assertGreater(maintain.call_count, 3)

    def test_the_maintenance_ticks_both_slots_and_one_failing_does_not_skip_the_other(self) -> None:
        transcriptions, downloads = mock.Mock(), mock.Mock()
        transcriptions.maintain.side_effect = RuntimeError("boom")
        with mock.patch.object(setup_web, "_TRANSCRIPTIONS", transcriptions), \
                mock.patch.object(setup_web, "_MODEL_JOBS", downloads):
            setup_web._maintain_jobs()
        transcriptions.maintain.assert_called_once_with()
        downloads.maintain.assert_called_once_with()

    def test_goodbye_from_the_last_page_stops_after_the_grace(self) -> None:
        server = self._server(last_ago=5.0, bye_ago=2.0)
        self._watch(server)
        server.shutdown.assert_called_once_with()

    def test_goodbye_within_the_grace_does_not_stop(self) -> None:
        server = self._server(last_ago=5.0, bye_ago=0.0)
        self._watch(server, wait_s=0.2)
        server.shutdown.assert_not_called()

    def test_a_request_after_goodbye_keeps_the_server(self) -> None:
        server = self._server(last_ago=0.0, bye_ago=2.0)
        self._watch(server)
        server.shutdown.assert_not_called()

    def test_another_live_page_keeps_the_server(self) -> None:
        server = self._server(last_ago=5.0, bye_ago=2.0, clients_ago=(20.0,))
        self._watch(server)
        server.shutdown.assert_not_called()

    def test_a_page_silent_past_the_live_window_does_not_keep_it(self) -> None:
        server = self._server(last_ago=5.0, bye_ago=2.0, clients_ago=(45.0,))
        self._watch(server)
        server.shutdown.assert_called_once_with()

    def test_long_silence_stops_without_goodbye(self) -> None:
        server = self._server(last_ago=61.0)
        self._watch(server)
        server.shutdown.assert_called_once_with()


class OneServerPerComputerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = setup_web._SetupServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = TOKEN
        self.port = self.server.server_address[1]
        self.thread = _serve(self.server)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_a_second_server_cannot_bind_the_same_port(self) -> None:
        with self.assertRaises(OSError):
            setup_web._SetupServer(("127.0.0.1", self.port), setup_web._Handler)

    def test_the_probe_finds_a_running_setup_page(self) -> None:
        self.assertEqual(setup_web._existing_setup_url(self.port), f"http://127.0.0.1:{self.port}")

    def test_a_refusing_elevated_setup_is_never_reused(self) -> None:
        self.server.odicto_elevated_refused_at = time.monotonic()
        try:
            self.assertEqual(setup_web._existing_setup(self.port), (f"http://127.0.0.1:{self.port}", True))
            self.assertEqual(setup_web._existing_setup_url(self.port), "")
        finally:
            del self.server.odicto_elevated_refused_at

    def test_the_probe_ignores_other_services_and_closed_ports(self) -> None:
        with mock.patch.object(setup_web, "runtime_status", lambda: {"service": "something-else"}):
            self.assertEqual(setup_web._existing_setup_url(self.port), "")
        closed = setup_web._SetupServer(("127.0.0.1", 0), setup_web._Handler)
        closed_port = closed.server_address[1]
        closed.server_close()
        self.assertEqual(setup_web._existing_setup_url(closed_port), "")

    def test_a_second_launch_shows_the_open_page(self) -> None:
        opened = mock.Mock()
        with tempfile.TemporaryDirectory() as isolated, mock.patch.object(setup_web, "ROOT", Path(isolated)), mock.patch.object(
            setup_web, "DATA_ROOT", Path(isolated)
        ), mock.patch.dict(os.environ, {"SETUP_PORT": str(self.port)}), mock.patch.object(
            setup_web.webbrowser, "open", opened
        ), redirect_stdout(io.StringIO()):
            setup_web.run_server(port=self.port, open_browser=True)
        opened.assert_called_once_with(f"http://127.0.0.1:{self.port}")


if __name__ == "__main__":
    unittest.main()


class TakeSetupLeaseTests(unittest.TestCase):
    class _Lease:
        def __init__(self, free_after: int) -> None:
            self.tries, self.free_after = 0, free_after

        def __enter__(self):
            self.tries += 1
            if self.tries <= self.free_after:
                raise OSError("owned")
            return self

    def test_a_live_page_is_reused(self) -> None:
        with mock.patch.object(setup_web, "_existing_setup", side_effect=lambda p: ("http://x", False) if p == 8766 else ("", False)):
            self.assertEqual(setup_web.take_setup_lease(self._Lease(99), 8765, wait_s=1.0, poll_s=0.01), ("http://x", 8766))

    def test_a_retiring_page_is_waited_out_and_the_lease_taken(self) -> None:
        lease = self._Lease(free_after=3)
        with mock.patch.object(setup_web, "_existing_setup", side_effect=lambda p: ("http://x", True) if p == 8765 else ("", False)):
            self.assertIsNone(setup_web.take_setup_lease(lease, 8765, wait_s=5.0, poll_s=0.01))
        self.assertEqual(lease.tries, 4)

    def test_a_retiring_page_that_stops_answering_is_still_waited_out(self) -> None:
        # The closing server answers /status once, then goes quiet while its cleanup still holds the lease.
        answers = iter([("http://x", True)])
        lease = self._Lease(free_after=4)
        with mock.patch.object(setup_web, "_existing_setup",
                               side_effect=lambda p: next(answers, ("", False)) if p == 8765 else ("", False)):
            self.assertIsNone(setup_web.take_setup_lease(lease, 8765, wait_s=5.0, poll_s=0.01))
        self.assertEqual(lease.tries, 5)

    def test_busy_with_no_page_gives_up_at_once(self) -> None:
        lease = self._Lease(99)
        with mock.patch.object(setup_web, "_existing_setup", return_value=("", False)):
            self.assertEqual(setup_web.take_setup_lease(lease, 8765, wait_s=5.0, poll_s=0.01), ("", 0))
        self.assertEqual(lease.tries, 1)
