import importlib.util
import io
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

import config
import odicto
import setup_web
import shortcuts
from tests.test_polish_upgrade import private_config


_CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "config.py")


def _reload_with(env: dict):
    """Load a PRIVATE copy of config.py under patched env vars.

    The shared sys.modules['config'] and its Config class are never replaced.
    """
    spec = importlib.util.spec_from_file_location("_config_private_copy", _CONFIG_PATH)
    module = importlib.util.module_from_spec(spec)
    # Skip .env so the developer's real file cannot override the patched values.
    with mock.patch.dict(os.environ, env), mock.patch("settings_file.load"), redirect_stdout(io.StringIO()):
        spec.loader.exec_module(module)
    return module


class TestConfigValidation(unittest.TestCase):
    def test_bad_int_names_key_and_falls_back(self) -> None:
        cfg = _reload_with({"MIN_HOLD_MS": "abc"})
        self.assertEqual(cfg.Config.MIN_HOLD_MS, 80)
        self.assertTrue(any("MIN_HOLD_MS" in w and "abc" in w for w in cfg.Config.CONFIG_WARNINGS))
        self.assertIs(cfg.Config.CONFIG_WARNINGS, cfg.CONFIG_WARNINGS)

    def test_bad_float_names_key_and_falls_back(self) -> None:
        cfg = _reload_with({"STT_DEADLINE_SECONDS": "soon"})
        self.assertEqual(cfg.Config.STT_DEADLINE_SECONDS, 20.0)
        self.assertTrue(any("STT_DEADLINE_SECONDS" in w for w in cfg.CONFIG_WARNINGS))

    def test_out_of_range_is_clamped_with_warning(self) -> None:
        cfg = _reload_with({"MAX_RECORDING_SECONDS": "99999", "LLM_DEADLINE_SECONDS": "0.5",
                            "PASTE_DELAY_SECONDS": "0"})
        self.assertEqual(cfg.Config.MAX_RECORDING_SECONDS, 7200)
        self.assertEqual(cfg.Config.LLM_DEADLINE_SECONDS, 3.0)
        self.assertEqual(cfg.Config.PASTE_DELAY_SECONDS, 0.15)
        for key in ("MAX_RECORDING_SECONDS", "LLM_DEADLINE_SECONDS", "PASTE_DELAY_SECONDS"):
            self.assertTrue(any(key in w for w in cfg.CONFIG_WARNINGS), key)

    def test_gemini_speech_defaults_are_transcribe_1(self) -> None:
        self.assertEqual(config.ENV_DEFAULTS["GEMINI_TRANSCRIBE_MODEL"], "gemini-transcribe-1")
        self.assertEqual(config.ENV_DEFAULTS["GEMINI_TRANSCRIBE_LIVE_MODEL"], "gemini-transcribe-live-1")
        with mock.patch.dict(os.environ):  # the real .env may already be in os.environ
            os.environ.pop("GEMINI_TRANSCRIBE_MODEL", None)
            os.environ.pop("GEMINI_TRANSCRIBE_LIVE_MODEL", None)
            unset = _reload_with({})
        self.assertEqual(unset.Config.GEMINI_TRANSCRIBE_MODEL, "gemini-transcribe-1")
        self.assertEqual(unset.Config.GEMINI_TRANSCRIBE_LIVE_MODEL, "gemini-transcribe-live-1")

    def test_a_saved_retired_gemini_speech_model_is_read_as_its_successor(self) -> None:
        cfg = _reload_with({"GEMINI_TRANSCRIBE_MODEL": "gemini-3.5-transcribe",
                            "GEMINI_TRANSCRIBE_LIVE_MODEL": " Gemini-3.5-Transcribe-Live "})
        self.assertEqual(cfg.Config.GEMINI_TRANSCRIBE_MODEL, "gemini-transcribe-1")
        self.assertEqual(cfg.Config.GEMINI_TRANSCRIBE_LIVE_MODEL, "gemini-transcribe-live-1")
        self.assertEqual(cfg.Config.stt_model_label("gemini"), "gemini-transcribe-1")

    def test_another_gemini_speech_model_is_kept(self) -> None:
        cfg = _reload_with({"GEMINI_TRANSCRIBE_MODEL": "gemini-transcribe-2-preview"})
        self.assertEqual(cfg.Config.GEMINI_TRANSCRIBE_MODEL, "gemini-transcribe-2-preview")

    def test_gemini_keeps_every_word_unless_smart_is_saved(self) -> None:
        # Smart rewrites: it drops words, and it follows spoken commands such as "delete that sentence".
        for saved, expected in (("", "verbatim"), ("verbatim", "verbatim"), ("off", "verbatim"),
                                ("smrt", "verbatim"), ("Smart", "smart"), ("true", "smart")):
            with self.subTest(saved=saved):
                self.assertEqual(_reload_with({"GEMINI_TRANSCRIBE_MODE": saved}).Config.gemini_transcribe_mode(), expected)

    def test_defaults(self) -> None:
        d = config.ENV_DEFAULTS
        self.assertEqual(d["PASTE_DELAY_SECONDS"], "1.0")
        self.assertEqual(d["MAX_RECORDING_SECONDS"], "600")
        self.assertEqual(d["STT_DEADLINE_SECONDS"], "20")
        self.assertEqual(d["LLM_DEADLINE_SECONDS"], "30")
        self.assertEqual(d["CANCEL_HOTKEY"], "esc")
        self.assertEqual(d["LOG_TRANSCRIPTS"], "false")
        self.assertEqual(d["POLISH_MAX_CHARS"], "1200")

    def test_default_attributes_when_env_unset(self) -> None:
        cfg = _reload_with({
            "PASTE_DELAY_SECONDS": "1.0", "MAX_RECORDING_SECONDS": "600",
            "STT_DEADLINE_SECONDS": "20", "LLM_DEADLINE_SECONDS": "30",
            "CANCEL_HOTKEY": " ESC ", "LOG_TRANSCRIPTS": "false", "POLISH_MAX_CHARS": "1200",
        })
        C = cfg.Config
        self.assertEqual(C.PASTE_DELAY_SECONDS, 1.0)
        self.assertEqual(C.MAX_RECORDING_SECONDS, 600)
        self.assertEqual(C.STT_DEADLINE_SECONDS, 20.0)
        self.assertEqual(C.LLM_DEADLINE_SECONDS, 30.0)
        self.assertEqual(C.CANCEL_HOTKEY, "esc")
        self.assertIs(C.LOG_TRANSCRIPTS, False)
        self.assertEqual(C.POLISH_MAX_CHARS, 1200)
        self.assertEqual(C.CONFIG_WARNINGS, [])

    def test_log_transcripts_parses_bool(self) -> None:
        self.assertIs(_reload_with({"LOG_TRANSCRIPTS": "true"}).Config.LOG_TRANSCRIPTS, True)
        self.assertIs(_reload_with({"LOG_TRANSCRIPTS": "no"}).Config.LOG_TRANSCRIPTS, False)

    def test_blank_cancel_hotkey_disables(self) -> None:
        self.assertEqual(_reload_with({"CANCEL_HOTKEY": ""}).Config.CANCEL_HOTKEY, "")


