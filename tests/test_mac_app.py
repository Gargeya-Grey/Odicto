"""The Odicto app of a Mac: one icon, one program for macOS to trust, and commands that run inside it."""
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools.distribution import mac_app

ROOT = Path(__file__).resolve().parents[1]
MAC = sys.platform == "darwin"

# A stand-in for <home>/launcher.py: it says what it was asked, on both streams, and ends with a known code.
LAUNCHER = '''import os, sys, time
print("asked", *sys.argv[1:], flush=True)
print("app", os.environ.get("ODICTO_MAC_APP"), file=sys.stderr, flush=True)
time.sleep(float(os.environ.get("ODICTO_TEST_SLOW", "0")))
print("last words", flush=True)
sys.exit(7)
'''


class _Home(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="odicto-mac-app-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "José's Odicto"
        self.home.mkdir()
        (self.home / "launcher.py").write_text(LAUNCHER, encoding="utf-8")
        self.app = self.root / "Applications" / mac_app.NAME
        for name, value in (("location", self.app), ("inside", False), ("permitted", False), ("_is_open", False)):
            patcher = patch.object(mac_app, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def app_exists(self, identifier=mac_app.IDENTIFIER, version=mac_app.VERSION):
        (self.app / "Contents").mkdir(parents=True, exist_ok=True)
        (self.app / "Contents/Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": identifier, "CFBundleVersion": version}))


