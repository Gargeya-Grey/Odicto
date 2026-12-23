"""The settings file and the AI prompt file: what a person wrote keeps its meaning, and no byte of it stops Odicto."""
import contextlib
import importlib.util
import io
import os
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dotenv import dotenv_values

import config
import settings_file
import setup_web
from tests.test_shortcuts import SetupServer

EXAMPLE = dotenv_values(setup_web.ENV_EXAMPLE_PATH)
OUTSIDE = {"FROM_THE_COMPUTER": "outside value"}


def used(text: str) -> dict:
    """What a start on this computer takes from a file, by python-dotenv itself. A blank line counts as no line."""
    with mock.patch.dict(os.environ, OUTSIDE, clear=True):
        found = dotenv_values(stream=io.StringIO(text))
    return {name: value for name, value in found.items() if value and value.strip()}


def loaded(text: str) -> dict:
    """What Odicto takes from the file on this computer. Windows writes every name in capitals."""
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, OUTSIDE, clear=True):
        file = Path(folder, ".env")
        file.write_bytes(text.encode("utf-8"))
        settings_file.load(file)
        return {name.upper(): value for name, value in os.environ.items() if value.strip()}


def save(text: str, changes: dict) -> str:
    """The file after a Save in Setup, which holds the file's values in its own environment."""
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, OUTSIDE, clear=True):
        file = Path(folder, ".env")
        file.write_bytes(text.encode("utf-8"))
        settings_file.load(file)
        with mock.patch.object(setup_web, "ENV_PATH", str(file)):
            setup_web.merge_env(changes)
        return file.read_text(encoding="utf-8")


def started_in(folder: Path):
    """A private copy of config that reads the files of ``folder``, as a start does."""
    spec = importlib.util.spec_from_file_location("_config_of_a_folder", config.__file__)
    module = importlib.util.module_from_spec(spec)
    clean = {name: value for name, value in os.environ.items() if name not in config.ENV_DEFAULTS}
    with mock.patch.dict(os.environ, clean, clear=True), mock.patch("paths.DATA_ROOT", folder), \
            contextlib.redirect_stdout(io.StringIO()) as said:
        spec.loader.exec_module(module)
        module.Config.validate()
    module.said = said.getvalue()
    return module


