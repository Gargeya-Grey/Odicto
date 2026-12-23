"""Odicto starts again after a crash, and only after a crash. No real Odicto starts here."""
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import indicator  # noqa: E402
import main  # noqa: E402
from tests import test_managed_distribution as fixtures  # noqa: E402
from tests.test_reliability import app_fixture  # noqa: E402
from tools.distribution import managed_admin, watch  # noqa: E402


class TestAnEndThatWasAskedFor(unittest.TestCase):
    """dictation.pid tells a crash from every other end: only a crash leaves it there."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pid_file = Path(folder.name) / "dictation.pid"
        self.pid_file.write_text(str(os.getpid()), encoding="ascii")
        self.app = app_fixture()
        self.app._runtime_enabled = True
        self.app.pid_file = str(self.pid_file)
        held = patch.object(main.platforms, "lock_is_held", return_value=True)
        held.start()
        self.addCleanup(held.stop)

    def sign_out(self):
        """The real Qt event loop ends. Windows ends the whole process right after Qt's own signal."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        qt = QApplication.instance() or QApplication([])
        QTimer.singleShot(0, qt.quit)
        indicator.DictationIndicator.start(SimpleNamespace(app=self.app, _qt_app=qt))

    def test_a_sign_out_removes_the_file_before_the_event_loop_returns(self):
        self.sign_out()
        self.assertFalse(self.pid_file.exists())

    def test_the_file_of_another_odicto_stays(self):
        self.pid_file.write_text("1", encoding="ascii")
        self.sign_out()
        self.assertEqual(self.pid_file.read_text(encoding="ascii"), "1")


class Computer:
    """What the watcher sees: processes, the pid file, the launcher, and a clock that only sleep moves."""

    def __init__(self, test):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        (self.home / "data").mkdir()
        self.now, self.living, self.plans = 1_700_000_000.0, set(), []
        self.began = self.now
        self.codes, self.starts = [], []
        self.owner(100)
        for name, value in (("time", SimpleNamespace(time=lambda: self.now, sleep=self.sleep)),
                            ("alive", self.living.__contains__), ("start", self.start)):
            patcher = patch.object(watch, name, value)
            patcher.start()
            test.addCleanup(patcher.stop)

    def owner(self, pid):
        """A new Odicto runs and writes its number, or a stop removes the number."""
        path = self.home / "data" / "dictation.pid"
        if pid is None:
            return path.unlink()
        self.living.add(pid)
        path.write_text(str(pid), encoding="ascii")

    def after(self, seconds, action):
        self.plans.append((self.began + seconds, action))

    def sleep(self, seconds):
        end = self.now + seconds
        for when, action in sorted((plan for plan in self.plans if plan[0] <= end), key=lambda plan: plan[0]):
            self.now = max(self.now, when)
            action()
        self.plans = [plan for plan in self.plans if plan[0] > end]
        self.now = end

    def start(self, home):
        """The launcher: 0 means that a new Odicto runs, and every other code that none does."""
        self.starts.append(self.now)
        code = self.codes.pop(0) if self.codes else 0
        if code == 0:
            self.owner(200)
        return code

    def dies(self):
        self.living.discard(100)

    def record(self):
        path = self.home / "data" / "restarted.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


class TestTheWatcher(unittest.TestCase):
    def setUp(self):
        self.computer = Computer(self)

    def watch(self):
        watch.watch(self.computer.home, 100)
        return len(self.computer.starts)

    def test_a_crash_starts_odicto_again_and_says_when_it_was(self):
        self.computer.after(100, self.computer.dies)
        self.assertEqual(self.watch(), 1)
        record = self.computer.record()
        self.assertEqual(record["pid"], 200)
        self.assertAlmostEqual(record["crashed_at"], self.computer.began + 100, delta=watch.POLL_SECONDS)
        self.assertLess(self.computer.starts[0], self.computer.began + 110)

    def test_a_quit_a_stop_and_a_sign_out_are_no_crash(self):
        """A stop ends the process first and removes the file a moment later."""
        for wait in (-1, 0, 2):
            with self.subTest(wait=wait):
                self.computer = Computer(self)
                self.computer.after(100, self.computer.dies)
                self.computer.after(100 + wait, lambda: self.computer.owner(None))
                self.assertEqual(self.watch(), 0)
                self.assertIsNone(self.computer.record())

    def test_a_restart_by_a_person_is_left_alone(self):
        self.computer.after(100, self.computer.dies)
        self.computer.after(101, lambda: self.computer.owner(300))
        self.assertEqual(self.watch(), 0)

    def test_three_starts_in_an_hour_are_the_most(self):
        for age, starts in ((3500, 0), (3700, 1)):
            with self.subTest(age=age):
                self.computer = Computer(self)
                times = [self.computer.began + 1 - age] * 3
                (self.computer.home / "data" / "restarted.json").write_text(json.dumps({"times": times}))
                self.computer.after(1, self.computer.dies)
                self.assertEqual(self.watch(), starts)

    def test_a_start_that_was_refused_is_tried_again_and_counts(self):
        self.computer.codes = [1, 1, 1, 1]
        self.computer.after(1, self.computer.dies)
        self.assertEqual(self.watch(), 3)
        self.assertNotIn("pid", self.computer.record())
        self.assertEqual(len(self.computer.record()["times"]), 3)

    def test_while_another_command_is_at_work_it_waits_and_counts_nothing(self):
        """An update that downloads for minutes holds the start up. Three tries in 30 s left Odicto off."""
        self.computer.codes = [76] * 30
        self.computer.after(1, self.computer.dies)
        self.assertEqual(self.watch(), 31)
        self.assertEqual(self.computer.record()["pid"], 200)
        self.assertEqual(len(self.computer.record()["times"]), 1)

    def test_it_waits_an_hour_at_most(self):
        self.computer.codes = [76] * 10_000
        self.computer.after(1, self.computer.dies)
        self.watch()
        self.assertGreater(self.computer.starts[-1], self.computer.began + 3500)
        self.assertLess(self.computer.starts[-1], self.computer.began + 3700)
        self.assertNotIn("pid", self.computer.record())

    def test_a_stop_while_it_waits_ends_it(self):
        self.computer.codes = [76] * 10_000
        self.computer.after(1, self.computer.dies)
        self.computer.after(100, lambda: self.computer.owner(None))
        self.watch()
        self.assertLess(self.computer.starts[-1], self.computer.began + 101)

    def test_another_copy_that_runs_ends_it(self):
        self.computer.codes = [75, 0]
        self.computer.after(1, self.computer.dies)
        self.assertEqual(self.watch(), 1)
        self.assertNotIn("pid", self.computer.record())


