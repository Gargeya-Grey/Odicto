"""What a click on the Odicto icon does, and how a command of a Mac terminal reaches the Odicto app."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import test_managed_distribution as fixtures
from tests.test_managed_launch import Child
from tools.distribution import mac_app

dist = fixtures.dist


class _Managed(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.TestManagedDistribution(methodName="test_new_install_creates_settings_once_from_the_example")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager
        self.record = self.fixture.initial()

    def patched(self, target, name, **options):
        patcher = patch.object(target, name, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def mac(self, inside=True, permitted=True, orphaned=False, served=False, clicked=False):
        self.patched(dist.sys, "platform", new="darwin")  # or the Windows run makes Start Menu items
        self.patched(self.manager, "_mac_app", return_value=mac_app)
        for name, value in (("inside", inside), ("permitted", permitted), ("orphaned", orphaned), ("serve", served),
                            ("click", clicked)):
            self.patched(mac_app, name, return_value=value)


class TestClick(_Managed):
    """`odicto open`, the command behind every Odicto icon."""

    def click(self, results=(), running=False):
        """The commands that a click runs. `results` are their exit codes in order, 0 when there is none left."""
        ran, codes = [], list(results)

        def run(command, **_):
            ran.append(command)
            self.manager.already_running = running and command == ["start"]
            result = codes.pop(0) if codes else 0
            if isinstance(result, Exception):
                raise result
            return result

        with patch.object(self.manager, "run", side_effect=run):
            self.code = self.manager.open()
        return ran

    def test_a_click_starts_odicto_and_opens_no_page(self):
        self.assertEqual(self.click(), [["start"]])

    def test_a_click_opens_setup_when_odicto_already_runs(self):
        self.assertEqual(self.click(running=True), [["start"], ["setup"]])

    def test_a_click_opens_setup_when_odicto_cannot_start(self):
        # A click has no window for an error, so a start that broke showed nothing at all.
        for failed in (2, OSError("no such program"), dist.DistributionError("Windows did not start Odicto in time")):
            with self.subTest(failed), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(self.click(results=[failed, 0]), [["start"], ["setup"]])
                self.assertEqual(self.code, 0)

    def test_a_second_click_during_a_start_does_nothing(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.click(results=[dist.BusyError("Another Odicto operation is running")]), [["start"]])
        self.assertEqual(self.code, 0)

    def test_a_mac_without_the_permissions_opens_setup_first(self):
        self.mac(permitted=False)
        self.assertEqual(self.click(), [["setup"]])

    def test_a_mac_terminal_opens_the_app_which_then_does_the_rest(self):
        # The terminal has no permissions, the app may have them: only the app can tell whether Odicto can start.
        self.mac(inside=False, permitted=False, clicked=True)
        self.assertEqual(self.click(), [])
        self.assertEqual(self.code, 0)

    def test_a_mac_terminal_without_an_app_opens_setup(self):
        self.mac(inside=False, permitted=False)
        self.assertEqual(self.click(), [["setup"]])

    def test_an_odicto_whose_app_was_closed_starts_again_in_the_new_app(self):
        self.mac(orphaned=True)
        self.assertEqual(self.click(), [["restart"]])

    def test_an_app_that_was_opened_for_a_command_runs_that_command_only(self):
        self.mac(served=True)
        self.assertEqual(self.click(), [])
        self.assertEqual(self.code, 0)

    def test_the_command_line_and_the_start_menu_use_it(self):
        with patch.object(dist, "Manager", return_value=self.manager), patch.object(self.manager, "bind_dependencies"), \
                patch.object(self.manager, "open", return_value=0) as opened:
            self.assertEqual(dist.main(["--home", str(self.manager.home), "open"]), 0)
        opened.assert_called_once_with()
        self.assertEqual([command for name, command, _ in dist.SHORTCUTS if name == "Odicto"], ["open"])


class TestStartedTwice(_Managed):
    def test_a_start_says_whether_odicto_ran_before(self):
        with patch.object(self.manager, "_ready", return_value=True):
            self.assertEqual(self.manager.run(["start"]), 0)
        self.assertTrue(self.manager.already_running)
        child = Child()
        with patch.object(self.manager, "_ready", side_effect=lambda directory, python, token="": bool(token)), \
                patch.object(dist.subprocess, "Popen", return_value=child):
            self.assertEqual(self.manager.run(["start"]), 0)
        self.assertFalse(self.manager.already_running)


class TestMacCommands(_Managed):
    """`run` asks the app first, and every other system and home runs the command as before."""

    def test_start_setup_and_restart_go_to_the_app_and_the_rest_stays(self):
        self.mac()
        asked = []
        self.patched(mac_app, "forward", side_effect=lambda home, command, flags: asked.append(
            (home, command, flags)) or 5)
        launch = self.patched(self.manager, "_launch", return_value=0)
        for command in ("start", "setup", "restart"):
            self.assertEqual(self.manager.run([command], automatic_updates=False), 5)
        self.assertEqual(asked, [(self.manager.home, [command], ["--no-auto-updates"])
                                 for command in ("start", "setup", "restart")])
        self.manager.run(["start"], automatic_updates=False, install_waiting=True, after_crash=True)
        self.assertEqual(asked.pop()[2], list(mac_app.FLAGS))  # the app takes every flag that a start can have
        launch.assert_not_called()
        with patch.object(dist.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(self.manager.run(["stop"]), 0)
        self.assertEqual(len(asked), 3)

    def test_a_command_the_app_leaves_runs_here(self):
        self.mac()
        self.patched(mac_app, "forward", return_value=None)
        launch = self.patched(self.manager, "_launch", return_value=0)
        self.assertEqual(self.manager.run(["setup"]), 0)
        launch.assert_called_once()

    @unittest.skipUnless(sys.platform == "darwin", "the app of a Mac")
    def test_another_home_than_the_standard_one_has_no_app(self):
        self.assertIsNone(mac_app.location(self.manager.home))
        self.assertIsNone(mac_app.forward(self.manager.home, ["start"], []))

    def test_other_systems_have_no_app(self):
        with patch.object(dist.sys, "platform", "linux"):
            self.assertIsNone(self.manager._mac_app())
        with patch.object(dist.sys, "platform", "win32"):
            self.assertIsNone(self.manager._mac_app())


class TestIcons(_Managed):
    """The icons come with the install, and with the first start after an update of an older install."""

    def start(self):
        with patch.object(self.manager, "_ready", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.manager.run(["start"]), 0)
        return out.getvalue()

    def test_a_start_makes_the_app_of_a_mac_once_and_says_so(self):
        self.mac()
        self.patched(mac_app, "forward", return_value=None)
        made = self.patched(mac_app, "ensure", side_effect=[True, False])
        root = self.manager.release_path(self.record)
        self.assertEqual(self.start(), "Odicto is now an app on this Mac. Press Command + Space and type Odicto.\n")
        self.assertEqual(self.start(), "")
        made.assert_called_with(self.manager.home, root / "assets/odicto.icns")

    def test_a_start_never_fails_because_of_an_icon(self):
        self.mac()
        self.patched(mac_app, "forward", return_value=None)
        self.patched(mac_app, "ensure", side_effect=RuntimeError("/Applications/Odicto.app is another app and was kept."))
        self.assertEqual(self.start(), "")
        self.assertIn("was kept", self.manager.update_log.read_text(encoding="utf-8"))

    def windows(self, refresh=lambda home: None):
        self.patched(self.manager, "support", return_value=SimpleNamespace(
            enabled=lambda home: False, elevated=lambda directory: False,
            _autostart=lambda directory: SimpleNamespace(refresh=refresh)))
        self.patched(dist.sys, "platform", new="win32")
        (self.manager.home / "bin").mkdir()
        (self.manager.home / "bin" / "odicto.cmd").write_text("synthetic launcher", encoding="ascii")
        return self.patched(dist.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="", stderr=""))

    def test_a_start_on_windows_brings_the_start_menu_of_an_older_release_up_to_date_once(self):
        # An update never touched it, so the icon still ran `start`: a click on a running Odicto opened nothing.
        powershell = self.windows()
        self.assertEqual((self.start(), self.start()), ("", ""))
        powershell.assert_called_once()
        said = powershell.call_args.kwargs["env"]
        self.assertEqual(said["ODICTO_REFRESH"], "1")
        self.assertIn(["Odicto", "open"], [entry[:2] for entry in json.loads(said["ODICTO_SHORTCUTS"])])

    def test_a_start_on_windows_looks_after_the_startup_entry_and_never_fails_because_of_it(self):
        asked = []

        def refresh(home):
            asked.append(home)
            raise RuntimeError("Windows could not make the startup shortcut. Try again.")

        self.windows(refresh)
        self.assertEqual(self.start(), "")
        self.assertEqual(asked, [self.manager.home])
        self.assertIn("could not make the startup shortcut", self.manager.update_log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