class TestASaveLeavesTheRest(unittest.TestCase):
    """Setup writes the file again on every Save. A setting that was not changed means the same afterwards."""

    def assert_kept(self, before: str) -> str:
        self.assertEqual(loaded(before), {name.upper(): value for name, value in {**OUTSIDE, **used(before)}.items()})
        after = save(before, {"THEME_COLOR": "ocean"})
        old, new = used(before), used(after)
        self.assertEqual(new.pop("THEME_COLOR"), "ocean")
        old.pop("THEME_COLOR", None)
        self.assertEqual({name: new.get(name) for name in old}, old)
        for name in new.keys() - old.keys():
            self.assertEqual(new[name], EXAMPLE[name], name)
        self.assertEqual(save(after, {"THEME_COLOR": "ocean"}), after, "a second Save changes nothing")
        return after

    def test_what_a_person_can_write_by_hand(self):
        for name, text in {
                "a prompt over several lines": 'SYSTEM_PROMPT="Rule one.\nGROQ_API_KEY=not a key\nBe kind"\nGROQ_API_KEY=gk\n',
                "words over several lines": "GEMINI_TRANSCRIBE_VOCABULARY='Odicto\n\n  Gargeya # x\nüber'\nLLM_NUM_CTX=4096",
                "a note after a value": "GROQ_API_KEY=gk  # from the console\nLIVE_HOTKEY=f4 # mine\n",
                "a value with a hash": 'AUDIO_INPUT_DEVICE="Mic #1"\nLLM_API_BASE=http://pc/#v1\n',
                "export and spaces": "  export GROQ_API_KEY = gk\r\n\r\nexport\tMY_KEY='a b'\r\n",
                "a value from a line above": "MY_KEY=gk\nGROQ_API_KEY=${MY_KEY}\nB=${GROQ_API_KEY}!\nA=${B}\n",
                "a value from a line below": "GROQ_API_KEY=x${MY_KEY}\nMY_KEY=gk\n",
                "a value from the computer": "GROQ_API_KEY=${FROM_THE_COMPUTER}\nOTHER=${MISSING:-standard}\n",
                "a name that the computer has too": "FROM_THE_COMPUTER=mine\nMY_KEY=${FROM_THE_COMPUTER}\n",
                "a name twice": "MY_KEY=1\nGROQ_STT_MODEL=${MY_KEY}\nMY_KEY=2\n",
                "a name in quotes": "'my key'=1\nMY_KEY=2\n'a b'=${MY_KEY}\n",
                "a name in quotes with a value that moves": "GROQ_API_KEY=1\n'a b'=${GROQ_API_KEY}\nGROQ_API_KEY=2\n",
                "a mark at the start": "﻿GROQ_API_KEY=gk\nHOTKEY=ctrl+f4\n",
                "nothing": ""}.items():
            with self.subTest(name):
                self.assert_kept(text)

    def test_a_value_from_the_computer_is_never_written_down(self):
        self.assertNotIn("outside value", self.assert_kept("GROQ_API_KEY=${FROM_THE_COMPUTER}\n"))

    def test_a_line_that_odicto_cannot_read_stays_and_harms_no_other(self):
        for text, lines in (
                ('GEMINI_TRANSCRIBE_VOCABULARY="Rule one\nMY_KEY=1\nRule two\nHOTKEY=ctrl+f4\n',
                 ('GEMINI_TRANSCRIBE_VOCABULARY="Rule one', "Rule two")),
                ("my key is gk\nHELLO\nHOTKEY=ctrl+f4\n", ("my key is gk", "HELLO")),
                ("SYSTEM_PROMPT='Do\nit\n", ("SYSTEM_PROMPT='Do", "it")),
                # Odicto reads this one. It is a line of the words, and no mark.
                ("GEMINI_TRANSCRIBE_VOCABULARY='one\n#? two\nthree'\n", ("two",))):
            with self.subTest(text):
                after = self.assert_kept(text)
                after = save(after, {"AUDIO_INPUT_DEVICE": 'Mic "#1"'})
                self.assertEqual(used(after)["AUDIO_INPUT_DEVICE"], 'Mic "#1"')
                self.assertEqual([line[3:] for line in after.splitlines() if line.startswith("#? ")], list(lines))

    def test_random_files(self):
        chance = random.Random(20261222)
        names = ("GROQ_API_KEY", "GEMINI_TRANSCRIBE_VOCABULARY", "SYSTEM_PROMPT", "AUDIO_INPUT_DEVICE", "LLM_MODEL",
                 "OPENROUTER_MODEL", "GROQ_STT_MODEL", "LIVE_HOTKEY", "MY_KEY", "OTHER")

        def text() -> str:
            parts = ("a", "Zz", " ", " #", "#", '"', "'", "\\", "\n", "\n\n", "=", "$", "{", "}", "é", "हि", "\t", " ",
                     "\\n", *(f"${{{name}}}" for name in (*names, "FROM_THE_COMPUTER", "MISSING:-b c")))
            return "".join(chance.choice(parts) for _ in range(chance.randrange(6)))

        def line() -> str:
            name, value = chance.choice((*names, "THEME_COLOR")), text()
            return chance.choice((f"{name}={value}", f'{name}="{value}"', f"{name}='{value}'", f" export {name} = {value}",
                                  f'{name}="{value}" # note', f"'{name}'={value}", f"# {value}", value, "")) + "\n"

        for number in range(250):
            before = "".join(line() for _ in range(chance.randrange(1, 9)))
            with self.subTest(number=number, file=before):
                self.assert_kept(before)


class TestALineReadsBack(unittest.TestCase):
    """The page takes any text. The line that Setup writes for it gives exactly that text back."""

    def test_random_texts(self):
        chance = random.Random(1)
        parts = ("a", " ", "#", '"', "'", "\\", "\n", "\r", "\r\n", "$", "${", "}", "${HOME}", ":-", "=", "é", "हि", "\t", "\x0b",
                 " ", "\\n", "export ", "HOTKEY=f4\n")
        for _ in range(20000):
            value = "".join(chance.choice(parts) for _ in range(chance.randrange(9)))
            line = settings_file.assignment("MY_KEY", value)
            self.assertEqual(dotenv_values(stream=io.StringIO(line + "\nNEXT=1\n")), {"MY_KEY": value, "NEXT": "1"}, line)
            self.assertNotRegex(line, r"[\r\n]")

    def test_a_simple_text_stays_simple(self):
        for value in ("", "gk", "http://localhost:11434/v1", "ctrl+grave", "English, Hindi", "C#", "50%"):
            self.assertEqual(settings_file.assignment("MY_KEY", value), f"MY_KEY={value}")

    def test_the_microphone_of_a_save_is_the_one_that_was_chosen(self):
        server = SetupServer(self)
        for name in ("Mic #1", 'Desk "left" mic', "Line In (${x})"):
            server.post("/save", {"AUDIO_INPUT_DEVICE": name})
            self.assertEqual(used(server.env.read_text(encoding="utf-8"))["AUDIO_INPUT_DEVICE"], name)