class TestTheRealProcess(unittest.TestCase):
    def test_only_code_that_knows_windows_asks_with_signal_zero(self):
        """There os.kill(pid, 0) is Ctrl+C for every program of the terminal. Ask watch.alive."""
        asks = [path.relative_to(ROOT).as_posix() for folder in ("app", "tools") for path in (ROOT / folder).rglob("*.py")
                if re.search(r"os\.kill\(.+, 0\)", path.read_text(encoding="utf-8"))]
        self.assertEqual(sorted(asks), ["tools/distribution/manager.py", "tools/distribution/watch.py"])

    def test_a_killed_program_brings_the_launcher(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "data").mkdir()
            (home / "launcher.py").write_text(
                "import json, pathlib, sys\n"
                "home = pathlib.Path(__file__).parent\n"
                "(home / 'ran.json').write_text(json.dumps(sys.argv[1:]))\n"
                "(home / 'data' / 'dictation.pid').write_text('1')\n", encoding="utf-8")
            owner = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            self.addCleanup(owner.wait)
            self.addCleanup(owner.kill)
            (home / "data" / "dictation.pid").write_text(str(owner.pid), encoding="ascii")
            quick = ("import runpy, sys, time; real = time.sleep; time.sleep = lambda seconds: real(seconds / 30); "
                     "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')")
            watcher = subprocess.Popen([sys.executable, "-I", "-c", quick,
                                        str(ROOT / "tools/distribution/watch.py"), str(home), str(owner.pid)])
            self.addCleanup(watcher.kill)
            with self.assertRaises(subprocess.TimeoutExpired):
                watcher.wait(1)
            self.assertFalse((home / "ran.json").exists())
            owner.kill()
            owner.wait()
            self.assertEqual(watcher.wait(30), 0)
            self.assertEqual(json.loads((home / "ran.json").read_text()),
                             ["run", "--no-auto-updates", "--after-crash", "start"])
            self.assertEqual(json.loads((home / "data" / "restarted.json").read_text())["pid"], 1)


