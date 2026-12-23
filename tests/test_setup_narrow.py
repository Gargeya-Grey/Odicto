"""Setup page at narrow widths: the rules that keep every control inside its panel at 390 px.

The page is HTML and CSS, so most checks read assets/setup_template.html; the rows of the local models are built by
script and are read from the page in Node (tests/page_fakes.py).
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from tests.page_fakes import model, needs_node, use_page

TEMPLATE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
SCRIPT = TEMPLATE[TEMPLATE.index("<script>"):]


def media(width: int) -> str:
    """The body of the ``@media (max-width: <width>px)`` block."""
    start = TEMPLATE.index("@media (max-width: %dpx) {" % width)
    depth, i = 0, TEMPLATE.index("{", start)
    for j in range(i, len(TEMPLATE)):
        depth += TEMPLATE[j] == "{"
        depth -= TEMPLATE[j] == "}"
        if depth == 0:
            return TEMPLATE[i + 1:j]
    raise AssertionError("unclosed media block")


class TestSaveBar(unittest.TestCase):
    def test_it_is_as_wide_as_the_column_and_never_wider_than_the_window(self):
        self.assertIn("width: min(var(--col) - 40px, calc(100vw - 32px));", TEMPLATE)

    def test_beside_the_list_of_settings_it_stands_under_the_column(self):
        # The column is moved right by half of the list and the gap, and the bar with it.
        frame = re.search(r'data-place="setting"\] \.frame \{[^}]*grid-template-columns: var\(--list-w\)[^;]*; gap: (\d+)px', TEMPLATE)
        bar = re.search(r'data-place="setting"\] \.savebar \{ left: calc\(50% \+ (\d+)px\); width: min\(var\(--col\) - 40px, calc\(100vw - (\d+)px\)\); \}', TEMPLATE)
        list_width = int(re.search(r"--list-w: (\d+)px;", TEMPLATE).group(1))
        beside = list_width + int(frame.group(1))
        self.assertLessEqual(abs(int(bar.group(1)) - beside / 2), 4)
        self.assertGreaterEqual(int(bar.group(2)), beside)

    def test_on_a_phone_it_is_short(self):
        self.assertIn(".savebar-sub, .dirty-more { display: none; }", media(560))
        self.assertIn('<span id="dirty_chip">Unsaved<span class="dirty-more"> changes</span></span>', TEMPLATE)

    def test_the_prompt_editor_always_leaves_room_for_it(self):
        body = SCRIPT[SCRIPT.index("function syncPromptPanelHeight"):]
        body = body[:body.index("\n}\n")]
        self.assertRegex(body, r"var reserve = (\d+);")
        self.assertGreaterEqual(int(re.search(r"var reserve = (\d+);", body).group(1)), 112)
        self.assertNotIn("savebar", body, "the room is constant: the editor must not resize when the bar appears")


class TestPanelsCanShrink(unittest.TestCase):
    def test_grid_cells_and_selects_may_be_narrower_than_their_text(self):
        self.assertIn(".row-grid > div { min-width: 0; }", TEMPLATE)
        self.assertRegex(TEMPLATE, r"\.cselect \{ position: relative; min-width: 0; \}")
        self.assertRegex(TEMPLATE, r"\.cselect-trigger \{[^}]*max-width: 100%")

    def test_a_block_row_does_not_wrap_its_column(self):
        self.assertIn(".row.block { flex-wrap: nowrap; }", media(720))

    def test_no_part_has_a_width_of_its_own_in_the_markup(self):
        self.assertNotRegex(TEMPLATE, r'style="[^"]*width')

    def test_a_control_goes_under_its_text_when_the_row_is_narrow(self):
        first = re.search(r":is\(([^{]*)\) \.row-text \{ flex: 1 1 100%; \}", media(720)).group(1).split(", ")
        for row in (".row-keys", ".row-field", ".row-swatches", ".row-update", "#sub_consent_sect .row", "#sub_fail_sect .row"):
            self.assertIn(row, first)
        self.assertIn(".lm-row .row-ctl { flex-wrap: wrap; }", media(720))


class TestCanvasesScaleWithoutSquashing(unittest.TestCase):
    """The styles size a canvas; the script gives it the pixels of that size and draws a leaf that fits
    (tests/test_leaf_preview.py), so a narrow canvas shows a smaller leaf and never a squashed one."""

    def test_every_canvas_may_be_narrower_than_its_usual_width(self):
        for rule in (".leaf-stage canvas { display: block; width: 100%; height: 168px; }",
                     ".look-art canvas { display: block; width: 208px; max-width: 100%; height: 80px; }",
                     ".hero-stage canvas { display: block; width: 239px; max-width: 100%; height: 71px; }"):
            self.assertIn(rule, TEMPLATE)

    def test_the_script_never_sizes_a_canvas_on_the_page(self):
        drawing = SCRIPT[SCRIPT.index("class LeafStage {"):SCRIPT.index("function initThemePicker(")]
        self.assertNotRegex(drawing, r"style\.(width|height)")

    def test_the_pictures_of_the_choices_wrap(self):
        self.assertRegex(TEMPLATE, r"\.looks \{ display: grid; grid-template-columns: repeat\(auto-fill, minmax\(min\(100%,")


class TestSwatchesAndRecipes(unittest.TestCase):
    def test_swatches_wrap_and_sit_under_the_title_when_narrow(self):
        self.assertRegex(TEMPLATE, r"\.swatches, \.swatch-set \{ display: flex; flex-wrap: wrap;")
        self.assertIn('<li class="row row-swatches">', TEMPLATE)
        self.assertIn(".row-swatches .row-ctl { flex: 1 1 100%; }", media(720))

    def test_the_custom_swatch_is_one_of_the_wrapped_items(self):
        swatches = TEMPLATE[TEMPLATE.index('id="theme_swatches"'):TEMPLATE.index('id="theme_name"')]
        self.assertIn('class="swatch custom', swatches)

    def test_the_keys_of_a_recipe_stand_above_its_words_when_narrow(self):
        self.assertRegex(TEMPLATE, r"\n\.recipe \{[^}]*grid-template-columns: 132px minmax\(0, 1fr\);")
        self.assertRegex(media(720), r"\.recipe \{ grid-template-columns: minmax\(0, 1fr\);")

    def test_a_row_of_the_settings_list_breaks_long_values(self):
        self.assertRegex(TEMPLATE, r"\.meter-value, \.meter-sub \{[^}]*overflow-wrap: anywhere; \}")
        self.assertIn(".meter-main { flex: 1; min-width: 0; }", TEMPLATE)


class TestSubtitlesWhereBar(unittest.TestCase):
    """The where-bar repeated the engine card, and wrapped to an orphan dot at 390 px. Unit 4 removed it: the card says
    where the audio goes, and the one fact it lacks (the price) is a link under the list."""

    def test_the_bar_and_its_separator_are_gone(self):
        self.assertNotIn("sub-where-bar", TEMPLATE)
        self.assertNotIn("sub_where", TEMPLATE)
        self.assertNotIn("\\u00a0\\u00b7\\u00a0", SCRIPT)

    def test_the_price_is_a_link_under_the_list(self):
        self.assertIn('id="sub_pricing"', TEMPLATE)
        self.assertIn("function subRenderPricing()", SCRIPT)


@needs_node
class TestLocalModelRows(unittest.TestCase):
    """The state is a dot and a word beside the action, not a chip in the title; buttons name their model."""

    def rows(self, *rows: dict, job=None) -> list:
        """For each row: the chips in the title, the state, its dot, the buttons as they are spoken, the progress."""
        listed = {"ok": True, "models": list(rows), "job": job or {}, "downloaded": 0, "bytes_on_disk": 0}
        return use_page("""
