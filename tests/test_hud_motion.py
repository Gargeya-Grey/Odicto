"""HUD motion and paste-delivery contract. No real paste, microphone or hooks.

Done shows on the frame the text is delivered; the clipboard wait and
PROCESSING still run until the restore finishes.

The widget (indicator.DictationIndicator) owns the state, the clock and the window. The look
is hud_leaf.LeafPainter (tests/test_hud_leaf.py). These tests check what the widget feeds the
painter and when it repaints. They never compare pixels (docs/engineering-notes.md, 3.5).
"""

from __future__ import annotations

import contextlib
import dataclasses
import io
import itertools
import math
import os
import random
import re
import statistics
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import hud_leaf as hl
import indicator
import typer
from app_state import AppState
from config import Config
from indicator import (
    GuiState,
    _BLEED,
    _DT_MAX,
    _STEM_SETTLE_S,
    cubic_bezier,
)
from tests.test_clipboard_safety import ClipboardSafetyBase
from tests.test_reliability import app_fixture

FIELDS = tuple(f.name for f in dataclasses.fields(hl.Opening))


def _qt_app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _hud(**attrs):
    from indicator import DictationIndicator

    _qt_app()
    app = MagicMock()
    app.state = AppState.IDLE
    app.last_status = None
    app.use_llm = False
    app.ready = True
    app.recorder = None
    app.live_active = False
    app.live_preview = ""
    for name, value in attrs.items():
        setattr(app, name, value)
    hud = DictationIndicator(app)
    return app, hud


def _close(hud) -> None:
    hud._tick.stop()
    hud._hide_timer.stop()
    hud.close()


def _read(hud) -> list[str]:
    """What is written on the pill now: every string the widget paints, each one once."""
    from PySide6.QtGui import QPainter

    seen: dict[str, None] = {}

    class Reader(QPainter):
        def drawText(self, *args):
            seen.update(dict.fromkeys(a for a in args if isinstance(a, str)))
            return super().drawText(*args)

    with patch("indicator.QPainter", Reader):
        hud.grab()
    return list(seen)


def _settle(hud) -> None:
    """Jump to the end of every animation, the way real time would."""
    for tween in (hud._w_tw, hud._h_tw):
        tween.snap(tween.b)
    hud._phase = "open"
    hud._phase_t0 = indicator.clock() - 10.0
    hud._glyph_fade = 1.0
    hud._voice.clear()


class TestCubicBezier(unittest.TestCase):
    """The one easing primitive: CSS cubic-bezier(x1, y1, x2, y2)."""

    def test_the_linear_curve_is_the_identity(self):
        linear = cubic_bezier(0.0, 0.0, 1.0, 1.0)
        for i in range(11):
            self.assertAlmostEqual(linear(i / 10), i / 10, places=6)

    def test_a_symmetric_curve_is_slow_at_both_ends(self):
        ease_in_out = cubic_bezier(0.42, 0.0, 0.58, 1.0)
        self.assertAlmostEqual(ease_in_out(0.5), 0.5, places=6)
        self.assertLess(ease_in_out(0.25), 0.25)
        self.assertGreater(ease_in_out(0.75), 0.75)

    def test_clamps_outside_the_unit_range(self):
        curve = cubic_bezier(0.2, 0.0, 0.0, 1.0)
        self.assertEqual(curve(-0.5), 0.0)
        self.assertEqual(curve(1.5), 1.0)


class TestLeafWidth(unittest.TestCase):
    """The window and the label width follow the painter's own fit."""

    def test_the_target_label_width_is_the_painters_fit(self):
        from PySide6.QtGui import QFontMetricsF

        app, hud = _hud(state=AppState.PROCESSING, use_llm=True)
        try:
            hud._sync_from_app()
            metrics = QFontMetricsF(hud._font)
            with_ai = metrics.horizontalAdvance("Thinking") + 24.0   # the AI glyph and its gap
            self.assertAlmostEqual(hud._label_target, with_ai, places=6)
            app.use_llm = False
            hud._sync_from_app()  # "Transcribing", no AI mark
            self.assertAlmostEqual(hud._label_target, metrics.horizontalAdvance("Transcribing"),
                                   places=6)
        finally:
            _close(hud)

    def test_listening_reserves_room_for_the_dots(self):
        from PySide6.QtGui import QFontMetricsF

        _, hud = _hud(state=AppState.RECORDING)
        try:
            hud._sync_from_app()
            word = QFontMetricsF(hud._font).horizontalAdvance("Listening")
            self.assertAlmostEqual(hud._label_target, word + 17.0, places=6)
        finally:
            _close(hud)

    def test_a_long_label_is_wider_than_a_short_one(self):
        app, hud = _hud()
        try:
            hud.gui_state = GuiState.SUCCESS
            done = hud._layout_target()[0]
            app.last_status = "clipboard_not_restored"
            self.assertGreater(hud._layout_target()[0], done + 40.0)
        finally:
            _close(hud)

    def test_the_window_covers_the_leaf_and_the_shadow(self):
        app, hud = _hud(state=AppState.PROCESSING, use_llm=True)
        try:
            hud._sync_from_app()
            self.assertEqual(hud._canvas_w % 4, 0)
            self.assertEqual(hud._canvas_h % 4, 0)
            self.assertGreaterEqual(hud._canvas_w, hl.leaf_width(hud._label_target) + 2 * _BLEED)
            self.assertGreaterEqual(hud._canvas_h, hl.LEAF_H + 2 * _BLEED)
            self.assertEqual(_BLEED, 32)  # the painter's shadow reaches 28 px; 12 px of rise
            app.state = AppState.RECORDING
            app.live_active = True
            hud._sync_from_app()
            self.assertGreaterEqual(hud._canvas_w, hl.leaf_width(hl.CAPTION_W) + 2 * _BLEED)
            self.assertGreaterEqual(hud._canvas_h, hl.CAPTION_H + 2 * _BLEED)
            self.assertEqual(hl.CAPTION_H, 56)  # leaf 36 + one more line of 20
        finally:
            _close(hud)


class TestPasteDelivery(ClipboardSafetyBase):
    def _order(self):
        order = []
        self.mocks["send_paste"].side_effect = lambda: order.append("paste")
        self.mocks["send_text_bulk"].side_effect = lambda text: order.append("typed") or True
        self.on_window = lambda t: order.append("window")
        return order

    def _run(self, order, **kwargs):
        with patch("typer.time.sleep", side_effect=lambda s: order.append(("sleep", s))):
            typer.paste_text("transcript", on_delivered=lambda: order.append("delivered"),
                             **kwargs)

    def test_paste_reports_delivery_before_the_restore_sleep(self):
        order = self._order()
        self._run(order)
        i_paste = order.index("paste")
        i_done = order.index("delivered")
        i_floor = order.index(("sleep", 0.15))
        self.assertLess(i_paste, i_done)
        self.assertLess(i_done, i_floor)
        self.assertLess(i_done, order.index("window"))
        self.assertEqual(self.clip.text, "user clip")  # the restore still ran

    def test_live_paste_without_restore_reports_delivery(self):
        order = self._order()
        self._run(order, restore_clipboard=False)
        self.assertLess(order.index("paste"), order.index("delivered"))

    def test_terminal_typing_reports_delivery(self):
        order = self._order()
        self.mocks["foreground_is_terminal"].return_value = True
        with patch.object(Config, "TYPE_IN_TERMINAL", True):
            self._run(order)
        self.assertEqual(order[-2:], ["typed", "delivered"])

    def test_type_instead_reports_delivery(self):
        order = self._order()
        self.clip.non_text = b"image"
        self.clip.complete = False
        self._run(order)
        self.assertNotIn("paste", order)
        self.assertEqual(order[-2:], ["typed", "delivered"])

    def test_failed_injection_never_reports_delivery(self):
        delivered = []
        self.mocks["send_paste"].side_effect = RuntimeError("blocked")
        with patch("typer.time.sleep"), self.assertRaises(RuntimeError):
            typer.paste_text("transcript", on_delivered=lambda: delivered.append(1))
        self.assertEqual(delivered, [])

    def test_callback_error_does_not_skip_the_restore(self):
        def boom():
            raise RuntimeError("hud fault")

        with patch("typer.time.sleep"):
            typer.paste_text("transcript", on_delivered=boom)
        self.assertEqual(self.clip.text, "user clip")

    def test_thread_hook_is_used_and_cleared(self):
        delivered = []
        with patch("typer.time.sleep"), typer.delivery_callback(lambda: delivered.append(1)):
            typer.paste_text("transcript")
        self.assertEqual(delivered, [1])
        with patch("typer.time.sleep"):
            typer.paste_text("transcript")
        self.assertEqual(delivered, [1])


class TestPipelineDelivery(unittest.TestCase):
    def test_delivery_sets_done_while_still_processing(self):
        app = app_fixture()
        seen = {}

        def paste(text, **kwargs):
            typer._delivered(None)  # what the real paste_text does after the chord
            seen.update(delivered=app.paste_delivered, status=app.last_status,
                        state=app.state)

        with patch("main.paste_text", side_effect=paste), \
                patch.object(Config, "POLISH_DICTATION", False):
            app.process_and_paste(np.zeros(10), False)
        self.assertEqual(seen, {"delivered": True, "status": "success",
                                "state": AppState.PROCESSING})
        self.assertEqual(app.last_status, "success")
        self.assertEqual(app.state, AppState.IDLE)
        self.assertFalse(app.paste_delivered)

    def test_notice_after_delivery_replaces_done(self):
        app = app_fixture()
        app._paste_restore_failed = lambda: True

        with patch("main.paste_text", side_effect=lambda text, **kw: typer._delivered(None)), \
                patch.object(Config, "POLISH_DICTATION", False):
            app.process_and_paste(np.zeros(10), False)
        self.assertEqual(app.last_status, "clipboard_not_restored")


