"""A Save whose restart fails says so once, with a reason a person can act on. No real start."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import platforms  # noqa: E402
import setup_web  # noqa: E402
import windows_admin  # noqa: E402
from tests.test_shortcuts import SetupServer  # noqa: E402

NOT_RESTARTED = "Settings saved, but Odicto did not restart: "
NOT_STOPPED = (NOT_RESTARTED + "the running copy could not be stopped, so quit it from its icon "
               "and open Odicto again.")


class TestTheRestartSentence(unittest.TestCase):
    def setUp(self):
        real = setup_web.restart_odicto
        self.server = SetupServer(self)
        self.server.restart.side_effect = lambda: real()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        for name in ("launcher.py", "main.py", ".venv/bin/python", ".venv/Scripts/python.exe"):
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("synthetic")
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.enter(patch.dict(os.environ))
        os.environ.pop("ODICTO_MANAGED_HOME", None)
        self.problems = self.enter(patch("platforms.preflight.environment_problems", return_value=[]))
        self.admin = self.enter(patch.object(windows_admin, "run_if_needed", return_value=None))
        self.kill = self.enter(patch.object(platforms, "kill_other_odicto_processes", return_value=[]))
        self.spawn = self.enter(patch.object(platforms, "spawn_detached"))
        self.launch = self.enter(patch.object(setup_web.subprocess, "run"))
        self.enter(patch.object(setup_web, "ROOT", self.home))

    def enter(self, patcher):
        return self.stack.enter_context(patcher)

    def save(self):
        answer = self.server.post("/save", {"LLM_PROVIDER": "none"})[1]
        self.assertTrue(answer["saved"])
        return answer["kind"], answer["message"]

    def test_a_managed_restart_that_fails(self):  # bug 65
        os.environ["ODICTO_MANAGED_HOME"] = str(self.home)
        for outcome, reason in (
                (SimpleNamespace(returncode=3), "the new start failed, so restart your computer."),
                (SimpleNamespace(returncode=75),
                 "another copy of Odicto is running, so quit that copy and try again."),
                (SimpleNamespace(returncode=76),
                 "another Odicto command is still running, for example an update, so try again in a few minutes."),
                (subprocess.TimeoutExpired("synthetic", 90),
                 "it did not answer in time, so restart your computer.")):
            with self.subTest(outcome=outcome):
                self.launch.side_effect = [outcome]
                self.assertEqual(self.save(), ("err", NOT_RESTARTED + reason))
        (self.home / "launcher.py").unlink()
        self.assertEqual(self.save(), (
            "err", NOT_RESTARTED + "the installation is incomplete, so install Odicto again."))

    def test_a_managed_restart_shows_the_sentence_of_the_launcher(self):
        os.environ["ODICTO_MANAGED_HOME"] = str(self.home)

        def refused(command, **kwargs):
            kwargs["stderr"].write(b"Cannot start Odicto [config]: The AI address is not complete. Open Setup.\n"
                                   b"Odicto exited during startup (code 2); see dictation.log.\n")
            return SimpleNamespace(returncode=2)
        self.launch.side_effect = refused
        with patch.object(setup_web.sys, "stderr", None):
            self.assertEqual(self.save(), ("err", NOT_RESTARTED + "The AI address is not complete. Open Setup."))

    def test_an_administrator_restart_that_fails(self):  # bug 65
        self.admin.return_value = 3
        self.assertEqual(self.save(), ("err", NOT_RESTARTED +
                         "Windows did not finish the administrator step, so try again and choose "
                         "Yes when Windows asks."))
        self.admin.side_effect = RuntimeError("Admin mode is enabled (.marker) but the helper is missing")
        self.assertEqual(self.save(), (
            "err", NOT_RESTARTED + "the administrator setup is damaged, so install Odicto again."))

    def test_a_computer_that_cannot_run_odicto_gives_its_own_reason(self):
        if sys.platform == "win32":
            self.enter(patch.object(setup_web.sys, "platform", "linux"))
        self.problems.return_value = [SimpleNamespace(severity="error", message="Install xclip.")]
        self.assertEqual(self.save(), ("err", NOT_RESTARTED + "Install xclip."))

    def test_a_running_copy_that_will_not_stop(self):  # bug 65
        self.kill.side_effect = OSError(1, "Operation not permitted")
        self.assertEqual(self.save(), ("err", NOT_STOPPED))
        self.spawn.assert_not_called()

    def test_an_error_that_nobody_expected_does_not_hide_that_the_settings_are_saved(self):
        for trouble, name in ((patch.object(setup_web, "_start_blockers", side_effect=KeyError("synthetic")), "KeyError"),
                              (patch.object(setup_web, "validate_provider_requirements",
                                            side_effect=PermissionError(13, "x")), "PermissionError")):
            with self.subTest(name=name), trouble, patch.object(setup_web.sys, "platform", "linux"), \
                    redirect_stderr(io.StringIO()) as log:
                self.assertEqual(self.save(), ("err", NOT_RESTARTED + f"an unexpected error ({name}). "
                                                                      "Quit Odicto and start it again."))
                self.assertIn(name, log.getvalue())
            self.assertIn("LLM_PROVIDER=none", self.server.env.read_text(encoding="utf-8"))

    def test_a_new_copy_that_will_not_start_is_not_shown_as_success(self):  # bug 65
        self.spawn.side_effect = OSError(13, "Permission denied")
        self.assertEqual(self.save(), (
            "err", "Settings saved, but Odicto did not start: Permission denied."))


if __name__ == "__main__":
    unittest.main()
