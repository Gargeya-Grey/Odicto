"""Windows stop regressions with all process operations replaced by test doubles."""
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows process lifecycle")
class TestWindowsStop(unittest.TestCase):
    def setUp(self):
        from platforms import windows
        self.backend = windows
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.path = os.path.join(directory, "dictation.pid")
        with open(self.path, "w", encoding="ascii") as handle:
            handle.write("123456")
        self.stack.enter_context(patch.object(windows, "_self_and_parent_pids", return_value={999}))
        self.enumerate = self.stack.enter_context(patch.object(windows, "_enumerate_odicto_pids", return_value={123456}))
        self.run = self.stack.enter_context(patch.object(windows.subprocess, "run", return_value=SimpleNamespace(returncode=0)))
        self.exists = self.stack.enter_context(patch("psutil.pid_exists", return_value=False))
        self.sleep = self.stack.enter_context(patch.object(windows.time, "sleep"))

    def assert_preserved(self):
        with open(self.path, encoding="ascii") as handle:
            self.assertEqual(handle.read(), "123456")

    def test_execution_error_preserves_ownership(self):
        self.run.side_effect = FileNotFoundError("taskkill unavailable")
        with self.assertRaises((OSError, RuntimeError)):
            self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()

    def test_taskkill_timeout_preserves_ownership(self):
        self.run.side_effect = subprocess.TimeoutExpired("taskkill", 5)
        with self.assertRaises((OSError, RuntimeError)):
            self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()

    def test_refused_stop_preserves_ownership(self):
        self.run.return_value = SimpleNamespace(returncode=5)
        self.exists.return_value = True
        with self.assertRaises(PermissionError):
            self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()

    def test_parent_tree_stop_tolerates_already_exited_child(self):
        self.enumerate.return_value = {123456, 123457}
        self.run.side_effect = [SimpleNamespace(returncode=0), SimpleNamespace(returncode=128)]
        self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456, 123457])
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.run.call_count, 2)

    def test_live_process_after_deadline_cancels_restart(self):
        self.exists.return_value = True
        with patch.object(self.backend.time, "monotonic", side_effect=[0.0, 8.0]):
            with self.assertRaisesRegex(RuntimeError, "did not exit"):
                self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()

    def test_waits_until_native_process_exits(self):
        self.exists.side_effect = [True, False]
        self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456])
        self.sleep.assert_called_once()
        self.assertFalse(os.path.exists(self.path))

    def test_verification_error_preserves_ownership(self):
        self.exists.side_effect = OSError("process metadata unavailable")
        with self.assertRaises((OSError, RuntimeError)):
            self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()

    def test_success_needs_no_shell_poll_or_fixed_sleep(self):
        self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456])
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][0], "taskkill")
        self.assertLessEqual(self.run.call_args.kwargs["timeout"], 8.0)
        self.sleep.assert_not_called()

    def test_inaccessible_saved_owner_cancels_stop(self):
        import psutil
        self.enumerate.return_value = set()
        with patch("psutil.Process", side_effect=psutil.AccessDenied(123456)):
            with self.assertRaisesRegex(RuntimeError, "verify"):
                self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()
        self.run.assert_not_called()

    def test_recycled_saved_pid_never_kills_unrelated_process(self):
        self.enumerate.return_value = set()
        process = MagicMock()
        process.name.return_value = "python.exe"
        process.cmdline.return_value = ["python.exe", "other.py"]
        process.cwd.return_value = self.backend.base.install_root()
        with patch("psutil.Process", return_value=process):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [])
        self.run.assert_not_called()
        self.assertFalse(os.path.exists(self.path))

    def test_exited_saved_pid_can_be_removed(self):
        import psutil
        self.enumerate.return_value = set()
        with patch("psutil.Process", side_effect=psutil.NoSuchProcess(123456)):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [])
        self.run.assert_not_called()
        self.assertFalse(os.path.exists(self.path))

    def test_saved_owner_missed_by_enumeration_is_verified_before_stop(self):
        self.enumerate.return_value = set()
        process = MagicMock()
        process.name.return_value = "python.exe"
        process.cmdline.return_value = ["python.exe", "main.py"]
        process.cwd.return_value = self.backend.base.install_root()
        with patch("psutil.Process", return_value=process):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456])
        self.run.assert_called_once()

    def test_recycled_non_python_pid_with_inaccessible_command_can_be_removed(self):
        import psutil
        self.enumerate.return_value = set()
        process = MagicMock()
        process.name.return_value = "RzBTLEManager"
        process.cmdline.side_effect = psutil.AccessDenied(123456)
        process.cwd.side_effect = psutil.AccessDenied(123456)
        with patch("psutil.Process", return_value=process):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [])
        process.cmdline.assert_not_called()
        process.cwd.assert_not_called()
        self.run.assert_not_called()
        self.assertFalse(os.path.exists(self.path))

    def test_inaccessible_python_command_still_cancels_stop(self):
        import psutil
        self.enumerate.return_value = set()
        process = MagicMock()
        process.name.return_value = "pythonw.exe"
        process.cmdline.side_effect = psutil.AccessDenied(123456)
        with patch("psutil.Process", return_value=process):
            with self.assertRaisesRegex(RuntimeError, "verify"):
                self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()
        self.run.assert_not_called()

    def test_inaccessible_saved_process_name_still_cancels_stop(self):
        import psutil
        self.enumerate.return_value = set()
        process = MagicMock()
        process.name.side_effect = psutil.AccessDenied(123456)
        with patch("psutil.Process", return_value=process):
            with self.assertRaisesRegex(RuntimeError, "verify"):
                self.backend.kill_other_odicto_processes(self.path)
        self.assert_preserved()
        self.run.assert_not_called()


    def _lookup(self, tree, gone=()):
        """psutil.Process double over a {pid: [descendant pids]} table; ``gone`` PIDs have exited."""
        import psutil
        handles = {}

        def children_of(pid, recursive=True):
            direct = tree.get(pid, [])
            if not recursive:
                return [handle(p) for p in direct]
            out = []
            seen = set()
            stack = list(direct)
            while stack:
                p = stack.pop(0)
                if p in seen:
                    continue
                seen.add(p)
                out.append(handle(p))
                stack.extend(tree.get(p, []))
            return out

        def handle(pid):
            if pid not in handles:
                handles[pid] = MagicMock(pid=pid)
                handles[pid].children.side_effect = lambda recursive=True, pid=pid: children_of(pid, recursive=recursive)
            return handles[pid]

        def lookup(pid):
            if pid in gone:
                raise psutil.NoSuchProcess(pid)
            return handle(pid)
        return lookup, handle

    def test_owner_above_the_caller_is_stopped_without_the_callers_branch(self):
        # Setup opened from this owner's tray: 777 is its launcher stub, 888 the caller, 889 its worker.
        tree = {123456: [777, 888, 889, 555], 777: [888, 889], 888: [889]}
        lookup, handle = self._lookup(tree)
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, 123456]), \
                patch("psutil.Process", side_effect=lookup):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456])
        handle(555).kill.assert_called_once()
        for kept in (777, 888, 889):
            handle(kept).kill.assert_not_called()
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], ["taskkill", "/F", "/PID", "123456"])

    def test_caller_survives_when_its_branch_exits_during_the_stop(self):
        tree = {123456: [777, 888, 555]}
        lookup, handle = self._lookup(tree, gone={777})
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, 123456]), \
                patch("psutil.Process", side_effect=lookup):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456])
        handle(888).kill.assert_not_called()
        handle(777).kill.assert_not_called()
        handle(555).kill.assert_called_once()

    def _stub_and_interpreter(self, stub, interpreter):
        # Owner stub -> owner interpreter -> Setup stub 777 -> caller 888; 555 is the owner's other child.
        # The stub holds its interpreter in a kill-on-close job: stopping the stub ends the interpreter.
        self.enumerate.return_value = {stub, interpreter}
        tree = {stub: [interpreter, 777, 888, 555], interpreter: [777, 888, 555], 777: [888]}
        gone = set()
        lookup, handle = self._lookup(tree, gone=gone)
        events = []
        handle(555).kill.side_effect = lambda: events.append(("kill", 555))

        def taskkill(command, **_kwargs):
            pid = int(command[-1])
            events.append(("taskkill", pid))
            gone.add(pid)
            if pid == stub:
                gone.add(interpreter)
            return SimpleNamespace(returncode=0)
        self.run.side_effect = taskkill
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, interpreter, stub]), \
                patch("psutil.Process", side_effect=lookup):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), sorted([stub, interpreter]))
        handle(888).kill.assert_not_called()
        handle(777).kill.assert_not_called()
        self.assertEqual(events, [("kill", 555), ("taskkill", interpreter), ("taskkill", stub)])
        self.assertTrue(all("/T" not in call.args[0] for call in self.run.call_args_list))

    def test_owner_stub_and_interpreter_in_either_pid_order(self):
        self._stub_and_interpreter(123456, 123457)

    def test_owner_interpreter_and_stub_in_either_pid_order(self):
        self._stub_and_interpreter(123457, 123456)

    def test_intermediate_ancestor_between_two_owners_stays_alive(self):
        # Owner 123456 -> wrapper 600 -> owner 123457 -> Setup stub 777 -> caller 888.
        # 444 is owner 123456's sibling child; 601 is wrapper 600's helper; 555 is owner 123457's sibling child.
        self.enumerate.return_value = {123456, 123457}
        tree = {
            123456: [444, 600],
            600: [601, 123457],
            123457: [777, 555],
            777: [888],
        }
        lookup, handle = self._lookup(tree)
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, 123457, 600, 123456]), \
                patch("psutil.Process", side_effect=lookup):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456, 123457])
        handle(444).kill.assert_called_once()
        handle(555).kill.assert_called_once()
        for kept in (600, 601, 777, 888):
            handle(kept).kill.assert_not_called()
        self.assertEqual(
            [call.args[0] for call in self.run.call_args_list],
            [["taskkill", "/F", "/PID", "123457"], ["taskkill", "/F", "/PID", "123456"]],
        )

    def test_exited_ancestor_owner_is_not_taskkilled(self):
        # An owner that exits before its descendants are read must not be passed to taskkill (PID reuse).
        lookup, _handle = self._lookup({}, gone={123456})
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, 123456]), \
                patch("psutil.Process", side_effect=lookup):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [])
        self.run.assert_not_called()

    def test_reused_child_pid_across_owner_scans_kills_both_handles(self):
        import psutil
        self.enumerate.return_value = {123456, 123457}
        stale_child = MagicMock(pid=555)
        stale_child.kill.side_effect = psutil.NoSuchProcess(555)
        replacement_child = MagicMock(pid=555)
        stub_proc = MagicMock(pid=123456)
        stub_proc.children.return_value = [replacement_child]
        interp_proc = MagicMock(pid=123457)
        interp_proc.children.return_value = [stale_child]
        setup_stub = MagicMock(pid=777)
        setup_stub.children.return_value = []
        caller_proc = MagicMock(pid=888)
        caller_proc.children.return_value = []
        procs = {123456: stub_proc, 123457: interp_proc, 777: setup_stub, 888: caller_proc}
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, 123457, 123456]), \
                patch("psutil.Process", side_effect=lambda pid: procs[pid]):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456, 123457])
        stale_child.kill.assert_called_once()
        replacement_child.kill.assert_called_once()

    def test_refused_child_of_an_owner_above_the_caller_cancels_restart(self):
        import psutil
        lookup, handle = self._lookup({123456: [777, 555]})
        handle(555).kill.side_effect = psutil.AccessDenied(555)
        with patch.object(self.backend.base, "_own_pid", return_value=888), \
                patch.object(self.backend.base, "caller_lineage", return_value=[777, 123456]), \
                patch("psutil.Process", side_effect=lookup):
            with self.assertRaises(PermissionError):
                self.backend.kill_other_odicto_processes(self.path)
        self.run.assert_not_called()
        self.assert_preserved()

    def test_unrelated_owner_keeps_the_tree_stop(self):
        with patch.object(self.backend.base, "caller_lineage", return_value=[4242, 1]):
            self.assertEqual(self.backend.kill_other_odicto_processes(self.path), [123456])
        self.assertEqual(self.run.call_args.args[0], ["taskkill", "/F", "/T", "/PID", "123456"])


if __name__ == "__main__":
    unittest.main()