class TestHudDeliverySync(unittest.TestCase):
    def test_processing_with_delivery_shows_success(self):
        app, hud = _hud(state=AppState.PROCESSING, paste_delivered=True, last_status="success")
        try:
            hud._sync_from_app()
            self.assertEqual(hud.gui_state, GuiState.SUCCESS)
            # The clipboard wait is still running: no auto-hide yet.
            self.assertFalse(hud._hide_timer.isActive())

            app.state = AppState.IDLE
            hud._sync_from_app()
            self.assertEqual(hud.gui_state, GuiState.SUCCESS)
            self.assertTrue(hud._hide_timer.isActive())
            self.assertLessEqual(hud._hide_timer.interval(), 1200)
        finally:
            _close(hud)

    def test_processing_without_delivery_stays_processing(self):
        for flag in (None, False):
            with self.subTest(flag=flag):
                attrs = {"state": AppState.PROCESSING}
                if flag is not None:
                    attrs["paste_delivered"] = flag
                app, hud = _hud(**attrs)
                if flag is None:
                    del app.paste_delivered  # attribute absent
                try:
                    hud._sync_from_app()
                    self.assertEqual(hud.gui_state, GuiState.PROCESSING)
                finally:
                    _close(hud)

    def test_magicmock_flag_is_not_delivery(self):
        app, hud = _hud(state=AppState.PROCESSING)  # paste_delivered is a MagicMock
        try:
            hud._sync_from_app()
            self.assertEqual(hud.gui_state, GuiState.PROCESSING)
        finally:
            _close(hud)

    def test_label_change_eases_width_without_resizing_each_frame(self):
        app, hud = _hud(state=AppState.PROCESSING, paste_delivered=True, last_status="success")
        try:
            hud._sync_from_app()
            _settle(hud)
            done_w = hud._label_target
            resizes = []
            real = hud.setFixedSize
            with patch.object(hud, "setFixedSize",
                              side_effect=lambda *a: resizes.append(a) or real(*a)):
                app.state = AppState.IDLE
                app.last_status = "clipboard_not_restored"
                hud._sync_from_app()
                self.assertGreater(hud._label_target, done_w)
                # The window grew once, up front, to hold the target.
                self.assertEqual(len(resizes), 1)
                self.assertGreaterEqual(hud._canvas_w,
                                        hl.leaf_width(hud._label_target) + 2 * _BLEED)
                self.assertEqual(hud._w_tw.b, hud._label_target)
                start = indicator.clock()
                values = [hud._w_tw.value(start + i * 0.016) for i in range(60)]
                for _ in range(30):
                    hud._on_tick()
                self.assertEqual(len(resizes), 1, "the window resized again while the width eased")
            self.assertGreaterEqual(values[0], done_w)
            self.assertLess(values[0], hud._label_target)
            self.assertEqual(values, sorted(values))                  # one smooth move
            self.assertLessEqual(max(values), hud._label_target)      # no overshoot
            self.assertEqual(values[-1], hud._label_target)           # and it ends exactly
        finally:
            _close(hud)

    def test_a_label_change_with_no_state_change_is_not_clipped(self):
        """F7 stop: 'Finalizing', then the app clears last_status and the label is 'Transcribing'."""
        from PySide6.QtGui import QFontMetricsF

        app, hud = _hud(state=AppState.PROCESSING, last_status="finalizing")
        try:
            hud._sync_from_app()
            _settle(hud)
            finalizing_w = hud._label_target
            app.last_status = None  # process_and_paste starts: same state, longer word
            need = QFontMetricsF(hud._font).horizontalAdvance("Transcribing")
            self.assertGreater(need, finalizing_w, "the premise: the longer word needs a wider label")
            hud._on_tick()  # one tick refits the label
            self.assertAlmostEqual(hud._label_target, need, places=6)
            frame = hud._leaf_frame(indicator.clock() + 2.0)  # after the spring has settled
            self.assertEqual(frame.label, "Transcribing")
            self.assertEqual(frame.label_w, hud._label_target)
            self.assertGreaterEqual(frame.label_w, need)
        finally:
            _close(hud)

    def test_hide_plays_the_exit_then_hides(self):
        app, hud = _hud(state=AppState.RECORDING)
        try:
            hud._sync_from_app()
            _settle(hud)
            hud._do_hide()
            self.assertEqual(hud._phase, "leaving")
            self.assertTrue(hud.isVisible(), "the exit must play on screen")
            start = hud._phase_t0
            self.assertEqual(hud._opening(start), hl.OPEN)
            self.assertLess(hud._opening(start + 0.2).open_h, 1.0)
            self.assertEqual(hud._opening(start + 0.2).content, 0.0)
            end = start + hl.LEAVE_S + 0.01
            hud._advance_phase(end)
            self.assertEqual(hud._phase, "hidden")
            self.assertEqual(hud._opening(end).fade, 0.0)
            self.assertFalse(hud.isVisible())
        finally:
            _close(hud)

    def test_a_hide_during_the_entry_starts_from_the_current_opening_and_never_grows(self):
        app, hud = _hud(state=AppState.RECORDING)
        try:
            hud._sync_from_app()
            now = indicator.clock()
            hud._phase, hud._phase_t0 = "entering", now - 0.3
            base = hud._opening(now)
            self.assertNotEqual(base, hl.OPEN)
            self.assertGreater(base.open_h, 0.0)
            hud._begin_leave(now)
            self.assertEqual(hud._phase, "leaving")
            self.assertEqual(hud._opening(now), base)
            for i in range(0, 130):
                o = hud._opening(now + i * 0.004)
                for name in FIELDS:
                    self.assertLessEqual(getattr(o, name), getattr(base, name), (i, name))
            self.assertEqual(hud._opening(now + hl.LEAVE_S).fade, 0.0)
        finally:
            _close(hud)

    def test_a_show_during_the_exit_opens_again_from_where_the_exit_is(self):
        app, hud = _hud(state=AppState.RECORDING)
        try:
            hud._sync_from_app()
            _settle(hud)
            now = indicator.clock()
            hud._begin_leave(now)
            later = now + 0.08
            closing = hud._opening(later)
            self.assertLess(closing.tip, 1.0)
            hud._begin_show(later)
            self.assertEqual(hud._phase, "entering")
            self.assertEqual(hud._opening(later), closing)  # no jump at the turn
            previous = closing
            for i in range(1, 60):
                o = hud._opening(later + i * 0.012)
                for name in FIELDS:
                    self.assertGreaterEqual(getattr(o, name), getattr(previous, name), (i, name))
                previous = o
            self.assertEqual(hud._opening(later + hl.ENTER_S), hl.OPEN)
        finally:
            _close(hud)

    def test_a_show_during_the_exit_does_not_play_the_vein_sweep_again(self):
        app, hud = _hud(state=AppState.RECORDING)
        try:
            hud._sync_from_app()
            _settle(hud)
            now = indicator.clock()
            hud._begin_leave(now)
            hud._begin_show(now + 0.15)
            for t in (0.0, 0.2, 0.4, 0.6):
                frame = hud._leaf_frame(now + 0.15 + t)
                self.assertGreaterEqual(frame.since_enter, 1.1 * hl.ENTER_S, t)  # past the sweep
        finally:
            _close(hud)


