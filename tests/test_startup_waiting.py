"""Start-up that waits: the owner says what it waits for, and the launcher accepts a running owner.

Fakes only: no microphone, model download, network, keyboard hook or real Odicto process.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import config
import main
import odicto
import transcriber
from app_state import AppState
from config import Config
from platforms import preflight
from platforms.base import ShortcutTakenError
from tests import test_managed_distribution as fixtures
from tests.test_managed_launch import Child
from tests.test_pipeline_deadlines import _Base
from tests.test_reliability import app_fixture

dist = fixtures.dist
APP_DIR = Path(odicto.__file__).resolve().parent


class TestWaitReadyReportsWaiting(unittest.TestCase):
    """`odicto.py wait-ready --report-waiting` for a verified owner that is not ready."""

    def health(self, **update):
        value = {"pid": 12345, "updated_at": time.time(), "ready": False, "initialized": False,
                 "launch_token": "tok", "code_root": "root",
                 "init": {"stage": None, "reason": None},
                 "microphone": {"closed": False, "callback_age_s": 0.05, "callback_count": 0}}
        value.update(update)
        return value

    def check(self, health, *, report=True, timeout=0, token=None, root=None, verified=True, created=None):
        output, errors = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            with open(os.path.join(directory, "dictation.pid"), "w") as handle:
                handle.write("12345")
            with open(os.path.join(directory, "dictation-health.json"), "w") as handle:
                json.dump(health, handle)
            owner = MagicMock()
            owner.create_time.return_value = time.time() - 20 if created is None else created
            args = SimpleNamespace(timeout=timeout, launch_token=token, expected_root=root)
            if report is not None:
                args.report_waiting = report
            with patch.object(odicto, "_data_root", return_value=directory), \
                    patch("psutil.Process", return_value=owner), \
                    patch("platforms.base.is_odicto_command", return_value=verified), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                code = odicto.cmd_wait_ready(args)
        return code, output.getvalue(), errors.getvalue()

    def test_each_waiting_state_prints_its_marker_and_exit_code(self):
        cases = (
            ("mic", {"init": {"stage": None, "reason": "mic"}}, 20),
            ("mic", {"initialized": True}, 20),  # only the microphone clause of readiness fails
            ("speech", {"init": {"stage": "speech", "reason": "speech"}}, 20),
            ("speech-download", {"init": {"stage": "speech-download", "reason": None}}, 21),
            ("hotkeys", {"init": {"stage": "hotkeys", "reason": "hotkeys"}}, 22),
        )
        for state, update, code in cases:
            with self.subTest(state=state, update=update):
                result, output, _ = self.check(self.health(**update))
                self.assertEqual((result, output), (code, f"ODICTO-WAITING {state}\n"))

    def test_a_failed_speech_try_that_downloads_again_is_speech_not_download(self):
        health = self.health(init={"stage": "speech-download", "reason": "speech"})
        self.assertEqual(self.check(health)[:2], (20, "ODICTO-WAITING speech\n"))

    def test_other_stages_and_an_owner_with_no_init_record_are_not_waiting(self):
        for init in ({"stage": None, "reason": "ai"}, {"stage": "hotkeys", "reason": None},
                     {"stage": "ai", "reason": None}, {"stage": "mic", "reason": None},
                     {"stage": "speech", "reason": None}, {}, None):
            with self.subTest(init=init):
                health = self.health(init=init)
                code, output, errors = self.check(health)
                self.assertEqual((code, output), (1, ""))
                self.assertIn("Readiness not confirmed", errors)
        health = self.health()
        del health["init"], health["initialized"]  # an owner older than this change
        self.assertEqual(self.check(health)[:2], (1, ""))

    def test_a_ready_owner_is_ready_and_prints_no_marker(self):
        health = self.health(ready=True, initialized=True,
                             microphone={"closed": False, "callback_age_s": 0.05, "callback_count": 4})
        code, output, _ = self.check(health)
        self.assertEqual(code, 0)
        self.assertIn("Odicto ready", output)
        self.assertNotIn("ODICTO-WAITING", output)

    def test_a_ready_owner_with_an_old_heartbeat_is_not_reported_as_waiting(self):
        # The owner says it is ready; only this reader's freshness window failed.
        health = self.health(ready=True, initialized=True, updated_at=time.time() - 4,
                             microphone={"closed": False, "callback_age_s": 0.05, "callback_count": 4})
        self.assertEqual(self.check(health)[:2], (1, ""))

    def test_without_the_flag_a_waiting_owner_is_still_not_ready(self):
        for report in (False, None):  # None: a namespace that never had the attribute
            for update in ({"init": {"stage": None, "reason": "mic"}}, {"initialized": True},
                           {"init": {"stage": "speech-download", "reason": None}}):
                with self.subTest(report=report, update=update):
                    code, output, errors = self.check(self.health(**update), report=report)
                    self.assertEqual((code, output), (1, ""))
                    self.assertIn("Readiness not confirmed", errors)

    def test_an_unverified_owner_never_counts_as_waiting(self):
        waiting = {"init": {"stage": None, "reason": "mic"}}
        cases = {
            "stale heartbeat": dict(health=self.health(updated_at=time.time() - 11, **waiting)),
            "pid mismatch": dict(health=self.health(pid=12346, **waiting)),
            "launch token": dict(health=self.health(**waiting), token="other"),
            "code root": dict(health=self.health(**waiting), root="elsewhere"),
            "not an Odicto process": dict(health=self.health(**waiting), verified=False),
            "process younger than heartbeat": dict(health=self.health(**waiting), created=time.time() + 5),
        }
        for name, case in cases.items():
            with self.subTest(name):
                code, output, _ = self.check(**case)
                self.assertEqual((code, output), (1, ""))

    def test_the_token_and_root_rules_apply_to_a_waiting_owner_that_matches(self):
        health = self.health(init={"stage": None, "reason": "mic"})
        code, output, _ = self.check(health, token="tok", root="root")
        self.assertEqual((code, output), (20, "ODICTO-WAITING mic\n"))

    def test_the_first_waiting_poll_ends_the_wait(self):
        started = time.monotonic()
        code, output, _ = self.check(self.health(init={"stage": None, "reason": "speech"}), timeout=30)
        self.assertEqual((code, output), (20, "ODICTO-WAITING speech\n"))
        self.assertLess(time.monotonic() - started, 5)

    def test_both_parsers_accept_the_flag(self):
        parsed = dist._app_parser().parse_args(["wait-ready", "--timeout", "0", "--report-waiting"])
        self.assertTrue(parsed.report_waiting)
        self.assertIsNone(dist._app_args_refused(["wait-ready", "--timeout", "0", "--report-waiting"]))
        with patch.object(sys, "argv", ["odicto.py", "wait-ready", "--timeout", "0", "--report-waiting"]), \
                patch.object(odicto, "cmd_wait_ready", return_value=0) as handler:
            self.assertEqual(odicto.main(), 0)
        self.assertTrue(handler.call_args.args[0].report_waiting)
        with patch.object(sys, "argv", ["odicto.py", "wait-ready"]), \
                patch.object(odicto, "cmd_wait_ready", return_value=0) as handler:
            odicto.main()
        self.assertFalse(handler.call_args.args[0].report_waiting)
        self.assertNotIn("report-waiting", dist._app_parser().format_help())


class TestStartupState(unittest.TestCase):
    """The manager's probe: a waiting state needs the exit code and the marker to agree."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.manager = dist.Manager(Path(self.temporary.name) / "managed")
        self.directory = Path(self.temporary.name) / "release"

    def state(self, code, stdout="", token=""):
        with patch.object(dist.subprocess, "run",
                          return_value=SimpleNamespace(returncode=code, stdout=stdout)) as run:
            return self.manager._startup_state(self.directory, Path("python"), token), run

    def test_the_command_asks_for_the_waiting_report_with_this_release_and_token(self):
        self.manager.data.mkdir(parents=True, exist_ok=True)
        (self.manager.data / "dictation-health.json").write_text(
            json.dumps({"launch_token": "t" * 32, "ready": False}), encoding="utf-8")
        _, run = self.state(0, token="t" * 32)
        command = run.call_args.args[0]
        self.assertEqual(command[2:], ["wait-ready", "--timeout", "0", "--report-waiting", "--expected-root",
                                       str(self.directory), "--launch-token", "t" * 32])
        self.assertEqual(run.call_args.kwargs["timeout"], 15)
        _, run = self.state(0)
        self.assertNotIn("--launch-token", run.call_args.args[0])

    def test_each_state_needs_its_code_and_its_marker(self):
        for code, marker, expected in ((0, "", "ready"), (20, "mic", "mic"), (20, "speech", "speech"),
                                       (21, "speech-download", "speech-download")):
            with self.subTest(code=code, marker=marker):
                text = f"ODICTO-WAITING {marker}\n" if marker else "Odicto ready (app PID 1)\n"
                self.assertEqual(self.state(code, text)[0], expected)

    def test_a_code_without_the_marker_is_none(self):
        for code in (20, 21, 3, 1, 2, -1, 75):
            with self.subTest(code=code):
                self.assertEqual(self.state(code, "")[0], "none")
                self.assertEqual(self.state(code, "some other output\n")[0], "none")

    def test_a_marker_that_disagrees_with_the_code_is_none(self):
        for code, text in ((20, "ODICTO-WAITING speech-download\n"), (21, "ODICTO-WAITING mic\n"),
                           (21, "ODICTO-WAITING speech\n"), (20, "ODICTO-WAITING bogus\n"),
                           (3, "ODICTO-WAITING mic\n"), (1, "ODICTO-WAITING speech\n"),
                           (20, "ODICTO-WAITING mic\nODICTO-WAITING speech\n"), (20, "ODICTO-WAITING\n"),
                           (20, "ODICTO-WAITING \n"), (21, " \nODICTO-WAITING\t\n"),
                           (20, "ODICTO-WAITING mic extra\n"), (20, "ODICTO-WAITINGmic\n")):
            with self.subTest(code=code, text=text):
                self.assertEqual(self.state(code, text)[0], "none")

    def test_a_dead_or_late_probe_is_none(self):
        for error in (subprocess.TimeoutExpired("wait-ready", 15), OSError("no python"),
                      subprocess.SubprocessError("broken")):
            with self.subTest(error=type(error).__name__):
                with patch.object(dist.subprocess, "run", side_effect=error):
                    self.assertEqual(self.manager._startup_state(self.directory, Path("python")), "none")

    def test_strict_counts_a_ready_owner_and_the_two_states_an_update_cannot_cause(self):
        for state, strict, expected in (("ready", True, "ready"), ("ready", False, "ready"),
                                        ("mic", True, "mic"), ("mic", False, "mic"),
                                        ("speech", False, "speech"), ("speech", True, "none"),
                                        ("speech-download", False, "speech-download"),
                                        ("speech-download", True, "speech-download"), ("none", False, "none")):
            with self.subTest(state=state, strict=strict):
                with patch.object(self.manager, "_startup_state", return_value=state):
                    self.assertEqual(self.manager._started_state(self.directory, Path("python"),
                                                                 strict=strict), expected)


