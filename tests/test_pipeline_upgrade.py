"""1.9.0 pipeline upgrade: selection protection, provider notices, speech failover wiring,
the long-audio speech deadline, RAM-only recent dictations, HUD screen choice and the tray.
Fakes only: no microphone, network, clipboard or keyboard hooks."""
import builtins
import io
import threading
import unittest
from contextlib import ExitStack, redirect_stdout
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import main
import provider_health
import transcriber
from app_state import AppState
from config import Config
from indicator import (
    ERROR_STATUS_LABELS,
    SUCCESS_NOTICE_LABELS,
    GuiState,
    orb_kind,
    recent_entry_label,
    status_label,
)
from tests.test_reliability import app_fixture

RATE = 16000


class _HTTPError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP {status}")
        self.status_code = status


def _engine(name, result=None, error=None):
    """A cloud transcriber double that cloud_transcriber_name() reads as ``name``."""
    calls = []

    def transcribe(audio, mode=None, allow_local_fallback=True):
        calls.append(allow_local_fallback)
        if error is not None:
            raise error
        return result

    engine = SimpleNamespace(provider_name=name, transcribe=transcribe,
                             local_fallback=MagicMock(return_value="local words"))
    engine.calls = calls
    return engine


class _Base(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in {"PLAY_AUDIO_CUES": False, "LOG_TRANSCRIPTS": False,
                            "RETRIGGER_COOLDOWN_MS": 0, "STT_DEADLINE_SECONDS": 20.0,
                            "GROQ_API_KEY": "", "GEMINI_API_KEY": "",
                            "OPENROUTER_API_KEY": ""}.items():
            self.stack.enter_context(patch.object(Config, name, value))
        self.paste = self.stack.enter_context(patch("main.paste_text"))
        provider_health.reset_provider_health()
        self.addCleanup(provider_health.reset_provider_health)
        self.out = self.stack.enter_context(redirect_stdout(io.StringIO()))


# ---------------------------------------------------------------- AI selection protection
class TestSelectionProtection(_Base):
    def _ai_app(self, *, selection="", reply=None, notice="ai_fallback", kind="rate_limit",
                failover_from="", used=""):
        app = app_fixture()
        app.refiner = MagicMock()
        app.refiner.conversation_history = []
        app.refiner.refine.return_value = "hello world" if reply is None else reply
        app.refiner.last_notice = notice
        app.refiner.last_error_kind = kind
        app.refiner.last_failover_from = failover_from
        app.refiner.last_provider_used = used
        app._capture_selection = MagicMock(return_value=(selection, None, None))
        return app

    def test_failure_with_a_selection_never_pastes_over_it(self):
        for kind, label in (("rate_limit", "AI limit hit · text kept"),
                            ("quota", "AI limit hit · text kept"),
                            ("auth", "AI key rejected · text kept"),
                            ("other", "AI failed · text kept")):
            with self.subTest(kind=kind):
                self.paste.reset_mock()
                app = self._ai_app(selection="The paragraph the user highlighted.", kind=kind)
                app.process_and_paste(np.zeros(10), True)
                self.paste.assert_not_called()
                self.assertEqual(app.last_status, "ai_kept_selection")
                self.assertEqual(app.last_notice_detail, label)
                self.assertEqual(app.state, AppState.IDLE)
                self.assertEqual(status_label(GuiState.ERROR, last_status=app.last_status,
                                              notice_detail=app.last_notice_detail), label)
                kept = app.recent_dictations()
                self.assertEqual([(e["text"], e["mode"]) for e in kept], [("hello world", "spoken")])

    def test_ai_timeout_with_a_selection_keeps_it(self):
        app = self._ai_app(selection="Highlighted text.")
        release = threading.Event()
        self.addCleanup(release.set)
        app.refiner.refine.side_effect = lambda *a, **k: release.wait(5) and "late reply"
        with patch.object(Config, "LLM_DEADLINE_SECONDS", 0.1):
            app.process_and_paste(np.zeros(10), True)
        self.paste.assert_not_called()
        self.assertEqual(app.last_status, "ai_kept_selection")
        self.assertEqual(app.last_notice_detail, "AI timed out · text kept")

    def test_failure_without_a_selection_still_pastes_the_raw_transcript(self):
        for kind, status, label in (("rate_limit", "ai_rate_limited", "AI limit hit · raw text"),
                                    ("auth", "ai_key_rejected", "AI key rejected · Setup"),
                                    ("other", "ai_fallback", "AI failed · raw text")):
            with self.subTest(kind=kind):
                self.paste.reset_mock()
                app = self._ai_app(selection="", kind=kind)
                app.process_and_paste(np.zeros(10), True)
                self.paste.assert_called_once_with("hello world")
                self.assertEqual(app.last_status, status)
                self.assertEqual(status_label(GuiState.SUCCESS, last_status=app.last_status,
                                              notice_detail=app.last_notice_detail), label)

    def test_a_successful_failover_names_both_providers(self):
        for kind, label in (("rate_limit", "Groq limit · used Gemini"),
                            ("transient", "Groq failed · used Gemini")):
            with self.subTest(kind=kind):
                self.paste.reset_mock()
                app = self._ai_app(selection="Some text.", reply="A reply.", notice="", kind=kind,
                                   failover_from="groq", used="gemini")
                app.process_and_paste(np.zeros(10), True)
                self.paste.assert_called_once_with("A reply.")
                self.assertEqual(app.last_status, "ai_failover")
                self.assertEqual(app.last_notice_detail, label)
                self.assertEqual(status_label(GuiState.SUCCESS, last_status="ai_failover",
                                              notice_detail=label), label)

    def test_the_target_app_identity_reaches_refine(self):
        identity = {"app": "Slack", "category": "chat"}
        app = self._ai_app(selection="", reply="Reply.", notice="")
        app._capture_selection.return_value = ("", None, identity)
        app.process_and_paste(np.zeros(10), True)
        self.assertEqual(app.refiner.refine.call_args.kwargs.get("app_identity"), identity)

    def test_app_identity_is_read_only_by_the_runtime_owner_and_never_raises(self):
        app = app_fixture()
        with patch("main.platforms.foreground_app_identity", return_value={"app": "Code"}) as read:
            self.assertIsNone(app._app_identity_now())
            read.assert_not_called()
            app._runtime_enabled = True
            self.assertEqual(app._app_identity_now(), {"app": "Code"})
        with patch("main.platforms.foreground_app_identity", side_effect=OSError("gone")):
            self.assertIsNone(app._app_identity_now())
        with patch("main.platforms.foreground_app_identity", return_value={}):
            self.assertIsNone(app._app_identity_now())


class TestPolishNotices(_Base):
    def setUp(self):
        super().setUp()
        for name, value in {"foreground_window_id": 42, "foreground_is_terminal": False,
                            "foreground_is_ide_host": False}.items():
            self.stack.enter_context(patch(f"main.platforms.{name}", return_value=value))
        self.stack.enter_context(patch("main.focused_polish_field", return_value=None))
        self.stack.enter_context(patch("main.get_selected_text", return_value="Some draft text."))

    def _polish(self, kind):
        app = app_fixture()
        app._cycle = main._Cycle(1)
        app.refiner = MagicMock()
        app.refiner.polish.return_value = "Some draft text."
        app.refiner.last_notice = "polish_fallback"
        app.refiner.last_error_kind = kind
        app._polish_selection()
        return app

    def test_limit_and_key_failures_have_their_own_labels(self):
        for kind, status, label in (("rate_limit", "polish_rate_limited", "Polish limit hit · try again"),
                                    ("quota", "polish_rate_limited", "Polish limit hit · try again"),
                                    ("auth", "polish_key_rejected", "Polish key rejected · Setup"),
                                    ("other", "polish_fallback", "Polish unavailable - text kept")):
            with self.subTest(kind=kind):
                app = self._polish(kind)
                self.paste.assert_not_called()
                self.assertEqual(app.last_status, status)
                self.assertEqual(status_label(GuiState.ERROR, last_status=status), label)

    def test_polish_start_warms_only_the_ai_connection(self):
        app = app_fixture()
        app.refiner = MagicMock()
        app.state = AppState.IDLE
        app.paste_delivered = False
        with patch.object(app, "_polish_selection"), patch("main.threading.Thread"):
            app._start_polish_selection()
        app.refiner.prewarm.assert_called_once_with()
        app.transcriber.prewarm.assert_not_called()


# ---------------------------------------------------------------- speech deadline
class TestSpeechDeadline(_Base):
    def test_long_audio_scales_and_caps(self):
        self.assertEqual(main.effective_stt_deadline(np.zeros(RATE * 120, dtype=np.float32)), 45.0)
        self.assertEqual(main.effective_stt_deadline(np.zeros(RATE * 1000, dtype=np.float32)), 180.0)

    def test_short_audio_and_paths_keep_the_configured_deadline(self):
        with patch.object(Config, "STT_DEADLINE_SECONDS", 6.0):
            self.assertEqual(main.effective_stt_deadline(np.zeros(RATE * 5)), 6.0)
            self.assertEqual(main.effective_stt_deadline("capture.wav"), 6.0)
            self.assertEqual(main.effective_stt_deadline(None), 6.0)
        with patch.object(Config, "STT_DEADLINE_SECONDS", 240.0):
            self.assertEqual(main.effective_stt_deadline(np.zeros(RATE * 1000)), 240.0)

    def test_the_stage_waits_the_scaled_deadline(self):
        app = app_fixture()
        app.transcriber = _engine("groq", result="long words")
        seen = []
        real_await = app._await_stage

        def recording(stage, seconds, cycle):
            seen.append(seconds)
            return real_await(stage, seconds, cycle)

        app._await_stage = recording
        with patch.object(Config, "effective_stt_provider", return_value="groq"):
            app.process_and_paste(np.zeros(RATE * 120, dtype=np.float32), False)
        self.assertEqual(seen, [45.0])
        self.paste.assert_called_once_with("long words")
        self.assertEqual(app.transcriber.calls, [False])  # the pipeline owns local fallback


# ---------------------------------------------------------------- cloud speech failover
class TestCloudSpeechFailover(_Base):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(Config, "effective_stt_provider", return_value="groq"))
        # The opt-in local backup; tests/test_words_never_lost.py covers the default.
        self.stack.enter_context(patch.object(Config, "LOCAL_SPEECH_BACKUP", True))

    def _run(self, primary, backups=None, keys=("GROQ_API_KEY",), app=None):
        for key in keys:
            self.stack.enter_context(patch.object(Config, key, "synthetic-key"))
        self.stack.enter_context(patch.object(
            transcriber, "build_cloud_transcriber", side_effect=lambda name: backups[name]))
        app = app or app_fixture()
        app.transcriber = primary
        app.process_and_paste(np.zeros(RATE, dtype=np.float32), False)
        return app

    def test_groq_limit_moves_to_gemini_and_says_so(self):
        backup = _engine("gemini", result="gemini words")
        app = self._run(_engine("groq", error=_HTTPError(429)), {"gemini": backup},
                        keys=("GROQ_API_KEY", "GEMINI_API_KEY"))
        self.paste.assert_called_once_with("gemini words")
        self.assertEqual(app.last_status, "stt_failover")
        self.assertEqual(app.last_notice_detail, "Groq limit · used Gemini")
        self.assertEqual(status_label(GuiState.SUCCESS, last_status=app.last_status,
                                      notice_detail=app.last_notice_detail), "Groq limit · used Gemini")
        app.transcriber.local_fallback.assert_not_called()

    def _slow(self, name, words, release):
        engine = _engine(name)
        engine.transcribe = lambda audio, **_: (release.wait(10), words)[1]
        return engine

    def test_a_slow_engine_gets_help_and_the_pill_says_so(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.stack.enter_context(patch.object(transcriber, "SLOW_SECONDS", 0.05))
        app = self._run(self._slow("gemini", "late words", release), {"groq": _engine("groq", result="groq words")},
                        keys=("GROQ_API_KEY", "GEMINI_API_KEY"))
        self.paste.assert_called_once_with("groq words")
        self.assertEqual((app.last_status, app.last_notice_detail), ("stt_failover", "Gemini slow · used Groq"))
        release.set()
        self.paste.assert_called_once_with("groq words")  # the late text goes nowhere

    def test_an_engine_that_was_skipped_after_a_failure_is_not_called_a_limit(self):
        provider_health.provider_health().record_failure("stt", "groq", provider_health.ProviderError("transient"))
        app = self._run(_engine("groq", result="groq words"), {"gemini": _engine("gemini", result="gemini words")},
                        keys=("GROQ_API_KEY", "GEMINI_API_KEY"))
        self.assertEqual(app.transcriber.calls, [])
        self.assertEqual(app.last_notice_detail, "Groq paused · used Gemini")

    def test_a_cancelled_dictation_never_reaches_a_second_engine(self):
        release, helper = threading.Event(), _engine("groq", result="groq words")
        self.addCleanup(release.set)
        self.stack.enter_context(patch.object(transcriber, "SLOW_SECONDS", 0.4))
        app, slow = app_fixture(), self._slow("gemini", "late words", release)
        answer = slow.transcribe
        slow.transcribe = lambda audio, **kwargs: (app._cycle.cancel.set(), answer(audio))[1]
        self._run(slow, {"groq": helper}, keys=("GROQ_API_KEY", "GEMINI_API_KEY"), app=app)
        self.assertEqual(app.last_status, "cancelled")
        threading.Event().wait(0.6)  # past the moment when the helper would be asked
        self.assertEqual(helper.calls, [])
        self.paste.assert_not_called()

    def test_every_cloud_limit_falls_back_to_whisper_with_a_notice(self):
        backup = _engine("gemini", error=_HTTPError(429))
        app = self._run(_engine("groq", error=_HTTPError(429)), {"gemini": backup},
                        keys=("GROQ_API_KEY", "GEMINI_API_KEY"))
        self.paste.assert_called_once_with("local words")
        app.transcriber.local_fallback.assert_called_once()
        self.assertEqual(app.last_status, "stt_rate_limited")
        self.assertEqual(status_label(GuiState.SUCCESS, last_status=app.last_status,
                                      notice_detail=app.last_notice_detail),
                         "Cloud limit · local speech")

    def test_a_single_provider_limit_names_it(self):
        app = self._run(_engine("groq", error=_HTTPError(429)), {})
        self.paste.assert_called_once_with("local words")
        self.assertEqual(app.last_status, "stt_rate_limited")
        self.assertEqual(app.last_notice_detail, "Groq limit · local speech")

    def test_a_rejected_key_says_so(self):
        app = self._run(_engine("groq", error=_HTTPError(401)), {})
        self.paste.assert_called_once_with("local words")
        self.assertEqual(app.last_status, "stt_key_rejected")
        self.assertEqual(status_label(GuiState.SUCCESS, last_status=app.last_status),
                         "Speech key rejected · local")

    def test_a_connection_timeout_reads_as_slow_cloud(self):
        app = self._run(_engine("groq", error=TimeoutError("read timed out")), {})
        self.assertEqual(app.last_status, "stt_fallback")


# ---------------------------------------------------------------- F7 Live rate limit
class TestLiveRateLimit(_Base):
    def setUp(self):
        super().setUp()
        self.stack.enter_context(patch.object(Config, "LOCAL_SPEECH_BACKUP", True))
        self.stack.enter_context(patch.object(Config, "effective_stt_provider", return_value="gemini"))
        self.stack.enter_context(patch.object(Config, "effective_live_stt_provider",
                                              return_value="gemini"))

    def test_a_rate_limited_live_call_skips_the_gemini_batch_retry(self):
        app = app_fixture()
        app.transcriber = _engine("gemini", result="gemini words")
        groq = _engine("groq", result="groq words")
        with patch("main.configured_cloud_stt_fallbacks", return_value=["groq"]), \
                patch("main.build_cloud_transcriber", return_value=groq) as build, \
                patch.object(app, "_live_transcribe") as live:
            app.process_and_paste(np.zeros(RATE), False, live=True, live_rate_limited=True)
        build.assert_called_once_with("groq")
        live.assert_not_called()
        self.assertEqual(app.transcriber.calls, [], "no unary Gemini call after a Live rate limit")
        self.paste.assert_called_once_with("groq words", restore_clipboard=False)
        self.assertEqual(app.last_status, "stt_failover")
        self.assertEqual(app.last_notice_detail, "Gemini limit · used Groq")

    def test_without_another_cloud_key_local_whisper_serves(self):
        app = app_fixture()
        app.transcriber = _engine("gemini", result="gemini words")
        with patch("main.configured_cloud_stt_fallbacks", return_value=[]):
            app.process_and_paste(np.zeros(RATE), False, live=True, live_rate_limited=True)
        self.assertEqual(app.transcriber.calls, [])
        app.transcriber.local_fallback.assert_called_once()
        self.paste.assert_called_once_with("local words", restore_clipboard=False)
        self.assertEqual(app.last_status, "stt_rate_limited")
        self.assertEqual(app.last_notice_detail, "Gemini limit · local speech")

    def test_finish_passes_the_rate_limit_to_the_pipeline(self):
        app = app_fixture()
        session = SimpleNamespace(stop=lambda **k: "", needs_batch_fallback=True,
                                  auth_rejected=False, rate_limited=True)
        with patch.object(app, "process_and_paste") as pipeline:
            app._finish_live_session(session, np.zeros(10), 3)
        self.assertIs(pipeline.call_args.kwargs.get("live_rate_limited"), True)
        self.assertNotIn("live_key_rejected", pipeline.call_args.kwargs)


# ---------------------------------------------------------------- recent dictations
class TestRecentDictations(_Base):
    def test_ring_keeps_ten_newest_first_as_copies(self):
        app = app_fixture()
        for n in range(12):
            app._remember_dictation(f"text {n}", "dictation")
        app._remember_dictation("   ", "dictation")  # blank text is never kept
        entries = app.recent_dictations()
        self.assertEqual([e["text"] for e in entries], [f"text {n}" for n in range(11, 1, -1)])
        self.assertEqual(set(entries[0]), {"text", "mode", "ts"})
        entries[0]["text"] = "edited"
        self.assertEqual(app.recent_dictations()[0]["text"], "text 11")

    def test_each_insertion_mode_is_recorded(self):
        app = app_fixture()
        app.process_and_paste(np.zeros(10), False)
        app.process_and_paste(None, False, pre_transcript="live words", live=True)
        self.assertEqual([(e["text"], e["mode"]) for e in app.recent_dictations()],
                         [("live words", "live"), ("hello world", "dictation")])

    def test_copy_writes_only_the_chosen_entry(self):
        app = app_fixture()
        app._remember_dictation("older", "ai")
        app._remember_dictation("newest", "polish")
        with patch("main.platforms.clipboard_write", return_value=True) as write:
            self.assertTrue(app.copy_recent_dictation())
            self.assertTrue(app.copy_recent_dictation(1))
            self.assertFalse(app.copy_recent_dictation(5))
            self.assertFalse(app.copy_recent_dictation(-1))
        self.assertEqual([c.args[0] for c in write.call_args_list], ["newest", "older"])
        with patch("main.platforms.clipboard_write", side_effect=OSError("busy")):
            self.assertFalse(app.copy_recent_dictation())
        app.clear_recent_dictations()
        with patch("main.platforms.clipboard_write") as write:
            self.assertFalse(app.copy_recent_dictation())
        write.assert_not_called()

    def test_never_written_to_disk_or_logged(self):
        app = app_fixture()
        opened = []
        real_open = builtins.open

        def guard(file, *args, **kwargs):
            opened.append(file)
            return real_open(file, *args, **kwargs)

        with patch("builtins.open", guard), patch("main.platforms.clipboard_write", return_value=True):
            app.transcriber.transcribe.return_value = "private spoken words"
            app.process_and_paste(np.zeros(10), False)
            app.recent_dictations()
            app.copy_recent_dictation()
            app.clear_recent_dictations()
        self.assertEqual(opened, [])
        self.assertNotIn("private spoken words", self.out.getvalue())

    def test_shutdown_clears_the_ring(self):
        app = app_fixture()
        app._remember_dictation("words", "dictation")
        with patch("main.platforms.unhook_all"), patch("main.flush_pending_restore"):
            app._shutdown()
        self.assertEqual(app.recent_dictations(), [])


# ---------------------------------------------------------------- HUD labels
class TestNoticeLabels(unittest.TestCase):
    def test_fixed_labels(self):
        expected = {
            "stt_rate_limited": "Cloud limit · local speech",
            "stt_key_rejected": "Speech key rejected · local",
            "stt_failover": "Backup speech used",
            "ai_rate_limited": "AI limit hit · raw text",
            "ai_key_rejected": "AI key rejected · Setup",
            "ai_failover": "Backup AI used",
        }
        for status, label in expected.items():
            self.assertEqual(status_label(GuiState.SUCCESS, last_status=status), label)
            self.assertEqual(orb_kind(GuiState.SUCCESS, status), "notice")
        for status, label in {"ai_kept_selection": "AI failed · text kept",
                              "polish_rate_limited": "Polish limit hit · try again",
                              "polish_key_rejected": "Polish key rejected · Setup"}.items():
            self.assertEqual(status_label(GuiState.ERROR, last_status=status), label)

    def test_existing_labels_are_unchanged(self):
        for status, label in {"stt_fallback": "Cloud slow · local speech",
                              "ai_fallback": "AI failed · raw text",
                              "ai_timeout": "AI timed out · raw text",
                              "mic_gap": "Mic gap · check text"}.items():
            self.assertEqual(SUCCESS_NOTICE_LABELS[status], label)
        self.assertEqual(ERROR_STATUS_LABELS["polish_fallback"], "Polish unavailable - text kept")

    def test_detail_replaces_only_detail_notices(self):
        self.assertEqual(status_label(GuiState.SUCCESS, last_status="stt_failover",
                                      notice_detail="Groq limit · used Gemini"),
                         "Groq limit · used Gemini")
        self.assertEqual(status_label(GuiState.SUCCESS, last_status="stt_fallback",
                                      notice_detail="Groq limit · used Gemini"),
                         "Cloud slow · local speech")
        self.assertEqual(status_label(GuiState.SUCCESS, last_status="ai_failover",
                                      notice_detail=MagicMock()), "Backup AI used")
        long = status_label(GuiState.SUCCESS, last_status="ai_failover", notice_detail="x" * 90)
        self.assertLessEqual(len(long), 40)
        self.assertEqual(status_label(GuiState.SUCCESS, last_status="success",
                                      notice_detail="stale"), "Done")


# ---------------------------------------------------------------- HUD screen and tray
class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])