class TestLiveCaption(unittest.TestCase):
    """F7 captions: wrapped, revealed smoothly, never wider than their room on the leaf."""

    def _live(self, preview=""):
        app, hud = _hud(state=AppState.RECORDING, live_active=True, live_preview=preview)
        hud._sync_from_app()
        return app, hud

    def _words_image(self, hud, **kwargs):
        """The words painted alone: (image, the rect of their two rows, the strings drawn)."""
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter

        drawn = []

        class Spy(QPainter):
            def drawText(self, *args):
                if len(args) == 2 and isinstance(args[1], str):
                    drawn.append(args[1])
                return super().drawText(*args)

        rect = QRectF(16, 16, hl.CAPTION_W, 2 * hl.CAPTION_LINE)
        image = QImage(int(rect.width()) + 32, int(rect.height()) + 32,
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = Spy(image)
        hud._paint_caption(painter, rect, 1.0, **kwargs)
        painter.end()
        return image, rect, drawn

    def test_wrap_words_breaks_greedily_and_keeps_long_words_whole(self):
        from indicator import wrap_words

        def lines(text, room):
            return wrap_words(text, len, room)
        self.assertEqual(lines([], 100), [])
        self.assertEqual(lines([" aaa", " bbb", " cc"], 10), [(0, 3)])   # "aaa bbb cc" fits: a line starts without its space
        self.assertEqual(lines([" aaa", " bbb", " ccc"], 10), [(0, 2), (2, 3)])
        self.assertEqual(lines([" aaa", "bbb", "cccc"], 10), [(0, 3)])   # no space between them
        self.assertEqual(lines([" aa", " bbbbbbbbbbbbbbb", " cc"], 10), [(0, 1), (1, 2), (2, 3)])
        words = [" word"] * 40
        for end in range(41):   # and more words leave the lines before them as they are
            whole = lines(words, 26)
            self.assertEqual(lines(words[:end], 26), [(a, min(b, end)) for a, b in whole if a < end])

    def test_a_line_is_as_wide_as_it_is_drawn_not_as_the_sum_of_its_words(self):
        """Between two Hindi words Qt takes the space of another font than for a space alone."""
        from indicator import wrap_words

        def width(text):   # a space is 3, and 5 between two words
            return 10 * len(text.replace(" ", "")) + 3 * text.count(" ") + 2 * len(re.findall(r"(?<=\S) (?=\S)", text))
        for a, b in wrap_words([" ab"] * 30, width, 118):
            self.assertLessEqual(width(" ".join(["ab"] * (b - a))), 118)
        self.assertEqual(wrap_words([" ab"] * 5, width, 118), [(0, 4), (4, 5)])   # 4 * 20 + 3 * 5 = 95; a fifth makes 120, added up it was 112

    def test_words_are_revealed_a_little_at_a_time_and_never_lag_behind(self):
        from indicator import _CAPTION_WORDS_PER_S
        _, hud = self._live("one two three four five six seven eight")
        try:
            hud._advance_caption(0.016)
            self.assertGreater(hud._cap_shown, 0.0)
            self.assertLess(hud._cap_shown, 8.0, "all eight words appeared in one frame")
            self.assertGreaterEqual(hud._cap_shown, _CAPTION_WORDS_PER_S * 0.016 - 1e-9)
            shown = []
            for _ in range(120):  # 2 s of frames
                hud._advance_caption(0.016)
                shown.append(hud._cap_shown)
            self.assertEqual(shown, sorted(shown), "the reveal went backwards")
            self.assertEqual(hud._cap_shown, 8.0)
            self.assertEqual(" ".join(hud._cap_lines), "one two three four five six seven eight")
        finally:
            _close(hud)

    def test_a_longer_text_carries_on_and_a_revised_word_is_shown_again(self):
        app, hud = self._live("alpha beta gamma delta")
        try:
            for _ in range(120):
                hud._advance_caption(0.016)
            self.assertEqual(hud._cap_shown, 4.0)
            app.live_preview = "alpha beta gamma delta epsilon"  # more words, same start
            hud._advance_caption(0.016)
            self.assertGreaterEqual(hud._cap_shown, 4.0)
            for _ in range(120):
                hud._advance_caption(0.016)
            app.live_preview = "alpha beta GAMMA delta epsilon"  # the service revised a word
            hud._advance_caption(0.016)
            self.assertLess(hud._cap_shown, 3.0, "the revised word was not typed again")
            for _ in range(120):
                hud._advance_caption(0.016)
            self.assertIn("GAMMA", " ".join(hud._cap_lines))
        finally:
            _close(hud)

    def test_lines_fit_the_leaf_and_a_new_line_slides_up(self):
        from indicator import _CAPTION_LINE, _CAPTION_LINES
        from PySide6.QtGui import QFontMetrics
        text = " ".join(f"word{i}" for i in range(60))
        _, hud = self._live(text)
        try:
            slid = False
            for _ in range(400):
                hud._advance_caption(0.016)
                slid = slid or hud._cap_scroll > 0.5
                self.assertLessEqual(hud._cap_scroll, _CAPTION_LINE * 1.5)
                self.assertLessEqual(len(hud._cap_lines), _CAPTION_LINES + 1)
                metrics = QFontMetrics(hud._font_caption)
                for line in hud._cap_lines:
                    self.assertLessEqual(metrics.horizontalAdvance(line), hl.CAPTION_W, line)
            self.assertTrue(slid, "no line ever slid up")
            self.assertEqual(hud._cap_scroll, 0.0, "the slide did not settle")
            self.assertTrue(hud._cap_lines[-1].endswith("word59"))
        finally:
            _close(hud)

    def test_the_words_have_the_room_right_of_the_stem_from_the_first_word_on(self):
        """The leaf opens at its full length at once, so arriving words never move sideways."""
        for preview in ("", "hello", " ".join(["hello"] * 40)):
            _, hud = self._live(preview)
            try:
                self._settle_caption(hud, 200)
                self.assertEqual(hud._layout_target()[0], hl.CAPTION_W, preview)
                _settle(hud)
                geo = hl.leaf_geometry(hud._leaf_frame(indicator.clock()))
                words_end = geo.stem_x + hl.TEXT_GAP + hl.CAPTION_W
                self.assertAlmostEqual(geo.left + geo.w - words_end, hl.RIGHT_INSET, places=6)
            finally:
                _close(hud)

    def _settle_caption(self, hud, frames=1500):
        for _ in range(frames):
            hud._advance_caption(0.016)

    def test_a_long_text_slides_only_when_a_real_line_begins(self):
        """Past 80 words a window that slid would re-flow the lines and fake new ones."""
        words = [f"w{i % 7}{'x' * (i % 5)}" for i in range(220)]
        _, hud = self._live(" ".join(words))
        try:
            real_starts = {a for a, _ in self._lines_of(hud, words)}
            seen, slides, previous = [], 0, 0.0
            for _ in range(1500):
                hud._advance_caption(0.016)
                if hud._cap_last_first is not None:
                    seen.append(hud._cap_last_first)
                if hud._cap_scroll > previous + 5.0:  # a slide jumps by a whole row
                    slides += 1
                previous = hud._cap_scroll
            self.assertEqual(seen, sorted(seen), "the newest line moved back")
            self.assertLessEqual(set(seen) - {0}, real_starts, "a line began that is not in the text")
            lines = len(real_starts)
            self.assertLessEqual(slides, lines - 1, "more slides than lines that began")
            self.assertGreaterEqual(slides, 1)
        finally:
            _close(hud)

    def test_a_word_wider_than_the_leaf_shows_its_end_and_stays_inside(self):
        long_word = "a" * 20 + "".join(chr(ord("b") + i % 20) for i in range(160)) + "END"
        for revealed in (True, False):  # fully shown, then mid fade-in
            with self.subTest(revealed=revealed):
                _, hud = self._live(f"short words then {long_word}")
                try:
                    self._settle_caption(hud, 400)
                    if not revealed:
                        hud._cap_shown = 3.5
                        hud._advance_caption(0.0)
                        hud._cap_shown = 3.5
                        hud._advance_caption(0.0)
                    image, rect, _ = self._words_image(hud)
                    low, high = rect.left() - 2, rect.right() + 2
                    columns = [x for x in range(image.width())
                               if any(image.pixelColor(x, y).alpha() for y in range(image.height()))]
                    self.assertTrue(columns, "nothing was painted")
                    self.assertGreaterEqual(min(columns), low, "text spilled past the left edge")
                    self.assertLessEqual(max(columns), high, "text spilled past the right edge")
                    if revealed:
                        self.assertTrue(hud._cap_lines[-1].endswith("END"))
                finally:
                    _close(hud)

    def test_a_revision_above_the_lines_on_screen_does_not_start_the_caption_over(self):
        words = [f"word{i}" for i in range(120)]
        app, hud = self._live(" ".join(words))
        try:
            self._settle_caption(hud)
            self.assertEqual(hud._cap_shown, 120.0)
            self.assertGreater(hud._cap_visible_from, 60)
            revised = list(words)
            revised[2] = "REVISED"  # far above the lines on screen
            app.live_preview = " ".join(revised)
            hud._advance_caption(0.016)
            self.assertEqual(hud._cap_shown, 120.0, "an unseen revision rewound the caption")
            revised[118] = "LATE"  # inside the newest line
            app.live_preview = " ".join(revised)
            hud._advance_caption(0.016)
            self.assertLess(hud._cap_shown, 119.0, "a visible revision was not shown again")
        finally:
            _close(hud)

    def _lines_of(self, hud, words):
        from indicator import wrap_words
        return wrap_words([" " + word for word in words], hud._text_width, hl.CAPTION_W)

    def test_only_the_two_lines_that_are_read_count_as_visible(self):
        """The third line is only leaving. A change on it must not rewind the caption, and a
        change above the visible lines must not hide a visible one further on."""
        words = [f"word{i}" for i in range(120)]
        app, hud = self._live(" ".join(words))
        try:
            self._settle_caption(hud)
            spans = self._lines_of(hud, words)
            leaving, read = spans[-3][0], spans[-2][0]
            self.assertEqual(hud._cap_visible_from, read)
            revised = list(words)
            revised[leaving] = "LEAVING"
            app.live_preview = " ".join(revised)
            hud._advance_caption(0.016)
            self.assertEqual(hud._cap_shown, 120.0, "a change on the leaving line rewound the caption")
            revised[2] = "FAR_ABOVE"  # an earlier invisible change, and a visible one together
            revised[read + 1] = "VISIBLE"
            app.live_preview = " ".join(revised)
            hud._advance_caption(0.016)
            self.assertLess(hud._cap_shown, read + 2, "the visible change was masked by an earlier one")
            self.assertGreater(hud._cap_shown, read - 1, "the caption started over")
        finally:
            _close(hud)

    def test_a_word_added_or_removed_above_the_lines_on_screen_keeps_them(self):
        """The words after an insertion move by one place; they did not change."""
        words = [f"word{i}" for i in range(120)]
        for edit, expected in (("insert", 121.0), ("delete", 119.0)):
            with self.subTest(edit=edit):
                app, hud = self._live(" ".join(words))
                try:
                    self._settle_caption(hud)
                    edited = list(words)
                    if edit == "insert":
                        edited.insert(3, "INSERTED")
                    else:
                        del edited[3]
                    app.live_preview = " ".join(edited)
                    hud._advance_caption(0.001)
                    self.assertEqual(hud._cap_shown, expected, "the caption was revealed again")
                    # The lines re-wrap (a word above moved), but no word is hidden again.
                    self.assertTrue(hud._cap_lines[-1].endswith("word119"), hud._cap_lines)
                    self.assertEqual(hud._cap_fading, "")
                finally:
                    _close(hud)

    def test_dropping_a_word_from_the_front_scrolls_nothing(self):
        """Every line re-flows, but no new words appeared, so nothing new slides up."""
        words = [f"word{i}" for i in range(120)]
        app, hud = self._live(" ".join(words))
        try:
            self._settle_caption(hud)
            for drop in range(1, 12):
                app.live_preview = " ".join(words[drop:])
                hud._advance_caption(0.001)
                self.assertEqual(hud._cap_scroll, 0.0, f"a false slide after dropping {drop} word(s)")
                self.assertGreater(hud._cap_shown, 100.0)
        finally:
            _close(hud)

    def _heard(self, hud, *previews):
        """The strings on the words' two rows after each preview has been written."""
        for preview in previews:
            hud.app.live_preview = preview
            self._settle_caption(hud, 200)
            yield self._words_image(hud)[2]

    def test_every_word_that_was_heard_is_on_the_leaf_as_it_was_said(self):
        """Nothing is shortened. A line is as wide as its text, not as the sum of rounded words."""
        said = "way plan with captions we or be pill this new some them than which us"
        pick = random.Random(4)
        texts = [said] + [" ".join(pick.choices(said.split(), k=14)) for _ in range(60)]
        _, hud = self._live("")
        try:
            lines = list(self._heard(hud, *texts))
            self.assertEqual([" ".join(drawn) for drawn in lines], texts)
            self.assertIn(2, {len(drawn) for drawn in lines})
        finally:
            _close(hud)

    def test_no_line_is_wider_than_its_room_in_any_language(self):
        """Not one letter may be cut at the end of the leaf. And a word arrives in its place: it does not move when it is whole."""
        said = {"Hindi": "\u0938\u0941\u092c\u0939 \u0926\u0938 \u092c\u091c\u0947 \u0924\u0915 \u0915\u093e\u092e \u092a\u0942\u0930\u093e \u0915\u0930 \u0926\u0942\u0901\u0917\u093e \u0905\u0917\u0930 \u0906\u092a \u0939\u092e \u0915\u094b \u0939\u0948 \u0928",
                "Bengali": "\u0986\u09ae\u09bf \u0986\u099c \u09ac\u09be\u09a1\u09bc\u09bf\u09a4\u09c7 \u0986\u099b\u09bf \u098f\u09ac\u0982 \u0995\u09be\u09b2 \u09a8\u09be \u0993 \u09b8\u09c7 \u0995\u09bf",
                "Hindi with English": "\u0906\u091c meeting \u0939\u0948 \u0914\u0930 call \u092e\u0947\u0902 plan \u0915\u094b check \u0915\u0930 \u0926\u094b we go",
                "Tamil": "\u0ba8\u0bbe\u0ba9\u0bcd \u0b87\u0ba9\u0bcd\u0bb1\u0bc1 \u0bb5\u0bc0\u0b9f\u0bcd\u0b9f\u0bbf\u0bb2\u0bcd \u0b89\u0bb3\u0bcd\u0bb3\u0bc7\u0ba9\u0bcd \u0b8e\u0ba9\u0bcd",
                "Arabic": "\u0645\u0631\u062d\u0628\u0627 \u0643\u064a\u0641 \u062d\u0627\u0644\u0643 \u0627\u0644\u064a\u0648\u0645 \u0641\u064a \u0645\u0646",
                "Korean": "\uc624\ub298 \ub0a0\uc528\uac00 \uc815\ub9d0 \uc88b \uac19\uc774 \uac08\uae4c\uc694 \uc774 \uadf8"}
        pick, (app, hud) = random.Random(7), self._live("")
        width = hud._fm_caption.horizontalAdvance
        try:
            for language, words in said.items():
                with self.subTest(language=language):
                    widest = 0.0
                    for _ in range(12):
                        app.live_preview = ""
                        hud._advance_caption(0.016)
                        app.live_preview = " ".join(pick.choices(words.split(), k=40))
                        for _ in range(60):
                            hud._advance_caption(0.05)
                            lines, word = list(hud._cap_lines), hud._cap_fading
                            if word:    # in Korean a line may break inside a word too
                                lines[-1] = next(line for line in (lines[-1] + space + word for space in (" ", "")) if line.strip() in app.live_preview).strip()
                                self.assertAlmostEqual(hud._cap_fading_x + width(word), width(lines[-1]))
                            widest = max(widest, *map(width, lines))
                    self.assertLessEqual(widest, hl.CAPTION_W + 0.01)
                    self.assertGreater(widest, hl.CAPTION_W - 60)   # the lines are full
        finally:
            _close(hud)

    def test_a_word_wider_than_the_leaf_goes_on_in_the_next_line(self):
        """Also on a computer that has no font for Thai: it draws boxes, which have another width."""
        _, hud = self._live("")
        try:
            for part in ("abcdefghij", "\u0e01\u0e33\u0e25\u0e31\u0e07"):   # letters, and Thai, which has marks above a letter
                with self.subTest(part=part):
                    word = part * math.ceil(1.4 * hl.CAPTION_W / hud._text_width(part))   # it needs a line and a half
                    [drawn] = self._heard(hud, word + " ends here")
                    self.assertEqual("".join(drawn), word + " ends here")
                    self.assertEqual(len(drawn), 2)
        finally:
            _close(hud)

    def test_a_language_without_spaces_is_written_on_and_gets_its_second_line(self):
        text = "\u4eca\u5929\u7684\u5929\u6c14\u5f88\u597d\u6211\u4eec\u4e00\u8d77\u53bb\u516c\u56ed" * 3   # forty-two characters, about 630 px
        app, hud = self._live(text[:5])
        try:
            self._settle_caption(hud, 200)
            for heard in range(6, len(text) + 1, 2):
                before = "".join(self._words_image(hud)[2])
                app.live_preview = text[:heard]
                hud._advance_caption(0.016)
                now = "".join(self._words_image(hud)[2])
                self.assertEqual(now[:len(before)], before, "the words that were there went away")
                self._settle_caption(hud, 200)
            drawn = self._words_image(hud)[2]
            self.assertEqual("".join(drawn), text)
            self.assertEqual(len(drawn), 2)
        finally:
            _close(hud)

    def test_a_line_breaks_between_characters_where_a_writer_would_break_it(self):
        """Without spaces every character is a word: a changed one keeps those before it, and no line starts with a stop."""
        app, hud = self._live("\u4eca\u5929\u7684\u5929\u6c14")
        try:
            self._settle_caption(hud, 200)
            app.live_preview = "\u4eca\u5929\u7684\u7530\u6c14"
            hud._advance_caption(0.016)
            self.assertEqual("".join(self._words_image(hud)[2])[:3], "\u4eca\u5929\u7684")
            full = int(hl.CAPTION_W // hud._text_width("\u4eca"))
            [drawn] = self._heard(hud, "\u4eca" * full + "\u3002\u5929")
            self.assertEqual(drawn, ["\u4eca" * (full - 1), "\u4eca\u3002\u5929"])
        finally:
            _close(hud)

    def test_a_word_that_gets_longer_keeps_the_part_that_is_written(self):
        """A service often sends the start of a word first, or a full stop after it."""
        def right_end(hud):
            image, _, _ = self._words_image(hud)
            return max(x for x in range(image.width())
                       if any(image.pixelColor(x, y).alpha() > 200 for y in range(image.height())))

        app, hud = self._live("we meet on Thu")
        try:
            self._settle_caption(hud, 200)
            end = right_end(hud)
            for text in ("we meet on Thursday", "we meet on Thursday."):
                app.live_preview = text
                hud._advance_caption(0.016)
                self.assertGreaterEqual(right_end(hud), end - 1, "the word was written from its first letter again")
                self._settle_caption(hud, 200)
                self.assertGreater(right_end(hud), end)
                end = right_end(hud)
        finally:
            _close(hud)

    def test_a_preview_that_drops_its_oldest_words_keeps_the_caption_in_place(self):
        words = [f"word{i}" for i in range(120)]
        app, hud = self._live(" ".join(words))
        try:
            self._settle_caption(hud)
            app.live_preview = " ".join(words[10:] + ["word120", "word121"])  # slid by ten
            hud._advance_caption(0.016)
            self.assertGreater(hud._cap_shown, 105.0, "the caption started over when the head slid")
            self._settle_caption(hud, 200)
            self.assertTrue(hud._cap_lines[-1].endswith("word121"))
            signs = "".join(chr(0x4e00 + i) for i in range(120))   # and in a language without spaces
            app.live_preview = signs[:110]
            self._settle_caption(hud)
            app.live_preview = signs[10:]
            hud._advance_caption(0.016)
            self.assertGreater(hud._cap_shown, 99.0, "the caption started over when the head slid")
        finally:
            _close(hud)

    def test_repeated_words_are_not_mistaken_for_a_slide(self):
        from indicator import DictationIndicator
        old = ["no"] * 6
        self.assertEqual(DictationIndicator._preview_head_dropped(old, ["no"] * 7), 0)
        self.assertEqual(DictationIndicator._preview_head_dropped(
            ["a", "b", "c", "d", "e"], ["c", "d", "e", "f"]), 2)
        self.assertEqual(DictationIndicator._preview_head_dropped(
            ["a", "b", "c", "d", "e"], ["d", "e", "f"]), 0)  # two words in common: too weak

    def test_it_resets_when_the_preview_is_empty_or_not_text(self):
        app, hud = self._live("some live words")
        try:
            for _ in range(60):
                hud._advance_caption(0.016)
            self.assertTrue(hud._cap_lines)
            app.live_preview = ""
            hud._advance_caption(0.016)
            self.assertEqual((hud._cap_lines, hud._cap_words, hud._cap_shown), ([], [], 0.0))
            app.live_preview = MagicMock()  # a test double is not text
            hud._advance_caption(0.016)
            self.assertEqual(hud._cap_lines, [])
        finally:
            _close(hud)

    def test_two_lines_paint_inside_their_two_rows(self):
        _, hud = self._live("Hello, this is a longer live caption that needs two rows to be read well.")
        try:
            self._settle_caption(hud, 200)
            self.assertEqual(len(hud._cap_lines), 2)
            image, rect, _ = self._words_image(hud)
            lit = [(x, y) for x in range(image.width()) for y in range(image.height())
                   if image.pixelColor(x, y).alpha() > 0]
            self.assertGreater(len(lit), 50, "nothing was painted")
            self.assertGreaterEqual(min(y for _, y in lit), rect.top())
            self.assertLessEqual(max(y for _, y in lit), rect.bottom())
        finally:
            _close(hud)

    def test_with_no_words_yet_the_leaf_asks_for_speech(self):
        _, hud = self._live("")
        try:
            self.assertEqual(self._words_image(hud)[2], ["Speak, then tap F7 to insert"])
        finally:
            _close(hud)


class TestLiveLayout(unittest.TestCase):
    """F7 opens the same leaf long; its bottom edge stays and a second line grows it upward."""

    TWO_LINES = "so the plan for next week is to ship the new pill first and then look at the live captions"

    def _clocked(self, **attrs):
        """A settled widget on a clock the test moves: (app, hud, run(seconds) -> frames)."""
        clock = [1000.0]
        fake = patch("indicator.clock", lambda: clock[0])
        fake.start()
        self.addCleanup(fake.stop)
        app, hud = _hud(**attrs)
        self.addCleanup(_close, hud)
        hud._tick.stop()

        def run(seconds):
            for _ in range(round(seconds * 60)):
                clock[0] += 1 / 60
                hud._on_tick()
                yield hud._leaf_frame(clock[0])

        hud._sync_from_app()
        list(run(1.0))
        return app, hud, run

    def test_the_leaf_opens_long_and_its_bottom_edge_never_moves(self):
        app, hud, run = self._clocked(state=AppState.RECORDING)

        def bottom(frame):
            return hud.y() + frame.bottom

        compact_w, compact_h = hud._canvas_w, hud._canvas_h
        still = bottom(hud._leaf_frame(1001.0))
        self.assertEqual(hud._pill_h, hl.LEAF_H)
        app.live_active = True
        app.live_preview = "so the plan"
        hud._sync_from_app()
        for frame in run(1.0):
            self.assertEqual(bottom(frame), still)
        self.assertEqual((frame.label_w, frame.height), (hl.CAPTION_W, hl.LEAF_H))   # one line: as low as before
        self.assertGreater(hud._canvas_w, compact_w)

        app.live_preview = self.TWO_LINES
        heights = []
        for frame in run(4.0):
            self.assertEqual(bottom(frame), still)
            heights.append(frame.height)
        self.assertEqual(heights, sorted(heights))                                   # it only grows
        self.assertEqual(frame.height, hl.CAPTION_H)
        self.assertEqual(hud._canvas_h, compact_h)                                   # the window kept its height
        geo = hl.leaf_geometry(frame)
        self.assertGreaterEqual(geo.top, 28.0)                                       # room for the shadow
        self.assertAlmostEqual(geo.left + geo.w / 2.0, hud._canvas_w / 2.0, delta=1.0)

        app.state = AppState.PROCESSING
        app.live_active, app.live_preview = False, ""
        app.paste_delivered, app.last_status = True, "success"
        hud._sync_from_app()
        for frame in run(1.5):
            self.assertEqual(bottom(frame), still)
        self.assertEqual(frame.height, hl.LEAF_H)
        self.assertLessEqual(hud._canvas_w, compact_w)                               # and the window shrank again

    def test_the_line_on_screen_never_jumps_when_a_second_one_comes(self):
        """It rides up with the leaf's top edge, a few pixels a frame."""
        from PySide6.QtGui import QImage, QPainter

        app, hud, run = self._clocked(state=AppState.RECORDING, live_active=True, live_preview="")
        words = self.TWO_LINES.split()
        app.live_preview = " ".join(words[:9])
        list(run(2.0))
        self.assertEqual(hud._cap_lines, [" ".join(words[:9])])
        app.live_preview = self.TWO_LINES
        seen = []

        class Spy(QPainter):
            def drawText(self, *args):
                if len(args) == 2 and isinstance(args[1], str) and args[1].startswith("so the plan"):
                    seen.append(args[0].y())
                return super().drawText(*args)

        for frame in run(1.5):
            image = QImage(hud._canvas_w, hud._canvas_h, QImage.Format.Format_ARGB32_Premultiplied)
            p = Spy(image)
            hud._paint_words(p, frame)
            p.end()
        self.assertEqual(len(hud._cap_lines), 2)
        self.assertEqual(seen, sorted(seen, reverse=True), "the line went down")
        self.assertEqual(seen[0] - seen[-1], hl.CAPTION_LINE)
        self.assertLessEqual(max(a - b for a, b in zip(seen, seen[1:])), 4.0, "the line jumped")

    def test_the_words_and_the_label_are_never_on_the_leaf_together(self):
        app, hud, run = self._clocked(state=AppState.RECORDING, live_active=True, live_preview="hello there")
        list(run(1.0))
        shown = []

        def look(seconds):
            for _ in run(seconds):
                with patch.object(hud._painter, "_paint_label") as label, \
                        patch.object(hud, "_paint_caption") as words:
                    hud.grab()
                self.assertFalse(label.called and words.called, hud._cap_share)
                shown.append("label" if label.called else "words" if words.called else "")

        look(0.2)
        self.assertEqual(set(shown), {"words"})
        app.state, app.live_active, app.live_preview = AppState.PROCESSING, False, ""
        app.paste_delivered, app.last_status = True, "success"
        hud._sync_from_app()
        look(0.5)
        self.assertEqual([k for k, prev in zip(shown, [""] + shown) if k and k != prev], ["words", "label"])
        self.assertEqual(hud._cap_share, 0.0)

    def test_the_words_that_were_there_fade_and_nothing_takes_their_place(self):
        """Done, or Esc: the app forgets the words at once, and the leaf shows them until they are gone."""
        for how, after in (("done", ["Done"]), ("cancelled", [])):
            with self.subTest(how=how):
                app, hud, run = self._clocked(state=AppState.RECORDING, live_active=True, live_preview=self.TWO_LINES)
                list(run(3.0))
                words = _read(hud)
                self.assertEqual(" ".join(words), self.TWO_LINES)
                app.state = AppState.PROCESSING if how == "done" else AppState.IDLE
                app.live_active, app.live_preview = False, ""
                app.paste_delivered, app.last_status = how == "done", "success" if how == "done" else None
                hud._sync_from_app()
                seen = [text for _ in run(0.6) if (text := _read(hud))]
                self.assertGreater(seen.count(words), 3, "the words were gone at once")
                self.assertEqual([text for text, _ in itertools.groupby(seen)], [words] + ([after] if after else []))

    def test_the_words_never_leave_the_leaf(self):
        """While the leaf grows for a second line, and while it shrinks to Done."""
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter

        def ink(hud, draw):
            image = QImage(hud._canvas_w, hud._canvas_h, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            draw(p)
            p.end()
            return np.frombuffer(image.constBits(), np.uint8).reshape(hud._canvas_h, -1, 4)[..., 3].copy()

        for how in ("a second line", "done"):
            with self.subTest(how=how):
                app, hud, run = self._clocked(state=AppState.RECORDING, live_active=True,
                                              live_preview="so the plan for next week is to ship")
                if how == "done":
                    app.live_preview = self.TWO_LINES
                list(run(3.0))
                if how == "done":
                    app.state, app.live_active, app.live_preview = AppState.PROCESSING, False, ""
                    app.paste_delivered, app.last_status = True, "success"
                    hud._sync_from_app()
                app.live_preview, looked = "" if how == "done" else self.TWO_LINES, 0
                for frame in run(0.5):
                    if frame.caption > 0.5:
                        geo = hl.leaf_geometry(frame)
                        leaf = ink(hud, lambda p: p.fillPath(hl.leaf_path(geo), Qt.GlobalColor.white))
                        words = ink(hud, lambda p: hud._paint_words(p, frame))
                        self.assertGreater(int(words.max()), 0)
                        self.assertEqual(int(words[leaf == 0].max()), 0, "ink outside of the leaf")
                        looked += 1
                self.assertGreater(looked, 3)

    def test_after_the_second_tap_a_light_runs_over_the_words(self):
        """While Odicto works they are not a still picture; while you speak they stand still to be read."""
        app, hud, run = self._clocked(state=AppState.RECORDING, live_active=True, live_preview=self.TWO_LINES)
        list(run(3.0))

        def pictures():
            images = [TestLiveCaption._words_image(self, hud, now=frame.now)[0] for frame in run(0.5)]
            return {bytes(image.constBits()) for image in images}

        self.assertEqual(len(pictures()), 1)
        app.state, app.live_active, app.last_status = AppState.PROCESSING, False, "finalizing"
        hud._sync_from_app()
        list(run(0.5))
        self.assertGreater(len(pictures()), 10)

    def test_a_frame_with_captions_paints_the_words_on_the_leaf(self):
        app, hud = _hud(state=AppState.RECORDING, live_active=True, live_preview=self.TWO_LINES)
        try:
            hud._sync_from_app()
            for _ in range(200):
                hud._advance_caption(0.016)
            hud._sync_geometry()
            _settle(hud)
            image = hud.grab().toImage()
            geo = hl.leaf_geometry(hud._leaf_frame(indicator.clock()))
            self.assertEqual(geo.h, hl.CAPTION_H)
            inside = [(x, y) for x in range(int(geo.stem_x) + 8, int(geo.left + geo.w) - 28)
                      for y in range(int(geo.top) + 4, int(geo.top + geo.h) - 4)]
            solid = sum(1 for x, y in inside if image.pixelColor(x, y).alpha() > 200)
            self.assertGreater(solid, 0.9 * len(inside), "the leaf's surface is missing")
            for top in (geo.top, geo.cy):   # the older line, then the newest
                bright = sum(1 for x, y in inside if top <= y < top + geo.h / 2
                             and image.pixelColor(x, y).red() > 130)
                self.assertGreater(bright, 40, "a line of the caption is missing")
        finally:
            _close(hud)


class TestStemAndAiMark(unittest.TestCase):
    """State to stem and AI mark, as the painter receives them."""

    def test_every_state_and_status_maps_to_a_stem(self):
        from indicator import (ERROR_STATUS_LABELS, ERROR_STATUSES, SUCCESS_NOTICE_LABELS,
                               SUCCESS_STATUSES, orb_kind)

        for state in GuiState:
            if state is GuiState.HIDDEN:
                continue
            statuses = [None, "unknown_status"]
            if state is GuiState.SUCCESS:
                statuses += list(SUCCESS_STATUSES) + list(SUCCESS_NOTICE_LABELS)
            if state is GuiState.ERROR:
                statuses += list(ERROR_STATUSES) + list(ERROR_STATUS_LABELS)
            for status in statuses:
                with self.subTest(state=state.name, status=status):
                    self.assertIsInstance(hl.STEM_FOR_ORB[orb_kind(state, status)], hl.Stem)

    def test_the_widget_picks_the_stem_from_the_state(self):
        cases = [
            (dict(state=AppState.RECORDING), hl.Stem.LISTEN),
            (dict(state=AppState.PROCESSING), hl.Stem.WORK),
            (dict(state=AppState.PROCESSING, paste_delivered=True, last_status="success"), hl.Stem.DONE),
            (dict(state=AppState.PROCESSING, paste_delivered=True, last_status="ai_fallback"),
             hl.Stem.NOTICE),
            (dict(state=AppState.IDLE, last_status="empty"), hl.Stem.ERROR),
        ]
        for attrs, stem in cases:
            with self.subTest(stem=stem.name):
                _, hud = _hud(**attrs)
                try:
                    hud._sync_from_app()
                    self.assertIs(hud._stem, stem)
                    self.assertIs(hud._leaf_frame(indicator.clock()).stem, stem)
                finally:
                    _close(hud)

    def test_the_ai_mark_is_on_only_for_recording_and_processing_with_ai(self):
        expected = {GuiState.BOOTING: False, GuiState.RECORDING: True, GuiState.PROCESSING: True,
                    GuiState.SUCCESS: False, GuiState.ERROR: False, GuiState.RESET: False}
        for use_llm in (True, False):
            for state, with_ai in expected.items():
                with self.subTest(state=state.name, use_llm=use_llm):
                    _, hud = _hud(use_llm=use_llm)
                    try:
                        hud.gui_state = state
                        frame = hud._leaf_frame(indicator.clock())
                        self.assertIs(frame.ai, use_llm and with_ai)
                    finally:
                        _close(hud)

    def test_the_frame_carries_the_label_the_clock_and_the_window_geometry(self):
        _, hud = _hud(state=AppState.RECORDING, use_llm=True)
        try:
            hud._sync_from_app()
            _settle(hud)
            now = indicator.clock()
            frame = hud._leaf_frame(now)
            self.assertEqual(frame.label, "Listening")
            self.assertIs(frame.voice, hud._voice)
            self.assertEqual(frame.label_w, hud._label_target)
            self.assertEqual(frame.cx, hud._canvas_w / 2.0)
            self.assertEqual(frame.bottom, float(hud._canvas_h - _BLEED))
            self.assertEqual(frame.opening, hl.OPEN)
            self.assertEqual(frame.now, now)
            self.assertGreaterEqual(frame.since_enter, 10.0)
            self.assertEqual(frame.since_state, _STEM_SETTLE_S)
        finally:
            _close(hud)


class TestHudSize(unittest.TestCase):
    """HUD_SIZE grows the window and the canvas; the bottom offset and the centre stay."""

    def _sized(self, size, **attrs):
        with patch.object(Config, "HUD_SIZE", size):
            app, hud = _hud(**attrs)
        _settle(hud)
        return app, hud

    def test_the_style_carries_the_configured_size(self):
        for size in hl.HUD_SIZE_SCALE:
            _, hud = self._sized(size)
            try:
                self.assertEqual(hud._style.size, size)
                self.assertEqual(hud._scale, hl.HUD_SIZE_SCALE[size])
            finally:
                _close(hud)

    def test_the_window_holds_the_scaled_leaf_and_its_shadow(self):
        for size, scale in hl.HUD_SIZE_SCALE.items():
            for live in (False, True):
                app, hud = self._sized(size, state=AppState.RECORDING, live_active=live)
                try:
                    hud._sync_from_app()
                    _settle(hud)
                    hud._fit_canvas(shrink=True)
                    inner_h = (hl.CAPTION_H if live else hl.LEAF_H) * scale
                    inner_w = hl.leaf_width(hl.CAPTION_W if live else hud._label_target) * scale
                    self.assertGreaterEqual(hud._bleed, 28 * scale, "the shadow reaches 28 design px")
                    self.assertGreaterEqual(hud._canvas_w, inner_w + 2 * hud._bleed, (size, live))
                    self.assertGreaterEqual(hud._canvas_h, inner_h + 2 * hud._bleed, (size, live))
                    self.assertEqual((hud._canvas_w % 4, hud._canvas_h % 4), (0, 0))
                    self.assertEqual((hud.width(), hud.height()), (hud._canvas_w, hud._canvas_h))
                finally:
                    _close(hud)

    def test_a_larger_size_makes_a_larger_window(self):
        sizes = []
        for size in hl.HUD_SIZE_SCALE:
            _, hud = self._sized(size, state=AppState.RECORDING, live_active=True)
            try:
                hud._sync_from_app()
                _settle(hud)
                hud._fit_canvas(shrink=True)
                sizes.append((hud.width(), hud.height()))
            finally:
                _close(hud)
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(len(set(sizes)), 3)

    def test_the_bottom_offset_and_the_centre_do_not_change_with_the_size(self):
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen().availableGeometry()
        for size in hl.HUD_SIZE_SCALE:
            for live in (False, True):
                _, hud = self._sized(size, state=AppState.RECORDING, live_active=live)
                try:
                    hud._sync_from_app()
                    _settle(hud)
                    hud._fit_canvas(shrink=True)
                    leaf_bottom = hud.y() + hud._canvas_h - hud._bleed
                    self.assertEqual(leaf_bottom, screen.y() + screen.height() - 64, (size, live))
                    self.assertLessEqual(abs(hud.x() + hud._canvas_w / 2 - (screen.x() + screen.width() / 2)), 0.5)
                finally:
                    _close(hud)

    def test_the_frame_is_in_design_pixels(self):
        for size, scale in hl.HUD_SIZE_SCALE.items():
            _, hud = self._sized(size, state=AppState.RECORDING)
            try:
                hud._sync_from_app()
                _settle(hud)
                frame = hud._leaf_frame(indicator.clock())
                self.assertAlmostEqual(frame.cx * scale, hud._canvas_w / 2.0, places=9)
                self.assertAlmostEqual(frame.bottom * scale, hud._canvas_h - hud._bleed, places=9)
            finally:
                _close(hud)

    def test_the_f7_leaf_paints_inside_the_window_at_every_size_and_shape(self):
        from PySide6.QtGui import QImage
        for size, shape in itertools.product(hl.HUD_SIZE_SCALE, hl.SHAPES):
            with patch.object(Config, "HUD_SHAPE", shape):
                app, hud = self._sized(size, state=AppState.RECORDING, live_active=True,
                                       live_preview="Hello, this is a live caption long enough to need two rows.")
            try:
                hud._sync_from_app()
                for _ in range(120):
                    hud._advance_caption(0.016)
                hud._sync_geometry()
                _settle(hud)
                self.assertEqual(hud._pill_h, hl.CAPTION_H)
                hud._fit_canvas(shrink=True)
                image = hud.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                self.assertEqual((image.width(), image.height()), (hud.width(), hud.height()))
                alpha = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), -1, 4)[..., 3]
                self.assertTrue(alpha.any(), (size, shape))
                # the shadow fades out before the window edge (a cut shadow shows a hard line)
                inside = np.zeros_like(alpha, bool)
                inside[2:-2, 2:-2] = True
                self.assertEqual(np.argwhere((alpha > 0) & ~inside).tolist(), [], (size, shape))
            finally:
                _close(hud)

    def test_the_caption_scales_with_the_leaf(self):
        """The prompt sits in the leaf's row, right of the stem, at every size."""
        from PySide6.QtGui import QImage, QPainter
        for size, scale in hl.HUD_SIZE_SCALE.items():
            _, hud = self._sized(size, state=AppState.RECORDING, live_active=True)
            try:
                hud._sync_from_app()
                _settle(hud)
                hud._cap_share = 1.0
                frame = hud._leaf_frame(indicator.clock())
                image = QImage(hud._canvas_w, hud._canvas_h, QImage.Format.Format_ARGB32_Premultiplied)
                image.fill(0)
                p = QPainter(image)
                hud._paint_words(p, frame)
                p.end()
                lit = [(x, y) for x in range(image.width()) for y in range(image.height())
                       if image.pixelColor(x, y).alpha() > 0]
                self.assertTrue(lit, size)
                geo = hl.leaf_geometry(frame)
                self.assertGreaterEqual(min(y for _, y in lit), geo.top * scale)
                self.assertLessEqual(max(y for _, y in lit), (geo.top + geo.h) * scale)
                start = min(x for x, _ in lit)
                self.assertAlmostEqual(start, (geo.stem_x + hl.TEXT_GAP) * scale, delta=3 * scale)
                self.assertLessEqual(max(x for x, _ in lit), (geo.left + geo.w - hl.RIGHT_INSET) * scale)
            finally:
                _close(hud)


class TestLeafStyle(unittest.TestCase):
    def test_every_config_choice_is_a_painter_style_with_the_same_default(self):
        import config

        self.assertEqual(
            config.HUD_CHOICES,
            {"HUD_" + field.upper(): values for field, values in hl.HUD_STYLE_CHOICES.items()})
        self.assertEqual(
            hl.HudStyle(),
            hl.HudStyle(**{f: config.ENV_DEFAULTS["HUD_" + f.upper()] for f in hl.HUD_STYLE_CHOICES}))
        self.assertEqual(hl.HudStyle().size, config.ENV_DEFAULTS["HUD_SIZE"])

    def _spy(self, seen):
        class Spy(hl.LeafPainter):
            def paint(self, p, frame, style):
                seen.append((frame, style))
                super().paint(p, frame, style)

        return Spy

    def test_hud_shape_capsule_reaches_the_painter(self):
        seen = []
        with patch("indicator.LeafPainter", self._spy(seen)), \
                patch.object(Config, "HUD_WAVEFORM", "water"), \
                patch.object(Config, "HUD_TEXTURE", "veins"), \
                patch.object(Config, "HUD_EDGE", "rim"), \
                patch.object(Config, "HUD_SHAPE", "capsule"):
            _, hud = _hud(state=AppState.RECORDING)
            try:
                hud._sync_from_app()
                hud.grab()
            finally:
                _close(hud)
        self.assertTrue(seen, "the painter was never called")
        self.assertEqual(seen[-1][1], hl.HudStyle(shape="capsule"))

    def test_all_four_choices_reach_the_painter(self):
        seen = []
        with patch("indicator.LeafPainter", self._spy(seen)), \
                patch.object(Config, "HUD_WAVEFORM", "stream"), \
                patch.object(Config, "HUD_TEXTURE", "plain"), \
                patch.object(Config, "HUD_EDGE", "soft"), \
                patch.object(Config, "HUD_SHAPE", "capsule"):
            _, hud = _hud(state=AppState.RECORDING)
            try:
                hud.grab()
            finally:
                _close(hud)
        self.assertEqual(seen[-1][1], hl.HudStyle("stream", "plain", "soft", "capsule"))

    def test_an_unknown_value_logs_one_line_and_uses_the_default_style(self):
        seen = []
        out = io.StringIO()
        with patch("indicator.LeafPainter", self._spy(seen)), \
                patch.object(Config, "HUD_WAVEFORM", "water"), \
                patch.object(Config, "HUD_TEXTURE", "veins"), \
                patch.object(Config, "HUD_EDGE", "rim"), \
                patch.object(Config, "HUD_SHAPE", "hexagon"), contextlib.redirect_stdout(out):
            _, hud = _hud(state=AppState.RECORDING)
            try:
                hud.grab()
            finally:
                _close(hud)
        self.assertEqual(seen[-1][1], hl.HudStyle())
        lines = [line for line in out.getvalue().splitlines() if "HUD style" in line]
        self.assertEqual(len(lines), 1, out.getvalue())

    def test_the_style_is_built_once(self):
        seen = []
        with patch("indicator.LeafPainter", self._spy(seen)):
            _, hud = _hud(state=AppState.RECORDING)
            try:
                hud.grab()
                first = seen[-1][1]
                hud.grab()
                self.assertIs(seen[-1][1], first)
            finally:
                _close(hud)

    def test_the_label_font_the_painter_gets_is_the_brand_family(self):
        from indicator import BRAND_FONT_FAMILY

        received = []

        class Spy(hl.LeafPainter):
            def __init__(self, font):
                received.append(font)
                super().__init__(font)

        with patch("indicator.LeafPainter", Spy):
            _, hud = _hud()
            try:
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0].family(), BRAND_FONT_FAMILY)
                self.assertEqual(received[0].pixelSize(), hl.LABEL_PX)
            finally:
                _close(hud)


