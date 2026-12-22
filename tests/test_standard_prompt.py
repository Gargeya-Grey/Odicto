"""A Save must not turn the standard AI prompt into a private copy that never changes again."""

from __future__ import annotations

import hashlib
import io
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import config  # noqa: E402
import setup_web  # noqa: E402
from config import DEFAULT_SYSTEM_PROMPT, Config  # noqa: E402

OLD_STANDARD = "You are the assistant Odicto shipped with last year.\nReply briefly."


class TestTheStandardPrompt(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.live = Path(directory.name, "prompt.txt")
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (config, setup_web):
            stack.enter_context(patch.object(module, "prompt_live_path", return_value=str(self.live)))
        stack.enter_context(patch.object(Config, "SYSTEM_PROMPT_FILE", "prompt.txt"))
        stack.enter_context(patch.object(Config, "SYSTEM_PROMPT", ""))
        stack.enter_context(patch.object(
            config, "_OLDER_PROMPT_HASHES", {hashlib.sha256(OLD_STANDARD.encode()).hexdigest()}))

    def saved_as(self, text):
        self.assertEqual(setup_web.apply_prompt_save(text), "")
        return self.live.read_bytes() if self.live.exists() else None

    def test_the_line_ends_of_a_form_do_not_make_it_private(self):  # bug 57
        self.assertIsNone(self.saved_as(DEFAULT_SYSTEM_PROMPT.replace("\n", "\r\n") + "\r\n"))

    def test_a_private_copy_of_a_standard_prompt_is_removed_by_the_next_save(self):
        for standard in (DEFAULT_SYSTEM_PROMPT, OLD_STANDARD):
            with self.subTest(standard=standard[:30]):
                self.live.write_text(standard + "\n", encoding="utf-8")
                self.assertIsNone(self.saved_as(standard))

    def test_a_private_copy_of_an_old_standard_prompt_is_not_used(self):
        self.live.write_bytes(OLD_STANDARD.replace("\n", "\r\n").encode() + b"\r\n")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(Config.effective_system_prompt(), DEFAULT_SYSTEM_PROMPT.strip())
            self.assertEqual(Config.prompt_source_label(), "prompt.txt.example")

    def test_a_new_standard_prompt_keeps_the_old_one_known(self):
        # When this fails: add the hash below to config._OLDER_PROMPT_HASHES, then put the new one here.
        self.assertEqual(hashlib.sha256(DEFAULT_SYSTEM_PROMPT.strip().encode()).hexdigest(),
                         "535c36913f86af0ad4f994e738a98193aa4c76e4a395d36df5027fffea82d874")

    def test_a_prompt_the_user_changed_stays(self):
        mine = DEFAULT_SYSTEM_PROMPT + "\nAlways answer in French."
        self.assertEqual(self.saved_as(mine.replace("\n", "\r\n")), (mine.strip() + "\n").encode())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(Config.effective_system_prompt(), mine.strip())
            self.assertEqual(Config.prompt_source_label(), "prompt.txt")


if __name__ == "__main__":
    unittest.main()
