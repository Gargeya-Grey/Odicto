"""Your words are never lost: kept speech, recovery key (F9), tray retry, and opt-in local backup.

Fakes only: no microphone, network, clipboard or keyboard hooks.
"""
import threading
import time
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import numpy as np

import provider_health
import shortcuts
import speech_recovery
import transcriber
from app_state import AppState
from config import Config
from indicator import GuiState, status_label
from tests.test_reliability import app_fixture
from tests.test_setup_appearance import _Roots
from tests.voice_sounds import breath, room, typing, voice
from transcriber import CloudTranscriber

AUDIO = np.ones(1600, dtype=np.float32) * 0.1


def _wait_idle(app, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if app.state == AppState.IDLE and app._cycle is None:
            return True
        time.sleep(0.01)
    return False


class _Base(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        for name, value in {"PLAY_AUDIO_CUES": False, "LOG_TRANSCRIPTS": False,
                            "RETRIGGER_COOLDOWN_MS": 0, "LOCAL_SPEECH_BACKUP": False,
                            "RECOVER_HOTKEY": "f9"}.items():
            stack.enter_context(patch.object(Config, name, value))
        stack.enter_context(patch.object(Config, "effective_stt_provider", return_value="groq"))
        self.paste = stack.enter_context(patch("main.paste_text"))
        self.app = app_fixture()
        self.app._speech_keeper = speech_recovery.SpeechKeeper()
        self.app.recover_hotkey = "f9"  # as _bind_hotkeys records a key that bound
        self.app.last_notice_detail = None
        self.keeper = self.app._speech_keeper

    def fail_capture(self, **kwargs):
        """A dictation whose every speech service fails."""
        self.app.transcriber.transcribe.side_effect = RuntimeError("HTTP 500")
        self.app.process_and_paste(AUDIO, False, **kwargs)
        self.app.transcriber.transcribe.side_effect = None

    def press_recover(self):
        self.app.state = AppState.IDLE
        self.app._recover_speech()
        self.assertTrue(_wait_idle(self.app))

    def keep_item(self, age=1.0, **kwargs):
        seq = self.app._next_speech_seq()
        return self.keeper.keep(AUDIO, now=time.monotonic() - age, seq=seq, **kwargs)

    def tray_retry(self, item, outcome):
        """One explicit tray retry whose cloud call returns ``outcome`` (text or an error)."""
        self.app.state = AppState.IDLE
        epoch = self.app._current_history_epoch()
        item.claimed = True
        call = patch("main.transcribe_cloud_with_failover",
                     **({"side_effect": outcome} if not isinstance(outcome, str)
                        else {"return_value": (outcome, {})}))
        with patch("main.cloud_transcriber_name", return_value="groq"), patch(
                "main.build_cloud_transcriber"), call:
            self.app._retry_kept_for_tray(item, epoch)

    def label(self):
        return status_label(GuiState.ERROR, False, self.app.last_status,
                            notice_detail=self.app.last_notice_detail)


class TestKeptSpeech(_Base):
    def test_cloud_failure_keeps_the_audio_and_loads_no_local_model(self):
        self.fail_capture()
        self.app.transcriber.local_fallback.assert_not_called()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "speech_kept")
        self.assertEqual(len(self.keeper), 1)
        self.assertEqual(self.label(), "Speech failed · F9 to retry")

    def test_a_failed_cohere_dictation_is_kept_too(self):
        # Its model can be gone, and another engine can still make the text.
        self.app.transcriber = MagicMock(spec=["transcribe"])
        with patch.object(Config, "effective_stt_provider", return_value="cohere"):
            self.fail_capture()
        self.assertEqual(self.app.last_status, "speech_kept")
        self.assertEqual(len(self.keeper), 1)

    def test_a_failed_whisper_dictation_is_kept_too(self):
        """A model that is broken or too slow for this computer lost the words."""
        self.app.transcriber = MagicMock(spec=["transcribe"])
        with patch.object(Config, "effective_stt_provider", return_value="whisper"):
            self.fail_capture()
            self.assertEqual((self.app.last_status, len(self.keeper)), ("speech_kept", 1))
            self.app.transcriber.transcribe.return_value = "the words came back"
            self.press_recover()
        self.paste.assert_called_once_with("the words came back")

    def test_cloud_failure_without_bound_key_points_to_the_tray(self):
        self.app.recover_hotkey = ""
        self.fail_capture()
        self.assertEqual(self.label(), "Speech failed · see tray")

    def test_a_chosen_local_backup_still_runs(self):
        self.app.transcriber.transcribe.side_effect = RuntimeError("HTTP 500")
        self.app.transcriber.local_fallback.return_value = "local words"
        with patch.object(Config, "LOCAL_SPEECH_BACKUP", True):
            self.app.process_and_paste(AUDIO, False)
        self.paste.assert_called_once_with("local words")
        self.assertEqual(len(self.keeper), 0)

    def test_words_are_kept_when_the_local_backup_fails_too(self):
        self.app.transcriber.local_fallback.side_effect = RuntimeError("no model")
        with patch.object(Config, "LOCAL_SPEECH_BACKUP", True):
            self.fail_capture()
        self.assertEqual((self.app.last_status, len(self.keeper)), ("speech_kept", 1))

    def test_ai_mode_keeps_the_spoken_words_beside_the_reply(self):
        self.app.transcriber.transcribe.return_value = "कल की मीटिंग का सार लिखो"
        self.app.refiner = MagicMock()
        self.app.refiner.refine.return_value = "A poor answer"
        self.app.process_and_paste(AUDIO, True, pre_context="selected text")
        entries = [(e["mode"], e["text"]) for e in self.app.recent_dictations()]
        self.assertEqual(entries, [("ai", "A poor answer"), ("spoken", "कल की मीटिंग का सार लिखो")])

    def test_raw_dictation_preserves_transcript_when_paste_fails(self):
        self.app.transcriber.transcribe.return_value = "मेरी बात खोनी नहीं चाहिए"
        self.paste.side_effect = RuntimeError("clipboard locked")
        self.app.process_and_paste(AUDIO, False)
        self.assertEqual(self.app.last_status, "error")
        self.assertEqual(self.app.recent_dictations()[0]["text"], "मेरी बात खोनी नहीं चाहिए")
        self.paste.side_effect = None
        self.paste.reset_mock()
        self.press_recover()
        self.paste.assert_called_once_with("मेरी बात खोनी नहीं चाहिए")

    def test_f7_preserves_transcript_when_paste_fails(self):
        self.paste.side_effect = RuntimeError("typing failed")
        self.app.process_and_paste(None, False, pre_transcript="live words", live=True)
        self.assertEqual(self.app.last_status, "error")
        self.assertEqual(self.app.recent_dictations()[0]["text"], "live words")
        self.paste.side_effect = None
        self.paste.reset_mock()
        self.press_recover()
        self.paste.assert_called_once_with("live words", restore_clipboard=False)

    def test_clearing_recent_dictations_drops_kept_speech(self):
        self.fail_capture()
        self.app.clear_recent_dictations()
        self.assertEqual(len(self.keeper), 0)

    def test_f7_tries_cloud_failover_before_keeping_audio(self):
        live_engine = CloudTranscriber("groq")
        self.app._speech_backends = {"groq": live_engine}
        self.app.transcriber = live_engine
        route = {"primary": "groq", "used": "gemini", "failover": True, "error_kind": "rate_limit"}
        with patch.object(Config, "effective_live_stt_provider", return_value="groq"), \
                patch("main.transcribe_cloud_with_failover", return_value=("rescued words", route)) as failover:
            self.app.process_and_paste(AUDIO, False, live=True)
        failover.assert_called_once()
        self.paste.assert_called_once_with("rescued words", restore_clipboard=False)
        self.assertEqual(self.app.last_status, "stt_failover")
        self.assertEqual(len(self.keeper), 0)

    def test_a_live_capture_uses_the_chosen_local_engine_when_that_is_whisper(self):
        live_engine = MagicMock()
        live_engine.local_fallback.return_value = "local words"
        self.app._speech_backends = {"gemini": live_engine}
        with patch.object(Config, "effective_stt_provider", return_value="whisper"), \
                patch.object(Config, "effective_live_stt_provider", return_value="gemini"), \
                patch.object(self.app, "_live_transcribe", side_effect=RuntimeError("HTTP 500")):
            self.app.process_and_paste(AUDIO, False, live=True)
        self.paste.assert_called_once_with("local words", restore_clipboard=False)
        self.assertEqual(len(self.keeper), 0)

    def test_a_live_capture_is_kept_when_its_engine_failed_to_start(self):
        self.app._speech_backends = {}
        with patch.object(Config, "effective_live_stt_provider", return_value="gemini"), \
                patch("main.GeminiTranscriber", side_effect=RuntimeError("no client")):
            self.app.process_and_paste(AUDIO, False, live=True)
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "speech_kept")
        item, _ = self.keeper.claim_newest(time.monotonic())
        self.assertTrue(item.live)