class TestEverySavedLineCanBeRead(unittest.TestCase):
    """Anything can stand in the settings file. No line of it stops the start, an update (which runs the same
    check with the person's file) or Setup, the only place where they can repair it."""

    WRONG = ("?!", "-1", "99999999999", "nan", "yes")
    BLANK_IS_OFF = {*shortcuts.FIELDS, "AI_MODIFIER"}

    def loaded(self, saved: dict):
        with redirect_stdout(io.StringIO()):
            return private_config(saved).Config

    def values(self, saved: dict) -> dict:
        return {name: value for name, value in vars(self.loaded(saved)).items()
                if name.isupper() and not name.startswith("_") and name != "CONFIG_WARNINGS"}

    def test_no_value_stops_the_start(self) -> None:
        for name in config.ENV_DEFAULTS:
            for value in self.WRONG:
                with self.subTest(f"{name}={value}"), redirect_stdout(io.StringIO()):
                    self.loaded({name: value}).validate()

    def test_a_blank_line_is_no_line_and_a_blank_shortcut_is_off(self) -> None:
        standard = self.values({})
        for name in config.ENV_DEFAULTS:
            with self.subTest(name):
                expected = dict(standard)
                if name in self.BLANK_IS_OFF:
                    expected[name] = type(standard[name])()
                self.assertEqual(self.values({name: " "}), expected)

    def test_a_word_that_odicto_does_not_know_is_named_and_gives_the_default(self) -> None:
        for name, default in (("META_REASONING_EFFORT", "low"), ("GEMINI_THINKING_LEVEL", "minimal"),
                              ("OPENROUTER_REASONING_EFFORT", "none"), ("OPENROUTER_PROVIDER_SORT", "latency"),
                              ("LLM_REASONING_EFFORT", "")):
            with self.subTest(name):
                loaded = self.loaded({name: "fastest"})
                self.assertEqual(getattr(loaded, name), default)
                self.assertEqual(len(loaded.CONFIG_WARNINGS), 1)
                self.assertIn(f"{name}='fastest'", loaded.CONFIG_WARNINGS[0])

    def test_a_yes_or_no_in_any_common_word(self) -> None:
        for name, standard in self.values({}).items():
            if not isinstance(standard, bool):
                continue
            for words, used in ((("true", "1", "yes", "on", "Y", "T"), True), (("false", "0", "no", "OFF", "n", "f"), False)):
                for word in words:
                    with self.subTest(f"{name}={word}"):
                        loaded = self.loaded({name: word})
                        self.assertEqual((getattr(loaded, name), loaded.CONFIG_WARNINGS), (used, []))
            with self.subTest(f"{name}=maybe"):
                loaded = self.loaded({name: "maybe"})
                self.assertFalse(getattr(loaded, name))
                self.assertEqual(loaded.CONFIG_WARNINGS, [f"{name}='maybe' is not true or false; using false"])

    def test_a_number_that_odicto_cannot_use_is_named_and_gives_the_nearest_one(self) -> None:
        for name, saved, used in (("SAMPLE_RATE", "44100", 16000), ("SAMPLE_RATE", "8000", 16000),
                                  ("CHANNELS", "0", 1), ("CHANNELS", "6", 2), ("LLM_MAX_TOKENS", "-1", 0),
                                  ("LLM_NUM_CTX", "8", 256), ("GEMINI_MAX_OUTPUT_TOKENS", "-1", 0)):
            with self.subTest(f"{name}={saved}"):
                loaded = self.loaded({name: saved})
                self.assertEqual(getattr(loaded, name), used)
                self.assertEqual(len(loaded.CONFIG_WARNINGS), 1)
                self.assertIn(f"{name}={saved}", loaded.CONFIG_WARNINGS[0])

    def test_setup_opens_with_any_saved_port(self) -> None:
        class Asked(Exception):
            pass

        def asked(*args):
            raise Asked(args)

        def lease_port(start):
            with mock.patch.object(setup_web, "take_setup_lease", asked), self.assertRaises(Asked) as stop:
                start()
            return stop.exception.args[0][1]

        def server_port(asked_for):
            with mock.patch.object(setup_web, "_SetupServer", asked), self.assertRaises(Asked) as stop:
                setup_web._run_server(asked_for, open_browser=False)
            return stop.exception.args[0][0][1]

        def with_line(saved):
            return mock.patch.dict(os.environ, {**managed, "SETUP_PORT": saved})

        managed = {"ODICTO_MANAGED_HOME": "synthetic-home", "ODICTO_LAUNCH_TOKEN": "synthetic-token"}
        for saved, port in (("9000", 9000), ("0", 0), ("", 8765), (" ", 8765), ("?!", 8765), ("nan", 8765),
                            ("-1", 0), ("99999999999", 65526)):
            with self.subTest(saved), with_line(saved), \
                    mock.patch.object(odicto, "_managed_startup_guard"), redirect_stdout(io.StringIO()):
                self.assertEqual(lease_port(lambda: odicto.cmd_managed_setup(None)), port)
                self.assertEqual(lease_port(setup_web.run_server), port)
                self.assertEqual(server_port(8765), port)
        for saved, port in (("", 7000), (" ", 7000), ("9000", 9000)):
            with self.subTest(saved, asked_for=7000), with_line(saved), redirect_stdout(io.StringIO()):
                self.assertEqual(lease_port(lambda: setup_web.run_server(7000)), port)
                self.assertEqual(server_port(7000), port)