class TestHudScreen(_QtCase):
    def test_the_screen_under_the_pointer_wins(self):
        import indicator
        pointer, primary = object(), object()
        gui = MagicMock()
        gui.screenAt.return_value = pointer
        gui.primaryScreen.return_value = primary
        with patch.object(indicator, "QGuiApplication", gui), \
                patch.object(indicator, "QCursor") as cursor:
            self.assertIs(indicator.hud_screen(), pointer)
            gui.screenAt.assert_called_once_with(cursor.pos.return_value)
            gui.screenAt.return_value = None
            self.assertIs(indicator.hud_screen(), primary)

    def test_reposition_uses_that_screen_and_keeps_it_for_the_show(self):
        import indicator
        from PySide6.QtCore import QRect

        second = MagicMock()
        second.availableGeometry.return_value = QRect(1920, 0, 1920, 1080)
        other = MagicMock()
        other.availableGeometry.return_value = QRect(0, 0, 1920, 1080)
        hud = SimpleNamespace(_canvas_w=200, _canvas_h=100, _bleed=10, move=MagicMock())
        gui = MagicMock()
        gui.screens.return_value = [second, other]
        with patch.object(indicator, "QGuiApplication", gui), \
                patch.object(indicator, "hud_screen", side_effect=[second, other]):
            indicator.DictationIndicator._reposition_bottom_center(hud)
            indicator.DictationIndicator._reposition_bottom_center(hud)  # a resize mid-show
        x, y = hud.move.call_args_list[0].args
        self.assertEqual(x, 1920 + (1920 - 200) // 2)
        self.assertEqual(hud.move.call_args_list[1].args, (x, y))


class TestTray(_QtCase):
    def _hud(self, entries):
        from indicator import DictationIndicator
        app = app_fixture()
        app.ready = True
        app.state = AppState.IDLE
        for entry in reversed(entries):
            app._remember_dictation(*entry)
        with patch.object(DictationIndicator, "_setup_tray"):
            hud = DictationIndicator(app)
        hud._tray = None
        hud._tray_menu = hud._build_tray_menu()
        self.addCleanup(self._close, hud)
        return app, hud

    @staticmethod
    def _close(hud):
        hud._tick.stop()
        hud._hide_timer.stop()
        hud.close()

    def test_menu_has_the_new_actions_and_keeps_setup_and_quit(self):
        _, hud = self._hud([])
        texts = [a.text() for a in hud._tray_menu.actions() if a.isVisible() and not a.isSeparator()]
        self.assertEqual(texts, ["Copy last dictation", "Recent dictations", "Speech engine", "Open log",
                                 "Setup…", "Quit Odicto"])
        hud._refresh_tray()
        self.assertFalse(hud._copy_last_action.isEnabled())
        self.assertFalse(hud._recent_menu.isEnabled())

    def test_recent_menu_lists_previews_and_copies_the_chosen_one(self):
        long_text = "A very long dictated sentence that keeps going well past the tray preview limit."
        app, hud = self._hud([("newest & best", "ai"), (long_text, "dictation")])
        hud._refresh_tray()
        self.assertTrue(hud._copy_last_action.isEnabled())
        actions = [a for a in hud._recent_menu.actions() if not a.isSeparator()]
        self.assertEqual(actions[0].text(), "newest && best  ·  AI")
        self.assertTrue(actions[1].text().endswith("…  ·  Dictation"))
        self.assertLessEqual(len(actions[1].text().split("  ·  ")[0]), 48)
        self.assertEqual(actions[-1].text(), "Clear history")
        with patch("main.platforms.clipboard_write", return_value=True) as write:
            actions[1].trigger()
            hud._copy_last_action.trigger()
        self.assertEqual([c.args[0] for c in write.call_args_list], [long_text, "newest & best"])
        actions[-1].trigger()
        self.assertEqual(app.recent_dictations(), [])
        self.assertFalse(hud._recent_menu.isEnabled())

    def test_kept_audio_alone_offers_a_retry_and_clear_history(self):
        import time
        import speech_recovery
        app, hud = self._hud([])
        app._speech_keeper = speech_recovery.SpeechKeeper()
        app._speech_keeper.keep(np.ones(1600, dtype=np.float32), now=time.monotonic())
        hud._refresh_tray()
        self.assertTrue(hud._recent_menu.isEnabled())
        actions = [a for a in hud._recent_menu.actions() if not a.isSeparator()]
        self.assertEqual([a.text() for a in actions], ["Retry kept speech", "Clear history"])
        with patch.object(app, "retry_kept_speech_now", return_value=True) as retry:
            actions[0].trigger()
        retry.assert_called_once_with()
        actions[1].trigger()
        self.assertEqual(app.kept_speech_count(), 0)
        self.assertFalse(hud._recent_menu.isEnabled())

    def test_tooltip_names_the_active_providers(self):
        import indicator
        with patch.object(Config, "effective_stt_provider", return_value="groq"), \
                patch.object(Config, "LLM_PROVIDER", "gemini"):
            self.assertEqual(indicator.tray_tooltip(), "Odicto · Groq speech · Gemini AI")
        with patch.object(Config, "effective_stt_provider", return_value="whisper"), \
                patch.object(Config, "LLM_PROVIDER", "none"):
            self.assertEqual(indicator.tray_tooltip(), "Odicto · Local speech")

    def test_open_log_never_raises(self):
        _, hud = self._hud([])
        with patch("PySide6.QtGui.QDesktopServices.openUrl", side_effect=RuntimeError("no viewer")):
            hud._open_log()

    def test_entry_label_is_one_line(self):
        self.assertEqual(recent_entry_label({"text": "two\nlines", "mode": "live"}), "two lines  ·  Live")


if __name__ == "__main__":
    unittest.main()
