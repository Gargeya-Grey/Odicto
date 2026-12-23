"""app/managed_updates.py: what Setup and the running app do about a managed install's updates."""
from __future__ import annotations

import contextlib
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
from unittest.mock import MagicMock, patch

import config
import main
import managed_updates
import odicto
import setup_web
import windows_admin
from platforms import base

HOUR = 3600.0


class _Home(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="odicto-updates-")
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.launcher = str(self.home / "launcher.py")


class TestInstall(_Home):
    def spawned(self, port=None, *, elevated=False, shell=None):
        with patch.dict(os.environ, {windows_admin._HANDED_OVER: ""}), \
                patch.object(windows_admin, "caller_is_elevated", return_value=elevated), \
                patch.object(windows_admin, "spawn_independent_as_shell_user", side_effect=shell) as as_user, \
                patch.object(base, "spawn_independent") as plain:
            managed_updates.install(str(self.home), port)
        return [c.args[0] for c in plain.call_args_list], [c.args[0] for c in as_user.call_args_list]

    def test_it_starts_the_managers_apply_operation(self):
        command = [sys.executable, self.launcher, "update", "--apply"]
        self.assertEqual(self.spawned(), ([command], []))
        self.assertEqual(self.spawned(8766), ([command + ["--reopen-setup", "8766"]], []))

    def test_an_administrator_setup_hands_it_to_the_normal_user(self):
        command = [sys.executable, self.launcher, "update", "--apply"]
        self.assertEqual(self.spawned(elevated=True), ([], [command]))
        self.assertEqual(self.spawned(elevated=True, shell=RuntimeError("no shell")), ([command], [command]))
        uncertain = windows_admin.ShellLaunchUncertain("it may have started")
        self.assertEqual(self.spawned(elevated=True, shell=uncertain), ([], [command]))  # never twice

    def test_the_operation_outlives_the_process_that_asked_for_it(self):
        seen = self.home / "seen"
        (self.home / "launcher.py").write_text(
            "import os, sys, time\nfrom pathlib import Path\ntime.sleep(1.5)\n"
            "Path(__file__).with_name('seen.new').write_text(' '.join(sys.argv[1:]))\n"
            "os.replace(Path(__file__).with_name('seen.new'), Path(__file__).with_name('seen'))\n",
            encoding="utf-8")
        asking = ("import sys; sys.path.insert(0, sys.argv[1]); import managed_updates; "
                  "managed_updates.install(sys.argv[2], 8765)")
        began = time.monotonic()
        subprocess.run([sys.executable, "-c", asking, str(Path(managed_updates.__file__).parent), str(self.home)],
                       check=True, timeout=60)
        self.assertFalse(seen.exists(), "the asking process waited for the operation")
        while not seen.exists() and time.monotonic() - began < 30:
            time.sleep(0.05)
        self.assertEqual(seen.read_text(), "update --apply --reopen-setup 8765")


class _Watched(_Home):
    def setUp(self):
        super().setUp()
        self.now = 1_000_000.0
        self.spawned = []
        self.watch = managed_updates.Watch(str(self.home), clock=lambda: self.now)
        spawn = patch.object(managed_updates, "_spawn", side_effect=self.spawned.append)
        spawn.start()
        self.addCleanup(spawn.stop)

    def at(self, seconds):
        self.now = 1_000_000.0 + seconds
        return self.watch.tick()

    def result(self, **values):
        record = {"version": "1.3.0", "ok": False, "message": "Odicto 1.3.0 did not start.", "time": self.now}
        (self.home / "update-result.json").write_text(json.dumps(record | values), encoding="utf-8")


