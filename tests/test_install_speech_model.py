"""The installed launcher must be ready for Setup before it touches speech model files."""
import contextlib
import io
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import test_managed_distribution as fixtures

dist = fixtures.dist


class TestInstallOpensPathToSetup(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.TestManagedDistribution(
            methodName="test_new_install_creates_settings_once_from_the_example")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.manager = self.fixture.manager

    def run_main(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(dist, "Manager", return_value=self.manager), \
                patch.object(self.manager, "install_launchers") as launchers, \
                patch.object(self.manager, "expose_command", return_value=Path("odicto")), \
                patch.object(self.manager, "install_shortcuts", return_value=[]), \
                patch.object(dist.subprocess, "run", side_effect=AssertionError("unexpected child")) as run, \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = dist.main(["--home", str(self.manager.home), *arguments])
        self.assertEqual(run.call_count, 0, "Install must leave speech preparation to first start")
        self.assertEqual((code, errors.getvalue()), (0, ""))
        return output.getvalue(), launchers.call_count

    def test_clean_install_exposes_setup_without_waiting_for_the_speech_model(self):
        output, launcher_calls = self.run_main("install")
        record = self.manager.active()
        self.assertTrue((self.manager.data / ".env").is_file())
        self.assertTrue((self.manager.release_path(record) / ".odicto-ready.json").is_file())
        self.assertEqual(launcher_calls, 1)
        self.assertIn(f"Configure with: {dist.setup_command(self.manager.home)}", output)
        self.assertIn(f"Odicto {record['version']} is active.", output)
        self.assertNotIn("Getting the speech model", output)

    def test_repair_reuses_the_release_and_keeps_existing_settings(self):
        self.run_main("install")
        record = self.manager.active()
        settings = self.manager.data / ".env"
        settings.write_bytes(b"WHISPER_MODEL_SIZE=base\n")
        _, launcher_calls = self.run_main("install")
        self.assertEqual(launcher_calls, 1)
        self.assertEqual(self.manager.active(), record)
        self.assertEqual(settings.read_bytes(), b"WHISPER_MODEL_SIZE=base\n")

    def test_update_without_install_does_not_replace_the_launcher(self):
        self.run_main("install")
        _, launcher_calls = self.run_main("update")
        self.assertEqual(launcher_calls, 0)


if __name__ == "__main__":
    unittest.main()