@unittest.skipIf(os.name == "nt", "the app of a Mac")
class TestAsking(_Home):
    """`forward` in a terminal, `serve` in the app: the same command, the same words, the same code."""

    def ask(self, command=("start",), flags=(), opens=True):
        """The code and the two outputs of a command that a terminal gives to the app."""
        opened = []

        def fake_open(app):
            opened.append(app)
            if opens and len(opened) == 1:
                threading.Thread(target=mac_app.serve, args=(self.home,), daemon=True).start()
            return True

        out, err = io.StringIO(), io.StringIO()
        with patch.object(mac_app, "_open", side_effect=fake_open), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mac_app.forward(self.home, list(command), flags)
        self.opened = opened
        return code, out.getvalue(), err.getvalue()

    def left_behind(self):
        folder = self.home / mac_app.REQUESTS
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def test_the_app_runs_the_command_and_the_terminal_shows_its_words_and_code(self):
        self.app_exists()
        code, out, err = self.ask(["restart"], ["--no-auto-updates"])
        self.assertEqual(code, 7)
        self.assertEqual(out, "asked run --no-auto-updates restart\nlast words\n")
        self.assertIn("app ", err)
        self.assertEqual(self.opened, [self.app])
        self.assertEqual(self.left_behind(), [])

    def test_a_start_keeps_its_update_rules(self):
        self.app_exists()
        self.assertIn("asked run start\n", self.ask(["start"])[1])
        self.assertIn("asked run --no-auto-updates --install-waiting start\n",
                      self.ask(["start"], ["--no-auto-updates", "--install-waiting"])[1])

    def test_words_arrive_while_the_command_still_runs(self):
        self.app_exists()
        seen = []

        class Stream(io.StringIO):
            def write(self, text):
                seen.append((time.monotonic(), text))
                return super().write(text)

        with patch.dict(os.environ, {"ODICTO_TEST_SLOW": "1.5"}), \
                patch.object(mac_app, "_open", side_effect=lambda app: threading.Thread(
                    target=mac_app.serve, args=(self.home,), daemon=True).start() or True), \
                contextlib.redirect_stdout(Stream()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mac_app.forward(self.home, ["start"], []), 7)
        self.assertGreater(seen[-1][0] - seen[0][0], 1.0)

    def test_the_command_runs_here_when_the_app_cannot_help(self):
        self.assertIsNone(mac_app.forward(self.home, ["start"], []))
        self.app_exists(identifier="com.example.odicto")
        self.assertIsNone(mac_app.forward(self.home, ["start"], []))
        self.app_exists()
        with patch.object(mac_app, "inside", return_value=True):
            self.assertIsNone(mac_app.forward(self.home, ["start"], []))
        with patch.object(mac_app, "permitted", return_value=True):
            self.assertIsNone(mac_app.forward(self.home, ["start"], []))
        self.assertEqual(self.left_behind(), [])

    def test_a_click_from_a_terminal_opens_the_app_unless_the_terminal_can_do_it_itself(self):
        opened = []
        with patch.object(mac_app, "_open", side_effect=lambda app: opened.append(app) or True):
            self.assertFalse(mac_app.click(self.home))
            self.app_exists(identifier="com.example.odicto")
            self.assertFalse(mac_app.click(self.home))
            self.app_exists()
            for name in ("inside", "permitted"):
                with patch.object(mac_app, name, return_value=True):
                    self.assertFalse(mac_app.click(self.home))
            self.assertEqual(opened, [])
            self.assertTrue(mac_app.click(self.home))
        self.assertEqual(opened, [self.app])
        self.assertEqual(self.left_behind(), [])
        with patch.object(mac_app, "_open", return_value=False):
            self.assertFalse(mac_app.click(self.home))

    def test_a_screen_that_cannot_open_the_app_withdraws_the_request(self):
        self.app_exists()
        with patch.object(mac_app, "_open", return_value=False):
            self.assertIsNone(mac_app.forward(self.home, ["start"], []))
        self.assertFalse(mac_app.serve(self.home))
        self.assertEqual(self.left_behind(), [])

    def test_an_app_that_never_takes_the_request_is_opened_again_and_then_given_up(self):
        self.app_exists()
        with patch.object(mac_app, "CLAIM_SECONDS", 0.5), patch.object(mac_app, "REOPEN_SECONDS", 0.2):
            code, _, _ = self.ask(opens=False)
        self.assertIsNone(code)
        self.assertGreater(len(self.opened), 1)
        self.assertEqual(self.left_behind(), [])

    def test_a_request_is_run_once_however_often_the_app_is_opened(self):
        self.app_exists()
        with patch.object(mac_app, "_open", side_effect=lambda app: [threading.Thread(
                target=mac_app.serve, args=(self.home,), daemon=True).start() for _ in range(4)] or True), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mac_app.forward(self.home, ["setup"], []), 7)
        self.assertEqual(out.getvalue().count("asked"), 1)

    def test_an_app_that_dies_on_the_way_ends_the_wait(self):
        self.app_exists()

        def taken_and_dead(app):
            request, = (self.home / mac_app.REQUESTS).glob("*.ask")
            ended = subprocess.Popen([sys.executable, "-c", ""])
            ended.wait()
            request.with_suffix(".run").write_text(json.dumps({"pid": ended.pid}), encoding="utf-8")
            request.unlink()
            return True

        with patch.object(mac_app, "_open", side_effect=taken_and_dead):
            self.assertEqual(mac_app.forward(self.home, ["start"], []), 1)
        self.assertEqual(self.left_behind(), [])

    def test_the_app_runs_nothing_but_the_three_commands_and_no_old_request(self):
        folder = self.home / mac_app.REQUESTS
        folder.mkdir()
        (folder / ("a" * 32 + ".ask")).write_text('{"command": ["stop"], "flags": []}')
        (folder / ("d" * 32 + ".ask")).write_text('{"command": ["start"], "flags": ["--home=/tmp"]}')
        (folder / ("b" * 32 + ".ask")).write_text("not json")
        old = folder / ("c" * 32 + ".ask")
        old.write_text('{"command": ["restart"], "flags": []}')
        os.utime(old, (time.time() - 600, time.time() - 600))
        with patch.object(mac_app.subprocess, "run") as run:
            self.assertFalse(mac_app.serve(self.home))
        run.assert_not_called()


