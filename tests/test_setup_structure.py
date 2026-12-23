"""Setup page structure and naming (unit 4): one name per thing, a clear order inside each view.

The markup checks read the rendered page; the behaviour checks run the page's own functions in Node.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.test_equivalence import _render_page

TEMPLATE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
SCRIPT = TEMPLATE[TEMPLATE.index("<script>"):]
PAGE = _render_page({})


def view(name: str, page: str = PAGE) -> str:
    """The markup of one view, up to the next view."""
    start = page.index('<section class="view' + ('' if name != 'overview' else ' active') + '" id="view-%s"' % name)
    end = page.find('<section class="view"', start + 10)
    if end < 0:
        end = page.index('<!-- =========================================================== savebar')
    return page[start:end]


def visible_text(markup: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", markup))


def functions(*names: str) -> str:
    parts = []
    for name in names:
        match = re.search(r"(?:async )?function %s\(.*?\n}\n" % name, SCRIPT, re.S)
        assert match, name
        parts.append(match.group(0))
    return "\n".join(parts)


def run_node(source: str):
    out = subprocess.run(["node", "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


class TestOneNamePerThing(unittest.TestCase):
    """The gesture is Ask AI, its page is AI, its instructions are the AI prompt; a key is Saved or No key."""

    def nav_labels(self):
        return re.findall(r'<span class="nav-label">([^<]+)</span>', PAGE)

    def test_the_rail_names_the_ai_pages(self):
        labels = self.nav_labels()
        self.assertIn("AI", labels)
        self.assertIn("AI prompt", labels)
        self.assertFalse("AI answers" in labels)
        self.assertFalse("Prompt" in labels)
        self.assertIn('data-view="ai" title="AI"', PAGE)
        self.assertIn('data-view="prompt" title="AI prompt"', PAGE)

    def test_the_headings_are_ai_and_ai_prompt(self):
        self.assertIn('<h1 id="h_ai">AI</h1>', PAGE)
        self.assertIn('<h1 id="h_prompt">AI prompt</h1>', PAGE)
        self.assertRegex(view("ai"), r"powers Ask AI and Polish")

    def test_the_home_summary_uses_the_same_names(self):
        home = view("overview")
        self.assertIn('<span class="meter-label">AI</span>', home)
        self.assertIn('<span class="meter-label">AI prompt</span>', home)

    def test_the_old_names_are_gone_from_the_page_and_its_script(self):
        for old in (r"AI answers", r"AI replies", r"(?<!Ask )AI shortcut", r"AI answer\b", r"No cloud keys yet", r"No AI replies"):
            self.assertIsNone(re.search(old, PAGE), old)

    def test_a_key_is_saved_or_no_key(self):
        chips = re.findall(r'id="key_chip_[A-Z_]+">([^<]+)<', PAGE)
        self.assertEqual(len(chips), 4)
        self.assertEqual(set(chips), {"No key"})
        self.assertIn("chip.textContent = 'No key'", SCRIPT)
        self.assertNotIn("chip.textContent = 'Not set'", SCRIPT)

    def test_the_key_uses_follow_one_order_in_sentence_case(self):
        uses = re.findall(r'<span class="key-uses">([^<]+)</span>', PAGE)
        self.assertEqual(uses, ["Speech, AI", "Speech, live captions, AI", "Speech, AI", "AI"])

    def test_connections_has_no_one_item_list(self):
        self.assertNotIn("lead-list", view("connections"))
        self.assertIn("A saved key is never shown again", view("connections"))


def heading_ids(markup: str) -> list:
    return re.findall(r'<h2[^>]* id="(h_[a-z_]+)"', markup)


class TestSpeechView(unittest.TestCase):
    SPEECH = view("speech")

    def test_one_sentence_lede_and_no_lead_list_in_the_head(self):
        head = self.SPEECH[:self.SPEECH.index("</header>")]
        self.assertNotIn("lead-list", head)
        self.assertEqual(len(re.findall(r"<p>", head)), 1)

    def test_sections_run_microphone_engine_live_then_engine_settings_then_whisper_models_vocabulary(self):
        order = heading_ids(self.SPEECH)
        self.assertEqual(order[:3], ["h_mic", "h_engine", "h_live"])
        for later in ("h_whisper", "h_local_models", "h_vocabulary"):
            self.assertGreater(order.index(later), order.index("h_live"))
        self.assertLess(order.index("h_gemini_stt"), order.index("h_whisper"))
        self.assertLess(order.index("h_whisper"), order.index("h_local_models"))
        self.assertLess(order.index("h_local_models"), order.index("h_vocabulary"))

    def test_refresh_sits_in_the_control_row_not_in_the_section_label(self):
        label = re.search(r'<div class="sect-label"><h2 id="h_mic">.*?</div>', self.SPEECH, re.S).group(0)
        self.assertNotIn("<button", label)
        row = re.search(r'<div class="ctl-row">.*?</div>\s*</div>', self.SPEECH, re.S).group(0)
        self.assertIn('id="mic_refresh_btn"', row)
        self.assertIn('id="AUDIO_INPUT_DEVICE"', row)

    def test_the_whisper_sizes_have_human_names_and_keep_their_values(self):
        options = re.findall(r'<option value="([^"]+)"[^>]*>([^<]+)</option>', re.search(r'id="WHISPER_MODEL_SIZE".*?</select>', self.SPEECH, re.S).group(0))
        self.assertEqual([v for v, _ in options], [
            "tiny.en", "tiny", "base.en", "base", "small.en", "small", "distil-small.en", "medium.en", "medium",
            "distil-medium.en", "large-v3-turbo", "distil-large-v3", "large-v3", "large-v2"])
        labels = dict(options)
        self.assertEqual(labels["tiny.en"], "Draft (English) · 75 MB")
        self.assertEqual(labels["large-v3-turbo"], "Best · 1.6 GB")
        for value, label in options:
            self.assertFalse(label.startswith(value + " "), label)
            self.assertNotIn(" - ", label)
            self.assertNotRegex(label, r"GPU|CUDA|auto stays")
        self.assertRegex(self.SPEECH, r'data-detail="tiny\.en · fastest, least accurate · about 1 GB of GPU memory"')

    def test_the_device_and_live_engine_lists_use_plain_names_over_the_same_values(self):
        device = re.search(r'id="WHISPER_DEVICE".*?</select>', self.SPEECH, re.S).group(0)
        self.assertEqual(re.findall(r'<option value="(\w+)"', device), ["auto", "cuda", "cpu"])
        self.assertNotRegex(device, r"auto - |cuda - |cpu - ")
        live = re.search(r'id="LIVE_STT_PROVIDER".*?</select>', self.SPEECH, re.S).group(0)
        self.assertEqual(sorted(re.findall(r'<option value="(\w+)"', live)), ["auto", "cohere", "gemini", "groq", "openrouter", "whisper"])
        self.assertNotRegex(live, r"\w+ - ")

    def test_local_models_sit_behind_a_closed_disclosure_with_a_count(self):
        details = re.search(r'<details class="disclosure" id="lm_details"([^>]*)>', self.SPEECH)
        self.assertIsNotNone(details)
        self.assertNotIn("open", details.group(1))
        self.assertIn("Manage downloaded models", self.SPEECH)
        self.assertIn('id="lm_count"', self.SPEECH)
        self.assertRegex(self.SPEECH, r'<summary class="group disclosure-head">')

    def test_no_jargon_in_the_engine_list(self):
        engines = self.SPEECH[self.SPEECH.index('h_engine'):self.SPEECH.index('h_live')]
        self.assertNotIn("ONNX", engines)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestLocalModelsDisclosure(unittest.TestCase):
    FAKE = r"""
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this._text = ''; this.hidden = false; this.disabled = false; }
Node_.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.addEventListener = function () {};
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this._text = String(v); this.children = []; }
});
Node_.prototype.style = {};
var document = { createElement: function (t) { return new Node_(t); }, createTextNode: function (t) { var n = new Node_('#text'); n._text = t; return n; } };
var byId = { lm_list: new Node_('ul'), lm_total: new Node_('span'), lm_count: new Node_('span'), lm_details: { open: false }, lm_meter: new Node_('div'), lm_meter_fill: new Node_('span') };
byId.lm_meter_fill.style = {};
function el(id) { return byId[id] || null; }
var LM = { data: null, timer: 0, confirm: '', busy: false, opened: false };
function lmCancel() {} function lmDelete() {} function lmDownload() {}
"""

    def run_steps(self, steps: str):
        parts = [re.search(r"function %s\(.*?\n}\n" % n, SCRIPT, re.S).group(0) for n in ("mk", "fmtBytes", "lmRow", "renderLocalModels")]
        model = {"id": "tiny", "label": "Draft", "family": "Whisper", "downloaded": False, "bytes_on_disk": 0, "approx_bytes": 75e6,
                 "available": True, "note": "", "memory_note": "", "used_by_dictation": False}
        data = lambda job, n=1: json.dumps({"bytes_on_disk": 0, "downloaded": n, "job": job, "models": [model, dict(model, id="base")]})
        source = self.FAKE + "\n".join(parts) + "\nvar IDLE = %s, BUSY = %s;\n" % (data({}), data({"state": "downloading", "model": "tiny", "bytes": 1, "total": 2}))
        source += steps + "\nconsole.log(JSON.stringify(out));"
        return run_node(source)

    def test_it_says_how_many_are_downloaded_and_stays_closed_while_idle(self):
        out = self.run_steps("LM.data = IDLE; renderLocalModels(); var out = { count: byId.lm_count.textContent, open: byId.lm_details.open };")
        self.assertEqual(out, {"count": " (1 of 2)", "open": False})

    def test_it_opens_when_a_download_is_running(self):
        out = self.run_steps("LM.data = BUSY; renderLocalModels(); var out = { open: byId.lm_details.open };")
        self.assertTrue(out["open"])

    def test_it_opens_once_and_does_not_fight_a_user_who_closed_it(self):
        out = self.run_steps("""