class TestVoice(unittest.TestCase):
    def _recording(self, bands=None, raises=None, recorder=True):
        rec = MagicMock()
        if raises is not None:
            rec.get_bands.side_effect = raises
        else:
            rec.get_bands.side_effect = lambda n: list(bands)
        app, hud = _hud(state=AppState.RECORDING, recorder=rec if recorder else None)
        hud._sync_from_app()
        return app, hud, rec

    def test_a_high_band_only_lights_the_top_row(self):
        _, hud, rec = self._recording([0.0, 0.0, 0.0, 0.0, 1.0])
        try:
            hud._advance_voice(0.05)
            self.assertGreater(hud._voice.rows[0], 0.8)      # 1 - exp(-0.05 / 0.025) = 0.865
            self.assertEqual(hud._voice.rows[1:], [0.0] * 4)
            rec.get_bands.assert_called_with(5)
        finally:
            _close(hud)

    def test_a_low_band_only_lights_the_bottom_row(self):
        _, hud, _ = self._recording([1.0, 0.0, 0.0, 0.0, 0.0])
        try:
            hud._advance_voice(0.05)
            self.assertGreater(hud._voice.rows[4], 0.8)
            self.assertEqual(hud._voice.rows[:4], [0.0] * 4)
        finally:
            _close(hud)

    def test_a_recorder_that_raises_reads_as_silence(self):
        _, hud, _ = self._recording(raises=RuntimeError("stream gone"))
        try:
            hud._advance_voice(0.1)
            self.assertEqual(hud._voice.rows, [0.0] * 5)
            self.assertEqual(hud._voice.level, 0.0)
        finally:
            _close(hud)

    def test_a_wrong_length_or_a_missing_recorder_reads_as_silence(self):
        _, hud, _ = self._recording([1.0, 1.0, 1.0])
        try:
            hud._advance_voice(0.1)
            self.assertEqual(hud._voice.rows, [0.0] * 5)
        finally:
            _close(hud)
        _, hud, _ = self._recording([1.0] * 5, recorder=False)
        try:
            hud._advance_voice(0.1)
            self.assertEqual(hud._voice.rows, [0.0] * 5)
        finally:
            _close(hud)
        _, hud = _hud(state=AppState.RECORDING)   # a MagicMock recorder: not five numbers
        try:
            hud.app.recorder = MagicMock()
            hud._sync_from_app()
            hud._advance_voice(0.1)
            self.assertEqual(hud._voice.rows, [0.0] * 5)
        finally:
            _close(hud)

    def test_out_of_range_bands_are_clamped(self):
        _, hud, _ = self._recording([7.0, -3.0, 0.0, math.nan, 0.0])
        try:
            hud._advance_voice(1.0)
            self.assertLessEqual(max(hud._voice.rows), 1.0)
            self.assertGreaterEqual(min(hud._voice.rows), 0.0)
            self.assertEqual(hud._voice.rows[1], 0.0, "a band that is not a number was loud")
        finally:
            _close(hud)

    def test_outside_recording_the_voice_decays_to_exact_rest_and_a_new_recording_clears_it(self):
        app, hud, _ = self._recording([0.0, 0.2, 0.5, 0.8, 1.0])
        try:
            for _ in range(10):
                hud._advance_voice(0.05)
            self.assertGreater(hud._voice.level, 0.1)
            app.state = AppState.PROCESSING
            hud._sync_from_app()
            hud._advance_voice(0.05)
            self.assertGreater(hud._voice.rows[0], 0.0)   # decaying, not gone
            for _ in range(200):
                hud._advance_voice(0.05)
            self.assertEqual(hud._voice.rows, [0.0] * 5)  # exactly at rest
            self.assertEqual(hud._voice.level, 0.0)
            hud._voice.rows = [0.9] * 5
            hud._voice.level = 0.9
            app.state = AppState.RECORDING
            hud._sync_from_app()
            self.assertEqual(hud._voice.rows, [0.0] * 5)  # a new recording starts clean
            self.assertEqual(hud._voice.level, 0.0)
        finally:
            _close(hud)

    def test_a_stalled_tick_never_jumps_the_voice(self):
        _, hud, _ = self._recording([1.0] * 5)
        try:
            hud._last_tick = indicator.clock() - 5.0     # the timer stalled for 5 s
            hud._on_tick()
            ceiling = 1.0 - math.exp(-_DT_MAX / 0.025)  # one capped step
            self.assertLessEqual(hud._voice.rows[0], ceiling + 1e-9)
        finally:
            _close(hud)


