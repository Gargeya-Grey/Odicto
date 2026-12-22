"""The tray's speech engine switch: another engine from the next dictation on, without a restart."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import weakref
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import setup_web
import speech_recovery
from app_state import AppState
from config import Config
from indicator import DictationIndicator, GuiState, orb_kind, status_label
from provider_health import reset_provider_health
from state_lock import StateLease
from tests.test_reliability import app_fixture
from transcriber import CohereTranscriber

ROOT = Path(__file__).resolve().parent.parent
AUDIO = np.ones(1600, dtype=np.float32) * 0.1
ENV = "# my notes\nGROQ_API_KEY=key-one\nSTT_PROVIDER=groq   \n\nHUD_SIZE=1.3x\n"


class _Engine:
    """A speech engine that answers with its own name."""

    def __init__(self, name):
        self.provider_name = name

    def transcribe(self, audio, mode=None, allow_local_fallback=True):
        return f"{self.provider_name} words"


class _LocalEngine(_Engine):
    """One with a model. ``memory`` lists what happened to the models."""

    memory, loads = [], True

    def load(self):
        if not self.loads:
            raise RuntimeError("not enough memory")
        self.memory.append(f"{self.provider_name} loaded")

    def release(self):
        self.memory.append(f"{self.provider_name} released")


def _whisper(**_):
    engine = _LocalEngine("whisper")
    engine.load()  # the real one loads its model when it is made
    return engine


class _Base(unittest.TestCase):
    def setUp(self):
        self.stack = stack = ExitStack()
        self.addCleanup(stack.close)
        self.env = os.path.join(stack.enter_context(tempfile.TemporaryDirectory()), ".env")
        Path(self.env).write_text(ENV, encoding="utf-8")
        stack.enter_context(patch.object(setup_web, "ENV_PATH", self.env))
        for name, value in {"STT_PROVIDER": "groq", "LIVE_STT_PROVIDER": "auto", "GROQ_API_KEY": "key-one",
                            "GEMINI_API_KEY": "key-two", "OPENROUTER_API_KEY": "", "PLAY_AUDIO_CUES": False,
                            "LOCAL_SPEECH_BACKUP": False, "RETRIGGER_COOLDOWN_MS": 0}.items():
            stack.enter_context(patch.object(Config, name, value))
        self.cohere_here = stack.enter_context(patch("cohere_onnx.cohere_weights_cached", return_value=True))
        self.whisper_here = stack.enter_context(patch("main.whisper_on_disk", return_value=False))
        stack.enter_context(patch("main.GeminiTranscriber", lambda: _Engine("gemini")))
        stack.enter_context(patch("main.CloudTranscriber", _Engine))
        stack.enter_context(patch("main.CohereTranscriber", lambda **_: _LocalEngine("cohere")))
        stack.enter_context(patch("main.WhisperTranscriber", _whisper))
        stack.enter_context(patch("transcriber.build_cloud_transcriber", _Engine))  # no test asks a real service
        reset_provider_health()  # another test can leave Groq cooling down
        self.addCleanup(reset_provider_health)
        self.memory = stack.enter_context(patch.object(_LocalEngine, "memory", []))
        self.paste = stack.enter_context(patch("main.paste_text"))
        self.app = app_fixture()
        self.app.transcriber, self.app.state = _Engine("groq"), AppState.IDLE
        self.app.last_notice_detail = None
        self.app._speech_keeper = speech_recovery.SpeechKeeper()
        self.addCleanup(self.settle)  # before the settings file and the engines are real again
        self.addCleanup(self.app._closing.set)

    def settle(self):
        """Wait until every click has been dealt with."""
        for thread in threading.enumerate():
            if thread.name == "odicto-engine-switch":
                thread.join(5.0)
                self.assertFalse(thread.is_alive())

    def until(self, happened, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if happened():
                return True
            time.sleep(0.005)
        return False

    def switch(self, name):
        self.app.use_speech_engine(name)
        self.settle()

    def dictate(self, **kwargs):
        self.paste.reset_mock()
        self.app.state = AppState.PROCESSING
        self.app.process_and_paste(AUDIO, False, **kwargs)
        return self.paste.call_args.args[0]

    def label(self, state=GuiState.SUCCESS):
        return status_label(state, False, self.app.last_status, notice_detail=self.app.last_notice_detail)


class TestSwitch(_Base):
    def test_the_next_dictation_uses_the_chosen_engine(self):
        self.switch("gemini")
        self.assertEqual(self.dictate(), "gemini words")
        self.assertEqual(self.dictate(live=True), "gemini words")  # F7 follows the speech engine

    def test_the_choice_is_saved_and_nothing_else_in_the_settings_changes(self):
        self.switch("gemini")
        self.assertEqual(Path(self.env).read_text(encoding="utf-8"),
                         ENV.replace("STT_PROVIDER=groq   ", "STT_PROVIDER=gemini"))
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.env))), [".env", ".env.lock"])  # no copy of the keys

    def test_the_pill_names_the_new_engine(self):
        self.switch("gemini")
        self.assertEqual((self.label(), orb_kind(GuiState.SUCCESS, self.app.last_status)), ("Speech · Gemini", "done"))

    def test_a_choice_that_cannot_be_saved_says_so(self):
        with patch.object(setup_web, "set_env_key", side_effect=PermissionError("in use")):
            self.switch("gemini")
        self.assertEqual(self.label(), "Gemini · not saved")
        self.assertEqual(self.dictate(), "gemini words")

    def test_a_running_dictation_ends_with_the_engine_it_began_with(self):
        self.app.state = AppState.PROCESSING
        groq = self.app.transcriber
        self.app.use_speech_engine("gemini")
        time.sleep(0.3)
        self.assertIs(self.app.transcriber, groq)
        self.app.state = AppState.IDLE
        self.assertTrue(self.until(lambda: self.app.transcriber is not groq))

    def test_the_last_of_two_quick_clicks_wins(self):
        self.app.state = AppState.RECORDING
        for name in ("gemini", "cohere", "groq", "cohere"):
            self.app.use_speech_engine(name)
        self.app.state = AppState.IDLE
        self.settle()
        self.assertIn("STT_PROVIDER=cohere\n", Path(self.env).read_text(encoding="utf-8"))
        self.assertEqual(self.dictate(), "cohere words")

    def test_a_replaced_click_loads_nothing_and_leaves_nothing_in_memory(self):
        """Cohere, then Whisper, then back to the old engine, all while one dictation runs."""
        self.app.state = AppState.RECORDING
        self.app.use_speech_engine("cohere")
        self.assertTrue(self.until(lambda: self.memory == ["cohere loaded"]))
        self.app.use_speech_engine("whisper")
        self.app.use_speech_engine("groq")
        self.settle()  # the dictation still runs
        self.assertEqual(self.memory, ["cohere loaded", "cohere released"])
        self.assertEqual(self.app.transcriber.provider_name, "groq")

    def test_the_engine_that_stands_in_can_be_kept(self):
        """Cohere is saved but its model is missing, so Whisper runs. A click on Whisper makes that the choice."""
        Path(self.env).write_text("STT_PROVIDER=cohere\n", encoding="utf-8")
        self.app.transcriber = _LocalEngine("whisper")
        with patch.object(Config, "STT_PROVIDER", "cohere"):
            self.switch("whisper")
            self.assertEqual(Config.STT_PROVIDER, "whisper")
        self.assertEqual(Path(self.env).read_text(encoding="utf-8"), "STT_PROVIDER=whisper\n")

    def test_f7_and_dictation_share_one_model(self):
        """F7 had Cohere for itself. Two copies would take 4 GB."""
        self.app._speech_backends["cohere"] = _LocalEngine("cohere")
        with patch.object(Config, "LIVE_STT_PROVIDER", "cohere"):
            self.switch("cohere")
            self.assertIs(self.app._live_backend(), self.app.transcriber)
        self.assertEqual(self.memory, ["cohere loaded", "cohere released"])
        self.assertEqual(self.app._speech_backends, {})

    def test_the_words_of_a_dictation_that_just_ended_stay_on_the_pill(self):
        """The usual reason to switch: the old engine is failing right now."""
        with patch("main.PILL_SECONDS", 0.4):
            self.app.state = AppState.PROCESSING
            self.app.use_speech_engine("gemini")
            self.app.last_status, self.app._last_cycle_end = "speech_kept", time.monotonic()
            self.app.state = AppState.IDLE
            self.assertTrue(self.until(lambda: self.app.transcriber.provider_name == "gemini"))
            time.sleep(0.1)
            self.assertEqual(self.app.last_status, "speech_kept")
            self.settle()
        self.assertEqual(self.app.last_status, "engine_switched")

    def test_an_engine_that_does_not_start_leaves_the_old_one(self):
        with patch.object(_LocalEngine, "loads", False):
            self.switch("cohere")
        self.assertEqual(self.label(GuiState.ERROR), "Cohere did not start")
        self.assertEqual(Path(self.env).read_text(encoding="utf-8"), ENV)
        self.assertEqual(self.dictate(), "groq words")

    def test_the_pill_says_that_a_model_is_loading(self):
        loading, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        with patch.object(_LocalEngine, "load", lambda _: loading.set() or go_on.wait(3.0)):
            self.app.use_speech_engine("cohere")
            self.assertTrue(loading.wait(3.0))
            self.assertEqual((self.app.last_status, self.label(GuiState.BOOTING)), ("engine_loading", "Loading Cohere"))
            self.assertEqual(self.dictate(), "groq words")  # the old engine works meanwhile
            go_on.set()
            self.assertTrue(self.until(lambda: self.app.last_status == "engine_switched"))

    def test_a_local_engine_frees_its_memory_when_another_takes_over(self):
        self.app.transcriber = old = CohereTranscriber(idle_release=True)
        old._model = type("Model", (), {"close": lambda self: None})()
        old._arm_timer()  # its own release is ten minutes away
        model = weakref.ref(old._model)
        self.switch("gemini")
        self.assertIsNone(model())

    def test_kept_speech_is_retried_with_an_engine_on_this_computer(self):
        """The cloud fails, the user picks the local engine, then "Retry kept speech": it did nothing."""
        self.app._speech_keeper.keep(AUDIO, now=time.monotonic(), seq=1)
        self.switch("cohere")
        self.assertTrue(self.app.retry_kept_speech_now())
        self.assertTrue(self.until(lambda: self.app.last_status == "speech_ready"))
        self.assertEqual(self.app.recent_dictations()[0]["text"], "cohere words")

    def test_kept_speech_of_f7_is_retried_with_the_engine_of_f7(self):
        self.app._speech_keeper.keep(AUDIO, now=time.monotonic(), seq=1, live=True)
        with patch.object(Config, "LIVE_STT_PROVIDER", "cohere"):
            self.assertTrue(self.app.retry_kept_speech_now())
            self.assertTrue(self.until(lambda: self.app.last_status == "speech_ready"))
        self.assertEqual(self.app.recent_dictations()[0]["text"], "cohere words")

    def test_f7_on_this_computer_never_goes_to_a_service(self):
        """Cohere was chosen for F7 and its model is gone. The recording went to Groq."""
        self.cohere_here.return_value = False
        with patch.object(Config, "LIVE_STT_PROVIDER", "cohere"):
            self.assertEqual(self.dictate(live=True), "whisper words")
        self.assertEqual(self.dictate(), "groq words")

    def test_words_of_f7_wait_for_a_model_that_still_downloads(self):
        """The first F7 on this computer can need more than its time. A retry takes the model that is on its way."""
        here, made = threading.Event(), []
        self.addCleanup(here.set)

        def downloading(**_):
            made.append("whisper")
            here.wait(5.0)
            return _whisper()

        with patch("main.WhisperTranscriber", downloading), patch.object(Config, "LIVE_STT_PROVIDER", "whisper"):
            with patch.object(Config, "STT_DEADLINE_SECONDS", 0.1):
                self.app.state = AppState.PROCESSING
                self.app.process_and_paste(AUDIO, False, live=True)
            self.assertEqual((self.app.last_status, len(self.app._keeper())), ("speech_kept", 1))
            self.app._recover_speech()
            here.set()
            self.assertTrue(self.until(lambda: self.app.last_status == "speech_recovered"))
        self.assertEqual((self.paste.call_args.args[0], made), ("whisper words", ["whisper"]))

    def test_words_are_kept_when_the_model_was_deleted_meanwhile(self):
        self.app.transcriber = CohereTranscriber(idle_release=False)
        self.cohere_here.return_value = False
        with patch.object(Config, "STT_PROVIDER", "cohere"), \
             patch("cohere_onnx.cohere_folder", side_effect=FileNotFoundError("gone")):
            self.app.state = AppState.PROCESSING
            self.app.process_and_paste(AUDIO, False)
        self.assertEqual((self.app.last_status, len(self.app._keeper())), ("speech_kept", 1))

    def test_a_key_saved_in_setup_at_the_same_moment_is_kept(self):
        """The tray and Setup are two processes. Setup saves while the tray has read the file and not yet written it."""
        code = ("import sys; sys.path[:0] = ['app', '.']; import setup_web; setup_web.ENV_PATH = sys.argv[1]\n"
                "print('ready', flush=True); sys.stdin.readline()\n"
                "setup_web.merge_env({'GROQ_API_KEY': 'key-two'})")
        setup = subprocess.Popen([sys.executable, "-B", "-c", code, self.env], cwd=ROOT, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(setup.kill)
        self.assertEqual(setup.stdout.readline(), "ready\n")
        put_in_place = os.replace

        def after_setup_began(source, target):
            if not setup.stdin.closed:
                setup.stdin.close()  # the end of its input is the signal to save
                time.sleep(0.5)  # enough for the whole save when nothing holds it back
            put_in_place(source, target)

        with patch("os.replace", after_setup_began):
            self.switch("gemini")
        setup.stdout.close()
        self.assertEqual(setup.wait(10), 0)
        saved = setup_web.read_env_raw()
        self.assertEqual((saved["GROQ_API_KEY"], saved["STT_PROVIDER"]), ("key-two", "gemini"))
        self.assertEqual(self.label(), "Speech · Gemini")

    def test_a_save_that_never_gets_its_turn_says_so(self):
        with StateLease(self.env + ".lock"), patch.object(setup_web, "_ENV_LOCK_SECONDS", 0.05):
            self.switch("gemini")
        self.assertEqual(self.label(), "Gemini · not saved")
        self.assertEqual(Path(self.env).read_text(encoding="utf-8"), ENV)

    def test_a_save_waits_while_another_program_reads_the_settings(self):
        """Windows refuses to replace a file that is open."""
        put_in_place, refusals = os.replace, [PermissionError("in use"), PermissionError("in use")]

        def busy_twice(source, target):
            if refusals:
                raise refusals.pop()
            put_in_place(source, target)

        with patch("os.replace", busy_twice):
            self.switch("gemini")
        self.assertIn("STT_PROVIDER=gemini\n", Path(self.env).read_text(encoding="utf-8"))


class TestEngineList(_Base):
    def names(self):
        return [(e["id"], e["running"]) for e in self.app.speech_engines()]

    def test_only_engines_that_can_run_now_are_offered(self):
        self.assertEqual(self.names(), [("groq", True), ("gemini", False), ("cohere", False)])
        self.cohere_here.return_value, self.whisper_here.return_value = False, True
        with patch.object(Config, "GEMINI_API_KEY", ""), patch.object(Config, "OPENROUTER_API_KEY", "key-three"):
            self.assertEqual(self.names(), [("groq", True), ("openrouter", False), ("whisper", False)])

    def test_the_mark_is_on_the_engine_that_really_runs(self):
        # Cohere was saved before its model was here, so Whisper stands in for it.
        self.app.transcriber = _LocalEngine("whisper")
        with patch.object(Config, "STT_PROVIDER", "cohere"):
            self.assertEqual([name for name, running in self.names() if running], ["whisper"])

    def test_nothing_is_offered_while_odicto_starts(self):
        self.app.ready = False
        self.assertEqual(self.app.speech_engines(), [])

    def test_the_labels_say_what_each_engine_is_good_for(self):
        self.whisper_here.return_value = True
        with patch.object(Config, "OPENROUTER_API_KEY", "key-three"), patch.object(
                Config, "OPENROUTER_STT_MODEL", "x-ai/grok-stt-1.0"), patch.object(Config, "WHISPER_MODEL_SIZE", "tiny.en"):
            self.assertEqual([e["label"] for e in self.app.speech_engines()], [
                "Groq Whisper  ·  very fast", "Gemini Transcribe  ·  for mixed languages", "OpenRouter  ·  grok-stt-1.0",
                "Cohere Transcribe 2 Nano  ·  on this computer, 14 languages",
                "Whisper  ·  on this computer, English only"])

    def test_opening_the_menu_loads_no_speech_library(self):
        """The list is read on the screen's own thread, and most people never run a local model."""
        code = ("import sys; sys.path[:0] = ['app', '.']\n"
                "import transcriber, cohere_onnx\n"
                "print(transcriber.whisper_on_disk('tiny.en'), cohere_onnx.cohere_weights_cached(),"
                " [m for m in ('faster_whisper', 'ctranslate2', 'onnxruntime', 'huggingface_hub._snapshot_download')"
                " if m in sys.modules])")
        with tempfile.TemporaryDirectory() as home:
            said = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True, text=True,
                                  env={**os.environ, "HF_HOME": home, "HF_HUB_CACHE": os.path.join(home, "hub")})
        self.assertEqual(said.stdout.strip(), "False False []", said.stderr)

    def test_a_whisper_model_on_disk_is_found(self):
        from huggingface_hub import constants

        from transcriber import whisper_on_disk

        with tempfile.TemporaryDirectory() as home, patch.object(constants, "HF_HUB_CACHE", home):
            snapshot = Path(home, "models--Systran--faster-whisper-tiny.en", "snapshots", "abc")
            snapshot.mkdir(parents=True)
            self.assertFalse(whisper_on_disk("tiny.en"))  # an interrupted download
            (snapshot / "model.bin").write_bytes(b"weights")
            self.assertTrue(whisper_on_disk("tiny.en"))
            self.assertFalse(whisper_on_disk("tiny"))