class TestWhoIsAsked(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "the app of a Mac")
    def test_a_process_is_inside_only_while_its_app_is_open(self):
        shown = lambda text: patch.object(mac_app.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, text))
        with patch.dict(os.environ, {"ODICTO_MAC_APP": "4711"}):
            with shown("/Users/José/Applications/Odicto.app/Contents/MacOS/applet\n".encode()):
                self.assertTrue(mac_app.inside())
            for other in (b"", b"/bin/zsh\n", b"/Applications/Other.app/Contents/MacOS/applet\n"):
                with self.subTest(other=other), shown(other):
                    self.assertFalse(mac_app.inside())
        with patch.dict(os.environ), shown(b"/Applications/Odicto.app/Contents/MacOS/applet\n"):
            os.environ.pop("ODICTO_MAC_APP", None)
            self.assertFalse(mac_app.inside())

    def test_an_odicto_whose_app_was_closed_is_an_orphan(self):
        with tempfile.TemporaryDirectory() as folder:
            health = Path(folder) / "dictation-health.json"
            self.assertFalse(mac_app.orphaned(Path(folder)))
            ended = subprocess.Popen([sys.executable, "-c", ""])
            ended.wait()
            for value, open_app, expected in (
                    ({"pid": ended.pid, "mac_app": "4711"}, False, False),
                    ({"pid": os.getpid(), "mac_app": "4711"}, False, True),
                    ({"pid": os.getpid(), "mac_app": "4711"}, True, False),
                    ({"pid": os.getpid(), "mac_app": ""}, False, False),
                    ({"pid": os.getpid()}, False, False)):
                with self.subTest(value=value, open_app=open_app):
                    health.write_text(json.dumps(value), encoding="utf-8")
                    with patch.object(mac_app, "is_app", return_value=open_app):
                        self.assertEqual(mac_app.orphaned(Path(folder)), expected)

    def test_permission_means_both_switches(self):
        for accessibility, keyboard, expected in (([], [], True), (["no"], [], False), ([], ["no"], False)):
            with self.subTest(accessibility=accessibility, keyboard=keyboard), patch.object(
                    mac_app.runpy, "run_path", return_value={
                        "_macos_accessibility": lambda: accessibility, "_macos_input_monitoring": lambda: keyboard}):
                self.assertEqual(mac_app.permitted(), expected)
        with patch.object(mac_app.runpy, "run_path", side_effect=OSError):
            self.assertFalse(mac_app.permitted())


@unittest.skipUnless(MAC, "builds a real app with the tools of macOS")
class TestBuilding(_Home):
    ICON = ROOT / "assets" / "odicto.icns"

    def test_the_app_carries_odictos_name_icon_and_only_the_microphone_text(self):
        self.assertTrue(mac_app.ensure(self.home, self.ICON))
        info = plistlib.loads((self.app / "Contents/Info.plist").read_bytes())
        self.assertEqual({key: info.get(key) for key in (
            "CFBundleIdentifier", "CFBundleName", "CFBundleDisplayName", "LSUIElement", "CFBundleIconFile")},
            {"CFBundleIdentifier": "com.odicto.app", "CFBundleName": "Odicto", "CFBundleDisplayName": "Odicto",
             "LSUIElement": True, "CFBundleIconFile": "Odicto"})
        self.assertEqual([key for key in info if key.endswith("UsageDescription")], ["NSMicrophoneUsageDescription"])
        self.assertNotIn("CFBundleIconName", info)
        self.assertEqual((self.app / "Contents/Resources/Odicto.icns").read_bytes(), self.ICON.read_bytes())
        self.assertEqual(subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(self.app)]).returncode, 0)
        self.assertEqual(sorted(path.name for path in self.app.parent.iterdir()), [mac_app.NAME])

    def test_a_second_run_leaves_the_app_alone_and_an_older_one_is_replaced(self):
        self.app_exists(version="0")
        self.assertTrue(mac_app.ensure(self.home, self.ICON))
        before = os.stat(self.app / "Contents/Info.plist").st_mtime_ns
        self.assertFalse(mac_app.ensure(self.home, self.ICON))
        self.assertEqual(os.stat(self.app / "Contents/Info.plist").st_mtime_ns, before)

    def test_two_macs_get_the_same_app_so_macos_knows_it_again(self):
        def identity():
            mac_app.ensure(self.home, self.ICON)
            text = subprocess.run(["/usr/bin/codesign", "-dvvv", str(self.app)], capture_output=True, text=True).stderr
            return [line for line in text.splitlines() if line.startswith("CDHash=")]
        first = identity()
        shutil.rmtree(self.app)
        self.assertTrue(first)
        self.assertEqual(identity(), first)


@unittest.skipIf(os.name == "nt", "the app of a Mac")
class TestOtherApps(_Home):
    def test_an_app_of_somebody_else_with_this_name_stays(self):
        self.app_exists(identifier="com.example.odicto")
        with patch.object(mac_app, "build") as build, self.assertRaisesRegex(RuntimeError, "was kept"):
            mac_app.ensure(self.home, ROOT / "assets/odicto.icns")
        build.assert_not_called()
        self.assertTrue((self.app / "Contents/Info.plist").exists())


if __name__ == "__main__":
    unittest.main()