class TestStemClock(unittest.TestCase):
    """The stem timeline restarts when the stem changes, whatever caused it."""

    def _open_done(self):
        app, hud = _hud(state=AppState.PROCESSING, paste_delivered=True, last_status="success")
        hud._sync_from_app()
        _settle(hud)
        self.assertIs(hud._stem_now(), hl.Stem.DONE)
        return app, hud

    def test_the_clock_restarts_only_when_the_stem_changes(self):
        app, hud = _hud(state=AppState.PROCESSING)
        try:
            hud._sync_from_app()
            hud._glyph_fade = 0.6
            hud._stem_now()
            self.assertEqual(hud._glyph_fade, 0.6)    # BOOTING and PROCESSING share the stem
            app.state = AppState.RECORDING
            hud._sync_from_app()
            self.assertIs(hud._stem, hl.Stem.LISTEN)
            self.assertEqual(hud._glyph_fade, 0.0)
        finally:
            _close(hud)

    def test_reset_flash_restarts_the_clock_from_done(self):
        _, hud = self._open_done()
        try:
            hud._do_flash_reset()
            self.assertIs(hud._stem_now(), hl.Stem.NOTICE)
            self.assertEqual(hud._glyph_fade, 0.0)
        finally:
            _close(hud)

    def test_a_notice_set_while_processing_still_restarts_the_clock(self):
        app, hud = self._open_done()
        try:
            app.last_status = "ai_fallback"  # main sets it before IDLE, with no notify
            self.assertIs(hud._stem_now(), hl.Stem.NOTICE)
            self.assertEqual(hud._glyph_fade, 0.0)
        finally:
            _close(hud)

    def test_the_clock_reaches_the_end_exactly_and_is_frame_rate_independent(self):
        results = {}
        for fps in (30, 120):
            _, hud = _hud(state=AppState.RECORDING)
            try:
                hud._sync_from_app()
                for _ in range(fps // 5):     # 0.2 s
                    hud._advance_stem(1.0 / fps)
                results[fps] = hud._glyph_fade
                for _ in range(fps * 3):
                    hud._advance_stem(1.0 / fps)
                self.assertEqual(hud._glyph_fade, 1.0)
                self.assertEqual(hud._leaf_frame(indicator.clock()).since_state, _STEM_SETTLE_S)
            finally:
                _close(hud)
        self.assertAlmostEqual(results[30], results[120], places=9)
        self.assertAlmostEqual(results[30], 0.2 / _STEM_SETTLE_S, places=9)

    def test_waking_from_the_slow_tick_does_not_count_the_wait(self):
        _, hud = _hud()
        try:
            hud._tick.setInterval(250)
            hud._last_tick = 0.0
            hud._wake_tick()
            self.assertEqual(hud._tick.interval(), 16)
            self.assertIsNone(hud._last_tick)  # the next tick steps one nominal frame
        finally:
            _close(hud)


class TestErrorDroop(unittest.TestCase):
    def _droop_after(self, hud, fps, seconds):
        for _ in range(round(fps * seconds)):
            hud._advance_stem(1.0 / fps)
        return hud._droop_now()

    def test_the_leaf_droops_for_an_error_and_comes_back_exactly(self):
        mid = {}
        for fps in (30, 120):
            app, hud = _hud(state=AppState.RECORDING)
            try:
                hud._sync_from_app()
                _settle(hud)
                self.assertEqual(hud._droop_now(), hl.DROOP)
                app.state = AppState.IDLE
                app.last_status = "empty"
                hud._sync_from_app()
                self.assertIs(hud._stem, hl.Stem.ERROR)
                self.assertEqual(hud._droop_now(), hl.DROOP)       # starts where it was
                mid[fps] = self._droop_after(hud, fps, 0.2)
                self.assertGreater(mid[fps], hl.DROOP)
                self.assertLess(mid[fps], hl.DROOP_ERROR)
                self.assertEqual(self._droop_after(hud, fps, 3.0), hl.DROOP_ERROR)
                self.assertEqual(hud._leaf_frame(indicator.clock()).droop, hl.DROOP_ERROR)

                app.state = AppState.RECORDING
                app.last_status = None
                hud._sync_from_app()
                self.assertIs(hud._stem, hl.Stem.LISTEN)
                self.assertEqual(hud._droop_now(), hl.DROOP_ERROR)   # continuous at the turn
                self.assertEqual(self._droop_after(hud, fps, 3.0), hl.DROOP)
            finally:
                _close(hud)
        self.assertAlmostEqual(mid[30], mid[120], places=9)

    def test_a_change_in_the_middle_of_the_ease_continues_from_where_it_is(self):
        app, hud = _hud(state=AppState.RECORDING)
        try:
            hud._sync_from_app()
            _settle(hud)
            app.state = AppState.IDLE
            app.last_status = "empty"
            hud._sync_from_app()
            partway = self._droop_after(hud, 60, 0.15)
            app.state = AppState.RECORDING
            app.last_status = None
            hud._sync_from_app()
            self.assertEqual(hud._droop_now(), partway)
            self.assertEqual(self._droop_after(hud, 60, 3.0), hl.DROOP)
        finally:
            _close(hud)

    def test_a_fresh_entry_starts_at_the_droop_of_its_stem(self):
        app, hud = _hud(state=AppState.IDLE, last_status="empty")
        try:
            hud._sync_from_app()
            _settle(hud)
            self.assertEqual(hud._droop_now(), hl.DROOP_ERROR)
            hud._do_hide()
            hud._advance_phase(hud._phase_t0 + 10.0)
            self.assertEqual(hud._phase, "hidden")
            app.last_status = None
            app.state = AppState.RECORDING
            hud._sync_from_app()
            self.assertEqual(hud._phase, "entering")
            self.assertEqual(hud._droop_now(), hl.DROOP)
        finally:
            _close(hud)


class TestTick(unittest.TestCase):
    def _cases(self):
        return {
            "Done": dict(state=AppState.PROCESSING, paste_delivered=True, last_status="success"),
            "Notice": dict(state=AppState.PROCESSING, paste_delivered=True, last_status="ai_fallback"),
            "Error": dict(state=AppState.IDLE, last_status="empty"),
        }

    def test_motion_reads_a_clock_without_steps(self):
        # On Windows time.monotonic() moves every 15.6 ms (Python before 3.13): some frames stood still.
        seen = [indicator.clock()]
        while len(seen) < 50:
            if (now := indicator.clock()) != seen[-1]:
                seen.append(now)
        self.assertLess(statistics.median(b - a for a, b in zip(seen, seen[1:])), 0.001)

    def test_the_timer_is_exact_only_while_something_moves(self):
        # Qt's usual timer rounds to the steps of Windows: 33 ms took 47. An exact one is not for a leaf that rests.
        from PySide6.QtCore import Qt

        _, hud = _hud(**self._cases()["Error"])
        try:
            hud._sync_from_app()
            self.assertEqual(hud._tick.timerType(), Qt.TimerType.PreciseTimer)
            _settle(hud)
            hud._on_tick()
            self.assertEqual((hud._tick.interval(), hud._tick.timerType()), (250, Qt.TimerType.CoarseTimer))
            hud._wake_tick()
            self.assertEqual(hud._tick.timerType(), Qt.TimerType.PreciseTimer)
        finally:
            _close(hud)

    def test_a_settled_done_notice_or_error_uses_the_slow_tick(self):
        for name, attrs in self._cases().items():
            with self.subTest(name=name):
                _, hud = _hud(**attrs)
                try:
                    hud._sync_from_app()
                    self.assertEqual(hud._tick.interval(), 16)   # the entry animates
                    _settle(hud)
                    hud._on_tick()
                    self.assertEqual(hud._tick.interval(), 250)
                    hud._glyph_fade = 0.2     # the stem is still drawing its check or cross
                    hud._on_tick()
                    self.assertEqual(hud._tick.interval(), 16)
                finally:
                    _close(hud)

    def test_a_reset_notice_settles_to_the_slow_tick_too(self):
        _, hud = _hud()
        try:
            hud._do_flash_reset()
            _settle(hud)
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 250)
        finally:
            _close(hud)

    def test_recording_and_processing_never_use_the_slow_tick(self):
        for name, attrs in (("Listening", dict(state=AppState.RECORDING)),
                            ("Working", dict(state=AppState.PROCESSING))):
            with self.subTest(name=name):
                _, hud = _hud(**attrs)
                try:
                    hud._sync_from_app()
                    _settle(hud)
                    hud._on_tick()
                    self.assertEqual(hud._tick.interval(), 16)
                finally:
                    _close(hud)

    def test_a_done_leaf_keeps_the_fast_tick_until_the_seed_has_gone(self):
        _, hud = _hud(**self._cases()["Done"])
        try:
            hud._sync_from_app()
            _settle(hud)
            hud._glyph_fade = 0.9
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 16)
            hud._glyph_fade = 1.0
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 250)
        finally:
            _close(hud)

    def test_a_voice_that_is_still_fading_keeps_the_fast_tick(self):
        _, hud = _hud(**self._cases()["Error"])
        try:
            hud._sync_from_app()
            _settle(hud)
            hud._voice.rows = [0.3] * 5
            hud._voice.level = 0.3
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 16)
        finally:
            _close(hud)

    def test_the_entry_keeps_the_fast_tick_until_the_vein_sweep_is_over(self):
        _, hud = _hud(**self._cases()["Error"])
        try:
            hud._sync_from_app()
            _settle(hud)
            hud._phase_t0 = indicator.clock() - hl.ENTER_S * 1.05
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 16)
            hud._phase_t0 = indicator.clock() - hl.ENTER_S * 1.2
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 250)
        finally:
            _close(hud)

    def test_the_slow_frames_are_identical_to_the_fast_ones(self):
        _, hud = _hud(**self._cases()["Error"])
        try:
            hud._sync_from_app()
            _settle(hud)
            hud._on_tick()
            self.assertEqual(hud._tick.interval(), 250)
            first = hud.grab().toImage()
            for _ in range(40):  # what the 60 FPS timer would have drawn meanwhile
                hud._on_tick()
            second = hud.grab().toImage()
            self.assertEqual(first, second)
        finally:
            _close(hud)


