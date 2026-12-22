"""Setup page at narrow widths: the rules that keep every control inside its panel at 390 px.

The page is HTML and CSS, so most checks read assets/setup_template.html; the local-model rows are built by
script and run in Node against a small stand-in for the DOM.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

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
    def test_on_desktop_it_is_as_wide_as_the_column_content(self):
        # the main column is 800 px with 40 px padding each side: 720 px of content
        self.assertIn("width: min(var(--col) - 80px, calc(100vw - var(--rail-w) - 48px));", TEMPLATE)

    def test_below_900_it_keeps_the_content_width(self):
        self.assertIn(".savebar { width: min(var(--col) - 80px, calc(100vw - var(--rail-w) - 52px)); }", media(900))

    def test_below_560_it_is_short_and_fits_beside_the_rail(self):
        narrow = media(560)
        self.assertIn(".savebar-sub, .dirty-more { display: none; }", narrow)
        self.assertIn(".savebar { width: calc(100vw - var(--rail-w) - 24px); }", narrow)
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

    def test_the_longest_answer_row_has_no_inline_width_and_stacks_when_narrow(self):
        self.assertNotIn('style="width:140px"', TEMPLATE)
        self.assertRegex(TEMPLATE, r'<li class="row row-field">\s*<div class="row-text"><h3><label for="LLM_MAX_TOKENS">')
        self.assertIn(".row-field:not(.lm-row) .row-ctl { width: 140px; }", TEMPLATE)
        self.assertRegex(media(720), r"\.row-field \.row-text[^{]*\{ flex: 1 1 100%; \}")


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


class TestSwatchesAndCards(unittest.TestCase):
    def test_swatches_wrap_and_sit_under_the_title_when_narrow(self):
        self.assertRegex(TEMPLATE, r"\.swatches \{ display: flex; flex-wrap: wrap;")
        self.assertIn('<li class="row row-swatches">', TEMPLATE)
        self.assertRegex(media(720), r"\.row-swatches \.row-text, \.row-swatches \.row-ctl \{ flex: 1 1 100%; \}")

    def test_the_custom_swatch_is_one_of_the_wrapped_items(self):
        swatches = TEMPLATE[TEMPLATE.index('id="theme_swatches"'):TEMPLATE.index('id="theme_name"')]
        self.assertIn('class="swatch custom', swatches)

    def test_every_howto_card_spans_the_column_when_narrow(self):
        self.assertIn(".howto-card, .howto-card.half { grid-column: 1 / -1; }", media(720))

    def test_a_setup_row_puts_its_label_above_its_value_when_very_narrow(self):
        narrow = media(560)
        self.assertIn(".meter { flex-wrap: wrap;", narrow)
        self.assertIn(".meter-label { width: 100%; }", narrow)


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


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestLocalModelRows(unittest.TestCase):
    """The state is a dot and a word beside the action, not a chip in the title; buttons name their model."""

    FAKE_DOM = r"""
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this.listeners = {}; this._text = ''; this.hidden = false; this.disabled = false; }
Node_.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this._text = String(v); this.children = []; }
});
Node_.prototype.style = {};
var document = { createElement: function (t) { return new Node_(t); }, createTextNode: function (t) { var n = new Node_('#text'); n._text = t; return n; } };
var byId = { lm_list: new Node_('ul'), lm_total: new Node_('span'), lm_meter: new Node_('div'), lm_meter_fill: new Node_('span') };
byId.lm_meter_fill.style = {};
function el(id) { return byId[id] || null; }
var LM = { data: null, timer: 0, confirm: '', busy: false };
function lmCancel() {} function lmDelete() {} function lmDownload() {}
"""

    def render(self, models, job=None) -> dict:
        names = ["mk", "fmtBytes", "lmRow", "renderLocalModels"]
        parts = []
        for name in names:
            match = re.search(r"function %s\(.*?\n}\n" % name, SCRIPT, re.S)
            self.assertIsNotNone(match, name)
            parts.append(match.group(0))
        source = self.FAKE_DOM + "\n".join(parts) + """
LM.data = %s;
renderLocalModels();
function dump(n) { return { tag: n.tag, cls: n.className, text: n.textContent, attrs: n.attrs, kids: n.children.map(dump) }; }
console.log(JSON.stringify(dump(byId.lm_list)));
""" % json.dumps({"bytes_on_disk": 0, "downloaded": 0, "job": job or {}, "models": models})
        out = subprocess.run(["node", "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def model(self, **kw) -> dict:
        row = {"id": "tiny", "label": "Draft", "family": "Whisper", "downloaded": False, "bytes_on_disk": 0,
               "approx_bytes": 75e6, "available": True, "note": "", "memory_note": "", "used_by_dictation": False}
        row.update(kw)
        return row

    def walk(self, node):
        yield node
        for kid in node["kids"]:
            yield from self.walk(kid)

    def test_the_title_holds_chips_for_what_the_model_is_and_never_for_its_state(self):
        tree = self.render([self.model()])
        title = next(n for n in self.walk(tree) if n["tag"] == "h3")
        chips = [k["text"] for k in title["kids"] if "chip" in k["cls"]]
        self.assertEqual(chips, ["Whisper", "tiny"])

    def test_the_state_is_a_dot_and_a_word_in_the_control_column(self):
        for row, word, dot in ((self.model(), "Not downloaded", "dot"), (self.model(downloaded=True, bytes_on_disk=75e6), "Downloaded", "dot ok"),
                               (self.model(bytes_on_disk=10e6), "Partly downloaded", "dot")):
            tree = self.render([row])
            ctl = next(n for n in self.walk(tree) if "row-ctl" in n["cls"])
            state = next(k for k in ctl["kids"] if k["cls"] == "lm-state")
            self.assertEqual(state["text"], word)
            self.assertEqual(state["kids"][0]["cls"], dot)

    def test_buttons_name_their_model_and_size(self):
        tree = self.render([self.model(), self.model(id="small", label="Higher", approx_bytes=484e6, bytes_on_disk=10e6)])
        labels = [n["attrs"]["aria-label"] for n in self.walk(tree) if n["tag"] == "button"]
        self.assertEqual(labels, ["Download Draft, 75 MB", "Resume downloading Higher, about 484 MB"])

    def test_a_model_that_cannot_run_here_has_no_state_and_no_action(self):
        tree = self.render([self.model(available=False, reason="Needs more memory.")])
        ctl = next(n for n in self.walk(tree) if "row-ctl" in n["cls"])
        self.assertEqual(ctl["kids"], [])


if __name__ == "__main__":
    unittest.main()
