"""Setup survives the restart that its own Save asks for.

Setup opened from the tray menu was a child of the running owner. Save restarts Odicto,
and the stop ends the owner with its process tree (``taskkill /T`` on Windows,
``children(recursive=True)`` on macOS and Linux), so Setup ended its own Save.

These tests run real processes in a private fixture root. The killer matches only
``<fixture>/main.py`` (``base.code_root`` is replaced inside the caller process), so a
real owner on this computer is never a target.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import psutil

APP_DIR = str(Path(__file__).resolve().parents[1] / "app")

# The fake owner: one ordinary child (it must die with the owner) and one child that
# calls the real stop, as Setup does when it was opened from the tray.
_OWNER = r"""
import json, os, subprocess, sys, time
root = os.path.dirname(os.path.abspath(__file__))
sibling = subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(120)", root])
with open(os.path.join(root, "owner.new"), "w") as handle:
    json.dump({"owner": os.getpid(), "sibling": sibling.pid}, handle)
os.replace(os.path.join(root, "owner.new"), os.path.join(root, "owner.json"))
subprocess.Popen([sys.executable, os.path.join(root, "caller.py"), sys.argv[1]])
time.sleep(120)
"""

_CALLER = r"""
import json, os, sys
root = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, sys.argv[1])
from platforms import base
base.code_root = lambda: root
if sys.platform == "win32":
    from platforms import windows as backend
else:
    from platforms import _posix as backend
try:
    killed = [int(pid) for pid in backend.kill_other_odicto_processes(None)]
    result = {"caller": os.getpid(), "killed": killed}
except BaseException as error:
    result = {"caller": os.getpid(), "error": repr(error)}
with open(os.path.join(root, "caller.new"), "w") as handle:
    json.dump(result, handle)