class TestPainterCaches(unittest.TestCase):
    """The painter caches the settled layers; the widget must never serve a stale one."""

    def test_a_settled_leaf_repaints_without_rebuilding_and_a_moving_one_never_reuses(self):
        _, hud = _hud(state=AppState.IDLE, last_status="empty")
        try:
            hud._sync_from_app()
            _settle(hud)
            with patch.object(hl, "_build_shadow", wraps=hl._build_shadow) as build:
                hud.grab()
                built = build.call_count
                self.assertGreaterEqual(built, 1)
                hud.grab()
                hud.grab()
                self.assertEqual(build.call_count, built, "a settled frame was rebuilt")

                hud._w_tw.to(hud._label_target + 60, indicator.clock())   # a width change in flight
                for _ in range(3):
                    time.sleep(0.03)   # the Windows clock ticks every 15.6 ms
                    hud.grab()
                self.assertGreaterEqual(build.call_count, built + 3,
                                        "a moving frame reused a stale layer")

                _settle(hud)   # the move ends; the new size is built once and then reused
                hud.grab()
                again = build.call_count
                hud.grab()
                self.assertEqual(build.call_count, again)
        finally:
            _close(hud)


class TestBrandLook(unittest.TestCase):
    """The leaf shares the Odicto Mobile / setup page tokens and font."""

    def test_brand_font_loads_from_the_install_root(self):
        import tempfile
        from pathlib import Path

        from indicator import BRAND_FONT_FAMILY, load_brand_font

        _qt_app()
        self.assertEqual(load_brand_font(), BRAND_FONT_FAMILY)
        with tempfile.TemporaryDirectory() as empty:
            self.assertIsNone(load_brand_font(Path(empty)))  # missing file: system face

    def test_the_caption_paints_with_the_brand_font(self):
        from indicator import BRAND_FONT_FAMILY

        _, hud = _hud()
        try:
            self.assertEqual(hud._font.family(), BRAND_FONT_FAMILY)
            self.assertEqual(hud._font_caption.family(), BRAND_FONT_FAMILY)
        finally:
            _close(hud)

    def test_the_colours_with_a_meaning_are_the_same_on_the_setup_page(self):
        import re
        from pathlib import Path

        from indicator import _Theme
        from paths import ROOT

        page = (Path(ROOT) / "assets" / "setup_template.html").read_text(encoding="utf-8")
        # The HUD is dark in every scheme, so it has the dark one of each pair.
        dark = dict(re.findall(r"--([a-z-]+): light-dark\(#[0-9a-f]{6}, (#[0-9a-f]{6})\);", page))
        for token, colour in {"logo-stem": _Theme.accent, "warn": _Theme.warn, "danger": _Theme.danger}.items():
            self.assertEqual(colour.name(), dark[token], token)
        self.assertEqual("#%02x%02x%02x" % tuple(hl.MOON), dark["moon"])


