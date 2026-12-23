"""Updates, starts, damage, power cuts and repairs in any order: a version that works is always there to go back to.

Each test in test_managed_distribution.py plays one order of events. This plays hundreds that nobody wrote down, and
checks after every event what must hold whatever came before. No real Odicto starts here.
"""
import contextlib
import io
import json
import os
import random
import sys
import unittest
from unittest.mock import patch

from tests import test_managed_distribution as fixtures

dist = fixtures.dist
PACKAGES = "Lib/site-packages" if os.name == "nt" else "lib/python{}.{}/site-packages".format(*sys.version_info)
WALKS, EVENTS = 40, 30

# How a start can end: its exit code or its exception, and what Odicto still waits for.
RUNS = {"runs": (0, ""), "runs without a microphone": (0, "mic")}
ENDS = {**RUNS, "runs without a shortcut": (0, "hotkeys"), "does not start": (1, ""),
        "breaks": (ValueError("synthetic"), ""), "is held up": (dist.BusyError("synthetic"), ""),
        "meets another Odicto": (dist.EXIT_ANOTHER_OWNER, "")}


class Install:
    """One install, what happens to it, and what a person would remember of it."""

    def __init__(self, test, seed):
        self.test, self.random, self.story = test, random.Random(seed), [f"walk {seed}"]
        fixture = fixtures.TestManagedDistribution(methodName="test_new_install_creates_settings_once_from_the_example")
        fixture.setUp()
        test.addCleanup(fixture.doCleanups)
        self.fixture, self.manager = fixture, fixture.manager
        self.manager.installer = self.build
        self.number = 2  # v1.2.0 is out
        self.proven = {"v1.2.0"}  # versions that ran, or that had no other version to go back to
        self.destroyed = set()  # folders that an event took away
        self.starts, self.in_use = [], False
        fixture.run_install()

    @staticmethod
    def build(directory, environment):
        (directory / ".venv" / PACKAGES).mkdir(parents=True)
        (directory / ".venv" / PACKAGES / "part.py").write_text("PART = 1\n", encoding="utf-8")
        (directory / ".venv" / "pyvenv.cfg").write_text(
            "version_info = {}.{}.0\n".format(*sys.version_info), encoding="utf-8")

    def pointer(self):
        return json.loads(self.manager.pointer.read_text(encoding="utf-8"))

    def folder(self, record):
        return self.manager.releases / record["directory"]

    def readable(self, record):
        ready = self.folder(record) / ".odicto-ready.json"
        return ready.exists() and ready.stat().st_size > 0

    def sound(self, record):
        environment = self.folder(record) / ".venv"
        return self.readable(record) and (environment / PACKAGES / "part.py").exists() and self.starts_python(record)

    def starts_python(self, record):
        return (self.folder(record) / ".venv" / "pyvenv.cfg").stat().st_size > 0

    def way_back(self, pointer):
        previous = pointer.get("previous")
        older = previous and dist.version_tuple(previous["version"]) < dist.version_tuple(pointer["version"])
        return previous if older and self.readable(previous) else None

    def command(self, *words):
        with contextlib.ExitStack() as stand_ins:
            for target, name, value in ((dist, "Manager", lambda home: self.manager), (dist.sys, "path", [*sys.path]),
                                        (self.manager, "_launch", self.launch), (self.manager, "_watch", print),
                                        (self.manager, "_mac_app", lambda *_: None),
                                        (self.manager, "_start_automatic_update", lambda: None)):
                stand_ins.enter_context(patch.object(target, name, value))
            stand_ins.enter_context(contextlib.redirect_stdout(io.StringIO()))
            stand_ins.enter_context(contextlib.redirect_stderr(io.StringIO()))
            return dist.main(["--home", str(self.manager.home), *words])

    def launch(self, directory, python, command, *, strict):
        pointer, (code, notice) = self.pointer(), ENDS[self.ends]
        self.bound = str(self.folder(pointer) / ".venv" / PACKAGES) in sys.path
        right = command == "start" and pointer.get("trial") is True and not self.in_use and self.way_back(pointer)
        if strict and notice == "hotkeys":
            code, notice = 1, ""  # a strict start does not accept it
        self.starts.append((pointer, strict, bool(right), code))
        self.manager.launch_notice = notice
        if self.ends in RUNS:
            self.proven.add(pointer["version"])
        if isinstance(code, Exception):
            raise code
        return code

    # Events -----------------------------------------------------------------------------------------------------

    def a_newer_version_comes_out(self):
        self.number += 1
        self.fixture.add_release(f"v1.{self.number}.0")

    def the_next_version_waits(self):
        self.command("stage")

    def the_version_that_waits_loses_a_part(self):
        waiting = self.manager.home / "pending.json"
        if waiting.exists():
            (self.folder(json.loads(waiting.read_text())) / ".venv" / PACKAGES / "part.py").unlink(missing_ok=True)

    def update(self):
        readable = self.readable(self.pointer())
        self.test.assertEqual(self.command("update"), 0 if readable else 1, "odicto update")

    def go_back_by_hand(self):
        self.command("rollback")

    def start(self, *command):
        self.ends = self.random.choice(list(ENDS))
        self.story[-1] += f" ({self.ends})"
        self.command(*(command or ("run", "start")))

    def click(self):
        self.start("open")

    def restart(self):
        self.start("run", "restart")

    def start_while_setup_is_open(self):
        with dist.file_lock(self.manager.data / "setup.lock"):
            self.in_use = True
            self.start("run", "--no-auto-updates", "start")
        self.in_use = False

    def a_part_goes_missing(self):
        (self.folder(self.pointer()) / ".venv" / PACKAGES / "part.py").unlink(missing_ok=True)

    def a_power_cut_empties_the_environment(self):
        (self.folder(self.pointer()) / ".venv" / "pyvenv.cfg").write_bytes(b"")

    def a_power_cut_empties_the_ready_file(self):
        (self.folder(self.pointer()) / ".odicto-ready.json").write_bytes(b"")

    def the_other_version_goes_missing(self):
        previous = self.pointer().get("previous")
        if previous and self.readable(previous):
            (self.folder(previous) / ".odicto-ready.json").unlink()
            self.destroyed.add(previous["directory"])

    def install_again(self):
        self.fixture.run_install()

    # What must hold ---------------------------------------------------------------------------------------------

    def happen(self):
        event = self.random.choice([self.start] * 5 + [self.click] * 2 + [self.update] * 3 + [self.install_again] * 3
                                   + [self.a_newer_version_comes_out] * 3 + [self.the_next_version_waits] * 2
                                   + [self.the_version_that_waits_loses_a_part, self.restart, self.go_back_by_hand,
                                      self.start_while_setup_is_open, self.a_part_goes_missing,
                                      self.a_power_cut_empties_the_environment,
                                      self.a_power_cut_empties_the_ready_file, self.the_other_version_goes_missing])
        self.story.append(event.__name__.replace("_", " "))
        before, was_sound, self.starts = self.pointer(), self.sound(self.pointer()), []
        way_back = self.way_back(before)
        event()
        after, check = self.pointer(), self.test
        if "previous" not in after:
            self.proven.add(after["version"])

        for pointer, strict, right, code in self.starts:
            check.assertEqual(strict, right, "strict")
            if strict and (isinstance(code, ValueError) or code == 1):
                check.assertEqual(after["directory"], pointer["previous"]["directory"], "a failed first start")
        if after.get("trial"):
            check.assertIn(after["previous"]["version"], self.proven, "the way back never ran")
        elif self.way_back(after):
            check.assertIn(after["version"], self.proven, "a version that never ran is not on trial")
        if before.get("trial") and way_back and after["version"] == before["version"]:
            check.assertTrue(after.get("trial") or after["version"] in self.proven, "the trial ended by itself")
        if after.get("previous"):
            check.assertTrue(after["previous"]["directory"] in self.destroyed or self.folder(after["previous"]).exists(),
                             "the folder of the way back was deleted")
        if event == self.install_again:
            check.assertTrue(self.sound(after), "the installer left a damaged version")
            if not was_sound:
                check.assertNotEqual((after.get("previous") or {}).get("directory"), before["directory"],
                                     "a damaged version is the way back")
                check.assertEqual((after.get("previous") or {}).get("directory"), (way_back or {}).get("directory"),
                                  "the last good version is not the way back")
        if (event in (self.start, self.click) and self.readable(before) and before.get("trial")
                and way_back and self.starts_python(way_back)):
            check.assertTrue(self.starts, "nothing was started, though there was a version to go back to")