LM.data = BUSY; renderLocalModels(); var first = byId.lm_details.open;
byId.lm_details.open = false; renderLocalModels();
var out = { first: first, afterClose: byId.lm_details.open };
LM.data = IDLE; renderLocalModels(); LM.data = BUSY; renderLocalModels(); out.nextJob = byId.lm_details.open;""")
        self.assertEqual(out, {"first": True, "afterClose": False, "nextJob": True})


def css_block(selector: str) -> str:
    """The declarations of the first rule that starts with this selector."""
    match = re.search(re.escape(selector) + r"\s*\{(.*?)\}", TEMPLATE, re.S)
    assert match, selector
    return match.group(1)


def css_px(selector: str, name: str) -> list:
    """The pixels that one declaration of that rule names."""
    return [int(n) for n in re.findall(r"(\d+)px", re.search(r"(?<![\w-])%s: ([^;]+);" % name, css_block(selector)).group(1))]


class TestSubtitlesView(unittest.TestCase):
    SUB = view("subtitles")

    def test_the_engine_comes_before_the_recording_and_the_states_come_first(self):
        order = heading_ids(self.SUB)
        self.assertEqual(order, ["h_sub_consent", "h_sub_progress", "h_sub_fail", "h_sub_result", "h_sub_engine", "h_sub_file"])

    def test_the_engine_section_holds_the_model_and_the_language(self):
        engine = self.SUB[self.SUB.index('id="sub_engine_sect"'):self.SUB.index('id="sub_file_sect"')]
        self.assertIn('id="sub_model"', engine)
        self.assertIn('id="sub_language"', engine)
        self.assertNotIn('id="sub_drop"', engine)

    def test_the_consent_asks_in_plain_words_and_shows_the_address_in_mono(self):
        consent = self.SUB[self.SUB.index('id="sub_consent_sect"'):self.SUB.index('id="sub_progress_sect"')]
        self.assertIn(">Not now<", consent)
        self.assertIn(">Send the audio<", consent)
        self.assertNotIn("Choose another", consent)
        self.assertIn('<code id="sub_consent_origin"></code>', consent)
        self.assertIn("'Send the audio to ' + subRecipient(snapshot) + '?'", SCRIPT)

    def test_the_failure_section_is_named_for_what_happened(self):
        self.assertIn('<h2 id="h_sub_fail">Not finished</h2>', self.SUB)

    def test_the_where_bar_is_gone(self):
        self.assertNotIn("sub_where", self.SUB)

    def test_the_cue_list_no_longer_animates_its_height(self):
        self.assertNotRegex(TEMPLATE, r"transition:[^;]*max-height")
        self.assertIn(".cue-list.settling li { animation: cue-settle var(--t-med)", TEMPLATE)

    def test_every_duration_in_the_subtitles_styles_is_a_token(self):
        start = TEMPLATE.index("/* Subtitles studio:")
        end = TEMPLATE.index("/* A control beside its action")
        literal = re.findall(r"[:\s,](\d+(?:\.\d+)?ms)\b", TEMPLATE[start:end])
        self.assertEqual(literal, [])

    def test_the_small_controls_reach_32px(self):
        for selector in (".sub-skip-btn", ".sub-pill-btn", ".sub-search-clear"):
            self.assertRegex(css_block(selector), r"height: 32px", selector)
        self.assertRegex(css_block(".sub-eng-action"), r"min-height: 32px")
        # The drawn pill stays small; its hit area grows to 32 px.
        self.assertIn("button.cue-time::after, .cue-copy::after { content: ''; position: absolute; inset: -5px -3px; }", TEMPLATE)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestEngineCards(unittest.TestCase):
    FAKE = r"""
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this._text = ''; this.hidden = false; this.disabled = false; this.childNodes = this.children; }
Node_.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.addEventListener = function () {};
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this._text = String(v); this.children = []; this.childNodes = this.children; }
});
var document = { createElement: function (t) { return new Node_(t); } };
var byId = {};
function el(id) { return byId[id] || (byId[id] = new Node_('x')); }
var SUB = { engines: [], engineId: 'a', modelId: '', defaultId: 'a', vocabCount: 0 };
function subEngine(id) { return SUB.engines.filter(function (e) { return e.id === id; })[0] || null; }
function subModel() { return null; } function subPickModel() { return ''; } function subStartBlocked() { return ''; }
function subRenderOptions() {} function subRenderPricing() {} function subRenderDropHint() {} function subControls() {}
function subBusy() { return false; } function subSelectEngine() {} function showView() {}
"""

    def render(self, engines):
        parts = [re.search(r"function %s\(.*?\n}\n" % n, SCRIPT, re.S).group(0) for n in ("mk", "subRenderEngines")]
        source = self.FAKE + "\n".join(parts) + """
