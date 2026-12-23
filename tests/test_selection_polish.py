"""Explicit selection polish stays separate from voice transcription; no real hooks or input."""
import unittest
from unittest.mock import MagicMock, patch

import shortcuts
from app_state import AppState
from config import Config
from platforms.polish_field import PolishField, IneligibleField
from main import _Cycle
from tests.test_reliability import app_fixture


class TestSelectionPolish(unittest.TestCase):
    def setUp(self):
        focus = patch("main.platforms.foreground_window_id", return_value=42)
        terminal = patch("main.platforms.foreground_is_terminal", return_value=False)
        field = patch("main.focused_polish_field", return_value=None)
        ide = patch("main.platforms.foreground_is_ide_host", return_value=False)
        self.field = field.start()
        self.ide = ide.start()
        self.addCleanup(field.stop)
        self.addCleanup(ide.stop)
        self.focus = focus.start()
        self.terminal = terminal.start()
        self.addCleanup(focus.stop)
        self.addCleanup(terminal.stop)

    def fixture(self):
        app = app_fixture()
        app._cycle = _Cycle(1)
        app._cycle_seq = 1
        app.indicator = MagicMock()
        app.refiner = MagicMock()
        app.refiner.last_notice = ""
        app.refiner.polish.return_value = "These words are corrected."
        app.paste_delivered = False
        return app

    def test_shortcut_rejects_shared_primary_and_allows_blank_or_chord(self):
        others = {"HOTKEY": "ctrl+grave", "LIVE_HOTKEY": "f7", "RESET_CONTEXT_HOTKEY": "f5", "CANCEL_HOTKEY": "esc"}
        for value in ("f7", "ctrl+f7", "ctrl+grave", "esc"):
            refused = shortcuts.refusals({**others, "POLISH_HOTKEY": value}, changed="POLISH_HOTKEY")
            self.assertEqual([refusal.field for refusal in refused], ["POLISH_HOTKEY"], value)
        for value in ("", "ctrl+shift+p"):
            self.assertEqual(shortcuts.refusals({**others, "POLISH_HOTKEY": value}), [], value)

    def test_polish_action_dispatches_without_recording(self):
        app = self.fixture()
        with patch.object(app, "_start_polish_selection") as start, patch.object(app, "on_press") as record:
            app._execute_hotkey_action("polish", (), None)
        start.assert_called_once_with()
        record.assert_not_called()

    def test_empty_selection_never_calls_model_or_pastes(self):
        app = self.fixture()
        with patch("main.get_selected_text", return_value=""), patch("main.paste_text") as paste:
            app._polish_selection()
        app.refiner.polish.assert_not_called()
        paste.assert_not_called()
        self.assertEqual(app.state, AppState.IDLE)

    def test_no_selection_polishes_the_intact_field_without_copying_a_line(self):
        app = self.fixture()
        select = MagicMock(return_value=True)
        self.field.return_value = PolishField(17, 2, "My complete draft.", select)
        def paste(result, *, before_inject):
            before_inject()
            self.assertEqual(result, "These words are corrected.")
        with patch("main.get_selected_text") as copy, patch("main.paste_text", side_effect=paste):
            app._polish_selection()
        app.refiner.polish.assert_called_once_with("My complete draft.")
        select.assert_called_once_with()
        copy.assert_not_called()
        self.assertEqual(app.last_status, "polished")

    def test_changed_control_caret_or_content_keeps_the_field_untouched(self):
        original = PolishField(10, 1, "original", MagicMock())
        for control, caret, text in [(20, 1, "original"), (10, 3, "original"), (10, 1, "revised")]:
            app = self.fixture()
            select = MagicMock()
            self.field.side_effect = [original, PolishField(control, caret, text, select)]
            def paste(result, *, before_inject):
                before_inject()
                self.fail("A stale edit reached the paste chord")
            with patch("main.paste_text", side_effect=paste):
                app._polish_selection()
            self.assertEqual(app.last_status, "polish_target")
            select.assert_not_called()

    def test_unsupported_ide_does_not_submit_copy_current_line(self):
        app = self.fixture()
        self.ide.return_value = True
        with patch("main.get_selected_text") as copy:
            app._polish_selection()
        copy.assert_not_called()
        app.refiner.polish.assert_not_called()

    def test_protected_control_never_calls_copy_or_model(self):
        app = self.fixture()
        self.field.side_effect = IneligibleField
        with patch("main.get_selected_text") as copy:
            app._polish_selection()
        copy.assert_not_called()
        app.refiner.polish.assert_not_called()

    def test_selected_text_is_replaced_in_place_with_one_undoable_paste(self):
        # Owner decision 2026-11-04: polish replaces the selection; Ctrl+Z undoes it.
        app = self.fixture()
        with patch("main.get_selected_text", return_value="These words is wrong.") as selection, patch("main.paste_text") as paste:
            app._polish_selection()
        app.refiner.polish.assert_called_once_with("These words is wrong.")
        self.assertEqual(selection.call_count, 2, "read before the model call and again before replacing")
        paste.assert_called_once_with("These words are corrected.")
        self.assertNotIn("show_polish_result", [c[0] for c in app.indicator.method_calls])
        app.recorder.start.assert_not_called()
        app.transcriber.transcribe.assert_not_called()
        self.assertEqual(app.last_status, "polished")
        self.assertEqual(app.state, AppState.IDLE)

    def test_changed_selection_keeps_document_untouched(self):
        app = self.fixture()
        with patch("main.get_selected_text", side_effect=["original selection", "different selection"]), patch("main.paste_text") as paste:
            app._polish_selection()
        app.refiner.polish.assert_called_once_with("original selection")
        paste.assert_not_called()
        self.assertEqual(app.last_status, "polish_target")

    def test_focus_change_during_model_call_keeps_document_untouched(self):
        app = self.fixture()
        self.focus.side_effect = [42, 42, 99]
        with patch("main.get_selected_text", return_value="original selection") as selection, patch("main.paste_text") as paste:
            app._polish_selection()
        app.refiner.polish.assert_called_once_with("original selection")
        paste.assert_not_called()
        self.assertEqual(selection.call_count, 1, "no second copy into another window")
        self.assertEqual(app.last_status, "polish_target")

    def test_hud_says_polished_at_delivery_and_after(self):
        app = self.fixture()
        seen = []
        def paste(text):
            import typer
            typer._DELIVERY.callback()  # what paste_text does once the text is in
            seen.append((app.last_status, app.paste_delivered))
        with patch("main.get_selected_text", return_value="These words is wrong."), patch(
            "main.paste_text", side_effect=paste
        ), patch.object(app, "_paste_restore_failed", return_value=False):
            app._polish_selection()
        self.assertEqual(seen, [("polished", True)])
        self.assertEqual(app.last_status, "polished")

    def test_lost_clipboard_restore_is_reported(self):
        app = self.fixture()
        with patch("main.get_selected_text", return_value="These words is wrong."), patch(
            "main.paste_text"
        ), patch.object(app, "_paste_restore_failed", return_value=True):
            app._polish_selection()
        self.assertEqual(app.last_status, "clipboard_not_restored")

    def test_cancel_during_second_selection_read_inserts_nothing(self):
        app = self.fixture()
        def read(timeout):
            if read.calls:
                app._cycle.cancel.set()
            read.calls += 1
            return "original selection"
        read.calls = 0
        with patch("main.get_selected_text", side_effect=read), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()
        self.assertEqual(app.last_status, "cancelled")

    def test_shutdown_before_the_paste_inserts_nothing(self):
        app = self.fixture()
        def read(timeout):
            if read.calls:
                app._closing.set()
            read.calls += 1
            return "original selection"
        read.calls = 0
        with patch("main.get_selected_text", side_effect=read), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()

    def test_shutdown_after_the_model_sends_no_second_copy(self):
        app = self.fixture()
        app.refiner.polish.side_effect = lambda text: (app._closing.set(), "polished")[1]
        with patch("main.get_selected_text", return_value="original selection") as selection, patch(
            "main.paste_text"
        ) as paste:
            app._polish_selection()
        self.assertEqual(selection.call_count, 1)
        paste.assert_not_called()

    def test_focus_change_after_second_read_inserts_nothing(self):
        app = self.fixture()
        self.focus.side_effect = [42, 42, 42, 99]
        with patch("main.get_selected_text", return_value="original selection"), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()
        self.assertEqual(app.last_status, "polish_target")

    def test_failed_paste_reports_an_error_not_success(self):
        app = self.fixture()
        with patch("main.get_selected_text", return_value="These words is wrong."), patch(
            "main.paste_text", side_effect=RuntimeError("blocked")
        ):
            app._polish_selection()
        self.assertEqual(app.last_status, "polish_fallback")
        self.assertEqual(app.state, AppState.IDLE)

    def test_terminal_selection_is_not_polished_or_typed(self):
        app = self.fixture()
        self.terminal.return_value = True
        with patch("main.get_selected_text") as selection, patch("main.paste_text") as paste:
            app._polish_selection()
        selection.assert_not_called()
        app.refiner.polish.assert_not_called()
        paste.assert_not_called()
        self.assertEqual(app.last_status, "polish_target")

    def test_unidentified_foreground_does_not_read_selection(self):
        app = self.fixture()
        self.focus.return_value = None
        with patch("main.get_selected_text") as selection, patch("main.paste_text") as paste:
            app._polish_selection()
        selection.assert_not_called()
        paste.assert_not_called()
        self.assertEqual(app.last_status, "polish_target")

    def test_unchanged_polish_does_not_replace_selection(self):
        app = self.fixture()
        app.refiner.polish.return_value = "already clean"
        with patch("main.get_selected_text", return_value="already clean"), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()

    def test_failed_model_does_not_replace_selection(self):
        app = self.fixture()
        app.refiner.polish.side_effect = RuntimeError("offline")
        with patch("main.get_selected_text", return_value="original selection"), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()
        self.assertEqual(app.state, AppState.IDLE)

    def test_empty_model_response_does_not_erase_selection(self):
        app = self.fixture()
        app.refiner.polish.return_value = ""
        with patch("main.get_selected_text", return_value="original selection"), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()

    def test_cancel_during_polish_discards_model_result(self):
        app = self.fixture()
        def cancelled(text):
            app._cycle.cancel.set()
            return "late polished text"
        app.refiner.polish.side_effect = cancelled
        with patch("main.get_selected_text", return_value="original selection"), patch("main.paste_text") as paste:
            app._polish_selection()
        paste.assert_not_called()

    def test_busy_app_does_not_start_selection_polish(self):
        for state in (AppState.RECORDING, AppState.PROCESSING):
            with self.subTest(state=state):
                app = self.fixture()
                app.state = state
                with patch("main.threading.Thread") as worker:
                    app._start_polish_selection()
                worker.assert_not_called()

    def test_raw_dictation_never_polishes_even_with_legacy_flag_enabled(self):
        for live in (False, True):
            with self.subTest(live=live):
                app = self.fixture()
                with patch.object(Config, "POLISH_DICTATION", True), patch("main.paste_text") as paste:
                    app.process_and_paste(None, False, pre_transcript="raw words unchanged", live=live)
                app.refiner.polish.assert_not_called()
                self.assertEqual(paste.call_args.args[0], "raw words unchanged")


if __name__ == "__main__":
    unittest.main()