class TestLaunchAcceptsAWaitingOwner(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.TestManagedDistribution(
            methodName="test_new_install_creates_settings_once_from_the_example")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager
        self.old = self.fixture.initial()
        self.home = self.manager.home

    def child(self, code=None):
        child = Child(code=code)
        child.stdin = MagicMock(spec=io.BytesIO)
        child.stdin.closed = False
        return child

    def probe(self, *states):
        """A _startup_state double: the first states in turn, then the last one for ever."""
        queue = list(states)
        calls = []

        def state(directory, python, token=""):
            calls.append((time.monotonic(), token))
            return queue.pop(0) if len(queue) > 1 else queue[0]
        state.calls = calls
        return state

    def start(self, child, probe, **run_arguments):
        errors = io.StringIO()
        with patch.object(self.manager, "_startup_state", side_effect=probe), \
                patch.object(dist.subprocess, "Popen", return_value=child) as spawn, \
                patch.object(sys, "stderr", errors):
            result = self.manager.run(["start"], **{"automatic_updates": False, **run_arguments})
        return result, errors.getvalue(), spawn

    def test_mic_and_speech_are_accepted_at_once_with_the_same_handoff_as_ready(self):
        for state in ("ready", "mic", "speech", "hotkeys"):
            with self.subTest(state=state):
                child = self.child()
                result, errors, _ = self.start(child, self.probe("none", state))
                self.assertEqual(result, 0)
                self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S", b"R"])
                child.stdin.close.assert_called_once()
                self.assertEqual(child.wait_calls, 0)
                self.assertFalse((self.home / "launch-intent.json").exists())
                self.assertFalse(list(self.home.glob("launch-receipt-*")))
                if state == "ready":
                    self.assertEqual(errors, "")
                    self.assertEqual(self.manager.launch_notice, "")
                else:
                    self.assertEqual(self.manager.launch_notice, state)
                    self.assertEqual(errors.strip(), dist._LAUNCH_NOTICES[state])

    def test_a_start_shows_the_preflight_warnings_that_the_owner_logged(self):
        # Review of 1.6.0: a refused Mac microphone is a warning in dictation.log, and the installer
        # shows only the output of the start.
        log = self.manager.data / "dictation.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("2026-01-01 00:00:00 Preflight warning: an earlier run\n", encoding="utf-8")

        calls = []

        def probe(directory, python, token=""):
            calls.append(token)
            if len(calls) == 1:
                return "none"  # the check for a running owner, before the launch
            if len(calls) == 2:
                with log.open("a", encoding="utf-8") as handle:
                    handle.write("2026-01-01 00:00:01 Preflight warning: Microphone access is off; open System Settings\n")
            return "mic"
        result, errors, _ = self.start(self.child(), probe)
        self.assertEqual(result, 0)
        self.assertIn("Warning: Microphone access is off; open System Settings", errors.splitlines())
        self.assertNotIn("an earlier run", errors)
        self.assertLess(errors.index("Microphone access is off"), errors.index(dist._LAUNCH_NOTICES["mic"]))

    def test_the_notice_texts_are_the_plain_lines(self):
        # Re-check of 1.6.0: a later start of a Mac owner that waits on a refusal must still say where
        # the switch is.
        mac = (" On a Mac, also open System Settings > Privacy & Security > Microphone and turn on "
               "Odicto, or the terminal app you used to start it.")
        self.assertEqual(dist._MAC_MICROPHONE_HINT, mac)
        self.assertEqual(dist._LAUNCH_NOTICES, {
            "mic": "Odicto is running, but it cannot hear a microphone. Connect one or choose one in "
                   "Odicto Setup. Odicto tries again by itself." + (mac if sys.platform == "darwin" else ""),
            "speech": "Odicto is running, but its speech model did not load. Check the internet "
                      "connection. Odicto tries again by itself.",
            "speech-download": "Odicto is running and still downloads its speech model. Dictation works "
                               "when the download ends.",
            "hotkeys": "Odicto is running, but one of its keyboard shortcuts does not work. Open Odicto "
                       "Setup to see why. Odicto tries again by itself."})

    def test_speech_download_is_accepted_only_after_the_wait(self):
        child = self.child()
        probe = self.probe("none", "speech-download")
        with patch.object(dist, "DOWNLOAD_ACCEPT_SECONDS", 0.4):
            result, errors, _ = self.start(child, probe)
        self.assertEqual(result, 0)
        downloading = [when for when, _ in probe.calls[1:]]
        self.assertGreaterEqual(len(downloading), 3, "the first polls must not accept a download")
        self.assertGreaterEqual(downloading[-1] - downloading[0], 0.2)
        self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S", b"R"])
        self.assertEqual(errors.strip(), dist._LAUNCH_NOTICES["speech-download"])

    def test_a_download_that_outlasts_the_start_is_not_accepted(self):
        child = self.child()
        with patch.object(dist, "DOWNLOAD_ACCEPT_SECONDS", 100), patch.object(dist, "STARTUP_TIMEOUT", 0.35):
            result, errors, _ = self.start(child, self.probe("none", "speech-download"))
        self.assertEqual(result, 1)
        self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S"])
        child.stdin.close.assert_called_once()
        self.assertEqual(child.wait_calls, 1)
        self.assertNotIn("is running", errors)

    def test_the_default_accept_time_is_below_every_caller_limit(self):
        self.assertEqual(dist.DOWNLOAD_ACCEPT_SECONDS, 45.0)
        self.assertLess(dist.DOWNLOAD_ACCEPT_SECONDS, dist.STARTUP_TIMEOUT)

    def test_a_strict_start_after_an_update_still_fails_and_rolls_back_for_a_speech_failure(self):
        self.manager.stage(self.fixture.add_release("v1.3.0"))
        child = self.child()
        with patch.object(dist, "STARTUP_TIMEOUT", 0.3):
            result, errors, spawn = self.start(child, self.probe("speech"), automatic_updates=True)
        self.assertEqual(result, 1)
        spawn.assert_called_once()  # the waiting owner was not mistaken for an owner that runs
        self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S"])
        self.assertEqual(self.manager.active()["directory"], self.old["directory"])
        self.assertEqual(self.manager._read_json(self.manager.marker)["blocked_version"], "v1.3.0")
        self.assertIn("previous version is active again", errors)
        self.assertNotIn("is running", errors)
        self.assertFalse((self.home / "launch-intent.json").exists())

    def test_a_missing_microphone_or_a_model_download_does_not_undo_an_update(self):
        # Bug 23: a computer with no microphone plugged in rolled back and blocked every update.
        for tag, state in (("v1.3.0", "mic"), ("v1.4.0", "speech-download")):
            with self.subTest(state=state):
                self.manager.stage(self.fixture.add_release(tag))
                child = self.child()
                with patch.object(dist, "STARTUP_TIMEOUT", 0.3), patch.object(dist, "DOWNLOAD_ACCEPT_SECONDS", 0):
                    result, errors, _ = self.start(child, self.probe("none", state), automatic_updates=True)
                self.assertEqual(result, 0)
                self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S", b"R"])
                self.assertEqual(self.manager.active()["version"], tag)
                self.assertNotIn("blocked_version", self.manager._read_json(self.manager.marker))
                self.assertEqual(errors.strip(), dist._LAUNCH_NOTICES[state])
                marker = self.manager._read_json(self.manager.marker)
                marker.pop("last_check", None)
                dist.atomic_json(self.manager.marker, marker)
                (self.home / "pending.json").unlink(missing_ok=True)

    def test_a_start_with_no_activation_is_not_strict(self):
        seen = []
        original = self.manager._launch

        def launch(*args, **kwargs):
            seen.append(kwargs.get("strict"))
            return original(*args, **kwargs)
        with patch.object(self.manager, "_launch", side_effect=launch):
            self.start(self.child(), self.probe("none", "mic"))
        self.assertEqual(seen, [False])

    def test_an_update_before_start_makes_the_start_strict(self):
        self.manager.stage(self.fixture.add_release("v1.3.0"))
        seen = []
        with patch.object(self.manager, "_launch", side_effect=lambda *a, **k: seen.append(k["strict"]) or 0):
            self.manager.run(["start"])
        self.assertEqual(seen, [True])

    def test_restart_and_setup_are_never_strict(self):
        seen = []
        with patch.object(self.manager, "_launch", side_effect=lambda *a, **k: seen.append(k["strict"]) or 0):
            self.manager.run(["restart"], automatic_updates=False)
            self.manager.run(["setup"], automatic_updates=False)
        self.assertEqual(seen, [False, False])

    def test_opening_setup_keeps_the_active_release_and_skips_the_update_check(self):
        active = self.manager.active()
        self.manager.stage(self.fixture.add_release("v1.3.0"))
        with patch.object(self.manager, "_launch", return_value=0) as launch, \
                patch.object(self.manager, "_start_automatic_update") as update:
            self.assertEqual(self.manager.run(["setup"]), 0)
        update.assert_not_called()
        self.assertEqual(self.manager.active(), active)
        self.assertEqual(launch.call_args.args[0], self.manager.release_path(active))

    def test_the_precheck_accepts_a_waiting_owner_without_spawning(self):
        for state in ("mic", "speech", "speech-download"):
            with self.subTest(state=state):
                result, errors, spawn = self.start(self.child(), self.probe(state))
                self.assertEqual(result, 0)
                spawn.assert_not_called()
                self.assertEqual(errors.strip(), dist._LAUNCH_NOTICES[state])

    def test_the_precheck_after_an_update_still_launches_for_a_waiting_owner(self):
        self.manager.stage(self.fixture.add_release("v1.3.0"))
        child = self.child(code=3)
        result, _, spawn = self.start(child, self.probe("speech"), automatic_updates=True)
        self.assertEqual(result, 3)
        spawn.assert_called_once()

    def test_a_child_that_exits_or_a_dead_probe_is_still_a_failure(self):
        result, errors, _ = self.start(self.child(code=3), self.probe("none"))
        self.assertEqual(result, 3)
        self.assertIn("exited during startup (code 3)", errors)
        child = self.child()
        with patch.object(dist, "STARTUP_TIMEOUT", 0.3):
            result, _, _ = self.start(child, self.probe("none"))
        self.assertEqual(result, 1)
        self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S"])

    def test_a_probe_that_disagrees_never_reaches_the_launcher_as_a_state(self):
        # Through the real probe: code 20 with no marker is none, so the child is cancelled.
        child = self.child()
        with patch.object(dist, "STARTUP_TIMEOUT", 0.3), \
                patch.object(dist.subprocess, "Popen", return_value=child), \
                patch.object(dist.subprocess, "run", return_value=SimpleNamespace(returncode=20, stdout="")):
            self.assertEqual(self.manager.run(["start"], automatic_updates=False), 1)
        self.assertEqual([call.args[0] for call in child.stdin.write.call_args_list], [b"S"])

    def test_a_ready_owner_after_a_waiting_poll_hands_off_without_a_notice(self):
        child = self.child()
        result, errors, _ = self.start(child, self.probe("none", "none", "ready"))
        self.assertEqual(result, 0)
        self.assertEqual(self.manager.launch_notice, "")
        self.assertEqual(errors, "")

    def test_the_notice_is_reset_for_every_run(self):
        self.start(self.child(), self.probe("mic"))
        self.assertEqual(self.manager.launch_notice, "mic")
        result, errors, _ = self.start(self.child(), self.probe("ready"))
        self.assertEqual((result, errors, self.manager.launch_notice), (0, "", ""))


class TestSetupSaveMessage(unittest.TestCase):
    def save(self, probe):
        import setup_web
        with tempfile.TemporaryDirectory() as directory:
            launcher = Path(directory) / "launcher.py"
            launcher.write_text("synthetic stable launcher")
            replies = [SimpleNamespace(returncode=0), probe]

            def run(command, **kwargs):
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply
            with patch.dict(os.environ, ODICTO_MANAGED_HOME=directory), \
                    patch("platforms.preflight.environment_problems", return_value=[]), \
                    patch.object(setup_web.subprocess, "run", side_effect=run) as execute:
                message = setup_web.restart_odicto()
            return message, execute, launcher

    def test_a_waiting_owner_is_named_in_the_save_message(self):
        message, execute, launcher = self.save(SimpleNamespace(returncode=20))
        self.assertEqual(message, "Settings saved. Odicto is running, but it waits for a microphone "
                                  "or its speech model.")
        self.assertTrue(message.started)
        probe = execute.call_args_list[1]
        self.assertEqual(probe.args[0], [sys.executable, str(launcher), "run", "--no-auto-updates",
                                         "wait-ready", "--timeout", "5", "--report-waiting"])
        self.assertTrue(probe.kwargs["capture_output"])
        self.assertEqual(probe.kwargs["timeout"], 20)

    def test_a_downloading_owner_is_named_in_the_save_message(self):
        message, _, _ = self.save(SimpleNamespace(returncode=21))
        self.assertEqual(message, "Settings saved. Odicto is running and still downloads its speech model.")
        self.assertTrue(message.started)

    def test_a_shortcut_that_does_not_work_is_named_in_the_save_message(self):
        message, _, _ = self.save(SimpleNamespace(returncode=22))
        self.assertEqual(message, "Settings saved. Odicto is running, but one of its shortcuts does not "
                                  "work yet. Home says why.")
        self.assertTrue(message.started)

    def test_only_a_confirmed_owner_is_called_ready(self):
        message, _, _ = self.save(SimpleNamespace(returncode=0))
        self.assertEqual(message, "Settings saved. Odicto is ready with the new settings.")
        self.assertTrue(message.started)

    def test_any_other_answer_leaves_readiness_unconfirmed(self):
        # An owner that ended after the restart answers 1; a look that cannot run answers nothing.
        for probe in (SimpleNamespace(returncode=1), SimpleNamespace(returncode=3),
                      subprocess.TimeoutExpired("wait-ready", 20), OSError("no python")):
            with self.subTest(probe=probe):
                message, _, _ = self.save(probe)
                self.assertEqual(message, "Settings saved. Odicto restarted, but it is not ready yet. "
                                          "Home shows when it is.")
                self.assertTrue(message.started)


class TestInitStage(_Base):
    """The owner publishes what start-up waits for."""

    def app(self):
        app = app_fixture()
        app.state = AppState.IDLE
        app.ready = False
        app.recorder = app.transcriber = app.refiner = None
        app.pid_file = "unused-test-pid"
        app._init_stage = app._init_reason = None
        for name, value in {"LLM_PROVIDER": "none", "_INIT_RETRY_DELAYS_S": (0.01,)}.items():
            target = main if name.startswith("_") else Config
            self.stack.enter_context(patch.object(target, name, value))
        self.stack.enter_context(patch.object(main, "_INSTANCE_LOCK_HELD", True))
        self.stack.enter_context(patch.object(Config, "effective_stt_provider", return_value="whisper"))
        self.stack.enter_context(patch("main.WhisperTranscriber"))
        self.stack.enter_context(patch("main.TextRefiner"))
        self.stack.enter_context(patch("main.environment_problems", return_value=[]))
        self.refused = self.stack.enter_context(patch("main.macos_microphone_problem", return_value=None))
        self.stack.enter_context(patch("main.platforms.unhook_all"))
        self.bind = self.stack.enter_context(patch.object(app, "_bind_hotkeys"))
        self.seen = []
        app._notify_ui = lambda: self.seen.append((app.last_status, app._init_reason, app._init_stage))
        self.quiet = self.stack.enter_context(patch("sys.stdout", new_callable=io.StringIO))
        self.stack.enter_context(patch("sys.stderr", new_callable=io.StringIO))
        return app

    def test_the_stage_names_each_step_while_it_runs_and_clears_at_the_end(self):
        app = self.app()
        app._health_wakeup = threading.Event()
        stages = []
        recorder = MagicMock()

        def mic(**kwargs):
            stages.append(app._init_stage)
            return recorder
        main.WhisperTranscriber.side_effect = lambda *a, **k: stages.append(app._init_stage) or MagicMock()
        self.bind.side_effect = lambda *a, **k: stages.append(app._init_stage)
        with patch("main.AudioRecorder", side_effect=mic):
            app.initialize_app()
        # The AI service is no step of the start: dictation is ready without it.
        self.assertEqual(stages, ["mic", "speech", "hotkeys"])
        self.assertIsNone(app._init_stage)
        self.assertIsNone(app._init_reason)
        self.assertTrue(app.ready)
        self.assertTrue(app._health_wakeup.is_set())

    def test_only_the_steps_that_run_are_named(self):
        app = self.app()
        app.recorder = MagicMock()
        app.transcriber = MagicMock()
        stages = []
        self.bind.side_effect = lambda *a, **k: stages.append(app._init_stage)
        with patch("main.AudioRecorder", side_effect=AssertionError("the microphone step must not run")):
            self.assertIsNone(app._init_attempt())
        self.assertEqual(stages, ["hotkeys"])
        self.assertIsNone(app._init_stage)

    def test_a_microphone_that_macos_refuses_waits_like_one_that_does_not_answer(self):
        # Review of 1.6.0: macOS records silence then, so a "ready" Odicto would type nothing.
        app = self.app()
        self.refused.return_value = preflight.Problem("warning", "macos_microphone", "Microphone access is off")
        with patch("main.AudioRecorder", side_effect=AssertionError("no capture while macOS refuses it")):
            self.assertEqual(app._init_attempt(), "mic")
        self.assertIsNone(app.recorder)
        self.assertIn("Microphone access is off", sys.stderr.getvalue())
        self.refused.return_value = None
        with patch("main.AudioRecorder", return_value=MagicMock()):
            self.assertIsNone(app._init_attempt())
        self.assertIsNotNone(app.recorder)

    def test_a_refusal_during_the_first_open_closes_the_microphone_and_waits(self):
        # Re-check of 1.6.0: the first open shows the macOS prompt; a "Don't Allow" then gave "ready".
        app = self.app()
        refusal = preflight.Problem("warning", "macos_microphone", "Microphone access is off")
        self.refused.side_effect = [None, refusal]
        recorder = MagicMock()
        with patch("main.AudioRecorder", return_value=recorder):
            self.assertEqual(app._init_attempt(), "mic")
        self.assertIsNone(app.recorder)
        recorder.close.assert_called_once_with()
        self.assertIn("Microphone access is off", sys.stderr.getvalue())
        self.refused.side_effect = None
        self.refused.return_value = None
        with patch("main.AudioRecorder", return_value=MagicMock()):
            self.assertIsNone(app._init_attempt())
        self.assertIsNotNone(app.recorder)

    def test_the_gate_keeps_start_up_off_the_hosts_microphone_consent(self):
        # Re-check of 1.6.0: tests/test_units.py (hash-frozen) starts Odicto without replacing the
        # macOS query, so a Mac that refused the test runner's microphone made it wait.
        from tools import run_tests
        refusal = [preflight.Problem("warning", "macos_microphone", "Microphone access is off")]
        with patch.object(sys, "platform", "darwin"), \
                patch.object(preflight, "_macos_microphone", return_value=refusal), \
                patch.object(main, "macos_microphone_problem", preflight.macos_microphone_problem):
            self.assertIsNotNone(main.macos_microphone_problem())
            with run_tests._microphone_consent_boundary():
                self.assertIsNone(main.macos_microphone_problem())

    def test_the_stage_clears_on_every_exit_of_an_attempt(self):
        app = self.app()
        with patch("main.AudioRecorder", side_effect=RuntimeError("no device")):
            self.assertEqual(app._init_attempt(), "mic")
        self.assertIsNone(app._init_stage)
        with patch("main.AudioRecorder", return_value=MagicMock()):
            main.WhisperTranscriber.side_effect = RuntimeError("no model")
            self.assertEqual(app._init_attempt(), "speech")
            self.assertIsNone(app._init_stage)
            main.WhisperTranscriber.side_effect = None
            self.bind.side_effect = RuntimeError("no hook")
            self.assertEqual(app._init_attempt(), "hotkeys")
            self.assertIsNone(app._init_stage)
            self.bind.side_effect = None
            app._closing.set()
            self.assertEqual(app._init_attempt(), "closing")
            self.assertIsNone(app._init_stage)

    def test_the_retry_loop_stores_the_failed_reason_and_a_success_of_that_step_clears_it(self):
        app = self.app()
        speech_saw = []
        main.WhisperTranscriber.side_effect = lambda *a, **k: speech_saw.append(
            (app._init_stage, app._init_reason)) or MagicMock()
        with patch("main.AudioRecorder", side_effect=[RuntimeError("no device"), MagicMock()]):
            app.initialize_app()
        # While the loop waited to retry, the reason was the failed step and no step ran.
        self.assertIn(("init_error", "mic", None), self.seen)
        # The retried mic step worked, so the old reason no longer labels the speech step.
        self.assertEqual(speech_saw, [("speech", None)])
        self.assertIsNone(app._init_reason)
        self.assertTrue(app.ready)

    def test_a_reason_of_a_later_step_survives_an_earlier_success(self):
        app = self.app()
        main.WhisperTranscriber.side_effect = [RuntimeError("no model"), MagicMock()]
        reasons = []
        main.TextRefiner.side_effect = lambda *a, **k: reasons.append(app._init_reason) or MagicMock()
        with patch("main.AudioRecorder", return_value=MagicMock()):
            app.initialize_app()
        self.assertIn(("init_error", "speech", None), self.seen)
        self.assertEqual(reasons, [None])  # the speech step then worked and cleared its reason
        self.assertIsNone(app._init_reason)

    def test_shutdown_leaves_no_reason(self):
        app = self.app()
        app._closing.set()
        with patch("main.AudioRecorder", return_value=MagicMock()):
            app.initialize_app()
        self.assertIsNone(app._init_reason)
        self.assertIsNone(app._init_stage)

    def test_the_snapshot_says_speech_download_only_while_the_model_downloads(self):
        app = self.app()
        app._init_reason = "mic"
        for stage, pending, expected in (("speech", True, "speech-download"), ("speech", False, "speech"),
                                         ("mic", True, "mic"), (None, True, None), ("ai", True, "ai")):
            with self.subTest(stage=stage, pending=pending):
                app._init_stage = stage
                with patch.object(transcriber, "model_download_pending", return_value=pending):
                    self.assertEqual(app._init_snapshot(), {"stage": expected, "reason": "mic"})

    def test_a_failing_pending_check_never_breaks_the_heartbeat(self):
        app = self.app()
        app._init_stage = "speech"
        with patch.object(transcriber, "model_download_pending", side_effect=RuntimeError("boom")):
            self.assertEqual(app._init_snapshot(), {"stage": "speech", "reason": None})

    def test_an_instance_that_never_ran_init_still_has_a_snapshot(self):
        app = app_fixture()  # built without __init__
        self.assertEqual(app._init_snapshot(), {"stage": None, "reason": None})

    def publish(self, app, microphone):
        class OneRound(threading.Event):
            def wait(self, timeout=None):
                app._closing.set()
                return True
        app._health_wakeup = OneRound()
        app._runtime_enabled = True
        app.recorder = MagicMock()
        app.recorder.health_snapshot.return_value = microphone
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(main, "DATA_ROOT", directory), \
                patch("main.platforms.lock_is_held", return_value=True):
            app._monitor_runtime()
            with open(os.path.join(directory, "dictation-health.json"), encoding="utf-8") as handle:
                return json.load(handle)

    def test_the_heartbeat_carries_initialized_and_init_beside_the_unchanged_ready_rule(self):
        app = self.app()
        app.ready = True
        app._init_stage, app._init_reason = None, None
        quiet = {"closed": False, "callback_count": 0, "callback_age_s": 0.0}
        health = self.publish(app, quiet)
        self.assertIs(health["initialized"], True)
        self.assertEqual(health["init"], {"stage": None, "reason": None})
        self.assertIs(health["ready"], False)  # initialized, but no audio yet: the old rule
        app = self.app()
        app.ready = True
        audio = {"closed": False, "callback_count": 5, "callback_age_s": 0.1}
        self.assertIs(self.publish(app, audio)["ready"], True)

    def test_a_new_state_wakes_the_heartbeat(self):
        """While a person tries Odicto on Setup's Home, the leaf there answers the voice. Two seconds later is too late."""
        app = self.app()
        app._health_wakeup = threading.Event()
        app._set_state(AppState.RECORDING)
        self.assertTrue(app._health_wakeup.is_set())

    def test_the_heartbeat_of_a_booting_owner_names_the_stage(self):
        app = self.app()
        app.ready = False
        app._init_stage, app._init_reason = "speech", "mic"
        with patch.object(transcriber, "model_download_pending", return_value=True):
            health = self.publish(app, {"closed": False, "callback_count": 5, "callback_age_s": 0.1})
        self.assertIs(health["initialized"], False)
        self.assertIs(health["ready"], False)
        self.assertEqual(health["init"], {"stage": "speech-download", "reason": "mic"})


class TestEveryRefusedStartSaysWhy(unittest.TestCase):
    """Bug 53: Setup's Start shows the sentence of `Cannot start Odicto [code]: ...`."""

    def refused(self, act):
        errors = io.StringIO()
        with patch.object(sys, "stderr", errors), self.assertRaises(SystemExit) as stopped:
            act()
        lines = [line for line in errors.getvalue().splitlines() if line.startswith("Cannot start Odicto [")]
        return stopped.exception.code, lines

    def test_a_lock_that_fails_is_said_and_a_copy_that_runs_still_exits_75(self):
        with patch.object(main, "_LOCK_REFUSED", False):
            self.assertEqual(self.refused(main.leave_without_lock), (2, [
                "Cannot start Odicto [lock]: Odicto could not check that only one copy runs. "
                "Restart the computer and try again."]))
        with patch.object(main, "_LOCK_REFUSED", True):
            self.assertEqual(self.refused(main.leave_without_lock), (75, []))


class _StartsWithoutNotices(_Base):
    app = TestInitStage.app

    def setUp(self):
        super().setUp()
        saved = list(config.NOTICES)
        config.NOTICES.clear()
        self.addCleanup(config.NOTICES.__setitem__, slice(None), saved)


class TestShortcutsThatCannotBeBound(_StartsWithoutNotices):
    """Bug 53: another app owns a key. Odicto stays up, says which one, and keeps trying."""

    def bound_app(self, fail_on=None, error=None):
        """The real binder over a fake keyboard that refuses the key ``fail_on``."""
        app = self.app()
        app.recorder, app.transcriber, app.refiner = MagicMock(), MagicMock(), MagicMock()
        self.hooked = []
        self.refuse = {fail_on}

        def hook_key(key, handler, suppress=False, **options):
            if key in self.refuse:
                raise error or ShortcutTakenError("Another application owns the shortcut.")
            self.hooked.append(key)
        self.stack.enter_context(patch("main.ensure_can_bind_hotkeys"))
        self.stack.enter_context(patch("main.platforms.hook_key", side_effect=hook_key))
        self.stack.enter_context(patch("main.platforms.unhook_all", side_effect=self.hooked.clear))
        for name, value in {"HOTKEY": "ctrl+grave", "AI_HOTKEY": "ctrl+shift+grave", "LIVE_HOTKEY": "f7",
                            "RESET_CONTEXT_HOTKEY": "f5", "POLISH_HOTKEY": "f8", "RECOVER_HOTKEY": "f9",
                            "CANCEL_HOTKEY": "esc"}.items():
            self.stack.enter_context(patch.object(Config, name, value))
        self.bind.side_effect = lambda: main.DictationApp._bind_hotkeys(app)
        return app

    def test_a_taken_key_leaves_nothing_bound_and_names_the_shortcut(self):
        for refused, label in (("grave", "Ctrl+`"), ("f7", "F7"), ("esc", "Esc")):
            with self.subTest(refused=refused):
                app = self.bound_app(fail_on=refused)
                app._init_reason = app._init_attempt()
                self.assertEqual(self.hooked, [])
                self.assertFalse(app.ready)
                self.assertFalse(app._hooks_bound)
                self.assertEqual(app.recover_hotkey, "")
                self.assertEqual(app._init_snapshot(), {
                    "stage": None, "reason": "hotkeys", "detail": f"Another app already uses {label}."})

    def test_the_next_try_binds_and_takes_the_sentence_back(self):
        app = self.bound_app(fail_on="f7")
        self.refuse |= {"f8", "f9"}
        app._init_reason = app._init_attempt()
        self.assertEqual(len(config.NOTICES), 2)
        self.refuse.clear()
        app._init_reason = app._init_attempt()
        self.assertTrue(app.ready)
        self.assertEqual(sorted(self.hooked), ["esc", "f5", "f7", "f8", "f9", "grave"])
        self.assertEqual(app._init_snapshot(), {"stage": None, "reason": None})
        self.assertEqual(config.NOTICES, [])

    def test_dictation_starts_without_polish_or_bring_back_speech_and_home_says_so(self):
        for refused, name in (("f8", "Polish"), ("f9", "Bring back speech")):
            with self.subTest(refused=refused):
                config.NOTICES.clear()
                app = self.bound_app(fail_on=refused)
                app._init_reason = app._init_attempt()
                self.assertTrue(app.ready)
                self.assertNotIn(refused, self.hooked)
                self.assertEqual([(item["message"], item["view"]) for item in config.NOTICES], [
                    (f"Another app already uses {refused.upper()}. {name} is off for now.", "controls")])

    def test_a_key_that_the_keyboard_does_not_have_turns_only_its_own_shortcut_off(self):
        # Waiting would not help: nobody lets go of this key.
        for refused, label, name in (("f7", "F7", "Live"), ("f5", "F5", "Clear AI memory"), ("esc", "Esc", "Cancel"),
                                     ("f8", "F8", "Polish"), ("f9", "F9", "Bring back speech")):
            with self.subTest(refused=refused):
                config.NOTICES.clear()
                app = self.bound_app(fail_on=refused, error=ValueError("unknown key"))
                app._init_reason = app._init_attempt()
                self.assertTrue(app.ready)
                self.assertEqual(sorted({"esc", "f5", "f7", "f8", "f9", "grave"} - {refused}), sorted(self.hooked))
                self.assertEqual([(item["message"], item["view"]) for item in config.NOTICES], [
                    (f"Odicto could not set up the shortcut {label}. {name} is off for now.", "controls")])

    def test_another_failure_says_which_shortcut_could_not_be_set_up(self):
        app = self.bound_app(fail_on="grave", error=ValueError("unknown key"))
        app._init_reason = app._init_attempt()
        self.assertEqual(app._init_snapshot()["detail"], "Odicto could not set up the shortcut Ctrl+`.")

    def test_without_both_locks_no_key_is_hooked(self):
        app = self.bound_app()
        with patch("main.ensure_can_bind_hotkeys", side_effect=RuntimeError("no lock")):
            app._init_reason = app._init_attempt()
        main.platforms.hook_key.assert_not_called()
        self.assertEqual(app._init_snapshot()["detail"], "Odicto could not set up its shortcuts.")


class TestAnAiThatCannotStart(_StartsWithoutNotices):
    """Bug 53: an AI service that cannot start never holds up dictation."""

    def start(self, app):
        """Run the real start on a thread; a start that never ends is stopped and fails the test."""
        thread = threading.Thread(target=app.initialize_app, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(app._closing.set)
        return thread

    def ai_notices(self):
        return [item for item in config.NOTICES if item["code"] == "ai"]

    def test_dictation_is_ready_when_the_ai_cannot_start(self):
        app = self.app()
        main.TextRefiner.side_effect = RuntimeError("no client")
        with patch("main.AudioRecorder"):
            thread = self.start(app)
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(app.ready)
        self.assertIsNone(app._init_reason)
        self.assertEqual(main.TextRefiner.call_count, 1)  # not asked again until somebody asks
        self.assertEqual(self.ai_notices(), [{
            "code": "ai", "view": "ai",
            "message": "Odicto could not start the AI, so Ask AI gives your spoken words for now. "
                       "Check the AI page."}])

    def test_a_slow_ai_service_does_not_delay_ready(self):
        app = self.app()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow():
            entered.set()
            release.wait(5)
            return True
        with patch.object(Config, "LLM_PROVIDER", "ollama"), patch("main.AudioRecorder"), \
                patch.object(app, "_ensure_ollama_running", side_effect=slow):
            self.start(app)
            self.assertTrue(entered.wait(5))
            self.assertTrue(app.ready)
            release.set()

    def test_an_ollama_that_does_not_start_is_said_on_home(self):
        app = self.app()
        with patch.object(Config, "LLM_PROVIDER", "ollama"), patch("main.AudioRecorder"), \
                patch.object(app, "_ensure_ollama_running", return_value=False):
            self.start(app).join(5)
        self.assertTrue(app.ready)
        self.assertIsNone(app.refiner)
        self.assertEqual([item["message"] for item in self.ai_notices()], [
            "Odicto could not start Ollama, so Ask AI gives your spoken words for now. "
            "Check that Ollama is installed, or choose another service on the AI page."])

    def ask(self, app, words, selection=""):
        app.state = AppState.PROCESSING
        app.transcriber = MagicMock()
        with patch.object(app, "_capture_selection", return_value=(selection, None)), \
                patch("main.paste_text") as paste, patch.object(app, "_remember_dictation"):
            app.process_and_paste(None, True, pre_transcript=words)
        return [call.args[0] for call in paste.call_args_list]

    def test_ask_ai_tries_the_ai_again_and_gives_the_spoken_words_until_it_works(self):
        app = self.app()
        app.ready = True
        main.TextRefiner.side_effect = RuntimeError("no client")
        self.assertEqual(self.ask(app, "first words"), ["first words"])
        self.assertEqual(main.TextRefiner.call_count, 1)
        self.assertEqual(len(self.ai_notices()), 1)

        working = MagicMock(last_notice="", conversation_history=[])
        working.refine.return_value = "An answer."
        main.TextRefiner.side_effect = None
        main.TextRefiner.return_value = working
        self.assertEqual(self.ask(app, "second words"), ["An answer."])
        self.assertEqual(main.TextRefiner.call_count, 2)
        self.assertEqual(self.ai_notices(), [])

    def test_a_highlighted_selection_is_kept_when_the_ai_cannot_start(self):
        app = self.app()
        app.ready = True
        main.TextRefiner.side_effect = RuntimeError("no client")
        self.assertEqual(self.ask(app, "make this shorter", selection="A long paragraph."), [])
        self.assertEqual(app.last_status, "ai_kept_selection")


class TestModelDownloadPending(unittest.TestCase):
    """`model_download_pending()`: the real faster-whisper class only, from the cache, no network."""

    def setUp(self):
        class RealModel:
            built = []

            def __init__(self, size, **kwargs):
                RealModel.built.append((size, kwargs, transcriber.model_download_pending()))
                if RealModel.fail:
                    raise RuntimeError("cannot build")
            fail = False
        self.real = RealModel
        self.calls = []

        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        self.cache = cache.name

        def download_model(size, **kwargs):
            self.calls.append((size, kwargs))
            if self.cached is False:
                raise OSError("not in the cache")
            if self.cached is True:
                for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
                    Path(self.cache, name).write_bytes(b"cached")
            return self.cache
        self.cached = False
        utils = type(sys)("faster_whisper.utils")
        utils.download_model = download_model
        package = type(sys)("faster_whisper")
        modules = patch.dict(sys.modules, {"faster_whisper": package, "faster_whisper.utils": utils})
        modules.start()
        self.addCleanup(modules.stop)
        for name, value in (("WhisperModel", RealModel), ("_REAL_WHISPER_MODEL", RealModel),
                            ("_DOWNLOADS_PENDING", 0)):
            patcher = patch.object(transcriber, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("WHISPER_MODEL_SIZE", "tiny.en"), ("WHISPER_DEVICE", "cpu")):
            patcher = patch.object(Config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        quiet = patch("sys.stdout", new_callable=io.StringIO)
        quiet.start()
        self.addCleanup(quiet.stop)

    def build(self):
        return transcriber.WhisperTranscriber()

    def test_nothing_is_pending_before_or_after_a_build(self):
        self.assertFalse(transcriber.model_download_pending())
        self.cached = False
        self.build()
        self.assertFalse(transcriber.model_download_pending())

    def test_the_flag_is_true_only_while_an_uncached_real_model_is_built(self):
        self.cached = False
        self.build()
        self.assertEqual([seen for _, _, seen in self.real.built], [True])

    def test_a_cached_model_is_not_a_download(self):
        self.cached = True
        self.build()
        self.assertEqual([seen for _, _, seen in self.real.built], [False])

    def test_a_folder_without_its_weights_is_a_download(self):
        self.cached = "partial"  # an interrupted download left the folder, not model.bin
        self.build()
        self.assertEqual([seen for _, _, seen in self.real.built], [True])

    def test_idle_reload_fetches_a_missing_model_config_even_if_weights_remain(self):
        from types import SimpleNamespace
        import numpy as np

        config = Path(self.cache, "config.json")

        class ReloadModel(self.real):
            def __init__(self, size, **kwargs):
                super().__init__(size, **kwargs)
                if kwargs.get("local_files_only") and not config.is_file():
                    raise OSError("missing cached model config")
                config.write_text("{}", encoding="utf-8")

            def transcribe(self, audio, **kwargs):
                return [SimpleNamespace(text="Still transcribing.")], None

        self.cached = True
        with patch.object(transcriber, "WhisperModel", ReloadModel), \
                patch.object(transcriber, "_REAL_WHISPER_MODEL", ReloadModel), \
                patch.object(transcriber, "_PRIMARY_IDLE_SUPPORTED", True), \
                patch.object(transcriber, "PRIMARY_WHISPER_IDLE_SECONDS", 0), \
                patch.object(transcriber.sys, "platform", "win32"):
            engine = transcriber.WhisperTranscriber(idle_release=True)
            self.assertTrue(engine.release_if_idle())
            self.cached = "partial"
            config.unlink()
            self.assertEqual(engine.transcribe(np.ones(16000, dtype=np.float32)), "Still transcribing.")
        self.assertEqual([seen for _, _, seen in self.real.built], [False, True])

    def test_the_flag_is_down_again_before_the_gpu_warmup(self):
        seen = []
        with patch.object(Config, "WHISPER_DEVICE", "cuda"), \
                patch.object(transcriber, "wait_for_cuda_driver", return_value=True), \
                patch.object(transcriber.WhisperTranscriber, "_warmup_gpu",
                             lambda _self: seen.append(transcriber.model_download_pending())):
            self.build()
        self.assertEqual([built for _, _, built in self.real.built], [True])  # the constructor saw it
        self.assertEqual(seen, [False])  # a hang in the warmup is not a download

    def test_the_cache_check_makes_no_network_call(self):
        self.cached = False
        self.build()
        self.assertEqual(self.calls, [("tiny.en", {"local_files_only": True})])

    def test_a_failing_build_clears_the_flag(self):
        self.real.fail = True
        with self.assertRaises(RuntimeError):
            self.build()
        self.assertFalse(transcriber.model_download_pending())
        self.assertEqual(transcriber._DOWNLOADS_PENDING, 0)

    def test_a_test_double_never_triggers_the_cache_check(self):
        for double in (MagicMock(), lambda *a, **k: MagicMock()):
            with self.subTest(double=type(double).__name__):
                self.calls.clear()
                with patch.object(transcriber, "WhisperModel", double):
                    self.build()
                self.assertEqual(self.calls, [])
        with patch.object(transcriber, "_REAL_WHISPER_MODEL", None):
            self.assertFalse(transcriber._model_files_missing("tiny.en"))
        self.assertEqual(self.calls, [])

    def test_an_existing_folder_counts_as_local(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(Config, "WHISPER_MODEL_SIZE", folder):
            self.build()
        self.assertEqual(self.calls, [])
        self.assertEqual([seen for _, _, seen in self.real.built], [False])

    def test_two_builds_at_once_keep_the_count(self):
        gates = [threading.Event(), threading.Event()]
        entered = [threading.Event(), threading.Event()]
        order = iter(range(2))
        claim = threading.Lock()

        class Slow(self.real):
            def __init__(self, size, **kwargs):
                with claim:
                    number = next(order)
                entered[number].set()
                gates[number].wait(5)
        with patch.object(transcriber, "WhisperModel", Slow), patch.object(transcriber, "_REAL_WHISPER_MODEL", Slow):
            threads = [threading.Thread(target=self.build) for _ in range(2)]
            for thread in threads:
                thread.start()
            self.assertTrue(entered[0].wait(5) and entered[1].wait(5))
            self.assertEqual(transcriber._DOWNLOADS_PENDING, 2)
            gates[0].set()
            deadline = time.monotonic() + 5
            while transcriber._DOWNLOADS_PENDING != 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            # One build is done; the other still downloads. A plain flag would be down here.
            self.assertEqual(transcriber._DOWNLOADS_PENDING, 1)
            self.assertTrue(transcriber.model_download_pending())
            gates[1].set()
            for thread in threads:
                thread.join(5)
        self.assertFalse(transcriber.model_download_pending())


class TestNothingImportedForTheCheck(unittest.TestCase):
    def test_the_pending_helpers_do_not_import_faster_whisper_or_the_hub(self):
        program = (f"import sys; sys.path.insert(0, {str(APP_DIR)!r})\n"
                   "import settings_file; settings_file.load = lambda path: None\n"
                   "import transcriber\n"
                   "assert transcriber.model_download_pending() is False\n"
                   "assert transcriber._model_files_missing('tiny.en') is False\n"
                   "print(sorted(m for m in ('faster_whisper', 'huggingface_hub', 'ctranslate2') if m in sys.modules))\n")
        with tempfile.TemporaryDirectory() as directory:
            environment = dict(os.environ, ODICTO_DATA_ROOT=directory, QT_QPA_PLATFORM="offscreen")
            done = subprocess.run([sys.executable, "-c", program], env=environment, capture_output=True,
                                  text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertEqual(done.stdout.strip().splitlines()[-1], "[]")


if __name__ == "__main__":
    unittest.main()