class _Service:
    """A speech service that answers ``answer`` or raises it, once ``first`` is set. None: it never answers."""

    def __init__(self, name, answer, first=None):
        self.provider_name, self.answer, self.first, self.asked = name, answer, first, threading.Event()

    def transcribe(self, audio, mode=None, allow_local_fallback=True):
        self.asked.set()
        if self.first is not None:
            self.first.wait(5)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class TestAnEmptyAnswerIsNoProof(_Base):
    """A service can answer without a word though somebody spoke. Only silence that all agree on is thrown away."""

    VOICE = np.concatenate([room(0.4), voice(1.5), room(0.4)])
    ANSWERS = {"text": "the words", "empty": " ", "dots": "...", "error": RuntimeError("HTTP 503"), "never": None}
    # What happens to a recording without a voice. One with a voice is never thrown away.
    #            the helper: none, text, empty, dots, error, never
    OUTCOMES = {"empty": ("empty", "pasted", "empty", "empty", "kept", "kept"),
                "dots": ("empty", "pasted", "empty", "empty", "kept", "kept"),
                "error": ("kept", "pasted", "kept", "kept", "kept", "kept"),
                "never": ("kept", "pasted", "kept", "kept", "kept", "kept")}

    def setUp(self):
        super().setUp()
        self.over = threading.Event()
        self.addCleanup(self.over.set)
        for target, name, value in ((transcriber, "_slow_after", lambda _audio: 0.02), (transcriber, "FAILOVER_MIN_REMAINING_S", 0.05),
                                    (Config, "GROQ_API_KEY", "synthetic"), (Config, "OPENROUTER_API_KEY", "")):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def dictate(self, audio, chosen, helper):
        """One dictation. The chosen service answers after the helper was asked."""
        self.keeper.clear()
        self.paste.reset_mock()
        second = None if helper is None else _Service("gemini", self.ANSWERS[helper], self.over if helper == "never" else None)
        first = self.over if chosen == "never" else second.asked if second else None
        self.app.transcriber = _Service("groq", self.ANSWERS[chosen], first)
        # Its own health record: a service of the dictation before may still fail, and would count here.
        with patch.object(provider_health, "_singleton", None), patch.object(
                Config, "GEMINI_API_KEY", "synthetic" if second else ""), patch.object(
                transcriber, "build_cloud_transcriber", lambda _name: second), patch.object(
                Config, "STT_DEADLINE_SECONDS", 0.25 if "never" in (chosen, helper) else 20.0):
            self.app.process_and_paste(audio, False)
        if self.paste.called:
            return "pasted"
        self.assertEqual(len(self.keeper), int(self.app.last_status == "speech_kept"))
        return "kept" if len(self.keeper) else self.app.last_status

    def test_whoever_answers_in_whatever_order_no_words_are_lost(self):
        helpers = (None, "text", "empty", "dots", "error", "never")
        for chosen, outcomes in self.OUTCOMES.items():
            for helper, quiet in zip(helpers, outcomes):
                for sound, audio, expected in (("typing", typing(2.0), quiet),
                                               ("voice", self.VOICE, "kept" if quiet == "empty" else quiet)):
                    with self.subTest(sound, chosen=chosen, helper=helper):
                        self.assertEqual(self.dictate(audio, chosen, helper), expected)

    def test_a_mistaken_tap_says_no_speech(self):
        for name, audio in (("quiet", room(1.5)), ("typing", typing(3.0)), ("breath", breath(3.0))):
            with self.subTest(name):
                self.assertEqual(self.dictate(audio, "empty", None), "empty")
                self.assertEqual(self.label(), "No speech")

    def test_an_f7_answer_without_words_beats_neither_the_caption_nor_the_recording(self):
        for final, caption, expected in ((".", "the caption", "the caption"), ("...", "", "the whole recording"),
                                         ("", "…", "the whole recording"), ("the final", "the caption", "the final")):
            with self.subTest(final=final, caption=caption):
                self.paste.reset_mock()
                self.app.transcriber = _Service("groq", "the whole recording")
                self.app.live_preview = caption
                session = MagicMock()
                session.stop.return_value = final
                with patch.object(Config, "effective_live_stt_provider", return_value="groq"):
                    self.app._finish_live_session(session, self.VOICE, self.app._live_epoch)
                self.assertEqual([call.args[0] for call in self.paste.call_args_list], [expected])

    def test_a_local_backup_that_hears_nothing_is_no_proof_either(self):
        self.app.transcriber.local_fallback.return_value = ""
        with patch.object(Config, "LOCAL_SPEECH_BACKUP", True):
            self.fail_capture()
        self.assertEqual((self.app.last_status, len(self.keeper)), ("speech_kept", 1))

    def test_another_engine_brings_the_words_back(self):
        self.assertEqual(self.dictate(self.VOICE, "empty", None), "kept")
        self.app.transcriber = _Service("groq", "the words")
        self.press_recover()
        self.paste.assert_called_once_with("the words")