class TestAnyEncoding(unittest.TestCase):
    """Notepad and PowerShell write other encodings, and a crash can leave NUL bytes. None of them stops anything."""

    SETTINGS = {
        "an old note": (b"# f\xfcr mich\nHOTKEY=ctrl+f4\n", {"HOTKEY": "ctrl+f4"}),
        "an old value": ("GEMINI_TRANSCRIBE_VOCABULARY=Müller\n".encode("cp1252"), {"GEMINI_TRANSCRIBE_VOCABULARY": "Müller"}),
        "one old line": ("GEMINI_TRANSCRIBE_VOCABULARY=हिन्दी\n".encode() + "AUDIO_INPUT_DEVICE=Müller\r\n".encode("cp1252"),
                         {"GEMINI_TRANSCRIBE_VOCABULARY": "हिन्दी", "AUDIO_INPUT_DEVICE": "Müller"}),
        "PowerShell": ("HOTKEY=ctrl+f4\r\nGEMINI_TRANSCRIBE_VOCABULARY=हिन्दी\r\n".encode("utf-16"),
                       {"HOTKEY": "ctrl+f4", "GEMINI_TRANSCRIBE_VOCABULARY": "हिन्दी"}),
        "PowerShell without a mark": ("HOTKEY=ctrl+f4\r\nLIVE_HOTKEY=f4\r\n".encode("utf-16-le"),
                                      {"HOTKEY": "ctrl+f4", "LIVE_HOTKEY": "f4"}),
        "a mark": ("HOTKEY=ctrl+f4\n".encode("utf-8-sig"), {"HOTKEY": "ctrl+f4"}),
        "a NUL": (b"HOTKEY=ctrl+f4\nX=a\x00b\nLIVE_HOTKEY=f4\n", {"HOTKEY": "ctrl+f4", "LIVE_HOTKEY": "f4"}),
        "a NUL in a name": (b"HOT\x00KEY=ctrl+f4\n", {"HOTKEY": "ctrl+f4"}),
        "only NULs": (b"\x00" * 4096, {}),
        "a name that no computer takes": (b"'a=b'=1\nHOTKEY=ctrl+f4\n", {"HOTKEY": "ctrl+f4"}),
    }
    PROMPTS = {"old": ("Für mich".encode("cp1252"), "Für mich"), "PowerShell": ("Für हिन्दी\r\nzwei".encode("utf-16"), "Für हिन्दी\nzwei"),
               "a NUL": (b"a\x00b", "ab"), "a mark": ("Rule one".encode("utf-8-sig"), "Rule one")}

    def test_settings(self):
        for name, (raw, expected) in self.SETTINGS.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                Path(folder, ".env").write_bytes(raw)
                loaded = started_in(Path(folder)).Config
                self.assertEqual({key: getattr(loaded, key) for key in expected}, expected)
                server = SetupServer(self)
                server.env.write_bytes(raw)
                for key, value in expected.items():
                    self.assertIn(value, setup_web._page())
                self.assertTrue(server.post("/save", {"THEME_COLOR": "ocean"})[1]["saved"])
                saved = used(server.env.read_text(encoding="utf-8"))
                self.assertEqual({key: saved[key] for key in expected}, expected)

    def test_the_ai_prompt(self):
        for name, (raw, expected) in self.PROMPTS.items():
            for file, settings in (("prompt.txt", ""), ("my.txt", "SYSTEM_PROMPT_FILE=my.txt\n")):
                with self.subTest(name, file=file), tempfile.TemporaryDirectory() as folder:
                    Path(folder, file).write_bytes(raw)
                    Path(folder, ".env").write_text(settings, encoding="utf-8")
                    self.assertEqual(started_in(Path(folder)).Config.effective_system_prompt(), expected)

    def test_a_folder_in_the_place_of_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in (".env", "prompt.txt"):
                Path(folder, name).mkdir()
            self.assertEqual(started_in(Path(folder)).Config.prompt_source_label(), "prompt.txt.example")

    def test_a_value_that_windows_refuses_is_left_out(self):
        class Windows(dict):
            def __setitem__(self, name, value):
                if len(value) > 32767:
                    raise ValueError("the environment variable is longer than 32767 characters")
                super().__setitem__(name, value)

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(settings_file.os, "environ", Windows()) as computer:
            Path(folder, ".env").write_text(f"POLISH_PROMPT_ENCODED={'x' * 32768}\nHOTKEY=f4\n", encoding="utf-8")
            settings_file.load(Path(folder, ".env"))
            self.assertEqual(computer, {"HOTKEY": "f4"})