os.replace(os.path.join(root, "caller.new"), os.path.join(root, "caller.json"))
"""


def _child_env(data_root: str) -> dict:
    env = dict(os.environ)
    env.pop("ODICTO_MANAGED_HOME", None)
    env["ODICTO_DATA_ROOT"] = data_root
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _wait_for(path: Path, seconds: float, tick=None) -> dict | None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if tick is not None:
            tick()
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        time.sleep(0.05)
    return None


def _gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.05)
    return False


def _kill_marked(pid: int, mark: str) -> None:
    """End a leftover fixture process, only when its command line names the fixture."""
    try:
        process = psutil.Process(pid)
        if any(mark in part for part in process.cmdline()):
            for child in process.children(recursive=True):
                child.kill()
            process.kill()
    except (psutil.Error, OSError):
        pass


class TestStopSparesItsCaller(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="odicto-restart-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        (self.root / "data").mkdir()
        (self.root / "main.py").write_text(_OWNER, encoding="utf-8")
        (self.root / "caller.py").write_text(_CALLER, encoding="utf-8")

    def test_setup_inside_the_owner_tree_survives_and_stops_the_owner(self):
        owner = subprocess.Popen([sys.executable, str(self.root / "main.py"), APP_DIR],
                                 cwd=str(self.root), env=_child_env(str(self.root / "data")),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        mark = str(self.root)
        started = _wait_for(self.root / "owner.json", 30)
        # Reap the owner as its real parent would (launchd, init or Explorer): a zombie still
        # counts as running, and the stop waits for the owner to exit.
        result = _wait_for(self.root / "caller.json", 60, tick=owner.poll)
        try:
            self.assertIsNotNone(started, "the fake owner did not start")
            self.assertIsNotNone(result, "the caller was killed by its own stop")
            self.assertNotIn("error", result, result.get("error"))
            self.assertIn(started["owner"], result["killed"])
            self.assertTrue(_gone(started["owner"], 10), "the owner still runs")
            self.assertTrue(_gone(started["sibling"], 10), "the owner's other child still runs")
            self.assertTrue(_gone(owner.pid, 10))
        finally:
            owner.poll()
            for pid in [owner.pid] + ([started["owner"], started["sibling"]] if started else []):
                _kill_marked(pid, mark)
            owner.wait(timeout=10)


class TestBranchToCaller(unittest.TestCase):
    def test_keeps_the_caller_and_everything_between_it_and_the_owner(self):
        from platforms import base

        tree = {10: [11], 20: [10, 11, 21], 30: [20, 10, 11, 21, 31]}
        lookup = lambda pid: SimpleNamespace(children=lambda recursive=True: [SimpleNamespace(pid=p) for p in tree[pid]])
        with patch.object(base, "_own_pid", return_value=10), patch("psutil.Process", side_effect=lookup):
            self.assertEqual(base.caller_branch(20, [20, 30, 1]), {10, 11})
            self.assertEqual(base.caller_branch(30, [20, 30, 1]), {10, 11, 20, 21})
            self.assertIsNone(base.caller_branch(40, [20, 30, 1]))
            self.assertIsNone(base.caller_branch(40, []))

    def test_a_member_that_exits_meanwhile_stays_kept(self):
        """The branch between caller and owner can exit; the caller must not become a target."""
        from platforms import base

        def lookup(pid):
            if pid == 20:
                raise psutil.NoSuchProcess(pid)
            return SimpleNamespace(children=lambda recursive=True: [])
        with patch.object(base, "_own_pid", return_value=10), patch("psutil.Process", side_effect=lookup):
            self.assertEqual(base.caller_branch(30, [20, 30, 1]), {10, 20})

    def test_posix_stop_never_kills_the_caller_when_its_branch_exits(self):
        from platforms import _posix, base

        caller, branch, sibling = MagicMock(pid=10), MagicMock(pid=20), MagicMock(pid=21)
        owner = MagicMock()
        owner.is_running.return_value = True
        owner.children.return_value = [branch, caller, sibling]

        def lookup(pid):
            if pid == 20:
                raise psutil.NoSuchProcess(pid)  # the branch exited after the owner's tree was read
            return SimpleNamespace(children=lambda recursive=True: [])
        with patch.object(base, "_own_pid", return_value=10), patch("psutil.Process", side_effect=lookup):
            _posix.kill_process_tree(_posix._VerifiedPid(30, owner), lineage=[20, 30, 1])
        caller.kill.assert_not_called()
        branch.kill.assert_not_called()
        sibling.kill.assert_called_once()
        owner.kill.assert_called_once()

    def test_lineage_is_this_process_ancestry(self):
        from platforms import base

        self.assertEqual(base.caller_lineage(), [p.pid for p in psutil.Process().parents()])

    def test_lineage_ignores_a_patched_getpid(self):
        """Tests patch os.getpid to stand in for other processes; the real lookup never uses it."""
        from platforms import base

        expected = [p.pid for p in psutil.Process().parents()]
        with patch.object(base.os, "getpid", return_value=1):
            self.assertEqual(base.caller_lineage(), expected)

    def test_unreadable_lineage_raises(self):
        from platforms import base

        with patch("psutil.Process", side_effect=psutil.AccessDenied(1)):
            with self.assertRaises(psutil.Error):
                base.caller_lineage()

    def test_only_a_caller_that_is_no_owner_may_stop_its_parent(self):
        from platforms import base

        self.assertTrue(base.caller_may_stop_parent())  # the test runner is no owner
        owner = os.path.join(base.code_root(), "main.py")
        with patch.object(base.sys, "argv", [owner]):
            self.assertFalse(base.caller_may_stop_parent())
        with patch.object(base.sys, "argv", [os.path.join(base.code_root(), "odicto.py"), "setup"]):
            self.assertTrue(base.caller_may_stop_parent())


class TestUnreadableAncestryCancelsTheStop(unittest.TestCase):
    def test_restart_is_cancelled_and_ownership_kept(self):
        if sys.platform == "win32":
            import platforms.windows as backend
            enumerate_name = "_enumerate_odicto_pids"
        else:
            import platforms._posix as backend
            enumerate_name = "enumerate_odicto_pids"
        folder = Path(tempfile.mkdtemp(prefix="odicto-ancestry-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        pid_file = folder / "dictation.pid"
        pid_file.write_text("424242", encoding="ascii")
        with patch.object(backend, enumerate_name, return_value={424242}), \
                patch.object(backend.base, "caller_lineage", side_effect=psutil.AccessDenied(1)), \
                patch.object(backend.subprocess, "run") as run, \
                patch.object(backend, "kill_process_tree", create=True) as tree:
            with self.assertRaisesRegex(RuntimeError, "ancestry"):
                backend.kill_other_odicto_processes(str(pid_file))
        run.assert_not_called()
        tree.assert_not_called()
        self.assertEqual(pid_file.read_text(encoding="ascii"), "424242")


class TestSpawnIndependent(unittest.TestCase):
    def test_started_process_is_outside_this_tree(self):
        from platforms import base

        folder = Path(tempfile.mkdtemp(prefix="odicto-spawn-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        pid_file = folder / "pid"
        base.spawn_independent([sys.executable, "-c",
                                "import os, sys, time; open(sys.argv[1] + '.new', 'w').write(str(os.getpid())); "
                                "os.replace(sys.argv[1] + '.new', sys.argv[1]); time.sleep(60)", str(pid_file)])
        deadline = time.monotonic() + 30
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(pid_file.exists(), "the independent process did not start")
        pid = int(pid_file.read_text(encoding="ascii"))
        try:
            process = psutil.Process(pid)
            self.assertNotIn(os.getpid(), [parent.pid for parent in process.parents()])
            self.assertNotIn(pid, [child.pid for child in psutil.Process().children(recursive=True)])
        finally:
            _kill_marked(pid, str(pid_file))

    def test_failed_launch_raises(self):
        from platforms import base

        with patch.object(base.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaises(RuntimeError):
                base.spawn_independent(["missing"])


_TRAY_PROBE = r"""
import json, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import indicator
import windows_admin
from platforms import base
with patch.object(windows_admin, "caller_is_elevated", return_value=False), \
     patch.object(base, "spawn_independent") as spawn:
    indicator._launch_setup_page()