SUB.engines = %s; subRenderEngines();
function dump(n) { return { tag: n.tag, cls: n.className, text: n.textContent, attrs: n.attrs, kids: n.children.map(dump) }; }
console.log(JSON.stringify(dump(byId.sub_engines)));""" % json.dumps(engines)
        return run_node(source)

    def walk(self, node):
        yield node
        for kid in node["kids"]:
            yield from self.walk(kid)

    def test_a_cloud_engine_without_a_key_says_it_once_and_offers_one_link(self):
        card = self.render([
            {"id": "a", "kind": "cloud", "label": "Engine A", "ready": True, "privacy": "Sent to A.", "bills": "A bills you."},
            {"id": "b", "kind": "cloud", "label": "Engine B", "ready": False, "needs_key": True, "reason": "No key saved.",
             "privacy": "Sent to B.", "bills": "B bills you.", "part_minutes": 20},
        ])
        row = card["kids"][1]
        text = row["text"]
        self.assertEqual(text.count("Needs a key"), 1)
        self.assertNotIn("No key saved", text)
        self.assertNotIn("Key required", text)
        self.assertNotIn("Add one on Connections", text)
        links = [n for n in self.walk(row) if "Add key" in n["text"] and n["tag"] == "button" and n["kids"] == []]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["attrs"]["aria-label"], "Add a key for Engine B")
        self.assertIn("Sent to B.", text)

    def test_a_ready_cloud_engine_has_no_add_key_link(self):
        card = self.render([{"id": "a", "kind": "cloud", "label": "Engine A", "ready": True, "privacy": "Sent to A.", "bills": "A bills you."}])
        self.assertNotIn("Add key", card["kids"][0]["text"])
        self.assertIn("Key saved", card["kids"][0]["text"])

    def test_an_engine_that_is_not_ready_for_another_reason_gives_that_reason(self):
        card = self.render([{"id": "a", "kind": "local", "label": "Engine A", "ready": False, "reason": "Not available on this computer."}])
        self.assertIn("Not available on this computer.", card["kids"][0]["text"])


class TestAppearanceView(unittest.TestCase):
    APP = view("appearance")

    def test_sections_are_this_page_then_colour_then_the_dictation_pill(self):
        self.assertEqual(heading_ids(self.APP), ["h_appearance_page", "h_appearance_preview", "h_appearance_colour", "h_appearance_style"])
        self.assertIn(">Dictation pill<", self.APP)
        self.assertNotIn(">Pill<", self.APP)

    def test_the_lede_says_what_changes_at_once_and_what_waits_for_save(self):
        self.assertIn("Choose how Odicto looks. This page changes at once; the pill changes when you save.", self.APP)

    def test_the_preview_is_a_sticky_stage_on_tall_screens_and_opaque(self):
        self.assertRegex(TEMPLATE, r"@media \(min-height: 700px\) \{\s*\.leaf-sticky \{ position: sticky; top: 16px;")
        stage = css_block(".leaf-stage")
        self.assertIn("var(--canvas)", stage)
        sticky = self.APP[self.APP.index('class="leaf-sticky"'):self.APP.index('id="h_appearance_colour"')]
        self.assertIn('id="leaf_preview"', sticky)
        # The sticky wrapper's parent must hold the rows it stays above.
        zone = self.APP[self.APP.index('class="pill-zone"'):]
        self.assertIn("h_appearance_style", zone)

    def test_the_keyboard_never_goes_to_a_control_under_the_stage_or_the_save_bar(self):
        """Both float over the page, so the browser scrolls what takes the focus clear of them, with its ring. That counts for
        every element: a list of tags missed one. In a text box the browser shows the line that is written, not the box."""
        ring = 4
        top, _, below = css_px(".leaf-stage", "padding")
        stage = int(re.search(r"\.leaf-sticky \{ position: sticky; top: (\d+)px", TEMPLATE).group(1)) + top + css_px(".leaf-stage canvas", "height")[0] + below
        self.assertGreaterEqual(css_px(".pill-zone section *", "scroll-margin-top")[0], stage + ring)
        bar = css_px(".savebar", "bottom")[0] + 2 * css_px(".savebar-inner", "padding")[0] + css_px("\n.btn", "height")[0]
        self.assertGreaterEqual(css_px(".main *", "scroll-margin-bottom")[0], bar + ring)
        self.assertGreaterEqual(css_px("html:has(.main textarea:focus)", "scroll-padding-bottom")[0], bar + ring)

    def test_forced_colours_draw_lines_for_choices_switches_and_the_focus(self):
        """Windows High Contrast paints over backgrounds and drops shadows, which are all that marks these three elsewhere."""
        page, block = TEMPLATE[:TEMPLATE.index("</style>")].split("@media (forced-colors: active)")
        marks = re.search(r"\n(.*?)\{ outline: 2px solid Highlight;", block, re.S).group(1)
        for mark in (".nav-pill", ".seg-knob", ".look > input:checked + .look-face::after", '[aria-checked="true"]'):
            self.assertIn(mark, marks)
        self.assertRegex(block, r"\.switch input:checked \+ \.switch-track \.switch-thumb \{ background: Highlight;")
        glows = re.findall(r":focus-visible \+ (\.[\w-]+) \{ box-shadow", page)  # an unseen input whose neighbour shows the focus
        self.assertIn(".switch-track", glows)
        ringed = re.search(r":focus-visible, input:focus-visible \+ :is\((.*?)\) \{ outline: 2px solid CanvasText !important;", block).group(1)
        self.assertEqual(set(ringed.split(", ")), set(glows))

    def test_the_swatches_are_a_radiogroup_with_one_tab_stop(self):
        group = re.search(r'<div class="swatch-set" id="theme_swatches" role="radiogroup" aria-labelledby="t_theme">(.*?)</span>\s*</div>', self.APP, re.S).group(1)
        radios = re.findall(r'<button type="button" class="swatch[^"]*" role="radio"[^>]*>', group)
        self.assertEqual(len(radios), 6)
        for radio in radios:
            self.assertRegex(radio, r'aria-checked="(true|false)"')
            self.assertNotIn("aria-pressed", radio)
            self.assertRegex(radio, r'tabindex="(0|-1)"')
        self.assertEqual(sum('tabindex="0"' in r for r in radios), 1)
        self.assertIn('data-theme-custom', radios[-1])
        self.assertNotIn("<label", group)

    def test_a_chosen_custom_colour_is_the_one_tab_stop(self):
        page = _render_page({"env": {"THEME_COLOR": "#3a7bd5"}})
        radios = re.findall(r'<button type="button" class="swatch[^"]*" role="radio"[^>]*>', page)
        stops = [r for r in radios if 'tabindex="0"' in r]
        self.assertEqual(len(stops), 1)
        self.assertIn("data-theme-custom", stops[0])
        self.assertIn('aria-checked="true"', stops[0])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestSwatchRadiogroup(unittest.TestCase):
    FAKE = r"""