class TestRecoveryKey(_Base):
    def test_retries_kept_audio_and_pastes_it(self):
        self.fail_capture()
        self.app.transcriber.transcribe.return_value = "the words came back"
        self.press_recover()
        self.paste.assert_called_once_with("the words came back")
        self.assertEqual(self.app.last_status, "speech_recovered")
        self.assertEqual(len(self.keeper), 0)

    def test_a_second_failure_keeps_the_same_audio_once(self):
        self.fail_capture()
        self.app.transcriber.transcribe.side_effect = RuntimeError("HTTP 500")
        self.press_recover()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "speech_kept")
        self.assertEqual(self.label(), "Speech failed · F9 to retry")
        self.assertEqual(len(self.keeper), 1)

    def test_a_recovered_capture_keeps_its_microphone_gap_warning(self):
        import main
        self.app._cycle = main._Cycle(1, gap=True)
        self.fail_capture()
        self.app.transcriber.transcribe.return_value = "words with a gap"
        self.press_recover()
        self.paste.assert_called_once_with("words with a gap")
        self.assertEqual(self.app.last_status, "mic_gap")

    def test_a_recovered_f7_capture_keeps_f7_clipboard_behaviour(self):
        self.keep_item(live=True)
        self.app.transcriber.transcribe.return_value = "live words"
        with patch.object(Config, "effective_live_stt_provider", return_value="groq"):
            self.press_recover()
        self.paste.assert_called_once_with("live words", restore_clipboard=False)

    def test_pastes_the_last_spoken_text_after_a_bad_ai_answer(self):
        self.app._remember_dictation("मेरे अपने शब्द", "spoken")
        self.app._remember_dictation("A poor answer", "ai")
        self.press_recover()
        self.paste.assert_called_once_with("मेरे अपने शब्द")
        self.assertEqual(self.app.last_status, "speech_recovered")

    def test_takes_the_newer_spoken_text_over_an_older_kept_capture(self):
        item = self.keep_item(age=100.0)
        self.app._remember_dictation("the newer words", "dictation")
        self.press_recover()
        self.paste.assert_called_once_with("the newer words")
        got, _ = self.keeper.claim_newest(time.monotonic())
        self.assertIs(got, item)

    def test_takes_a_kept_capture_newer_than_the_spoken_text(self):
        self.app._remember_dictation("the older words", "dictation")
        self.fail_capture()
        self.app.transcriber.transcribe.return_value = "the newer words"
        self.press_recover()
        self.paste.assert_called_once_with("the newer words")

    def test_does_not_skip_newest_capture_while_tray_retry_holds_it(self):
        self.keep_item(age=20.0)
        newest = self.keep_item(age=1.0)
        newest.claimed = True
        self.app.state = AppState.IDLE
        self.app._recover_speech()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "speech_kept")
        self.assertEqual(self.label(), "Speech failed · retrying")

    def test_clearing_during_a_key_retry_drops_its_text(self):
        self.fail_capture()

        def answer(*_args, **_kwargs):
            self.app.clear_recent_dictations()
            return "words the user cleared"
        self.app.transcriber.transcribe.side_effect = answer
        self.press_recover()
        self.paste.assert_not_called()
        self.assertEqual(self.app.recent_dictations(), [])

    def test_clearing_right_before_paste_aborts_recovery_insertion(self):
        self.fail_capture()
        self.app.transcriber.transcribe.return_value = "words cleared before paste"
        cleared_once = [False]
        real_lock = self.app._lifecycle_lock

        class _Gate:
            def __enter__(_self):
                real_lock.acquire()
                if not cleared_once[0]:
                    cleared_once[0] = True
                    self.app.clear_recent_dictations()
                return _self

            def __exit__(_self, *args):
                real_lock.release()

        self.app._lifecycle_lock = _Gate()
        self.press_recover()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "nothing_to_recover")
        self.assertEqual(self.app.recent_dictations(), [])

    def test_expired_audio_cannot_paste_when_ten_minutes_elapse_during_retry(self):
        item = self.keep_item(age=speech_recovery.KEEP_SECONDS - 0.5)

        def slow_stt(*_args, **_kwargs):
            item.kept_at -= 5.0  # past KEEP_SECONDS by the time STT returns
            return "too late"

        self.app.transcriber.transcribe.side_effect = slow_stt
        self.press_recover()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "nothing_to_recover")
        self.assertEqual(len(self.keeper), 0)
        self.assertEqual(self.app.recent_dictations(), [])

    def test_empty_or_punctuation_key_retry_keeps_audio(self):
        self.fail_capture()
        self.app.transcriber.transcribe.return_value = "..."
        self.press_recover()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "empty")
        self.assertEqual(len(self.keeper), 1)

    def test_says_so_when_there_is_nothing_to_bring_back(self):
        self.app.state = AppState.IDLE
        self.app._recover_speech()
        self.paste.assert_not_called()
        self.assertEqual(self.app.last_status, "nothing_to_recover")

    def test_does_nothing_during_a_capture(self):
        self.app._remember_dictation("words", "spoken")
        self.app.state = AppState.RECORDING
        self.app._recover_speech()
        self.paste.assert_not_called()


