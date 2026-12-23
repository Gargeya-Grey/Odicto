"""`odicto update --apply`: the one operation behind "Install and restart" in Setup and the tray.

The releases, the manager and the home are the synthetic ones of test_managed_distribution. Starting
and stopping Odicto and Setup is stood in at the manager's own process calls; nothing real starts."""
from __future__ import annotations

import io
import json
import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests import test_managed_distribution as fixtures

dist = fixtures.dist

SETTINGS = "SYNTHETIC_KEY=mine\n"


class TestApplyUpdate(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.TestManagedDistribution(
            methodName="test_new_install_creates_settings_once_from_the_example")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager
        self.home = self.manager.home
        self.old = self.fixture.initial()
        self.manager.initialize_settings(self.old)
        (self.manager.data / ".env").write_text(SETTINGS, encoding="utf-8")
        self.new = self.manager.stage(self.fixture.add_release("v1.3.0"))
        self.calls = []  # what was stopped and started, in order
        self.starts = []  # exit codes for the next starts; 0 once they run out
        self.stop_code = 0

    def launch(self, directory, python, command, *, reservation=None, strict=True):
        version = directory.name.split("-")[0]
        if command == "setup":
            said = self.result()
            self.calls.append(("setup", version, os.environ.get("ODICTO_SETUP_REOPEN"),
                               None if said is None else said["ok"]))
            return 0
        self.calls.append((command, version, "strict" if strict else "not strict"))
        return self.starts.pop(0) if self.starts else 0

    def stop(self, command, **kwargs):
        self.calls.append(("stop", self.manager.active()["version"]))
        return SimpleNamespace(returncode=self.stop_code)

    def apply(self, *extra, wait=0.5):
        with patch.object(dist, "Manager", return_value=self.manager), \
                patch.object(self.manager, "bind_dependencies"), \
                patch.object(self.manager, "_launch", side_effect=self.launch), \
                patch.object(dist.subprocess, "run", side_effect=self.stop), \
                patch.object(dist, "SETUP_CLOSE_WAIT_S", wait), patch.dict(os.environ):
            return dist.main(["--home", str(self.home), "update", "--apply", *extra])

    def result(self):
        path = self.home / "update-result.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def said(self):
        result = self.result()
        self.assertEqual(sorted(result), ["message", "ok", "time", "version"])
        return result["version"], result["ok"], result["message"]

    def marker(self):
        return self.manager._read_json(self.manager.marker)

    def set_marker(self, **values):
        dist.atomic_json(self.manager.marker, self.marker() | values)

    def test_it_stops_odicto_installs_starts_and_opens_setup_again(self):
        self.assertEqual(self.apply("--reopen-setup", "8766"), 0)
        self.assertEqual(self.calls, [("stop", "v1.2.0"), ("start", "v1.3.0", "strict"),
                                      ("setup", "v1.3.0", "8766", True)])  # the result is there first
        self.assertEqual(self.said(), ("1.3.0", True, "Odicto 1.3.0 is installed."))
        self.assertEqual(self.manager.active()["version"], "v1.3.0")
        self.assertEqual((self.manager.data / ".env").read_text(encoding="utf-8"), SETTINGS)

    def test_from_the_tray_no_setup_is_opened(self):
        self.assertEqual(self.apply(), 0)
        self.assertEqual(self.calls, [("stop", "v1.2.0"), ("start", "v1.3.0", "strict")])

    def test_asking_installs_with_automatic_updates_off_and_a_version_that_was_rolled_back(self):
        self.set_marker(automatic_updates=False, blocked_version="v1.3.0")
        self.assertEqual(self.apply(), 0)
        self.assertEqual(self.manager.active()["version"], "v1.3.0")
        self.assertNotIn("blocked_version", self.marker())
        self.assertFalse(self.marker()["automatic_updates"])

    def test_a_new_version_that_does_not_start_leaves_the_old_one_running(self):
        self.starts = [1]
        self.assertEqual(self.apply("--reopen-setup", "8765"), 1)
        self.assertEqual(self.calls, [("stop", "v1.2.0"), ("start", "v1.3.0", "strict"),
                                      ("start", "v1.2.0", "not strict"), ("setup", "v1.2.0", "8765", False)])
        self.assertEqual(self.said(), ("1.3.0", False,
                                       "Odicto 1.3.0 did not start. Odicto 1.2.0 still works."))
        self.assertEqual(self.manager.active()["directory"], self.old["directory"])
        self.assertEqual(self.marker()["blocked_version"], "v1.3.0")
        self.assertEqual((self.manager.data / ".env").read_text(encoding="utf-8"), SETTINGS)

    def test_it_says_so_when_the_old_version_does_not_start_again_either(self):
        self.starts = [1, 1]
        self.assertEqual(self.apply(), 1)
        self.assertEqual(self.said()[2], "Odicto 1.3.0 was not installed. Odicto 1.2.0 is still here, "
                                         "but it did not start. Open Setup and press Start.")

    def test_it_reports_the_version_that_a_check_brought_while_odicto_closed(self):
        for code, said in ((0, ("1.4.0", True, "Odicto 1.4.0 is installed.")),
                           (1, ("1.4.0", False, "Odicto 1.4.0 did not start. Odicto 1.2.0 still works."))):
            with self.subTest(code=code):
                self.starts = [code]

                def stop(command, **kwargs):
                    self.manager.stage(self.fixture.add_release("v1.4.0"))
                    return SimpleNamespace(returncode=0)

                self.stop = stop
                self.assertEqual(self.apply(), code)
                self.assertEqual(self.said(), said)
                if code == 0:
                    self.manager.rollback()
                    self.assertEqual(self.manager.active()["directory"], self.old["directory"])

    def test_nothing_is_stopped_or_activated_while_setup_stays_open(self):
        with dist.file_lock(self.manager.data / "setup.lock"):
            self.assertEqual(self.apply("--reopen-setup", "8765"), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.manager.active()["directory"], self.old["directory"])
        self.assertEqual(self.said(), ("1.3.0", False, "Odicto 1.3.0 was not installed, because Setup stayed "
                                                       "open. Close every Setup tab, then try again."))

    def test_it_waits_for_setup_to_close(self):
        held, release = threading.Event(), threading.Event()

        def setup():
            with dist.file_lock(self.manager.data / "setup.lock"):
                held.set()
                release.wait(10)

        closing = threading.Thread(target=setup)
        closing.start()
        self.assertTrue(held.wait(5))
        timer = threading.Timer(0.6, release.set)
        timer.start()
        try:
            self.assertEqual(self.apply(wait=10), 0)
        finally:
            release.set()
            closing.join(10)
            timer.cancel()
        self.assertEqual(self.manager.active()["version"], "v1.3.0")

    def test_an_odicto_that_does_not_close_is_left_alone(self):
        self.stop_code = 1
        self.assertEqual(self.apply(), 1)
        self.assertEqual(self.calls, [("stop", "v1.2.0")])
        self.assertEqual(self.manager.active()["directory"], self.old["directory"])
        self.assertEqual(self.said()[2], "Odicto 1.3.0 was not installed, because Odicto did not close. "
                                         "Quit Odicto, then try again.")

    def test_nothing_is_activated_while_odicto_or_another_start_holds_its_lock(self):
        for lock in (self.manager.data / "dictation.lock", self.home / "launch.lock"):
            with self.subTest(lock=lock.name), dist.file_lock(lock):
                self.calls.clear()
                self.assertEqual(self.apply(), 1)
                self.assertEqual(self.manager.active()["directory"], self.old["directory"])
                self.assertIn("Odicto 1.3.0 was not installed.", self.said()[2])
                self.assertNotIn("blocked_version", self.marker())

    def test_a_second_install_at_the_same_time_does_nothing(self):
        with dist.file_lock(self.home / "apply.lock"):
            self.assertEqual(self.apply("--reopen-setup", "8765"), 0)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.result())
        self.assertEqual(self.manager.active()["directory"], self.old["directory"])

    def test_with_nothing_waiting_nothing_is_stopped(self):
        (self.home / "pending.json").unlink()
        self.assertEqual(self.apply("--reopen-setup", "8765"), 0)
        self.assertEqual(self.calls, [("setup", "v1.2.0", "8765", None)])
        self.assertIsNone(self.result())

    def test_what_happened_is_written_to_the_update_log_and_nothing_is_printed(self):
        self.starts = [1]
        with patch.object(dist.sys, "stdout", new_callable=io.StringIO) as out, \
                patch.object(dist.sys, "stderr", new_callable=io.StringIO) as err:
            self.apply()
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertIn("previous version is active again",
                      self.manager.update_log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