print(json.dumps({"calls": [list(call.args[0]) for call in spawn.call_args_list],
                  "expected": [sys.executable, indicator.os.path.join(str(indicator.ROOT), "odicto.py"), "setup"]}))
"""


_ELEVATED_TRAY_PROBE = r"""
import json, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import indicator
import windows_admin
from platforms import base
results = {}
effects = {"elevated_shell_fails": RuntimeError("no desktop shell window"),
           "elevated_shell_slow": windows_admin.ShellLaunchUncertain("the launcher did not finish in time")}
for case in ("normal", "elevated", "elevated_shell_fails", "elevated_shell_slow"):
    shell_effect = effects.get(case)
    with patch.object(windows_admin, "caller_is_elevated", return_value=case != "normal"), \
         patch.object(windows_admin, "spawn_independent_as_shell_user", side_effect=shell_effect) as shell, \
         patch.object(base, "spawn_independent") as plain:
        indicator._launch_setup_page()
    results[case] = {"shell": shell.call_count, "plain": plain.call_count}
print(json.dumps(results))
"""


class TestTraySetupLaunch(unittest.TestCase):
    def test_tray_starts_setup_outside_the_owner_tree(self):
        # In a child with a private data root: importing indicator loads the configuration.
        data = tempfile.mkdtemp(prefix="odicto-tray-")
        self.addCleanup(lambda: __import__("shutil").rmtree(data, ignore_errors=True))
        env = _child_env(data)
        env["QT_QPA_PLATFORM"] = "offscreen"
        done = subprocess.run([sys.executable, "-c", _TRAY_PROBE, APP_DIR], env=env, cwd=data,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(report["calls"], [report["expected"]])


    def test_elevated_owner_opens_setup_with_normal_rights(self):
        # Admin mode: an elevated Setup refuses model files, so the tray hands Setup the shell's token.
        data = tempfile.mkdtemp(prefix="odicto-tray-")
        self.addCleanup(lambda: __import__("shutil").rmtree(data, ignore_errors=True))
        env = _child_env(data)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env.pop("ODICTO_NORMAL_USER", None)
        done = subprocess.run([sys.executable, "-c", _ELEVATED_TRAY_PROBE, APP_DIR], env=env, cwd=data,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual(report["normal"], {"shell": 0, "plain": 1})
        self.assertEqual(report["elevated"], {"shell": 1, "plain": 0})
        self.assertEqual(report["elevated_shell_fails"], {"shell": 1, "plain": 1}, "Setup must still open")
        self.assertEqual(report["elevated_shell_slow"], {"shell": 1, "plain": 0},
                         "a launcher that may still start Setup must not get an elevated twin")


class TestSetupLeavesTheAdministrator(unittest.TestCase):
    """Whoever starts Setup as administrator (a terminal, the installer), the desktop's normal user opens it: an
    administrator Setup refuses to delete a model, and then closes."""

    def opened(self, command, *, elevated=True, shell=None, **environment):
        """(commands given to the normal user, how often this process served Setup itself)"""
        import odicto
        import setup_web
        import windows_admin

        served = []
        managed = {"ODICTO_MANAGED_HOME": "synthetic-home", "ODICTO_LAUNCH_TOKEN": "synthetic-token",
                   windows_admin._HANDED_OVER: ""}
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {**managed, **environment}), \
                patch.object(windows_admin, "caller_is_elevated", return_value=elevated), \
                patch.object(windows_admin, "spawn_independent_as_shell_user", side_effect=shell) as given, \
                patch.object(odicto, "_managed_startup_guard"), patch.object(odicto, "_data_root", return_value=data), \
                patch.object(setup_web, "DATA_ROOT", Path(data)), \
                patch.object(setup_web, "_run_server", side_effect=lambda *_, **__: served.append(1)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(command(odicto)(None), 0)
        return [call.args[0] for call in given.call_args_list], len(served)

    def test_every_way_to_start_setup(self):
        import odicto
        import windows_admin

        setup = [sys.executable, str(Path(odicto.__file__).resolve().parent.parent / "odicto.py"), "setup"]
        for name, command in (("managed", lambda o: o.cmd_managed_setup), ("source and tray", lambda o: o.cmd_setup)):
            with self.subTest(name):
                self.assertEqual(self.opened(command, elevated=False), ([], 1))
                self.assertEqual(self.opened(command), ([setup], 0))
                self.assertEqual(self.opened(command, shell=RuntimeError("no desktop")), ([setup], 1), "it must open")
                slow = windows_admin.ShellLaunchUncertain("slow")
                self.assertEqual(self.opened(command, shell=slow), ([setup], 0), "never two of them")
                self.assertEqual(self.opened(command, **{windows_admin._HANDED_OVER: "1"}), ([], 1), "never in a circle")

    def test_no_other_test_opens_setup_on_the_desktop(self):
        """The gate sees an administrator on Windows, so without the mark in tests/__init__.py it would."""
        import windows_admin

        with patch.object(windows_admin, "caller_is_elevated", return_value=True), \
                patch.object(windows_admin, "spawn_independent_as_shell_user") as given:
            self.assertFalse(windows_admin.hand_to_normal_user(["x"]))
        given.assert_not_called()


class TestShellLaunchParts(unittest.TestCase):
    def test_environment_block_is_nul_separated_and_skips_drive_entries(self):
        import windows_admin

        block = windows_admin.environment_block({"PATH": "C:\\bin", "=C:": "C:\\x", "A": "1", "BAD": "x\0y"})
        self.assertTrue(block.endswith("\0\0"))
        self.assertEqual(block[:-1].split("\0")[:-1], ["A=1", "PATH=C:\\bin"])

    def test_launch_command_runs_the_independent_launcher(self):
        import windows_admin
        from platforms import base

        line = windows_admin.shell_launch_command(["C:\\Program Files\\py.exe", "odicto.py", "setup"])
        self.assertIn('"' + base._INDEPENDENT_LAUNCH + '"', line)
        self.assertIn('"C:\\Program Files\\py.exe" odicto.py setup', line)

    def test_shell_launch_refuses_off_windows(self):
        import windows_admin

        if sys.platform == "win32":
            return
        with self.assertRaises(RuntimeError):
            windows_admin.spawn_independent_as_shell_user(["x"])

if __name__ == "__main__":
    unittest.main()