class TestTray(_Base):
    """The menu and the pill of the real HUD object, without a system tray."""

    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        self.setup_page = self.stack.enter_context(patch.object(DictationIndicator, "_open_setup_page"))
        with patch.object(DictationIndicator, "_setup_tray"):
            self.hud = DictationIndicator(self.app)
        self.hud._tray, self.hud._tray_menu = MagicMock(), self.hud._build_tray_menu()
        self.addCleanup(self.hud.close)
        self.addCleanup(self.hud._tick.stop)
        self.addCleanup(self.hud._hide_timer.stop)
        self.hud._refresh_tray()

    def entries(self):
        return [a for a in self.hud._engine_menu.actions() if not a.isSeparator()]

    def test_one_click_changes_the_engine(self):
        self.assertEqual([(a.text().split()[0], a.isChecked()) for a in self.entries()],
                         [("Groq", True), ("Gemini", False), ("Cohere", False), ("Add", False)])
        self.entries()[1].trigger()
        self.settle()
        self.hud._sync_from_app()
        self.assertEqual([a.isChecked() for a in self.entries()], [False, True, False, False])
        self.assertIn("Odicto · Gemini speech", self.hud._tray.setToolTip.call_args.args[0])
        self.assertEqual(self.dictate(), "gemini words")

    def test_the_last_entry_opens_setup(self):
        self.assertEqual(self.entries()[-1].text(), "Add an engine in Setup…")
        self.entries()[-1].trigger()
        self.setup_page.assert_called_once()

    def test_the_menu_is_off_while_odicto_starts(self):
        self.app.ready = False
        self.hud._refresh_tray()
        self.assertFalse(self.hud._engine_menu.isEnabled())

    def test_a_normal_click_on_the_icon_opens_the_menu(self):
        from PySide6.QtWidgets import QSystemTrayIcon

        reason = QSystemTrayIcon.ActivationReason
        for system, click, opens in (("win32", reason.Trigger, True), ("linux", reason.Trigger, True),
                                     ("win32", reason.Context, False), ("darwin", reason.Trigger, False)):
            with self.subTest(system=system, click=click), patch("indicator.sys.platform", system):
                self.hud._on_tray_click(click)
                self.assertIs(self.hud._tray_menu.isVisible(), opens)
                self.hud._tray_menu.close()

    def test_the_pill_shows_the_news_between_two_dictations_and_leaves(self):
        for status, words, look in (("engine_loading", "Loading Cohere", GuiState.BOOTING),
                                    ("engine_switched", "Speech · Cohere", GuiState.SUCCESS),
                                    ("engine_failed", "Cohere did not start", GuiState.ERROR)):
            with self.subTest(status=status):
                self.app._show_idle_status(status, words)
                self.hud._sync_from_app()
                self.assertEqual((self.hud.gui_state, self.hud._label_for(look, False)), (look, words))
                self.assertIs(self.hud._hide_timer.isActive(), look is not GuiState.BOOTING)
        self.hud._do_hide()
        self.hud._sync_from_app()  # any later news must not bring the old one back
        self.assertEqual((self.hud.gui_state, self.app.last_status), (GuiState.HIDDEN, None))

    def test_a_second_choice_gets_its_full_time_on_the_pill(self):
        self.app._show_idle_status("engine_switched", "Speech · Gemini")
        self.hud._sync_from_app()
        self.hud._hide_timer.start(5)
        self.app._show_idle_status("engine_switched", "Speech · Groq")
        self.hud._sync_from_app()
        self.assertGreater(self.hud._hide_timer.remainingTime(), 1000)


if __name__ == "__main__":
    unittest.main()