class TestABrokenEnvironment(unittest.TestCase):
    def test_who_wants_odicto_gets_the_old_version_back_and_a_stop_changes_nothing(self):
        # A power cut right after the update emptied a file of the new version, and every command ended with an error.
        for *words, goes_on in (("run", True), ("run", "start", True), ("open", True), ("run", "setup", True),
                                ("run", "restart", True), ("run", "stop", False)):
            with self.subTest(words):
                install = self.install()
                install.a_power_cut_empties_the_environment()
                self.assertEqual(install.command(*words), 0 if goes_on else 1)
                self.assertEqual(install.pointer()["version"], "v1.2.0" if goes_on else "v1.3.0")
                self.assertEqual(len(install.starts), goes_on)
                if goes_on:
                    self.assertTrue(install.bound, "the packages of the old version")

    def test_a_version_that_ran_before_stays(self):
        install = self.install()
        self.assertEqual(install.command("run", "start"), 0)
        install.a_power_cut_empties_the_environment()
        self.assertEqual(install.command("run", "start"), 1)
        self.assertEqual(install.pointer()["version"], "v1.3.0")

    def install(self):
        install = Install(self, 0)
        install.ends = "runs"
        install.a_newer_version_comes_out()
        install.update()
        return install


class TestAnyOrderOfEvents(unittest.TestCase):
    def test_what_must_hold_after_every_event(self):
        for seed in range(WALKS):
            install = Install(self, seed)
            try:
                for _ in range(EVENTS):
                    install.happen()
            except AssertionError as error:
                raise AssertionError("\n  ".join(["", *install.story, str(error)])) from None
            finally:
                install.fixture.doCleanups()


if __name__ == "__main__":
    unittest.main()
