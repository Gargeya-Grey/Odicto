"""The entries of Odicto in the menu of a Linux desktop. Every folder here is a temporary one, on every system."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tests import test_managed_distribution as fixtures
from tools.distribution import linux_menu

dist = fixtures.dist
ICON = Path(__file__).resolve().parents[1] / "assets" / "odicto-icon-256.png"


def read_entry(path: Path) -> dict:
    """A .desktop file as a desktop reads it. The escapes of its strings come first, the rule of Exec is split_exec."""
    values = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    for key, value in values.items():
        out, rest = "", value
        while rest:
            if rest[0] == "\\" and len(rest) > 1:
                out, rest = out + {"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(rest[1], rest[1]), rest[2:]
            else:
                out, rest = out + rest[0], rest[1:]
        values[key] = out
    return values


def split_exec(text: str) -> list[str]:
    """The words of Exec: quotes group, a backslash escapes inside quotes, and %% is one percent sign."""
    words, word, quoted, rest = [], None, False, text
    while rest:
        if quoted and rest[0] == "\\" or rest[:2] == "%%":
            word, rest = (word or "") + rest[1], rest[2:]
            continue
        if rest[0] == '"':
            quoted, word = not quoted, word or ""
        elif rest[0] == " " and not quoted:
            words, word = words + ([word] if word is not None else []), None
        else:
            word = (word or "") + rest[0]
        rest = rest[1:]
    return words + ([word] if word is not None else [])


class _Menu(unittest.TestCase):
    FOLDER = "a $HOME 100% `b`"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / self.FOLDER
        self.home = self.root / "share" / "odicto"
        self.home.mkdir(parents=True)
        self.menu = self.root / "share" / "applications"
        change = patch.dict(os.environ, XDG_DATA_HOME=str(self.root / "share"))
        change.start()
        self.addCleanup(change.stop)

    def make(self, **options):
        return linux_menu.ensure(self.home, ICON, dist.SHORTCUTS, **options)

    def names(self):
        return sorted(path.name for path in self.menu.iterdir())


class TestTheEntries(_Menu):
    def test_each_entry_runs_one_command_of_the_stable_launcher(self):
        self.assertTrue(self.make())
        for name, file, command in (("Odicto", "odicto.desktop", "open"), ("Odicto Setup", "odicto-setup.desktop", "setup"),
                                    ("Stop Odicto", "odicto-stop.desktop", "stop")):
            with self.subTest(name):
                entry = read_entry(self.menu / file)
                self.assertEqual((entry["Type"], entry["Name"], entry["Terminal"]), ("Application", name, "false"))
                self.assertEqual(split_exec(entry["Exec"]), [str(self.home / "bin" / "odicto"), command])
                self.assertEqual(Path(entry["Icon"]).read_bytes(), ICON.read_bytes())
        self.assertEqual(self.names(), ["odicto-setup.desktop", "odicto-stop.desktop", "odicto.desktop"])

    def test_a_hard_path_survives_the_rules_of_the_desktop(self):
        for path in ("/home/a b/odicto", "/home/100%/odicto", "/home/$HOME/odicto", '/home/"a"/odicto',
                     "/home/back`tick/odicto", "C:\\back\\slash\\odicto", "/home/mix \"$`\\%/odicto"):
            with self.subTest(path):
                entry = self.root / "x.desktop"
                entry.write_text(f"[Desktop Entry]\nExec={linux_menu.command(path)} start\n", encoding="utf-8")
                self.assertEqual(split_exec(read_entry(entry)["Exec"]), [path, "start"])
        with self.assertRaises(RuntimeError):
            linux_menu.command("/home/a\nb/odicto")

    def test_what_a_person_changed_or_took_away_stays_so(self):
        self.make()
        (self.menu / "odicto-setup.desktop").write_text("changed", encoding="utf-8")
        for name in ("odicto-stop.desktop", "odicto.desktop"):
            (self.menu / name).unlink()
            self.assertFalse(self.make())
        self.assertEqual(self.names(), ["odicto-setup.desktop"])

    def test_asked_again_only_what_is_missing_comes_back(self):
        self.make()
        (self.menu / "odicto-setup.desktop").write_text("changed", encoding="utf-8")
        (self.menu / "odicto.desktop").unlink()
        self.assertTrue(self.make(again=True))
        self.assertEqual(len(self.names()), 3)
        self.assertEqual((self.menu / "odicto-setup.desktop").read_text(encoding="utf-8"), "changed")
        self.assertFalse(self.make(again=True))

    def test_what_was_cut_short_is_finished_the_next_time(self):
        replace, done = os.replace, []

        def full_disk(*paths):
            if done:
                raise OSError("No space left on device")
            done.append(replace(*paths))

        with patch.object(linux_menu.os, "replace", full_disk), self.assertRaises(OSError):
            self.make()
        self.assertTrue(self.make())
        self.assertEqual(len([name for name in self.names() if name.endswith(".desktop")]), 3)
        self.assertEqual((self.home / "odicto.png").read_bytes(), ICON.read_bytes())

    def test_a_relative_data_folder_does_not_count(self):
        """The rule of the XDG standard."""
        with patch.dict(os.environ, XDG_DATA_HOME="share"), patch.object(Path, "home", return_value=self.root):
            self.make()
        self.assertEqual(len(list((self.root / ".local/share/applications").iterdir())), 3)


@unittest.skipUnless(sys.platform.startswith("linux"), "the programs of a Linux desktop")
class TestARealDesktop(_Menu):
    FOLDER = "a $HOME `b`"  # the desktop library of GNOME finds no program under a folder with a percent sign

    def test_it_accepts_them_and_runs_the_command(self):
        program = self.home / "bin" / "odicto"
        program.parent.mkdir()
        program.write_text('#!/bin/sh\nprintf %s "$*" > "$(dirname "$0")/ran"\n', encoding="utf-8")
        program.chmod(0o755)
        self.make()
        checked = subprocess.run(["desktop-file-validate", *map(str, self.menu.iterdir())], capture_output=True, text=True)
        self.assertEqual((checked.returncode, checked.stdout + checked.stderr), (0, ""))
        subprocess.run(["gio", "launch", str(self.menu / "odicto-setup.desktop")], check=True, timeout=60)
        ran, end = program.with_name("ran"), time.monotonic() + 20
        while time.monotonic() < end and not (ran.exists() and ran.read_text(encoding="utf-8")):
            time.sleep(0.1)
        self.assertEqual(ran.read_text(encoding="utf-8"), "setup")


class TestTheManager(_Menu):
    def setUp(self):
        super().setUp()
        self.fixture = fixtures.TestManagedDistribution(methodName="test_new_install_creates_settings_once_from_the_example")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager
        self.directory = self.manager.release_path(self.fixture.initial())
        (self.directory / "assets").mkdir(exist_ok=True)
        (self.directory / "assets" / ICON.name).write_bytes(ICON.read_bytes())

    @contextlib.contextmanager
    def linux(self, standard_home):
        with patch.object(dist.sys, "platform", "linux"), patch.object(dist, "default_home", return_value=standard_home):
            yield

    def start(self, standard_home):
        with self.linux(standard_home), patch.object(self.manager, "_ready", return_value=True), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.manager.run(["start"]), 0)
        return out.getvalue()

    def test_a_start_makes_them_once_and_says_so(self):
        self.assertEqual(self.start(self.manager.home), "Odicto is now in the applications menu of this computer.\n")
        self.assertEqual(len(self.names()), 3)
        self.assertEqual(self.start(self.manager.home), "")

    def test_the_installer_brings_back_a_deleted_entry_and_a_start_does_not(self):
        self.start(self.manager.home)
        (self.menu / "odicto.desktop").unlink()
        self.assertEqual(self.start(self.manager.home), "")
        self.assertEqual(self.names(), ["odicto-setup.desktop", "odicto-stop.desktop"])
        with self.linux(self.manager.home):
            self.assertIn("Odicto is now in the applications menu", self.fixture.run_install())
        self.assertEqual(len(self.names()), 3)

    def test_another_home_than_the_standard_one_gets_none(self):
        self.assertEqual(self.start(self.root / "elsewhere"), "")
        self.assertFalse(self.menu.exists())


if __name__ == "__main__":
    unittest.main()