class TestThePromptInTheSettingsFile(unittest.TestCase):
    """Older files hold the AI prompt, or name another file for it. Odicto says that the next Save moves it."""

    PROMPT = "Rule one.\nBe kind"
    OLD = {'SYSTEM_PROMPT="Rule one.\nBe kind"\nHUD_SIZE=1.3x\n': ".env (SYSTEM_PROMPT)",
           "SYSTEM_PROMPT_FILE=my.txt\nHUD_SIZE=1.3x\n": ".env (SYSTEM_PROMPT_FILE=my.txt)"}

    def server(self, settings: str) -> SetupServer:
        server = SetupServer(self, settings)
        server.env.with_name("my.txt").write_text(self.PROMPT, encoding="utf-8")
        return server

    def prompt_shown(self) -> str:
        return re.search(r'id="SYSTEM_PROMPT"[^>]*>(.*?)</textarea>', setup_web._page(), re.S).group(1)

    def test_a_save_of_something_else_moves_it(self):
        for settings in self.OLD:
            with self.subTest(settings):
                server = self.server(settings)
                self.assertEqual(self.prompt_shown(), self.PROMPT)
                self.assertTrue(server.post("/save", {"HUD_SIZE": "1.5x"})[1]["saved"])
                self.assertEqual(server.prompt.read_text(encoding="utf-8").strip(), self.PROMPT)
                saved = used(server.env.read_text(encoding="utf-8"))
                self.assertEqual((saved.get("SYSTEM_PROMPT"), saved["SYSTEM_PROMPT_FILE"]), (None, "prompt.txt"))
                self.assertEqual(self.prompt_shown(), self.PROMPT)

    def test_the_start_tells_so(self):
        for settings, source in self.OLD.items():
            with self.subTest(settings), tempfile.TemporaryDirectory() as folder:
                Path(folder, ".env").write_text(settings, encoding="utf-8")
                Path(folder, "my.txt").write_text(self.PROMPT, encoding="utf-8")
                module = started_in(Path(folder))
                self.assertEqual(module.Config.effective_system_prompt(), self.PROMPT)
                self.assertIn(f"The AI prompt comes from {source}. The next Save in Setup moves it to prompt.txt.",
                              module.said)

    def test_after_restore_default_the_page_shows_the_standard_one(self):
        for settings in self.OLD:
            for path, fields in (("/save", {"SYSTEM_PROMPT": config.DEFAULT_SYSTEM_PROMPT}), ("/reset", {})):
                with self.subTest(settings, path=path):
                    server = self.server(settings)
                    self.assertEqual(self.prompt_shown(), self.PROMPT)
                    server.post(path, fields)
                    self.assertIn("You are the user", self.prompt_shown())
                    self.assertFalse(server.prompt.exists())

    def test_the_standard_prompt_is_not_a_prompt_of_their_own(self):
        server = SetupServer(self, settings_file.assignment("SYSTEM_PROMPT", config.DEFAULT_SYSTEM_PROMPT) + "\n")
        server.post("/save", {"HUD_SIZE": "1.5x"})
        self.assertFalse(server.prompt.exists())


class TestALineWithoutEffectIsNamed(unittest.TestCase):
    def test_the_log_names_it(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, ".env").write_text('HOTKEY=ctrl+f4\n\n\nLIVE_HOTKEY="f4\nHELLO\nAI_HOTKEY=\n', encoding="utf-8")
            said = started_in(Path(folder)).said
        self.assertEqual(re.findall(r"Line (\d+) of \.env cannot be read", said), ["4", "5"])


if __name__ == "__main__":
    unittest.main()
