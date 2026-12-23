"""The no-terminal Windows path: Start Menu shortcuts and the double-click installer."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DISTRIBUTION = ROOT / "tools" / "distribution"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


builder = _load("odicto_easy_installer_tested", DISTRIBUTION / "build_easy_installer.py")
dist = _load("odicto_distribution_shortcuts_tested", DISTRIBUTION / "manager.py")
WINDOWS = sys.platform == "win32"


def _powershell(script, **values):
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                          env=dict(os.environ, **values), capture_output=True, text=True, timeout=60, check=True)


def _make_links(*links):
    """Make every shortcut (path, target, arguments, icon) with one PowerShell process."""
    for path, *_ in links:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    _powershell("$s = New-Object -ComObject WScript.Shell;"
                "foreach ($row in $env:T_LINKS.Split([char]10)) { $p = $row.Split([char]9);"
                "$l = $s.CreateShortcut($p[0]); $l.TargetPath = $p[1]; $l.Arguments = $p[2];"
                "if ($p[3]) { $l.IconLocation = $p[3] }; $l.Save() }",
                T_LINKS="\n".join("\t".join(map(str, [*link, "", ""][:4])) for link in links))


class TestEasyInstallerBuild(unittest.TestCase):
    def setUp(self):
        self.bootstrap = (DISTRIBUTION / "bootstrap.ps1").read_text(encoding="utf-8")
        self.built = builder.build(self.bootstrap).decode("ascii")

    def test_embeds_the_bootstrap_unchanged_except_its_requires_line(self):
        body = "\r\n".join(line for line in self.bootstrap.splitlines() if not line.startswith("#Requires"))
        self.assertEqual(self.built.count(body), 1)
        self.assertNotIn("#Requires", self.built)

    def test_crlf_lines_and_one_marker_line_after_the_header(self):
        self.assertNotIn("\n", self.built.replace("\r\n", ""))
        lines = self.built.split("\r\n")
        self.assertEqual(lines[0], "@echo off")
        self.assertEqual(lines.count(builder.MARKER), 1)
        self.assertEqual(self.built.count(builder.MARKER), 1)
        self.assertLess(lines.index("exit /b %ODICTO_STATUS%"), lines.index(builder.MARKER))

    def test_it_looks_for_the_menu_items_that_the_manager_makes(self):
        """A second list in the installer once asked for an argument that no shortcut had any more."""
        looked_for = re.findall(r"Test-OdictoLink 'Odicto\\(.+?)\.lnk' '(\w+)'", self.built)
        self.assertEqual(set(looked_for), {(name, command) for name, command, _ in dist.SHORTCUTS})

    def test_installer_calls_only_setup(self):
        tail = self.built.split("$odicto = ", 1)[1]
        calls = [line.strip() for line in tail.splitlines() if line.strip().startswith("& $odicto ")]
        self.assertEqual(calls, ["& $odicto setup"])

    def test_cli_writes_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "Install-Odicto.cmd"
            self.assertEqual(builder.main([str(target)]), 0)
            self.assertEqual(target.read_bytes(), self.built.encode("ascii"))
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(builder.main([]), 2)


@unittest.skipUnless(WINDOWS, "cmd.exe and Windows PowerShell")
class TestWindowsEasyInstallerRuns(unittest.TestCase):
    """Runs the built file for real, with a fake bootstrap and a fake odicto command."""

    # The fake bootstrap puts the fake command where the real install puts odicto.cmd.
    INSTALL = ("param([string]$HomePath)\nNew-Item -ItemType Directory -Force -Path $env:T_BIN | Out-Null\n"
               "Copy-Item -LiteralPath $env:T_FAKE -Destination (Join-Path $env:T_BIN 'odicto.cmd')\n")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.folder = self.root / "O'Brien 100% (Downloads)"
        self.folder.mkdir()
        self.local = self.root / "local app data"
        self.roaming = self.root / "roaming app data"
        self.menu = self.roaming / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        self.bin = self.local / "Odicto" / "bin"
        self.fake = self.root / "fake-odicto.cmd"
        self.calls = self.root / "calls.txt"
        self.fake_odicto()

    def fake_odicto(self, failing=""):
        lines = ["@echo off", '>>"%T_CALLS%" echo %*']
        if failing:
            lines.append(f'if "%1"=="{failing}" exit /b 3')
        lines.append("exit /b 0")
        self.fake.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")

    def managed_links(self, *extra):
        _make_links(*[(self.menu / "Odicto" / (name + ".lnk"), self.bin / "odicto.cmd", command)
                      for name, command, _ in dist.SHORTCUTS], *extra)

    def run_installer(self, bootstrap=None):
        self.calls.unlink(missing_ok=True)
        installer = self.folder / "Install-Odicto.cmd"
        installer.write_bytes(builder.build(self.INSTALL if bootstrap is None else bootstrap))
        environment = dict(os.environ, LOCALAPPDATA=str(self.local), APPDATA=str(self.roaming),
                           T_BIN=str(self.bin), T_FAKE=str(self.fake), T_CALLS=str(self.calls))
        done = subprocess.run(["cmd.exe", "/d", "/c", str(installer)], env=environment, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)
        calls = self.calls.read_text(encoding="ascii").split() if self.calls.exists() else []
        return done, calls

    def test_new_install_opens_setup_only(self):
        self.managed_links()
        done, calls = self.run_installer("#Requires -Version 5.1\n" + self.INSTALL + "Write-Host 'FAKE BOOTSTRAP'\n")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("FAKE BOOTSTRAP", done.stdout)
        self.assertEqual(calls, ["setup"])
        self.assertIn("Odicto is installed. Continue in Setup.", done.stdout)
        self.assertIn("Step 2 of 2", done.stdout)
        self.assertNotIn("Odicto is ready.", done.stdout)
        self.assertIn("are in the Start Menu", done.stdout)

    def test_repair_keeps_the_sign_in_choice(self):
        self.managed_links()
        self.bin.mkdir(parents=True)
        (self.bin / "odicto.cmd").write_bytes(self.fake.read_bytes())
        receipt = self.local / "Odicto" / "autostart.json"
        receipt.write_bytes(b'{"path": "fixture", "sha256": "test"}\n')
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, ["setup"])
        self.assertEqual(receipt.read_bytes(), b'{"path": "fixture", "sha256": "test"}\n')

    def test_a_repair_without_a_receipt_keeps_sign_in_off(self):
        self.managed_links()
        self.bin.mkdir(parents=True)
        (self.bin / "odicto.cmd").write_bytes(self.fake.read_bytes())
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, ["setup"])

    def test_the_migrated_checkouts_menu_item_after_a_finished_migration_does_not_block(self):
        other = self.root / "checkout" / "start_dictation.bat"
        other.parent.mkdir()
        other.write_text("@exit /b 0\r\n", encoding="ascii")
        self.managed_links((self.menu / "Odicto" / "Odicto.lnk", other))
        (self.local / "Odicto").mkdir(parents=True)
        receipt = self.local / "Odicto" / "migration.json"
        record = {"state": "complete", "source": str(other.parent)}
        receipt.write_text(json.dumps(record), encoding="ascii")
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, ["setup"])
        receipt.write_text(json.dumps(dict(record, state="copying")), encoding="ascii")
        done, calls = self.run_installer()
        self.assertEqual(calls, [])

    def test_another_checkouts_menu_item_blocks_even_after_a_finished_migration(self):
        # Re-check of 1.6.0: only the migrated checkout forwards to the managed copy.
        other = self.root / "checkout2" / "start_dictation.bat"
        other.parent.mkdir()
        other.write_text("@exit /b 0\r\n", encoding="ascii")
        self.managed_links((self.menu / "Odicto" / "Odicto.lnk", other))
        (self.local / "Odicto").mkdir(parents=True)
        receipt = self.local / "Odicto" / "migration.json"
        for record in ({"state": "complete", "source": str(self.root / "checkout")}, {"state": "complete"}):
            with self.subTest(record=record):
                receipt.write_text(json.dumps(record), encoding="ascii")
                done, calls = self.run_installer()
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(calls, [])
                self.assertIn("another copy of Odicto is on this computer", done.stdout)

    def test_a_source_sign_in_shortcut_blocks_even_after_a_finished_migration(self):
        # The migration retires the source sign-in shortcut, so this one belongs to another copy.
        other = self.root / "checkout" / "start_dictation.bat"
        other.parent.mkdir()
        other.write_text("@exit /b 0\r\n", encoding="ascii")
        self.managed_links((self.menu / "Startup" / "Odicto.lnk", other))
        (self.local / "Odicto").mkdir(parents=True)
        (self.local / "Odicto" / "migration.json").write_text('{"state": "complete"}', encoding="ascii")
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, [])
        self.assertIn("another copy of Odicto is on this computer", done.stdout)

    def test_a_source_checkout_shortcut_stops_before_anything_starts(self):
        other = self.root / "checkout" / "start_dictation.bat"
        other.parent.mkdir()
        other.write_text("@exit /b 0\r\n", encoding="ascii")
        for link in (self.menu / "Odicto" / "Odicto.lnk", self.menu / "Startup" / "Odicto.lnk"):
            with self.subTest(link=link.parent.name):
                self.managed_links((link, other))
                done, calls = self.run_installer()
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(calls, [])
                self.assertIn("another copy of Odicto is on this computer", done.stdout)
                link.unlink()

    def test_migrated_source_items_are_not_reported_missing(self):
        (self.local / "Odicto").mkdir(parents=True)
        (self.local / "Odicto" / "migration.json").write_text('{"state": "complete"}', encoding="ascii")
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("Some Odicto Start Menu items are missing", done.stdout)
        self.assertIn("To reopen Setup, run this line in PowerShell.", done.stdout)

    def test_a_pending_sign_in_receipt_is_preserved_without_retrying(self):
        self.managed_links()
        self.bin.mkdir(parents=True)
        (self.bin / "odicto.cmd").write_bytes(self.fake.read_bytes())
        receipt = self.local / "Odicto" / "autostart.json"
        receipt.write_bytes(b'{"pending": true}\n')
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, ["setup"])
        self.assertEqual(receipt.read_bytes(), b'{"pending": true}\n')

    def test_a_failed_repair_says_to_stop_odicto_first(self):
        self.bin.mkdir(parents=True)
        (self.bin / "odicto.cmd").write_bytes(self.fake.read_bytes())
        done, calls = self.run_installer("param([string]$HomePath)\nthrow 'fixture busy'\n")
        self.assertEqual(done.returncode, 1)
        self.assertIn("If Odicto is open, stop it first", done.stdout)
        self.assertEqual(calls, [])

    def test_missing_start_menu_items_are_reported(self):
        self.managed_links()
        (self.menu / "Odicto" / "Odicto.lnk").unlink()
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, ["setup"])
        self.assertIn("Some Odicto Start Menu items are missing", done.stdout)
        self.assertNotIn("are in the Start Menu", done.stdout)

    def test_failed_bootstrap_runs_no_odicto_command(self):
        done, calls = self.run_installer("param([string]$HomePath)\nthrow 'fixture failure'\n")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Odicto was not installed: fixture failure", done.stdout)
        self.assertEqual(calls, [])

    def test_bootstrap_success_without_a_launcher_stops_before_setup(self):
        done, calls = self.run_installer("param([string]$HomePath)\n")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, [])
        self.assertIn("odicto.cmd is missing.", done.stdout)
        self.assertNotIn("Odicto is installed.", done.stdout)

    def test_failed_setup_keeps_the_installed_state(self):
        self.managed_links()
        self.fake_odicto(failing="setup")
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, ["setup"])
        self.assertIn("Odicto is installed. Continue in Setup.", done.stdout)
        self.assertIn("Odicto Setup could not start.", done.stdout)
        self.assertNotIn("Odicto is ready.", done.stdout)
        self.assertNotIn("double-click Install-Odicto.cmd again", done.stdout)

    def test_failed_setup_points_to_the_working_start_menu_shortcut(self):
        self.managed_links()
        self.fake_odicto(failing="setup")
        done, _ = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertIn("To reopen Setup, choose Odicto Setup in the Start Menu.", done.stdout)
        self.assertNotIn("run this line in PowerShell", done.stdout)

    def test_failed_setup_without_a_shortcut_prints_a_usable_resume_command(self):
        self.local = self.root / "O'Brien $test"
        self.bin = self.local / "Odicto" / "bin"
        self.fake_odicto(failing="setup")
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, ["setup"])
        command = next(line.strip() for line in done.stdout.splitlines() if line.startswith("  & '"))
        self.fake_odicto()
        (self.bin / "odicto.cmd").write_bytes(self.fake.read_bytes())
        _powershell("& ([scriptblock]::Create($env:T_RESUME)); exit $LASTEXITCODE",
                    T_RESUME=command, T_CALLS=str(self.calls))
        self.assertEqual(self.calls.read_text(encoding="ascii").split(), ["setup", "setup"])

    def test_resume_avoids_shortcut_with_the_wrong_arguments(self):
        link = self.menu / "Odicto" / "Odicto Setup.lnk"
        self.managed_links((link, self.bin / "odicto.cmd", "start"))
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, ["setup"])
        self.assertIn("To reopen Setup, run this line in PowerShell.", done.stdout)
        self.assertNotIn("choose Odicto Setup in the Start Menu", done.stdout)

    def test_resume_avoids_shortcut_to_another_program(self):
        link = self.menu / "Odicto" / "Odicto Setup.lnk"
        other = self.root / "unrelated.exe"
        self.managed_links((link, other, "setup"))
        before = link.read_bytes()
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, ["setup"])
        self.assertIn("To reopen Setup, run this line in PowerShell.", done.stdout)
        self.assertEqual(link.read_bytes(), before)

    def test_a_repair_with_missing_setup_shortcut_can_still_open_setup(self):
        self.managed_links()
        (self.menu / "Odicto" / "Odicto Setup.lnk").unlink()
        self.bin.mkdir(parents=True)
        (self.bin / "odicto.cmd").write_bytes(self.fake.read_bytes())
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 1)
        self.assertEqual(calls, ["setup"])
        self.assertIn("Some Odicto Start Menu items are missing", done.stdout)
        self.assertIn("To reopen Setup, run this line in PowerShell.", done.stdout)
        self.assertNotIn("Odicto Setup could not start.", done.stdout)

    def test_closed_setup_does_not_imply_dictation_has_started(self):
        self.managed_links()
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, ["setup"])
        self.assertNotIn("Odicto is running", done.stdout)
        self.assertNotIn("Try it now", done.stdout)

    def test_success_always_prints_how_to_reopen_setup(self):
        self.managed_links()
        done, _ = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("To reopen Setup, choose Odicto Setup in the Start Menu.", done.stdout)

    def test_fresh_install_creates_no_start_at_sign_in_entry(self):
        self.managed_links()
        done, calls = self.run_installer()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(calls, ["setup"])
        self.assertFalse((self.menu / "Startup").exists())
        self.assertFalse((self.local / "Odicto" / "autostart.json").exists())

    def test_real_bootstrap_payload_parses(self):
        installer = self.folder / "Install-Odicto.cmd"
        installer.write_bytes(builder.build((DISTRIBUTION / "bootstrap.ps1").read_text(encoding="utf-8")))
        _powershell("$t = [IO.File]::ReadAllText($env:T_FILE); $m = '#' + 'ODICTO-POWERSHELL'; $e = $null;"
                    "[void][Management.Automation.Language.Parser]::ParseInput($t.Substring($t.IndexOf($m)), [ref]$null, [ref]$e);"
                    "if ($e.Count) { $e | ForEach-Object { $_.Message }; exit 1 }", T_FILE=str(installer))


@unittest.skipUnless(WINDOWS, "Windows Start Menu shortcuts")
class TestWindowsStartMenuShortcuts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name).resolve()
        self.manager = dist.Manager(root / "Odicto home 100%")
        (self.manager.home / "bin").mkdir(parents=True)
        self.launcher = self.manager.home / "bin" / "odicto.cmd"
        self.launcher.write_text("@exit /b 0\r\n", encoding="ascii")
        self.programs = root / "Programs"
        self.folder = self.programs / "Odicto"

    def read(self):
        """All three shortcuts, read with one PowerShell process."""
        done = _powershell("$s = New-Object -ComObject WScript.Shell; $o = @{};"
                           "foreach ($n in $env:T_NAMES.Split([char]10)) {"
                           "$l = $s.CreateShortcut((Join-Path $env:T_DIR ($n + '.lnk')));"
                           "$o[$n] = @{target=$l.TargetPath; arguments=$l.Arguments; directory=$l.WorkingDirectory;"
                           "style=$l.WindowStyle; icon=$l.IconLocation} }; $o | ConvertTo-Json -Compress",
                           T_DIR=str(self.folder), T_NAMES="\n".join(name for name, _, _ in dist.SHORTCUTS))
        return json.loads(done.stdout)

    def with_release_icon(self):
        release = self.manager.home / "releases" / "fixture"
        (release / "assets").mkdir(parents=True)
        (release / "assets" / "odicto.ico").write_bytes(b"release icon")
        for name, value in (("active", {"directory": "fixture"}), ("release_path", release)):
            patcher = patch.object(self.manager, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_creates_three_shortcuts_that_run_the_stable_command(self):
        lines = self.manager.install_shortcuts(self.programs)
        self.assertEqual(lines, ["Start Menu: Odicto", "Start Menu: Odicto Setup", "Start Menu: Stop Odicto"])
        links = self.read()
        for name, command, _ in dist.SHORTCUTS:
            with self.subTest(name=name):
                link = links[name]
                del link["icon"]
                self.assertEqual(link, {"target": str(self.launcher), "arguments": command,
                                        "directory": str(self.manager.home), "style": 7})

    def test_second_run_refreshes_the_same_shortcuts(self):
        self.manager.install_shortcuts(self.programs)
        lines = self.manager.install_shortcuts(self.programs)
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line.startswith("Start Menu: ") for line in lines))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()),
                         ["Odicto Setup.lnk", "Odicto.lnk", "Stop Odicto.lnk"])

    def test_an_update_changes_only_the_command_of_the_odicto_item(self):
        # Every other property, item and command may be the person's own.
        self.assertEqual(self.manager.install_shortcuts(self.programs, refresh=True), [])
        self.assertFalse(self.programs.exists())
        icon = f"{self.programs.parent / 'mine.ico'},0"
        _make_links((self.folder / "Odicto.lnk", self.launcher, "start", icon),
                    (self.folder / "Odicto Setup.lnk", self.launcher, "setup --mine"))
        self.assertEqual(self.manager.install_shortcuts(self.programs, refresh=True), ["Start Menu: Odicto"])
        links = self.read()
        self.assertEqual((links["Odicto"]["arguments"], links["Odicto"]["icon"]), ("open", icon))
        self.assertEqual(links["Odicto Setup"]["arguments"], "setup --mine")
        self.assertFalse((self.folder / "Stop Odicto.lnk").exists())
        _make_links((self.folder / "Odicto.lnk", self.launcher, "start --mine"))
        self.assertEqual(self.manager.install_shortcuts(self.programs, refresh=True), [])
        self.assertEqual(self.read()["Odicto"]["arguments"], "start --mine")

    def test_a_shortcut_that_runs_another_program_is_kept(self):
        other = self.programs.parent / "source checkout" / "start_dictation.bat"
        other.parent.mkdir()
        other.write_text("@exit /b 0\r\n", encoding="ascii")
        _make_links((self.folder / "Odicto.lnk", other))
        lines = self.manager.install_shortcuts(self.programs)
        self.assertEqual(lines[0], "Kept Odicto (it runs another program)")
        links = self.read()
        self.assertEqual(links["Odicto"]["target"], str(other))
        self.assertEqual(links["Stop Odicto"]["target"], str(self.launcher))

    def test_icon_is_copied_into_the_home_and_used(self):
        self.with_release_icon()
        self.manager.install_shortcuts(self.programs)
        icon = self.manager.home / "odicto.ico"
        self.assertEqual(icon.read_bytes(), b"release icon")
        self.assertEqual(self.read()["Odicto"]["icon"], str(icon) + ",0")

    def test_an_icon_file_odicto_did_not_write_is_kept_and_not_used(self):
        self.with_release_icon()
        icon = self.manager.home / "odicto.ico"
        icon.write_bytes(b"the user's own file")
        self.manager.install_shortcuts(self.programs)
        self.assertEqual(icon.read_bytes(), b"the user's own file")
        self.assertNotIn("odicto.ico", self.read()["Odicto"]["icon"])

    def test_missing_launcher_creates_nothing(self):
        self.launcher.unlink()
        with self.assertRaises(dist.DistributionError):
            self.manager.install_shortcuts(self.programs)
        self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