class TestTrayRetry(_Base):
    def test_tray_retries_newest_kept_audio_without_pasting_and_f9_pastes_it(self):
        self.app.state = AppState.IDLE
        self.keep_item(age=1.0)
        with patch("main.cloud_transcriber_name", return_value="groq"), patch(
                "main.build_cloud_transcriber"), patch(
                "main.transcribe_cloud_with_failover", return_value=("tray words", {})):
            self.assertTrue(self.app.retry_kept_speech_now())
            end = time.monotonic() + 3.0
            while self.app.last_status != "speech_ready" and time.monotonic() < end:
                time.sleep(0.01)
        self.assertEqual(self.app.recent_dictations()[0]["text"], "tray words")
        self.assertEqual(self.app.recent_dictations()[0]["mode"], "spoken")
        self.paste.assert_not_called()
        self.assertEqual(self.label(), "Text ready · F9 to paste")
        self.assertFalse(self.app.retry_kept_speech_now())
        self.press_recover()
        self.paste.assert_called_once_with("tray words")

    def test_tray_recovered_f7_capture_keeps_f7_clipboard_behaviour_on_f9(self):
        item = self.keep_item(age=1.0, live=True)
        self.tray_retry(item, "live tray words")
        self.paste.assert_not_called()
        self.press_recover()
        self.paste.assert_called_once_with("live tray words", restore_clipboard=False)

    def test_tray_retry_points_to_tray_when_key_not_bound(self):
        self.app.recover_hotkey = ""
        self.tray_retry(self.keep_item(), "recovered words")
        self.assertEqual(self.label(), "Text ready · see tray")

    def test_tray_retry_points_to_tray_when_newer_capture_is_still_kept(self):
        older = self.keep_item(age=10.0)
        self.keep_item(age=1.0)
        self.tray_retry(older, "older words")
        self.assertEqual(self.label(), "Text ready · see tray")

    def test_tray_retry_points_to_tray_when_newer_dictation_exists(self):
        older = self.keep_item(age=10.0)
        self.app._remember_dictation("newer words", "dictation")
        self.tray_retry(older, "older words")
        self.assertEqual(self.label(), "Text ready · see tray")

    def test_tray_retry_uses_live_provider_for_f7_capture(self):
        item = self.keep_item(live=True)
        item.claimed = True
        epoch = self.app._current_history_epoch()
        with patch.object(Config, "effective_live_stt_provider", return_value="openrouter"), \
                patch("main.cloud_transcriber_name", return_value="groq"), \
                patch("main.build_cloud_transcriber") as build, \
                patch("main.transcribe_cloud_with_failover", return_value=("live words", {})):
            self.app._retry_kept_for_tray(item, epoch)
        build.assert_called_once_with("openrouter")

    def test_tray_retry_keeps_audio_on_empty_or_punctuation_answer(self):
        for reply in ("", "..."):
            with self.subTest(reply=reply):
                self.keeper.clear()
                item = self.keep_item()
                self.tray_retry(item, reply)
                self.assertIsNotNone(item.audio)
                self.assertFalse(item.claimed)
                self.assertEqual(len(self.keeper), 1)
                self.assertEqual(self.app.recent_dictations(), [])

    def test_tray_retry_stalled_ends_at_deadline_and_drops_late_answer(self):
        item = self.keep_item()
        release = threading.Event()
        self.addCleanup(release.set)
        with patch("main.effective_stt_deadline", return_value=0.2):
            started = time.monotonic()
            self.tray_retry(item, lambda *a, **k: release.wait(5) and ("late words", {}))
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertFalse(item.claimed)
        release.set()
        time.sleep(0.05)
        self.assertEqual(self.app.recent_dictations(), [])

    def test_tray_retry_drops_result_if_cleared_or_expired_mid_call(self):
        item = self.keep_item()

        def answer(*_args, **_kwargs):
            self.app.clear_recent_dictations()
            return "cleared words", {}

        self.tray_retry(item, answer)
        self.assertEqual(self.app.recent_dictations(), [])
        self.assertEqual(len(self.keeper), 0)

        expiring = self.keep_item(age=speech_recovery.KEEP_SECONDS - 0.5)

        def slow(*_args, **_kwargs):
            expiring.kept_at -= 5.0
            return "expired words", {}

        self.tray_retry(expiring, slow)
        self.assertEqual(self.app.recent_dictations(), [])
        self.assertEqual(len(self.keeper), 0)