class TestMotionCurves(unittest.TestCase):
    def test_brand_easing_decelerates_and_exit_easing_accelerates(self):
        from indicator import ease_accelerate, ease_standard

        for curve in (ease_standard, ease_accelerate):
            self.assertEqual(curve(0.0), 0.0)
            self.assertEqual(curve(1.0), 1.0)
            self.assertEqual(curve(-1.0), 0.0)
            self.assertEqual(curve(2.0), 1.0)
            samples = [curve(i / 50) for i in range(51)]
            self.assertEqual(samples, sorted(samples))  # never runs backwards
        self.assertGreater(ease_standard(0.25), 0.5)    # most of the move happens early
        self.assertLess(ease_accelerate(0.25), 0.2)     # an exit starts gently, ends fast

    def test_exit_is_shorter_than_entry_and_both_are_brief(self):
        self.assertLess(hl.LEAVE_S, hl.ENTER_S)
        self.assertLessEqual(hl.ENTER_S, 0.7)


class TestSizeSpring(unittest.TestCase):
    def _spring(self):
        from indicator import _Spring

        s = _Spring(100.0)
        s.value(0.0)
        s.to(300.0, 0.0)
        return s

    def test_the_result_does_not_depend_on_the_frame_interval(self):
        a, b, c = self._spring(), self._spring(), self._spring()
        for i in range(1, 16):
            a.value(i * 0.016)
        b.value(0.24)
        for t in (0.03, 0.05, 0.11, 0.17, 0.24):
            c.value(t)
        self.assertAlmostEqual(a.value(0.24), b.value(0.24), places=6)
        self.assertAlmostEqual(c.value(0.24), b.value(0.24), places=6)

    def test_size_never_overshoots_and_settles_exactly(self):
        s = self._spring()
        values = [s.value(i * 0.01) for i in range(1, 120)]
        self.assertTrue(all(v <= 300.0 for v in values))
        self.assertEqual(values, sorted(values))
        self.assertGreater(s.value(0.33), 297.0)  # within 1 % in about a third of a second
        self.assertTrue(s.done(1.5))
        self.assertEqual(s.value(1.5), 300.0)     # exact, so the frame can go static

    def test_retarget_keeps_the_motion_continuous(self):
        s = self._spring()
        before = s.value(0.1)
        s.to(50.0, 0.1)
        self.assertEqual(s.value(0.1), before)               # no jump at the retarget
        self.assertGreater(s.value(0.116), before)           # momentum carries on briefly
        self.assertFalse(s.done(0.1))


if __name__ == "__main__":
    unittest.main()