class TestWatch(_Watched):
    def test_it_looks_for_a_newer_version_once_an_hour(self):
        # Bug 24: an Odicto that ran for weeks never looked. The check itself runs only when due.
        for seconds in (0, 2, HOUR - 1):
            self.at(seconds)
        self.assertEqual(self.spawned, [])
        self.at(HOUR)
        self.at(HOUR + 2)
        self.assertEqual(self.spawned, [[sys.executable, self.launcher, "update", "--automatic-stage"]])
        self.at(3 * 24 * HOUR)  # the computer slept
        self.assertEqual(len(self.spawned), 2)

    def test_a_clock_set_back_does_not_stop_the_looking(self):
        self.at(-10 * HOUR)
        self.assertEqual(len(self.spawned), 1)

    def test_a_start_that_fails_is_tried_again_an_hour_later(self):
        with patch.object(managed_updates, "_spawn", side_effect=OSError("no process")):
            self.at(HOUR)
        self.at(2 * HOUR)
        self.assertEqual(len(self.spawned), 1)

    def test_an_install_that_failed_is_told_once(self):
        self.result()
        self.assertEqual(self.at(2), "Odicto 1.3.0 did not start.")
        self.assertIsNone(self.at(4))

    def test_an_old_or_good_or_unreadable_result_is_not_news(self):
        for values in ({"time": self.now - HOUR}, {"ok": True}, {"message": ""}, {"time": "soon"}):
            with self.subTest(values):
                self.result(**values)
                self.assertIsNone(self.at(2))
        (self.home / "update-result.json").write_text("{", encoding="utf-8")
        self.assertIsNone(self.at(4))


class TestRunningApp(_Watched):
    """The tray offers a waiting release, and a failed install reaches Home and the tray."""

    def setUp(self):
        super().setUp()
        for stand_in in (patch.dict(os.environ, {"ODICTO_MANAGED_HOME": str(self.home)}),
                         patch("indicator.app_version", return_value="1.2.0")):
            stand_in.start()
            self.addCleanup(stand_in.stop)
        said = list(config.NOTICES)  # main holds the same list, so it is emptied, not replaced
        config.NOTICES.clear()
        self.addCleanup(config.NOTICES.__setitem__, slice(None), said)

    def stage(self, version, **marker):
        directory = version + "-" + "a" * 12 + "-" + "b" * 8
        record = {"version": version, "directory": directory, "archive_sha256": "c" * 64}
        (self.home / "releases" / directory).mkdir(parents=True)
        (self.home / "releases" / directory / ".odicto-ready.json").write_text(json.dumps(record), encoding="utf-8")
        (self.home / "pending.json").write_text(json.dumps(record), encoding="utf-8")
        (self.home / ".odicto-managed.json").write_text(json.dumps({"schema": 1} | marker), encoding="utf-8")

    def app(self):
        from tests.test_reliability import app_fixture

        app = app_fixture()
        app._runtime_enabled = True
        app.indicator = MagicMock()
        return app

    def test_a_failed_install_is_said_on_home_and_in_the_tray(self):
        app = self.app()

        class OneRound(threading.Event):
            def wait(self, timeout=None):
                app._closing.set()
                return True

        app._health_wakeup = OneRound()
        app.recorder = None
        self.now = time.time()
        self.result(time=self.now)
        with tempfile.TemporaryDirectory() as data, patch.object(main, "DATA_ROOT", data), \
                patch("main.platforms.lock_is_held", return_value=True):
            app._monitor_runtime()
            health = json.loads((Path(data) / "dictation-health.json").read_text(encoding="utf-8"))
        self.assertEqual(health["notices"], [
            {"code": "update", "message": "Odicto 1.3.0 did not start.", "view": "updates"}])
        app.indicator.show_news.assert_called_once_with("Odicto 1.3.0 did not start.")

    def tray(self):
        from PySide6.QtWidgets import QApplication
        from indicator import DictationIndicator

        QApplication.instance() or QApplication([])
        with patch.object(DictationIndicator, "_setup_tray"):
            hud = DictationIndicator(self.app())
        self.addCleanup(hud.close)
        self.addCleanup(hud._tick.stop)
        self.addCleanup(hud._hide_timer.stop)
        hud._tray, hud._tray_menu = None, hud._build_tray_menu()
        return hud

    def offered(self, hud):
        hud._refresh_tray()
        return [a for a in hud._tray_menu.actions() if a.isVisible() and a.text().startswith("Install update")]

    def test_the_tray_offers_a_release_that_waits_and_installs_it(self):
        hud = self.tray()
        self.assertEqual(self.offered(hud), [])
        self.stage("v1.3.0")
        entry, = self.offered(hud)
        self.assertEqual(entry.text(), "Install update 1.3.0")
        done = threading.Event()
        with patch.object(managed_updates, "install", side_effect=lambda *a: done.set()) as install:
            entry.trigger()
            self.assertTrue(done.wait(10))
        install.assert_called_once_with(str(self.home))

    def test_the_tray_does_not_offer_a_rolled_back_or_installed_release(self):
        hud = self.tray()
        self.stage("v1.3.0", blocked_version="v1.3.0")
        self.assertEqual(self.offered(hud), [])
        with patch("indicator.app_version", return_value="1.3.0"):
            (self.home / ".odicto-managed.json").write_text('{"schema": 1}', encoding="utf-8")
            self.assertEqual(self.offered(hud), [])

    def test_a_tray_outside_a_managed_install_offers_nothing(self):
        self.stage("v1.3.0")
        with patch.dict(os.environ, {"ODICTO_MANAGED_HOME": ""}):
            self.assertEqual(self.offered(self.tray()), [])