class TestRecoveryKeyConfig(unittest.TestCase):
    def check(self, value, **extra):
        defaults = dict(RECOVER_HOTKEY=value, HOTKEY="ctrl+grave",
                        AI_HOTKEY="ctrl+shift+grave", AI_MODIFIER="", LIVE_HOTKEY="f7",
                        POLISH_HOTKEY="f8", CANCEL_HOTKEY="esc", RESET_CONTEXT_HOTKEY="f5",
                        CTRL_KEEP_CONTEXT_KEYS=("f6",))
        defaults.update(extra)
        with patch.multiple(Config, **defaults):
            return shortcuts.usable(Config.shortcut_values())[0]["RECOVER_HOTKEY"]

    def test_valid_keys_bind(self):
        for value in ("f9", "f12", "ctrl+alt+r"):
            self.assertEqual(self.check(value), value)

    def test_typing_keys_unknown_modifiers_and_conflicts_give_the_standard_key(self):
        for value in ("bogus+f9", "a", "grave", "space", "enter", "not-a-real-key", "f7", "ctrl+f8"):
            self.assertEqual(self.check(value), "f9", value)

    def test_legacy_ai_modifier_conflict_disables_recovery_key(self):
        self.assertEqual(self.check("f9", AI_HOTKEY="", AI_MODIFIER="f9"), "")
        self.assertEqual(self.check("f9", AI_HOTKEY="ctrl+shift+grave", AI_MODIFIER="f9"), "f9")

    def bind(self, failure):
        app = app_fixture()

        def hook(key, *_args, **_kwargs):
            if key == "f9":
                raise failure
        with patch.multiple(Config, HOTKEY="ctrl+grave", AI_HOTKEY="ctrl+shift+grave",
                            AI_MODIFIER="", POLISH_HOTKEY="f8", LIVE_HOTKEY="f7",
                            CANCEL_HOTKEY="esc", RESET_CONTEXT_HOTKEY="f5",
                            RECOVER_HOTKEY="f9"), \
                patch("main.ensure_can_bind_hotkeys"), \
                patch("main.platforms.hotkey_backend_name", return_value="x11"), \
                patch("main.platforms.hook_key", side_effect=hook) as bound:
            app._bind_hotkeys()
        keys = [call.args[0] for call in bound.call_args_list]
        self.assertIn("grave", keys)
        self.assertIn("esc", keys)
        self.assertEqual(app.recover_hotkey, "")

    def test_a_key_another_app_owns_leaves_dictation_bound(self):
        self.bind(RuntimeError("Another application owns X11 shortcut 'f9'; choose another shortcut."))

    def test_a_key_the_backend_does_not_know_leaves_dictation_bound(self):
        self.bind(ValueError("Unknown X11 shortcut key: 'f9'"))


class TestBackupSwitchOnSetup(_Roots):
    def test_a_save_keeps_a_disabled_recovery_or_cancel_key_disabled(self):
        import setup_web
        self._write_env({"RECOVER_HOTKEY": "", "CANCEL_HOTKEY": ""})
        setup_web.merge_env({"POLISH_MODEL": "custom/model"})
        values = setup_web.read_env()
        self.assertEqual(values.get("RECOVER_HOTKEY"), "")
        self.assertEqual(values.get("CANCEL_HOTKEY"), "")

    def test_a_hand_written_yes_shows_the_switch_on(self):
        import setup_web
        for value in ("yes", "1", "TRUE"):
            self._write_env({"LOCAL_SPEECH_BACKUP": value})
            page = setup_web._page()
            self.assertIn('data-select="LOCAL_SPEECH_BACKUP" aria-labelledby="t_local_backup" checked',
                          page, value)
            self.assertIn('<option value="true" selected>On</option>', page, value)


if __name__ == "__main__":
    unittest.main()