class TestAStopWins(unittest.TestCase):
    """The watcher looks, and its start needs seconds until it holds the lock. In that time a person can stop Odicto."""

    def setUp(self):
        fixture = fixtures.TestManagedDistribution(methodName="test_new_install_creates_settings_once_from_the_example")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.manager = fixture.manager
        self.release = self.manager.release_path(fixture.initial())
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        self.crashed = str(ended.pid)

    def normal_stop(self):
        """`odicto stop`, as the release runs it on this system. It looks at no real process."""
        if sys.platform == "win32":
            import platforms.windows as backend
            enumerator = "_enumerate_odicto_pids"
        else:
            import platforms._posix as backend
            enumerator = "enumerate_odicto_pids"
        with patch.object(backend, enumerator, return_value=set()), \
                patch.object(backend.base, "caller_may_stop_parent", return_value=False), \
                patch.object(backend.base, "lock_file_path", return_value=str(self.manager.data / "dictation.lock")):
            self.assertEqual(backend.kill_other_odicto_processes(str(self.manager.data / "dictation.pid")), [])

    def admin_stop(self):
        import windows_admin
        with patch.object(managed_admin, "_windows_admin", return_value=windows_admin), \
                patch.object(windows_admin, "_pid_alive", return_value=False), \
                patch.object(managed_admin, "assert_inactive"):
            self.assertEqual(managed_admin.stop(self.manager, self.release), 0)

    def test_a_stop_after_a_crash_is_the_last_word(self):
        # With Admin mode on, a person who stopped Odicto while it waited to come back got it back a minute later.
        for stop in (self.normal_stop, self.admin_stop):
            (self.manager.data / "dictation.pid").write_text(self.crashed, encoding="ascii")
            stop()
            with self.subTest(stop.__name__), patch.object(self.manager, "_launch", return_value=0) as launch, \
                    patch.object(self.manager, "_watch"):
                self.assertEqual(self.manager.run(["start"], automatic_updates=False, after_crash=True), 76)
                launch.assert_not_called()

    def test_only_the_number_of_a_dead_program_starts_it_again(self):
        number = self.manager.data / "dictation.pid"
        for text, code, starts in ((self.crashed, 0, 1), (None, 76, 0), (str(os.getpid()), 76, 0), ("?", 76, 0)):
            number.unlink(missing_ok=True)
            if text is not None:
                number.write_text(text, encoding="ascii")
            with self.subTest(text), patch.object(self.manager, "_launch", return_value=0) as launch, \
                    patch.object(self.manager, "_watch"):
                self.assertEqual(self.manager.run(["start"], automatic_updates=False, after_crash=True), code)
                self.assertEqual(launch.call_count, starts)

    def test_a_command_that_another_one_holds_up_ends_with_its_own_code(self):
        with fixtures.dist.file_lock(self.manager.home / "manager.lock"), \
                patch.object(fixtures.dist, "Manager", return_value=self.manager), \
                patch.object(self.manager, "bind_dependencies"), \
                patch.object(fixtures.dist.sys, "stderr", new_callable=io.StringIO) as said:
            self.assertEqual(fixtures.dist.main(["--home", str(self.manager.home), "run", "start"]), 76)
        self.assertIn("Retry when it finishes", said.getvalue())


class TestTheManagerLeavesOneRunning(unittest.TestCase):
    WINDOW = """import json, pathlib, sys
def window():
    if sys.platform != "win32":
        return False
    import ctypes
    console = ctypes.WinDLL("kernel32").GetConsoleWindow
    console.restype = ctypes.c_void_p
    return bool(console())
"""
    SCRIPT = WINDOW + """
pathlib.Path(sys.argv[1], "window.json").write_text(json.dumps(window()))
pathlib.Path(sys.argv[1], "watched.json").write_text(json.dumps(sys.argv[1:]))
"""

    def setUp(self):
        fixture = fixtures.TestManagedDistribution(methodName="test_new_install_creates_settings_once_from_the_example")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.manager = fixture.manager
        script = self.manager.release_path(fixture.initial()) / "tools/distribution/watch.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(self.SCRIPT, encoding="utf-8")
        (self.manager.data / "dictation.pid").write_text("4321", encoding="ascii")

    def watched(self, command, code=0, ran_before=False):
        """What the watcher was given after one command, or None when there was none."""
        def launch(*_, **__):
            self.manager.already_running = ran_before
            return code

        real, children = subprocess.Popen, []
        with patch.object(self.manager, "_launch", side_effect=launch), patch.object(
                fixtures.dist.subprocess, "Popen", side_effect=lambda *a, **k: children.append(real(*a, **k))):
            self.manager.run([command], automatic_updates=False)
        for child in children:
            child.wait(30)
        note = self.manager.home / "watched.json"
        if not note.exists():
            return None
        self.addCleanup(note.unlink, missing_ok=True)
        return json.loads(note.read_text())

    def test_after_a_start_and_a_restart(self):
        for command in ("start", "restart"):
            with self.subTest(command):
                self.assertEqual(self.watched(command), [str(self.manager.home), "4321"])
                (self.manager.home / "watched.json").unlink()

    def test_it_opens_no_window(self):
        # In v1.15.0 to v1.17.0 an empty black window stood on the Windows desktop for as long as Odicto ran.
        self.assertIsNotNone(self.watched("start"))
        self.assertIs(json.loads((self.manager.home / "window.json").read_text()), False)

    def test_the_window_of_an_older_manager_closes(self):
        """The manager that a person has now starts the first run of the next release, and opens the window."""
        code = self.WINDOW + ("sys.path.insert(0, sys.argv[1])\nfrom tools.distribution import watch\n"
                              "before = window(); watch.close_window(); print(json.dumps([before, window()]))")
        detached = {"creationflags": subprocess.DETACHED_PROCESS} if os.name == "nt" else {}
        done = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, text=True, timeout=60, **detached)
        before, after = json.loads(done.stdout)
        self.assertFalse(after, "the black window stays")
        if os.name == "nt" and sys.prefix != sys.base_prefix:       # a venv: else no window opens at all
            self.assertTrue(before, "this no longer shows the fault")

    def test_not_after_setup_a_failed_start_or_a_start_that_found_odicto_running(self):
        self.assertIsNone(self.watched("setup"))
        self.assertIsNone(self.watched("start", code=2))
        self.assertIsNone(self.watched("start", ran_before=True))

    def test_a_start_without_the_number_still_succeeds(self):
        (self.manager.data / "dictation.pid").unlink()
        self.assertIsNone(self.watched("start"))


if __name__ == "__main__":
    unittest.main()