class TestSetupOpenedAgain(_Home):
    """After an install, `update --apply` opens Setup again for the page that is still waiting."""

    def managed_setup(self, **patches):
        environment = {"ODICTO_MANAGED_HOME": str(self.home), "ODICTO_LAUNCH_TOKEN": "synthetic-token",
                       "ODICTO_SETUP_REOPEN": "8766"}
        with patch.dict(os.environ, environment), patch.object(odicto, "_managed_startup_guard"), \
                patch.object(odicto, "_data_root", return_value=str(self.home)), \
                patch.object(odicto, "_managed_receipt"), patch("webbrowser.open") as browser, \
                patch.object(setup_web, "_run_server", **patches) as server:
            code = odicto.cmd_managed_setup(None)
            left = (os.environ.get("SETUP_PORT"), os.environ.get("ODICTO_SETUP_REOPEN"))
        return code, browser, server, left

    def test_it_takes_the_same_port_and_opens_no_second_tab(self):
        code, browser, server, left = self.managed_setup()
        self.assertEqual(code, 0)
        browser.assert_not_called()
        self.assertEqual((server.call_args.kwargs["open_browser"], server.call_args.kwargs["reopened"]),
                         (False, True))
        self.assertEqual(left, ("8766", None))  # an Odicto restarted from this page does not inherit it

    def test_a_setup_that_is_already_open_is_left_as_it_is(self):
        with patch("state_lock.StateLease.__enter__", side_effect=OSError("owned")), \
                patch.object(setup_web, "_existing_setup", return_value=("http://127.0.0.1:8766", False)):
            code, browser, server, _ = self.managed_setup()
        self.assertEqual(code, 0)
        browser.assert_not_called()
        server.assert_not_called()

    def test_a_reopened_setup_that_no_page_asks_for_closes_by_itself(self):
        with patch.object(setup_web, "DATA_ROOT", self.home), patch.object(setup_web, "_TRANSCRIPTIONS", None), \
                patch.object(setup_web, "SETUP_REOPEN_WAIT_S", 0.5), \
                patch.dict(os.environ, {"SETUP_PORT": "0"}), contextlib.redirect_stdout(io.StringIO()):
            server = threading.Thread(target=setup_web._run_server, daemon=True,
                                      kwargs={"open_browser": False, "reopened": True})
            server.start()
            server.join(15)
        self.assertFalse(server.is_alive(), "Setup stayed open and would block the next update")


if __name__ == "__main__":
    unittest.main()
