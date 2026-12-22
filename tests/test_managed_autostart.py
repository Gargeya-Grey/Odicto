"""Managed startup entries use the stable launcher and preserve unknown files."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import managed_autostart

real_location = managed_autostart._location


class TestManagedAutostart(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "Odicto managed 100%"
        (self.home / "bin").mkdir(parents=True)
        self.target = self.root / "startup" / "odicto-entry"
        self.receipt = self.home / "autostart.json"
        self.context = ExitStack()
        self.addCleanup(self.context.close)
        self.context.enter_context(patch.object(managed_autostart, "_location", return_value=self.target))

    def platform(self, name, windows=False):
        self.context.enter_context(patch.object(managed_autostart, "sys", SimpleNamespace(platform=name)))
        self.context.enter_context(patch.object(managed_autostart, "os", SimpleNamespace(
            name="nt" if windows else "posix", replace=os.replace)))
        launcher = self.home / "bin" / ("odicto.cmd" if windows else "odicto")
        launcher.write_text("synthetic launcher", encoding="utf-8")
        return launcher.resolve()

    def test_mac_plist_launches_stable_command(self):
        launcher = self.platform("darwin")
        managed_autostart.configure(self.home, True)
        self.assertEqual(plistlib.loads(self.target.read_bytes()), {
            "Label": "com.odicto.managed", "ProgramArguments": [str(launcher), "start"],
            "RunAtLoad": True, "KeepAlive": False})
        self.assertNotIn("releases", self.target.read_text())

    def test_linux_desktop_launches_quoted_stable_command(self):
        launcher = self.platform("linux")
        managed_autostart.configure(self.home, True)
        command = str(launcher).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
        self.assertEqual(self.target.read_text(),
            "[Desktop Entry]\nType=Application\nName=Odicto\n"
            f'Exec="{command}" start\nTerminal=false\nX-GNOME-Autostart-enabled=true\n')

    @unittest.skipUnless(sys.platform == "win32", "a Windows shortcut")
    def test_windows_gets_a_shortcut_that_opens_no_window(self):
        launcher = self.home / "bin" / "odicto.cmd"
        launcher.write_text("synthetic launcher", encoding="utf-8")
        link = self.root / "startup" / "Odicto managed.lnk"
        with patch.object(managed_autostart, "_location", return_value=link), \
                patch.object(managed_autostart, "_task_manager", return_value=False):
            managed_autostart.configure(self.home, True)
            self.assertTrue(managed_autostart.is_on(self.home))
        shown = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "$l = (New-Object -ComObject WScript.Shell).CreateShortcut($env:SHOW); "
             "$l.TargetPath, $l.Arguments, $l.WindowStyle | ConvertTo-Json"],
            env=dict(os.environ, SHOW=str(link)), capture_output=True, text=True, check=True, timeout=60)
        target, arguments, style = json.loads(shown.stdout)
        self.assertTrue(os.path.samefile(target, launcher), target)
        self.assertEqual((arguments, style), ("start", 7))  # 7 is a minimised window

    @unittest.skipUnless(sys.platform == "win32", "a Windows shortcut")
    def test_windows_puts_it_into_the_startup_folder(self):
        shown = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                "[Environment]::GetFolderPath('Startup')"], capture_output=True, text=True, timeout=60)
        self.assertEqual(real_location(), Path(shown.stdout.strip()) / "Odicto managed.lnk")

    def test_repeat_enable_and_disable_preserve_unrelated_files(self):
        self.platform("linux")
        unknown = self.home / "unknown-owner.txt"
        unknown.write_bytes(b"keep me")
        managed_autostart.configure(self.home, True)
        original = self.target.read_bytes()
        managed_autostart.configure(self.home, True)
        self.assertEqual(self.target.read_bytes(), original)
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt, {"path": str(self.target),
                                  "sha256": hashlib.sha256(original).hexdigest()})
        managed_autostart.configure(self.home, False)
        managed_autostart.configure(self.home, False)
        self.assertFalse(self.target.exists())
        self.assertEqual(unknown.read_bytes(), b"keep me")

    def test_interrupted_enable_resumes_before_or_after_entry_replacement(self):
        self.platform("linux")
        replace = os.replace
        for after_replace in (False, True):
            with self.subTest(after_replace=after_replace):
                self.receipt.unlink(missing_ok=True)
                def interrupt(source, target):
                    if target == self.target:
                        if after_replace:
                            replace(source, target)
                        raise OSError("synthetic startup interruption")
                    replace(source, target)
                with patch.object(managed_autostart.os, "replace", side_effect=interrupt):
                    with self.assertRaisesRegex(OSError, "startup interruption"):
                        managed_autostart.configure(self.home, True)
                managed_autostart.configure(self.home, True)
                expected = self.target.read_bytes()
                self.assertEqual(json.loads(self.receipt.read_text()), {"path": str(self.target),
                    "sha256": hashlib.sha256(expected).hexdigest()})
                managed_autostart.configure(self.home, False)

    def test_pending_receipt_never_authorizes_an_unrelated_entry(self):
        self.platform("linux")
        replace = os.replace
        def interrupt(source, target):
            if target == self.target:
                raise OSError("synthetic startup interruption")
            replace(source, target)
        with patch.object(managed_autostart.os, "replace", side_effect=interrupt):
            with self.assertRaises(OSError):
                managed_autostart.configure(self.home, True)
        self.target.write_bytes(b"unrelated entry")
        with self.assertRaisesRegex(RuntimeError, "did not make is in the way"):
            managed_autostart.configure(self.home, True)
        self.assertEqual(self.target.read_bytes(), b"unrelated entry")

    def test_interrupted_owned_entry_update_can_resume_from_previous_hash(self):
        self.platform("linux")
        self.target.parent.mkdir()
        previous = b"owned earlier startup format"
        self.target.write_bytes(previous)
        self.receipt.write_text(json.dumps({"path": str(self.target),
            "sha256": hashlib.sha256(previous).hexdigest()}))
        replace = os.replace
        def interrupt(source, target):
            if target == self.target:
                raise OSError("synthetic update interruption")
            replace(source, target)
        with patch.object(managed_autostart.os, "replace", side_effect=interrupt):
            with self.assertRaises(OSError):
                managed_autostart.configure(self.home, True)
        self.assertEqual(self.target.read_bytes(), previous)
        managed_autostart.configure(self.home, True)
        self.assertNotEqual(self.target.read_bytes(), previous)
        self.assertNotIn("pending", json.loads(self.receipt.read_text()))

    def test_disable_without_existing_entry_is_a_no_op(self):
        managed_autostart.configure(self.home, False)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.receipt.exists())

    def test_unknown_existing_entry_is_preserved_when_enabling_or_disabling(self):
        self.platform("linux")
        self.target.parent.mkdir()
        self.target.write_bytes(b"belongs to someone else")
        for enabled in (True, False):
            with self.subTest(enabled=enabled), self.assertRaisesRegex(RuntimeError, "did not make is in the way"):
                managed_autostart.configure(self.home, enabled)
            self.assertEqual(self.target.read_bytes(), b"belongs to someone else")
        self.assertFalse(self.receipt.exists())

    def test_modified_owned_entry_is_preserved_when_enabling_or_disabling(self):
        self.platform("linux")
        managed_autostart.configure(self.home, True)
        original_receipt = self.receipt.read_bytes()
        self.target.write_bytes(b"external modification")
        for enabled in (True, False):
            with self.subTest(enabled=enabled), self.assertRaisesRegex(RuntimeError, "did not make is in the way"):
                managed_autostart.configure(self.home, enabled)
            self.assertEqual(self.target.read_bytes(), b"external modification")
            self.assertEqual(self.receipt.read_bytes(), original_receipt)

    def test_receipt_for_different_path_does_not_authorize_existing_entry(self):
        self.platform("linux")
        self.target.parent.mkdir()
        contents = b"unknown entry"
        self.target.write_bytes(contents)
        self.receipt.write_text(json.dumps({"path": str(self.root / "other-entry"),
            "sha256": hashlib.sha256(contents).hexdigest()}))
        with self.assertRaisesRegex(RuntimeError, "did not make is in the way"):
            managed_autostart.configure(self.home, False)
        self.assertEqual(self.target.read_bytes(), contents)

    def test_symlink_entry_guard_preserves_destination(self):
        self.platform("linux")
        self.target.parent.mkdir()
        self.target.write_bytes(b"symlink destination fixture")
        real_is_symlink = Path.is_symlink
        with patch.object(Path, "is_symlink", autospec=True,
            side_effect=lambda path: path == self.target or real_is_symlink(path)):
            with self.assertRaisesRegex(RuntimeError, "did not make is in the way"):
                managed_autostart.configure(self.home, False)
        self.assertEqual(self.target.read_bytes(), b"symlink destination fixture")

    def test_symlink_receipt_guard_preserves_entry_and_metadata(self):
        self.platform("linux")
        self.receipt.write_bytes(b"not owned metadata")
        real_is_symlink = Path.is_symlink
        with patch.object(Path, "is_symlink", autospec=True,
            side_effect=lambda path: path == self.receipt or real_is_symlink(path)):
            with self.assertRaisesRegex(RuntimeError, "metadata is a symlink"):
                managed_autostart.configure(self.home, True)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.receipt.read_bytes(), b"not owned metadata")

    def test_it_is_on_only_while_our_own_entry_is_there(self):
        self.platform("linux")
        self.assertFalse(managed_autostart.is_on(self.home))
        managed_autostart.configure(self.home, True)
        self.assertTrue(managed_autostart.is_on(self.home))
        managed_autostart.configure(self.home, False)
        self.assertFalse(managed_autostart.is_on(self.home))
        self.target.write_bytes(b"belongs to someone else")
        self.assertFalse(managed_autostart.is_on(self.home))

    def test_the_startup_settings_of_a_linux_desktop_turn_it_off_and_setup_turns_it_on(self):
        self.platform("linux")
        managed_autostart.configure(self.home, True)
        ours = self.target.read_text()
        for edited in (ours.replace("enabled=true", "enabled=false"), ours + "Hidden=true\n"):
            with self.subTest(edited):
                self.target.write_text(edited)
                self.assertFalse(managed_autostart.is_on(self.home))
                managed_autostart.configure(self.home, True)
                self.assertEqual(self.target.read_text(), ours)
                self.assertTrue(managed_autostart.is_on(self.home))

    def test_missing_launcher_creates_no_startup_entry(self):
        self.context.enter_context(patch.object(managed_autostart, "sys", SimpleNamespace(platform="linux")))
        self.context.enter_context(patch.object(managed_autostart, "os", SimpleNamespace(name="posix", replace=os.replace)))
        with self.assertRaisesRegex(RuntimeError, "Run the Odicto installer again"):
            managed_autostart.configure(self.home, True)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.receipt.exists())


class TestWindows(unittest.TestCase):
    """The rules of Windows on every system. PowerShell and the registry are stand-ins here."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / "Odicto"
        (self.home / "bin").mkdir(parents=True)
        (self.home / "bin" / "odicto.cmd").write_text("synthetic launcher")
        self.startup = self.home.parent / "Startup"
        self.startup.mkdir()
        self.link, self.older = self.startup / "Odicto managed.lnk", self.startup / "Odicto managed.cmd"
        self.registry = {}
        winreg = SimpleNamespace(HKEY_CURRENT_USER=0, KEY_READ=1, KEY_SET_VALUE=2, OpenKey=lambda *_: ExitStack(),
                                 QueryValueEx=self.value, DeleteValue=lambda _, name: self.registry.pop(name))
        for change in (patch.object(managed_autostart, "_location", return_value=self.link),
                       patch.object(managed_autostart, "sys", SimpleNamespace(platform="win32")),
                       patch.object(managed_autostart, "_shortcut", side_effect=lambda launcher: b"to %s" % bytes(launcher)),
                       patch.dict(sys.modules, winreg=winreg)):
            change.start()
            self.addCleanup(change.stop)

    def value(self, _, name):
        if name not in self.registry:
            raise FileNotFoundError(name)
        return self.registry[name], 3

    def from_an_older_release(self):
        """What `odicto autostart` of 1.14 left: a .cmd file, which opened a black window at every sign-in."""
        self.older.write_bytes(b'@echo off\r\ncall "odicto.cmd" start\r\n')
        (self.home / "autostart.json").write_text(json.dumps(
            {"path": str(self.older), "sha256": hashlib.sha256(self.older.read_bytes()).hexdigest()}))

    def files(self):
        return sorted(path.name for path in self.startup.iterdir())

    def test_on_and_off(self):
        managed_autostart.configure(self.home, True)
        self.assertEqual(self.link.read_bytes(), b"to %s" % bytes(self.home / "bin" / "odicto.cmd"))
        self.assertTrue(managed_autostart.is_on(self.home))
        self.link.write_bytes(b"Windows wrote its own details into the shortcut")
        self.assertTrue(managed_autostart.is_on(self.home))
        managed_autostart.configure(self.home, False)
        self.assertEqual((self.files(), managed_autostart.is_on(self.home)), ([], False))

    def test_a_shortcut_of_somebody_else_is_kept(self):
        self.link.write_bytes(b"belongs to someone else")
        self.assertFalse(managed_autostart.is_on(self.home))
        with self.assertRaisesRegex(RuntimeError, "did not make is in the way"):
            managed_autostart.configure(self.home, True)
        self.assertEqual(self.link.read_bytes(), b"belongs to someone else")

    def test_the_file_of_an_older_release_counts_and_goes(self):
        for enabled, left in ((False, []), (True, ["Odicto managed.lnk"])):
            with self.subTest(enabled=enabled):
                self.from_an_older_release()
                self.assertTrue(managed_autostart.is_on(self.home))
                self.assertTrue(managed_autostart.inspect(self.home)[2])
                managed_autostart.configure(self.home, enabled)
                self.assertEqual(self.files(), left)

    def test_the_older_release_turned_on_after_a_rollback_leaves_no_foreign_shortcut(self):
        managed_autostart.configure(self.home, True)
        self.from_an_older_release()  # its receipt names only its own file, beside the shortcut
        self.assertTrue(managed_autostart.is_on(self.home))
        managed_autostart.refresh(self.home)
        self.assertEqual(self.files(), ["Odicto managed.lnk"])
        managed_autostart.configure(self.home, False)
        self.assertEqual(self.files(), [])

    def test_a_start_replaces_the_file_of_an_older_release_once(self):
        self.from_an_older_release()
        managed_autostart.refresh(self.home)
        self.assertEqual(self.files(), ["Odicto managed.lnk"])
        with patch.object(managed_autostart, "configure") as configure:
            managed_autostart.refresh(self.home)
        configure.assert_not_called()

    def test_a_start_turns_nothing_on(self):
        managed_autostart.refresh(self.home)
        self.assertEqual(self.files(), [])
        self.from_an_older_release()
        self.registry["Odicto managed.cmd"] = bytes([3]) + bytes(11)
        managed_autostart.refresh(self.home)
        self.assertEqual(self.files(), ["Odicto managed.cmd"])
        self.registry.clear()
        self.older.write_bytes(b"changed by its owner")
        managed_autostart.refresh(self.home)
        self.assertEqual(self.files(), ["Odicto managed.cmd"])

    def test_the_switch_of_task_manager_is_the_same_switch(self):
        managed_autostart.configure(self.home, True)
        for first, on in ((2, True), (3, False), (6, True), (7, False)):
            self.registry[self.link.name] = bytes([first]) + bytes(11)
            self.assertEqual(managed_autostart.is_on(self.home), on, first)
        managed_autostart.configure(self.home, True)
        self.assertTrue(managed_autostart.is_on(self.home))
        self.assertEqual(self.registry, {})
