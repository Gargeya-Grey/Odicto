"""The two Windows command files for a user whose name has a letter outside ASCII.

Windows PowerShell 5.1 reads a script without a byte order mark in the old ANSI code page, and cmd.exe
reads a batch file in the console's code page. A path written as UTF-8 arrived as another path."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_managed_distribution import dist


class AccentedUser(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="odicto-command-files-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.user = self.root / "José"
        self.home = self.user / "AppData" / "Local" / "Odicto"
        self.bin = self.user / ".local" / "bin"
        self.addCleanup(patch.stopall)
        patch.object(dist.Path, "home", return_value=self.user).start()
        patch.object(dist, "_posix_host", return_value=False).start()

    def installed(self, private_uv: Path | None, *, path_uv: str = "", home: Path | None = None):
        """A manager whose launchers are written: with the private copy of private_uv, else with path_uv."""
        manager = dist.Manager(home or self.home)
        manager.initialize()
        with patch.dict(os.environ, {"ODICTO_BOOTSTRAP_UV": str(private_uv or ""), "UV": ""}), \
                patch.object(dist.shutil, "which", return_value=path_uv or None):
            manager.install_launchers()
        return manager

    def fake_uv(self) -> Path:
        source = self.root / "source" / dist.PRIVATE_UV_NAMES[0]
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b"stand-in")
        source.chmod(0o755)
        return source


class TestWhatIsWritten(AccentedUser):
    def test_powershell_finds_the_private_uv_from_its_own_folder(self):
        manager = self.installed(self.fake_uv())
        script = (manager.home / "bin" / "odicto.ps1").read_bytes()
        self.assertTrue(script.isascii(), script)
        self.assertIn(b"& (Join-Path $root 'tools\\uv\\uv", script)

    def test_a_uv_from_path_with_an_accent_is_written_so_powershell_reads_it(self):
        # An older install has no private uv, so the script has to hold the whole path.
        uv = str(self.user / "tools" / "uv.exe")
        manager = self.installed(None, path_uv=uv)
        script = (manager.home / "bin" / "odicto.ps1").read_bytes()
        self.assertTrue(script.startswith(b"\xef\xbb\xbf"), script[:20])
        self.assertIn(uv, script.decode("utf-8-sig"))

    def test_the_odicto_command_has_no_letter_outside_ascii(self):
        command = self.installed(self.fake_uv()).expose_command()
        self.assertEqual(command, self.bin / "odicto.cmd")
        self.assertEqual(command.read_bytes(),
                         b'@"%~dp0..\\..\\AppData\\Local\\Odicto\\bin\\odicto.cmd" %*\r\n')

    def test_the_command_an_earlier_release_wrote_is_replaced(self):
        manager = self.installed(self.fake_uv())
        self.bin.mkdir(parents=True)
        earlier = f'@"{manager.home / "bin" / "odicto.cmd"}" %*\r\n'.encode("utf-8")
        (self.bin / "odicto.cmd").write_bytes(earlier)
        manager.expose_command()
        self.assertEqual((self.bin / "odicto.cmd").read_bytes(),
                         b'@"%~dp0..\\..\\AppData\\Local\\Odicto\\bin\\odicto.cmd" %*\r\n')

    def test_a_command_of_someone_else_is_left_alone(self):
        manager = self.installed(self.fake_uv())
        self.bin.mkdir(parents=True)
        (self.bin / "odicto.cmd").write_bytes(b"@echo mine\r\n")
        with self.assertRaises(dist.DistributionError):
            manager.expose_command()
        self.assertEqual((self.bin / "odicto.cmd").read_bytes(), b"@echo mine\r\n")

    def test_no_command_is_written_when_it_could_not_be_read_right(self):
        manager = self.installed(self.fake_uv(), home=self.user / "Données" / "Odicto")
        with self.assertRaisesRegex(dist.DistributionError, "cannot read"):
            manager.expose_command()
        self.assertFalse((self.bin / "odicto.cmd").exists())


STAND_IN = r"""
using System;
using System.IO;
using System.Text;
public static class StandIn {
    public static void Main(string[] args) {
        File.WriteAllLines(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "args.txt"), args, Encoding.UTF8);
    }
}
"""


@unittest.skipUnless(sys.platform == "win32", "runs cmd.exe and Windows PowerShell")
class TestRunsFromAnAccentedFolder(AccentedUser):
    def build_stand_in(self) -> Path:
        """A uv.exe that only writes down what it was started with."""
        source, binary = self.root / "standin.cs", self.root / "source" / "uv.exe"
        source.write_text(STAND_IN, encoding="utf-8")
        binary.parent.mkdir()
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                        "Add-Type -TypeDefinition (Get-Content -Raw -LiteralPath $env:SOURCE) "
                        "-OutputAssembly $env:BINARY -OutputType ConsoleApplication"],
                       env={**os.environ, "SOURCE": str(source), "BINARY": str(binary)},
                       check=True, capture_output=True, timeout=120)
        return binary

    def test_both_files_start_uv_with_the_launcher_of_this_home(self):
        manager = self.installed(self.build_stand_in())
        command = manager.expose_command()
        heard = manager.home / "tools" / "uv" / "args.txt"
        expected = ["run", "--managed-python", "--python", "3.12", "--no-project", "--no-config",
                    str(manager.home / "launcher.py"), "version"]
        powershell = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      str(manager.home / "bin" / "odicto.ps1"), "version"]
        for invocation in (["cmd.exe", "/d", "/c", str(command), "version"], powershell):
            with self.subTest(invocation=invocation[0]):
                heard.unlink(missing_ok=True)
                done = subprocess.run(invocation, capture_output=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(heard.read_text(encoding="utf-8-sig").splitlines(), expected)


if __name__ == "__main__":
    unittest.main()