function Btn(theme, custom) {
  this.attrs = { 'data-theme': theme || null, 'aria-checked': 'false' }; this.cls = {}; this.tabIndex = -1; this.style = { setProperty: function () {} };
  this.custom = !!custom; this.classList = { toggle: function (n, on) { this.cls[n] = !!on; }.bind(this), add: function (n) { this.cls[n] = true; }.bind(this), contains: function (n) { return !!this.cls[n]; }.bind(this) };
}
Btn.prototype.getAttribute = function (k) { return this.attrs[k] === undefined ? null : this.attrs[k]; };
Btn.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Btn.prototype.focus = function () { document.activeElement = this; };
var names = ['forest', 'ocean', 'plum', 'ember', 'graphite'];
var buttons = names.map(function (n) { return new Btn(n, false); });
var custom = new Btn(null, true); buttons.push(custom);
buttons[0].attrs['aria-checked'] = 'true'; buttons[0].tabIndex = 0;
var handlers = {};
var box = { querySelector: function () { return custom; }, querySelectorAll: function () { return buttons; }, addEventListener: function (t, f) { handlers[t] = f; } };
var pickHandlers = {}; var pick = { value: '#3a7bd5', addEventListener: function (t, f) { pickHandlers[t] = f; }, click: function () {} };
var hid = { value: 'forest' }, label = { textContent: 'Forest' };
var byId = { theme_swatches: box, THEME_COLOR: hid, theme_custom: pick, theme_name: label };
function el(id) { return byId[id] || null; }
var document = { activeElement: null, documentElement: { style: { setProperty: function () {} } } };
var THEME_PRESETS = { forest: 1, ocean: 1, plum: 1, ember: 1, graphite: 1 };
function themeParse(v) { return THEME_PRESETS[v] ? v : (/^#[0-9a-f]{6}$/i.test(v) ? v.toLowerCase() : null); }
function themeHueK() { return [165, 1]; } function themeNum(v) { return v; } function themePalette() { return {}; }
var LEAF = { ready: false }; var CURRENT_VIEW = 'appearance'; var dirty = 0; function markDirty() { dirty++; } function leafPreviewSync() {}
"""

    def run_keys(self, steps: str):
        source = self.FAKE + functions("initThemePicker") + "\ninitThemePicker();\n" + steps
        return run_node(source)

    def test_arrow_keys_move_and_choose_and_wrap(self):
        got = self.run_keys("""
function press(key) { handlers.keydown({ key: key, preventDefault: function () {} }); }
buttons[0].focus();
press('ArrowRight'); var a = [hid.value, buttons[1].attrs['aria-checked'], buttons[0].attrs['aria-checked']];
press('ArrowDown'); var b = hid.value;
press('ArrowLeft'); var c = hid.value;
press('ArrowLeft'); press('ArrowLeft'); var wrap = hid.value;   // forest, then wraps to the custom swatch (empty: not chosen)
console.log(JSON.stringify({ a: a, b: b, c: c, wrap: wrap, focus: buttons.indexOf(document.activeElement) }));""")
        self.assertEqual(got["a"], ["ocean", "true", "false"])
        self.assertEqual((got["b"], got["c"]), ("plum", "ocean"))
        self.assertEqual(got["wrap"], "forest", "arrowing onto an empty Custom swatch chooses nothing")
        self.assertEqual(got["focus"], 5, "but it takes focus, so Space or Enter can open the picker")

    def test_only_the_chosen_swatch_is_a_tab_stop(self):
        got = self.run_keys("""
handlers.keydown && buttons[0].focus();
handlers.keydown({ key: 'ArrowRight', preventDefault: function () {} });
console.log(JSON.stringify(buttons.map(function (b) { return b.tabIndex; })));""")
        self.assertEqual(got, [-1, 0, -1, -1, -1, -1])

    def test_home_and_end_go_to_the_first_and_last(self):
        got = self.run_keys("""
buttons[2].focus();
handlers.keydown({ key: 'Home', preventDefault: function () {} }); var first = hid.value;
custom.classList.add('filled');
handlers.keydown({ key: 'End', preventDefault: function () {} });
console.log(JSON.stringify({ first: first, last: hid.value, customChecked: custom.attrs['aria-checked'] }));""")
        self.assertEqual(got, {"first": "forest", "last": "#3a7bd5", "customChecked": "true"})

    def test_a_key_outside_the_group_is_ignored(self):
        got = self.run_keys("""
document.activeElement = null;
handlers.keydown({ key: 'ArrowRight', preventDefault: function () { throw new Error('should not be handled'); } });
console.log(JSON.stringify({ value: hid.value }));""")
        self.assertEqual(got["value"], "forest")


class TestShortcutsView(unittest.TestCase):
    SHORT = view("controls")

    def test_one_sentence_lede_and_no_lead_list(self):
        head = self.SHORT[:self.SHORT.index("</header>")]
        self.assertNotIn("lead-list", head)
        self.assertEqual(len(re.findall(r"<p>", head)), 1)

    def test_the_three_fixed_rows_are_their_own_group_with_a_fixed_chip(self):
        self.assertEqual(heading_ids(self.SHORT), ["h_style", "h_keys_speak", "h_keys_edit", "h_keys_fixed"])
        group = self.SHORT[self.SHORT.index('id="h_keys_fixed"'):]
        self.assertIn(">Set in the settings file<", group)
        self.assertEqual(group.count('<span class="chip muted"'), 3)
        self.assertEqual(group.count(">Fixed</span>"), 3)
        for chords in ("keycaps_row_cancel", "keycaps_row_keep", "keycaps_row_reset"):
            self.assertIn(chords, group)
            self.assertNotIn(chords, self.SHORT[:self.SHORT.index('id="h_keys_fixed"')])

    def test_variable_names_live_in_tooltips_only(self):
        visible = visible_text(re.sub(r'title="[^"]*"', "", self.SHORT))
        for name in ("CANCEL_HOTKEY", "CTRL_KEEP_CONTEXT_KEYS", "RESET_CONTEXT_HOTKEY", ".env"):
            self.assertNotIn(name, visible)
        self.assertIn('title="Set CANCEL_HOTKEY in .env"', self.SHORT)

    def test_row_hints_have_no_bold_lead_in(self):
        for row in re.findall(r'<div class="row-text"><h3>.*?</div>', self.SHORT, re.S):
            self.assertNotIn("<strong>", row)

    def test_the_mac_footnote_is_built_from_keycaps(self):
        self.assertIn("function renderMacNote()", SCRIPT)
        body = functions("renderMacNote")
        self.assertIn("makeKeycap(key)", body)
        self.assertNotIn("createElement('kbd')", body)


class TestRail(unittest.TestCase):
    def icon(self, name: str) -> str:
        return re.search(r'data-view="%s"[^>]*><svg class="i" viewBox="0 0 24 24" aria-hidden="true">(.*?)</svg>' % name, PAGE).group(1)

    def test_subtitles_is_a_speech_bubble_and_does_not_look_like_shortcuts(self):
        self.assertNotEqual(self.icon("subtitles"), self.icon("controls"))
        self.assertNotIn("<rect", self.icon("subtitles"))
        self.assertIn("M21 15a2 2 0 0 1-2 2H8l-5 4V5", self.icon("subtitles"))


class TestPromptView(unittest.TestCase):
    def test_the_status_reads_in_plain_words_for_each_source(self):
        default = view("prompt", _render_page({}))
        self.assertIn(">Using the built-in prompt<", default)
        self.assertIn('data-own="false"', default)
        own = view("prompt", _render_page({"prompt_txt": "Be brief."}))
        self.assertIn(">Using your prompt<", own)
        self.assertIn('data-own="true"', own)

    def test_there_is_no_persona_chip_and_no_git_or_file_jargon_in_the_copy(self):
        page_view = view("prompt")
        self.assertNotIn(">persona<", page_view)
        copy = visible_text(re.sub(r'title="[^"]*"', "", page_view[:page_view.index('id="SYSTEM_PROMPT"')]))
        for word in ("git", "prompt.txt", ".example", "shipped"):
            self.assertNotIn(word, copy, word)
        self.assertIn("Save</strong> keeps your version on this computer and restarts Odicto.", page_view)
        self.assertIn("goes back to the built-in prompt", page_view)

    def test_the_file_names_live_in_the_tooltip(self):
        self.assertIn('title="The built-in prompt is prompt.txt.example. Your own version is saved as prompt.txt next to Odicto."', view("prompt"))


class TestSystemAndUpdatesViews(unittest.TestCase):
    def test_system_has_no_motion_and_its_last_section_is_not_called_reset_again(self):
        system = view("system")
        self.assertNotIn("Motion", system)
        self.assertEqual(heading_ids(system), ["h_admin", "h_about", "h_reset"])
        self.assertIn('<h2 id="h_reset">Start over</h2>', system)
        self.assertEqual(system.count(">Reset<"), 0)

    def test_updates_sits_in_a_version_section(self):
        updates = view("updates")
        self.assertIn('<h2 id="h_version">Version</h2>', updates)
        self.assertRegex(updates, r'<section class="sect" aria-labelledby="h_version">')

    def test_a_check_shows_a_spinner_and_checking(self):
        self.assertIn("'<span class=\"spinner\" aria-hidden=\"true\"></span>'", functions("updateBusy"))
        self.assertIn("updateBusy('Checking…');", SCRIPT)


class TestResetDialog(unittest.TestCase):
    DIALOG = re.search(r'<div id="reset_overlay".*?</div>\s*</div>\s*</div>', PAGE, re.S).group(0)

    def test_it_is_an_in_page_alert_dialog_with_a_danger_button_and_the_full_list(self):
        self.assertIn('role="alertdialog" aria-modal="true"', self.DIALOG)
        # A click on the dialog's own text must keep focus inside it, so Tab and Esc still reach its handler.
        self.assertIn('<div class="dialog-panel" tabindex="-1" role="alertdialog"', self.DIALOG)
        self.assertIn('aria-labelledby="reset_title"', self.DIALOG)
        self.assertIn('class="btn danger" id="reset_confirm">Reset everything<', self.DIALOG)
        text = visible_text(self.DIALOG)
        for fact in ("API keys are removed", "Models, shortcuts, microphone, vocabulary and look", "Your own AI prompt is deleted", "until you restart it", "cannot be undone"):
            self.assertIn(fact, text)

    def test_the_page_no_longer_uses_the_browsers_confirm_box(self):
        self.assertNotRegex(SCRIPT, r"[^.\w]confirm\(")

    def test_the_trigger_says_it_opens_a_dialog(self):
        self.assertIn('id="reset_button" onclick="resetSettings()" aria-haspopup="dialog">Reset…<', PAGE)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestResetDialogBehaviour(unittest.TestCase):
    FAKE = r"""
function Node_(id) { this.id = id; this.hidden = true; this.disabled = false; this.textContent = ''; this.listeners = {}; }
Node_.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
Node_.prototype.focus = function () { document.activeElement = this; };
var byId = {}; ['reset_overlay', 'reset_cancel', 'reset_confirm', 'reset_button'].forEach(function (i) { byId[i] = new Node_(i); });
byId.reset_confirm.textContent = 'Reset everything';
function el(id) { return byId[id] || null; }
var document = { activeElement: byId.reset_button, body: { style: {} } };
var calls = [], DIRTY = true, location = { hash: '#system', reload: function () { calls.push('reload'); } };
function toast(kind, text) { calls.push('toast:' + kind + ':' + text); }
var fetchReply = { ok: true };
function fetch(url, init) { calls.push('fetch:' + url + ':' + init.method); return Promise.resolve({ json: function () { return Promise.resolve(fetchReply); } }); }
function key(k, shift) { var ev = { key: k, shiftKey: !!shift, prevented: false, preventDefault: function () { this.prevented = true; }, stopPropagation: function () {} }; byId.reset_overlay.listeners.keydown(ev); return ev; }
"""

    def run_steps(self, steps: str):
        source = self.FAKE + functions("resetDialogOpen", "resetSettings", "closeResetDialog", "confirmReset", "initResetDialog") \
            + "\nvar RESET = { opener: null, busy: false };\ninitResetDialog();\n(async function () {\n" + steps + "\n})();"
        return run_node(source)

    def test_it_opens_with_the_safe_button_focused_and_the_page_scroll_locked(self):
        got = self.run_steps("""
resetSettings();
console.log(JSON.stringify({ open: !byId.reset_overlay.hidden, focus: document.activeElement.id, overflow: document.body.style.overflow, calls: calls }));""")
        self.assertEqual(got, {"open": True, "focus": "reset_cancel", "overflow": "hidden", "calls": []})

    def test_cancel_and_escape_close_it_return_focus_and_reset_nothing(self):
        got = self.run_steps("""
resetSettings(); byId.reset_cancel.listeners.click();
var a = { hidden: byId.reset_overlay.hidden, focus: document.activeElement.id, overflow: document.body.style.overflow };
resetSettings(); var esc = key('Escape'); var b = { hidden: byId.reset_overlay.hidden, prevented: esc.prevented, focus: document.activeElement.id };
byId.reset_overlay.hidden = false; byId.reset_overlay.listeners.click({ target: byId.reset_overlay }); var c = byId.reset_overlay.hidden;
console.log(JSON.stringify({ a: a, b: b, c: c, calls: calls }));""")
        self.assertEqual(got["a"], {"hidden": True, "focus": "reset_button", "overflow": ""})
        self.assertEqual(got["b"], {"hidden": True, "prevented": True, "focus": "reset_button"})
        self.assertTrue(got["c"])
        self.assertEqual(got["calls"], [], "no request is made until the danger button is pressed")

    def test_tab_stays_inside_the_dialog(self):
        got = self.run_steps("""
resetSettings();
key('Tab'); var first = document.activeElement.id;
key('Tab'); var wrap = document.activeElement.id;
key('Tab', true); var back = document.activeElement.id;
console.log(JSON.stringify([first, wrap, back]));""")
        self.assertEqual(got, ["reset_confirm", "reset_cancel", "reset_confirm"])

    def test_the_danger_button_posts_the_reset_once_and_reloads(self):
        got = self.run_steps("""
resetSettings(); byId.reset_confirm.listeners.click(); byId.reset_confirm.listeners.click();
await new Promise(function (r) { setTimeout(r, 20); });
console.log(JSON.stringify({ calls: calls, label: byId.reset_confirm.textContent, dirty: DIRTY }));""")
        self.assertEqual(got["calls"], ["fetch:/reset:POST", "reload"])
        self.assertEqual(got["label"], "Resetting…")
        self.assertFalse(got["dirty"])

    def test_a_failed_reset_says_why_and_leaves_the_dialog_usable(self):
        got = self.run_steps("""
fetchReply = { ok: false, message: 'Missing .env.example' };
resetSettings(); byId.reset_confirm.listeners.click();
await new Promise(function (r) { setTimeout(r, 20); });
console.log(JSON.stringify({ calls: calls, disabled: byId.reset_confirm.disabled, label: byId.reset_confirm.textContent, hidden: byId.reset_overlay.hidden }));""")
        self.assertEqual(got["calls"], ["fetch:/reset:POST", "toast:err:Missing .env.example"])
        self.assertFalse(got["disabled"])
        self.assertEqual(got["label"], "Reset everything")


class TestPolishView(unittest.TestCase):
    POLISH = view("polish")

    def test_there_is_one_title_not_a_stack_of_them(self):
        self.assertEqual(self.POLISH.count("<h1"), 1)
        for stacked in ("Text polish", "Polish text"):
            self.assertNotIn(stacked, self.POLISH)
        self.assertEqual(heading_ids(self.POLISH), ["h_polish", "h_polish_settings"])

    def test_the_flow_is_said_once(self):
        self.assertNotIn("Select text, press the shortcut, done", self.POLISH)
        self.assertEqual(self.POLISH.count('class="flow"'), 1)

    def test_terminals_are_said_in_plain_words(self):
        self.assertIn("Terminal windows</strong> are left alone", self.POLISH)
        self.assertNotIn("Terminal targets", self.POLISH)
        self.assertNotIn("skipped", self.POLISH)

    def test_the_placeholder_shows_what_the_standard_polish_does(self):
        placeholder = re.search(r'<textarea id="POLISH_PROMPT"[^>]*placeholder="([^"]+)"', self.POLISH).group(1)
        for what in ("spelling", "grammar", "punctuation", "fillers"):
            self.assertIn(what, placeholder)
        self.assertIn("added to the standard polish", self.POLISH)

    def test_the_polish_prompt_field_keeps_its_name_and_form_role(self):
        self.assertIn('name="POLISH_PROMPT"', self.POLISH)
        self.assertIn('name="POLISH_MODEL"', self.POLISH)


class TestAiView(unittest.TestCase):
    AI = view("ai")

    def test_the_backend_default_notes_are_gone(self):
        self.assertNotIn("Backend default:", self.AI)
        self.assertNotIn("saved value shown", PAGE)
        self.assertNotIn("__META_MODEL_DEFAULT_NOTE__", PAGE)

    def test_effort_options_are_sentence_case_over_the_same_values(self):
        for select in ("meta_reasoning_select", "openrouter_reasoning_select", "gemini_thinking_select", "openrouter_sort_select"):
            block = re.search(r'id="%s".*?</select>' % select, self.AI, re.S).group(0)
            for value, label in re.findall(r'<option value="([^"]*)">([^<]+)</option>', block):
                if value:
                    self.assertTrue(label[0].isupper(), (select, label))
        block = re.search(r'id="openrouter_reasoning_select".*?</select>', self.AI, re.S).group(0)
        self.assertIn('<option value="xhigh">Extra high</option>', block)
        self.assertIn('<option value="max">Maximum</option>', block)
        # The two defaults the frozen unit tests pin keep their words.
        self.assertIn("Backend default (none)", block)
        self.assertIn("Backend default (latency)", self.AI)

    def test_the_effort_words_come_from_one_table(self):
        got = run_node(functions("effortLabel") + "\nvar EFFORT_LABELS = %s;\nconsole.log(JSON.stringify(['xhigh', 'max', 'none', 'low', 'weird'].map(effortLabel)));"
                       % re.search(r"var EFFORT_LABELS = (\{.*?\});", SCRIPT).group(1)) if shutil.which("node") else None
        if got is not None:
            self.assertEqual(got, ["Extra high", "Maximum", "None (no thinking)", "Low", "weird"])

    def test_free_models_only_is_a_switch_not_a_native_checkbox_in_the_page_flow(self):
        row = re.search(r'<div class="free-filter">.*?</div>', self.AI, re.S).group(0)
        self.assertIn('<label class="switch"><input type="checkbox" id="openrouter_free_only"', row)
        self.assertIn('<label id="free_only_label" for="openrouter_free_only">Free models only</label>', row)
        self.assertNotRegex(TEMPLATE, r"\.free-filter input \{ width: 16px")