showView('speech'); el('lm_details').open = true; await wait(0);
var all = function (from, which, read) { return [].map.call(from.querySelectorAll(which), read); };
out = [].map.call(el('lm_list').children, function (row) { return {
  chips: all(row, 'h3 .chip', text), state: all(row, '.row-ctl > .lm-state', text), dot: all(row, '.lm-state .dot', function (dot) { return dot.className; }),
  buttons: all(row, 'button', function (button) { return button.getAttribute('aria-label'); }),
  says: text(row.querySelector('.row-text p')), bar: all(row, '[role="progressbar"]', function (bar) { return [bar.getAttribute('aria-label'), bar.getAttribute('aria-valuenow'), text(bar.nextElementSibling)]; }) }; });
""", answers={"/local-models": listed})

    def test_the_title_says_what_the_model_is_and_the_state_stands_beside_the_action(self):
        draft, higher, best = self.rows(
            model("tiny", "Draft", 75e6), model("small", "Higher", 484e6, downloaded=True, used_by_dictation=True),
            model("best", "Best", 1.6e9, bytes_on_disk=10e6))
        self.assertEqual(draft, {"chips": ["Whisper", "tiny"], "state": ["Not downloaded"], "dot": ["dot"], "buttons": ["Download Draft, 75 MB"], "says": "About 75 MB.", "bar": []})
        self.assertEqual(higher, {"chips": ["Whisper", "small", "Used by dictation"], "state": ["Downloaded"], "dot": ["dot ok"], "buttons": ["Delete Higher"], "says": "484 MB on disk.", "bar": []})
        # What a failed download left is named and can go. It is no "resume": the library starts an unfinished file again.
        self.assertEqual((best["state"], best["buttons"]), (["Not downloaded"], ["Delete the unfinished download of Best", "Download Best, 1.6 GB"]))
        self.assertEqual(best["says"], "About 1.6 GB. 10 MB is on this disk, from a download that has not finished.")

    def test_a_download_shows_how_far_it_is_and_can_be_cancelled(self):
        first, second = self.rows(model("tiny", "Draft", 75e6), model("small", "Higher", 484e6),
                                  job={"state": "downloading", "model": "small", "bytes": 121e6, "total": 484e6})
        self.assertEqual((second["state"], second["dot"], second["buttons"]), (["Downloading"], ["dot info"], ["Cancel the download of Higher"]))
        self.assertEqual(second["bar"], [["Downloading Higher", "25", "121 MB of about 484 MB."]])
        self.assertEqual(first["bar"], [])

    def test_a_model_that_cannot_run_here_has_no_state_and_no_action(self):
        row, = self.rows(model("tiny", "Draft", 75e6, available=False, reason="Needs more memory."))
        self.assertEqual((row["state"], row["buttons"]), ([], []))


if __name__ == "__main__":
    unittest.main()