class TestTheReportSaysWhatOdictoUses(unittest.TestCase):
    """`odicto config` is where a person looks when a shortcut does nothing."""

    def rows(self, **saved):
        with redirect_stdout(io.StringIO()):
            return {row["label"]: (row["value"], row["source"]) for row in private_config(saved).Config.explain()}

    def test_a_shortcut_that_cannot_work_is_not_shown_as_used(self) -> None:
        rows = self.rows(HOTKEY="Ctrl+F2", AI_HOTKEY="ctrl+shift+f3", LIVE_HOTKEY="space", POLISH_HOTKEY="g",
                         RECOVER_HOTKEY="ctrl+f10", RESET_CONTEXT_HOTKEY="", CANCEL_HOTKEY="ctrl+f11",
                         CTRL_KEEP_CONTEXT_KEYS="f7")
        for label, row in {
                "Dictation chord": ("ctrl+f2", ".env (HOTKEY)"),
                "AI reply chord": ("(none - AI mode off)",
                                   "Ask AI cannot use Ctrl+Shift+F3, because it must end with the same key as Dictate."),
                "Live tap-to-talk key": ("(disabled)", "Live cannot use Space, because Space would then stop typing."),
                "Selection shortcut": ("f8", "Polish cannot use G, because G would then stop typing."),
                "Recovery hotkey": ("ctrl+f10", ".env (RECOVER_HOTKEY)"),
                "Reset-context key": ("(disabled)", ".env (RESET_CONTEXT_HOTKEY)"),
                "Cancel hotkey": ("esc", "Cancel can use only one key, not Ctrl+F11."),
                "Keep-memory keys": ("f7", ".env (CTRL_KEEP_CONTEXT_KEYS)")}.items():
            with self.subTest(label):
                self.assertEqual(rows[label], row)

    def test_the_standard_shortcuts(self) -> None:
        rows = self.rows()
        self.assertEqual([rows[label] for label in ("Dictation chord", "AI reply chord", "Cancel hotkey")],
                         [("ctrl+grave", "default"), ("ctrl+shift+grave", "default"), ("esc", "default")])

    def test_an_old_ai_modifier_is_shown_only_when_it_works(self) -> None:
        self.assertEqual(self.rows(AI_HOTKEY="", AI_MODIFIER="right ctrl")["AI reply chord"],
                         ("ctrl+grave+right ctrl", ".env (AI_MODIFIER)"))
        self.assertEqual(self.rows(AI_HOTKEY="", AI_MODIFIER="ctrl")["AI reply chord"],
                         ("(none - AI mode off)", "Ask AI cannot use Ctrl, because Dictate already uses that key."))

    def test_the_key_of_each_ai_service_names_its_line(self) -> None:
        for service, line in (("openrouter", "OPENROUTER_API_KEY"), ("meta", "META_API_KEY"),
                              ("gemini", "GEMINI_API_KEY"), ("groq", "GROQ_API_KEY")):
            with self.subTest(service):
                self.assertEqual(self.rows(LLM_PROVIDER=service, **{line: "synthetic"})["API key"],
                                 ("<set>", f".env ({line})"))


if __name__ == "__main__":
    unittest.main()
