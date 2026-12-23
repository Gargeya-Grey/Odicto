"""F7 live captions fail: the leaf says why and that the text still arrives, naming the speech
service the pipeline really uses. No pixels compared."""

from __future__ import annotations

import itertools
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

import hud_leaf as hl
from app_state import AppState
from config import Config
from indicator import GuiState, LIVE_FAILURE_LABELS, live_failure_message, status_label
from tests.test_hud_motion import _close, _hud, _read

KEY = "live_key_rejected"
FAILED = "live_unavailable"
SERVICE = {"groq": "Groq", "openrouter": "OpenRouter", "whisper": "local Whisper",
           "gemini": "local Whisper"}


def _live(status, preview="", provider="whisper"):
    with patch.object(Config, "effective_stt_provider", return_value=provider):
        app, hud = _hud(state=AppState.RECORDING, live_active=True, live_preview=preview,
                        last_status=status)
        hud._sync_from_app()
        hud._live_failure_text()   # reads the provider while it is patched
    return app, hud


def _drawn(hud):
    """The strings painted where the F7 words go, and the rect of their two rows."""
    seen = []

    class Spy(QPainter):
        def drawText(self, *args):
            if len(args) == 2 and isinstance(args[1], str):
                seen.append(args[1])
            return super().drawText(*args)

    rect = QRectF(16, 16, hl.CAPTION_W, 2 * hl.CAPTION_LINE)
    image = QImage(int(rect.width()) + 32, int(rect.height()) + 32, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = Spy(image)
    hud._paint_caption(painter, rect, 1.0)
    painter.end()
    return seen, rect


class TestLiveFailureText(unittest.TestCase):
    def test_a_rejected_key_names_the_service_that_makes_the_text(self):
        for effective, service in SERVICE.items():
            with patch.object(Config, "effective_stt_provider", return_value=effective),                     patch.object(Config, "LOCAL_SPEECH_BACKUP", True):
                message = live_failure_message(KEY, Config.live_key_rejected_stt_provider())
            self.assertEqual(
                message, f"Gemini key rejected. Your text still goes through {service} when you tap F7.")

    def test_without_a_local_backup_a_rejected_gemini_key_keeps_the_words(self):
        with patch.object(Config, "effective_stt_provider", return_value="gemini"),                 patch.object(Config, "LOCAL_SPEECH_BACKUP", False),                 patch.object(Config, "RECOVER_HOTKEY", "f9"):
            message = live_failure_message(KEY, Config.live_key_rejected_stt_provider())
            with patch.object(Config, "RECOVER_HOTKEY", ""):
                keyless = live_failure_message(KEY, Config.live_key_rejected_stt_provider())
        self.assertEqual(message, "Gemini key rejected. F9 retries your kept words; "
                                  "saving in Setup restarts Odicto and drops them.")
        self.assertEqual(keyless, "Gemini key rejected. Your words are kept; "
                                  "saving in Setup restarts Odicto and drops them.")

    def test_a_failed_live_call_says_the_text_still_arrives(self):
        for provider in SERVICE:
            self.assertEqual(live_failure_message(FAILED, provider),
                             "Live captions failed. Your text still arrives when you tap F7.")

    def test_other_statuses_have_no_message(self):
        for status in (None, "success", "finalizing", "error"):
            self.assertEqual(live_failure_message(status, "groq"), "")

    def test_the_leaf_label_is_captions_off_for_both_statuses(self):
        self.assertEqual(set(LIVE_FAILURE_LABELS), {KEY, FAILED})
        for status in (KEY, FAILED):
            self.assertEqual(status_label(GuiState.RECORDING, False, status), "Captions off")
            self.assertEqual(status_label(GuiState.RECORDING, True, status), "Captions off")
        self.assertEqual(status_label(GuiState.RECORDING), "Listening")

    def test_the_named_provider_is_the_normal_one_and_gemini_gives_way_to_whisper(self):
        for backup, gemini_gives_way_to in ((True, "whisper"), (False, "")):
            for effective, used in (("whisper", "whisper"), ("groq", "groq"),
                                    ("openrouter", "openrouter"), ("gemini", gemini_gives_way_to)):
                with patch.object(Config, "effective_stt_provider", return_value=effective),                         patch.object(Config, "LOCAL_SPEECH_BACKUP", backup):
                    self.assertEqual(Config.live_key_rejected_stt_provider(), used, effective)


class TestLiveFailureOnTheLeaf(unittest.TestCase):
    def test_the_leaf_shows_the_whole_message_in_two_even_lines(self):
        for status in (KEY, FAILED):
            for effective in SERVICE:
                with self.subTest(status=status, provider=effective):
                    _, hud = _live(status, provider=effective)
                    try:
                        seen, rect = _drawn(hud)
                        with patch.object(Config, "effective_stt_provider",
                                          return_value=effective):
                            expected = live_failure_message(
                                status, Config.live_key_rejected_stt_provider())
                        self.assertEqual(" ".join(seen), expected)
                        self.assertEqual(len(seen), 2)
                        widths = [hud._fm_caption.horizontalAdvance(line) for line in seen]
                        self.assertLessEqual(max(widths), rect.width(), seen)
                        self.assertGreater(min(widths), 0.6 * max(widths), f"a stray last word: {seen}")
                        hud._sync_geometry()
                        self.assertEqual(hud._pill_h, hl.CAPTION_H)   # the leaf has room for both
                    finally:
                        _close(hud)

    def test_the_message_replaces_captions_that_arrived(self):
        """Old words would stand there as if they were still being heard."""
        app, hud = _live(None, preview="hello there this is live")
        try:
            for _ in range(80):
                hud._advance_caption(0.016)
            self.assertEqual(_drawn(hud)[0], ["hello there this is live"])
            app.last_status = KEY
            hud._advance_caption(0.016)
            seen, _ = _drawn(hud)
            self.assertIn("rejected", " ".join(seen))
            self.assertNotIn("hello", " ".join(seen))
            self.assertEqual(hud._label_for(GuiState.RECORDING, False), "Captions off")
        finally:
            _close(hud)

    def test_after_the_second_tap_the_captions_that_arrived_come_back(self):
        """The text is being made: the message about tapping F7 has done its work."""
        app, hud = _live(FAILED, preview="hello there this is live")
        try:
            hud._advance_caption(0.016)
            self.assertIn("failed", " ".join(_drawn(hud)[0]))
            app.state, app.live_active, app.last_status = AppState.PROCESSING, False, "finalizing"
            hud._sync_from_app()
            for _ in range(80):
                hud._advance_caption(0.016)
            self.assertEqual(" ".join(hud._cap_lines), "hello there this is live")
        finally:
            _close(hud)

    def test_the_reason_stays_until_the_label_takes_its_place(self):
        """After the second tap it fades. It must not turn into "Speak, then tap" on the way."""
        clock = [1000.0]
        with patch("indicator.time.monotonic", lambda: clock[0]):
            app, hud = _live(FAILED)

            def read(frames):
                for _ in range(frames):
                    clock[0] += 1 / 60
                    hud._on_tick()
                    yield " ".join(_read(hud))

            try:
                reason = live_failure_message(FAILED, "whisper")
                self.assertEqual(list(read(90))[-1], reason)
                app.state, app.live_active, app.last_status = AppState.PROCESSING, False, "finalizing"
                hud._sync_from_app()
                seen = [text for text in read(40) if text]
                self.assertEqual([text for text, _ in itertools.groupby(seen)], [reason, status_label(GuiState.PROCESSING, False, "finalizing")])
            finally:
                _close(hud)

    def test_without_a_failure_the_leaf_asks_for_speech(self):
        _, hud = _live(None)
        try:
            self.assertEqual(_drawn(hud)[0], ["Speak, then tap F7 to insert"])
        finally:
            _close(hud)

    def test_the_message_follows_a_change_of_status(self):
        app, hud = _live(FAILED)
        try:
            self.assertIn("failed", " ".join(_drawn(hud)[0]))
            app.last_status = KEY
            self.assertIn("rejected", " ".join(_drawn(hud)[0]))
            app.last_status = None
            self.assertEqual(_drawn(hud)[0], ["Speak, then tap F7 to insert"])
        finally:
            _close(hud)


if __name__ == "__main__":
    unittest.main()
