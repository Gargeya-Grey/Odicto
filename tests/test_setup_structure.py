"""Setup page structure and naming (unit 4): one name per thing, a clear order inside each view.

The markup checks read the rendered page; the behaviour checks open it in Node (tests/page_fakes.py) or run single
functions of it there.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.page_fakes import models, needs_node, use_page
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
        self.assertNotRegex(PAGE, r'class="nav-item[^>]* title=')  # the menu always shows its words, so none hides in a tooltip

    def test_the_headings_are_ai_and_ai_prompt(self):
        self.assertIn('<h1 id="h_ai">AI</h1>', PAGE)
        self.assertIn('<h1 id="h_prompt">AI prompt</h1>', PAGE)
        self.assertIn("The AI answers your questions and corrects your text. It is not needed to dictate.", view("ai"))

    def test_the_list_of_settings_uses_the_same_names(self):
        rows = view("settings")
        self.assertIn('<span class="meter-label">AI</span>', rows)
        self.assertIn('<span class="meter-label">AI prompt</span>', rows)

    def test_the_old_names_are_gone_from_the_page_and_its_script(self):
        # "The AI answers me" says what it does. "AI answers" was the name of its page.
        for old in (r"(?<![Tt]he )AI answers", r"AI replies", r"(?<!Ask )AI shortcut", r"AI answer\b", r"No cloud keys yet", r"No AI replies"):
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

    def test_sections_run_from_what_everybody_needs_to_what_few_need(self):
        self.assertEqual(heading_ids(self.SPEECH), [
            "h_mic", "h_languages", "h_engine", "h_gemini_stt", "h_cohere_stt", "h_groq_stt", "h_or_stt",
            "h_vocabulary", "h_live", "h_whisper", "h_local_models"])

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
        self.assertRegex(self.SPEECH, r'data-detail="tiny\.en · fastest, least accurate · about 1 GB on a graphics card"')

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
        self.assertRegex(self.SPEECH, r'<summary class="disclosure-head">')

    def test_no_jargon_in_the_engine_list(self):
        engines = self.SPEECH[self.SPEECH.index('h_engine'):self.SPEECH.index('h_live')]
        self.assertNotIn("ONNX", engines)


@needs_node
class TestLocalModelsDisclosure(unittest.TestCase):
    def page(self, steps: str, answers: list):
        return use_page("showView('speech'); var list = el('lm_details'); await wait(0);\n" + steps, answers={"/local-models": answers})

    def setUp(self):
        self.idle = models("small")
        self.busy = models("small", job={"state": "downloading", "model": "base", "bytes": 72.5e6, "total": 145e6})

    def test_it_says_how_many_are_downloaded_and_stays_closed_while_idle(self):
        out = self.page("out = [el('lm_count').textContent, list.open, el('lm_total').textContent];", [self.idle])
        self.assertEqual(out, [" (1 of 5)", False, "484 MB on this disk"])

    def test_it_opens_when_a_download_is_running_and_says_how_far_it_is(self):
        out = self.page("""var bar = list.querySelector('[role="progressbar"]');
out = [list.open, bar.getAttribute('aria-label'), bar.getAttribute('aria-valuenow'), bar.firstElementChild.style.transform,
  text(bar.nextElementSibling)];""", [self.busy])
        self.assertEqual(out, [True, "Downloading Standard", "50", "scaleX(0.5)", "73 MB of about 145 MB."])

    def test_it_opens_once_and_does_not_fight_a_user_who_closed_it(self):
        out = self.page("""
out = [list.open]; list.open = false; await wait(1000); out.push(list.open);
await wait(1000); await loadLocalModels(); out.push(list.open);""", [self.busy, self.busy, self.idle, self.busy])
        self.assertEqual(out, [True, False, True])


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

    def test_the_states_come_first_then_the_recording_then_how_odicto_listens(self):
        # One of the states stands alone while it lasts. When idle, the one thing to do is to drop a recording, and the
        # line below it says how Odicto will listen, before anything is sent.
        order = heading_ids(self.SUB)
        self.assertEqual(order, ["h_sub_consent", "h_sub_progress", "h_sub_fail", "h_sub_result", "h_sub_file", "h_sub_engine"])

    def test_the_engine_section_holds_the_model_and_the_language(self):
        engine = self.SUB[self.SUB.index('id="sub_engine_sect"'):]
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
        start = TEMPLATE.index("= subtitles */")
        end = TEMPLATE.index("= under the pointer")
        literal = re.findall(r"[:\s,](\d+(?:\.\d+)?ms)\b", TEMPLATE[start:end])
        self.assertEqual(literal, [])

    def test_the_small_controls_reach_32px(self):
        for selector in (".sub-skip-btn, .sub-pill-btn", ".sub-search-clear", ".sub-eng-action", ".sub-vocab-pill"):
            height = re.search(r"(?:^|[ ;{])(?:min-)?height: (\d+)px", css_block("\n" + selector))
            self.assertGreaterEqual(int(height.group(1)), 32, selector)
        # What is drawn smaller has a hit area that reaches further.
        self.assertIn("button.cue-time::after, .cue-copy::after, .sub-vocab-pill::after { content: ''; position: absolute; inset: -5px -3px; }", TEMPLATE)
        # A finger needs 44 px.
        self.assertRegex(TEMPLATE, r"@media \(pointer: coarse\) \{[^@]*\.sub-skip-btn, \.sub-pill-btn, \.sub-search-clear[^{]*\{ min-height: 44px; \}")


@needs_node
class TestEngineCards(unittest.TestCase):
    READY = {"id": "a", "kind": "cloud", "label": "Engine A", "ready": True, "privacy": "Sent to A.", "bills": "A bills you."}
    NO_KEY = {"id": "groq", "kind": "cloud", "label": "Engine B", "ready": False, "needs_key": True, "reason": "No key saved.",
              "privacy": "Sent to B.", "bills": "B bills you.", "part_minutes": 20}

    def page(self, engines: list, steps: str):
        return use_page("showView('subtitles'); await wait(0); var cards = el('sub_engines').children, details = el('sub_engine_details');\n" + steps,
                        answers={"/subtitles/engines": {"ok": True, "default": "a", "engines": engines, "vocabulary_count": 0}})

    def test_a_cloud_engine_without_a_key_says_it_once_and_offers_one_link(self):
        words, links, shown = self.page([self.READY, self.NO_KEY], """
details.open = true; var links = cards[1].querySelectorAll('.sub-eng-action');
out = [text(cards[1]), [].map.call(links, function (one) { return one.getAttribute('aria-label'); })];
await press(links[0]); out.push(text('#sheet_title'));""")
        self.assertEqual(words.count("Needs a key"), 1)
        self.assertNotIn("No key saved", words)
        self.assertNotIn("Add one on Connections", words)
        self.assertIn("Sent to B.", words)
        self.assertEqual(links, ["Add a key for Engine B"])
        self.assertEqual(shown, "Connect Groq")  # step by step, not a page full of fields

    def test_a_ready_cloud_engine_has_no_add_key_link(self):
        words = self.page([self.READY], "details.open = true; out = text(cards[0]);")
        self.assertNotIn("Add key", words)
        self.assertIn("Key saved", words)

    def test_an_engine_that_is_not_ready_for_another_reason_gives_that_reason(self):
        local = {"id": "a", "kind": "local", "label": "Engine A", "ready": False, "reason": "Not available on this computer."}
        self.assertIn("Not available on this computer.", self.page([local], "details.open = true; out = text(cards[0]);"))

    def test_the_part_is_closed_and_says_how_odicto_listens_until_a_choice_is_needed(self):
        shown = "out = [details.open, text('#sub_engine_details summary'), subStartBlocked(subEngine(SUB.engineId), '') !== ''];"
        self.assertEqual(self.page([self.READY, self.NO_KEY], shown),
                         [False, "Odicto listens with Engine A A bills you. It finds the language by itself.", False])
        opened, words, blocked = self.page([dict(self.READY, ready=False, reason="It is away.")], shown)
        self.assertEqual((opened, words, blocked), (True, "How Odicto listens First choose how Odicto listens.", True))

    def test_a_list_that_does_not_arrive_is_said_where_the_person_looks(self):
        shown = "out.push([text('#sub_drop_hint'), el('sub_drop').disabled, el('sub_engines').children.length]);"
        steps = "out = []; showView('subtitles'); await wait(0); %s showView('overview'); showView('subtitles'); await wait(0); %s" % (shown, shown)
        ready = {"ok": True, "default": "a", "engines": [self.READY, self.NO_KEY], "vocabulary_count": 0}
        ask, sorry = ["Audio goes to Engine A after you confirm. Video never leaves this computer.", False, 2], ["Setup did not answer. Reload the page.", True, 1]
        for answers, expected in (([None, ready], [sorry, ask]), ([ready, None], [ask, ask]), ([{"ok": False}, {"ok": False}], [sorry, sorry])):
            with self.subTest(answers=len(answers), first=expected[0][0]):
                self.assertEqual(use_page(steps, answers={"/subtitles/engines": answers}), expected)


class TestAppearanceView(unittest.TestCase):
    APP = view("appearance")

    def test_sections_are_this_page_then_colour_then_the_dictation_pill(self):
        self.assertEqual(heading_ids(self.APP), ["h_appearance_page", "h_appearance_preview", "h_appearance_colour", "h_appearance_style"])
        self.assertIn(">Dictation pill<", self.APP)
        self.assertNotIn(">Pill<", self.APP)

    def test_the_lede_says_what_changes_at_once_and_what_waits_for_save(self):
        self.assertIn("Choose how Odicto looks. This page changes at once; the pill changes when you save.", self.APP)

    def test_the_preview_is_a_sticky_stage_on_tall_screens_and_opaque(self):
        self.assertRegex(TEMPLATE, r"@media \(min-height: 700px\) \{\s*\.leaf-sticky \{ position: sticky; top: var\(--bar-h\);")  # below the bar
        self.assertRegex(css_block(".leaf-stage"), r"background: [^;]*, var\(--stage\);")  # the rows pass under it
        self.assertRegex(css_block(":root"), r"--stage: oklch\([^/]*\);")
        sticky = self.APP[self.APP.index('class="leaf-sticky"'):self.APP.index('id="h_appearance_colour"')]
        self.assertIn('id="leaf_preview"', sticky)
        # The sticky wrapper's parent must hold the rows it stays above.
        zone = self.APP[self.APP.index('class="pill-zone"'):]
        self.assertIn("h_appearance_style", zone)

    def test_the_keyboard_never_goes_to_a_control_under_the_stage_or_the_save_bar(self):
        """Both float over the page, so the browser scrolls what takes the focus clear of them, with its ring. The room for the
        bars is the window's own, so it counts for every element, and in a text box for the line that is written."""
        ring = 6
        self.assertIn(".leaf-sticky { position: sticky; top: var(--bar-h);", TEMPLATE)
        top, _, below = css_px(".leaf-stage", "padding")
        self.assertGreaterEqual(css_px(".pill-zone section *", "scroll-margin-top")[0], top + css_px(".leaf-stage canvas", "height")[0] + below + ring)
        above, under = re.search(r"\nhtml \{[^}]*scroll-padding-block: calc\(var\(--bar-h\) \+ (\d+)px\) (\d+)px;", TEMPLATE).groups()
        self.assertGreaterEqual(int(above), ring)
        over, _, low, _ = css_px(".savebar-inner", "padding")
        bar = css_px(".savebar", "bottom")[0] + over + css_px("\n.btn", "min-height")[0] + low
        self.assertGreaterEqual(int(under), bar + ring)

    def test_forced_colours_draw_lines_for_choices_switches_and_the_focus(self):
        """Windows High Contrast paints over every tone and drops the shadows, which are all that marks these elsewhere."""
        page, block = TEMPLATE[:TEMPLATE.index("</style>")].split("@media (forced-colors: active)")
        marks = block[:block.index("{ outline: 3px solid Highlight;")].rpartition("}")[2]
        for mark in (".seg-knob", ".cap.lit", ".btn.primary", ":checked + .look-face", ".swatch.selected", '[aria-checked="true"]', '[aria-pressed="true"]'):
            self.assertIn(mark, marks)
        self.assertIn(".switch input:checked + .switch-track { border: 3px solid Highlight; }", block)
        # The rule that takes the line from the text fields names their types, so a plain "input" would lose against it.
        fields = re.search(r'\n(input\[type="text"\], .*?textarea) \{\n', page).group(1)
        self.assertEqual(TEMPLATE.count(fields + " { border: 1px solid "), 2)
        # The focus is an outline everywhere, never a shadow, so it stays.
        self.assertNotRegex(page, r":focus-visible[^{}]*\{[^}]*(?<!outline: none; )box-shadow")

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
        self.assertIn(">Changed only in the settings file<", group)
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


class TestMenu(unittest.TestCase):
    def test_three_places_in_words(self):
        places = re.findall(r'<button type="button" class="nav-item[^"]*" data-view="(\w+)"[^>]*><span class="nav-label">([^<]+)</span>', PAGE)
        self.assertEqual(places, [("overview", "Home"), ("subtitles", "Subtitles"), ("settings", "Settings")])

    def test_the_list_of_settings_is_the_menu_with_what_is_set(self):
        picture = r'"[^>]*><svg class="i" aria-hidden="true"><use href="#(i-\w+)"/></svg><span class="(?:meter-main"><span class="meter|nav)-label">([^<]+)</span>'
        menu = re.findall(r'data-view="(\w+)' + picture, PAGE)
        rows = re.findall(r'data-goto="(\w+)' + picture, view("settings"))
        self.assertEqual([name for name, _, _ in menu], ["speech", "controls", "ai", "polish", "prompt", "connections", "appearance", "updates", "system"])
        self.assertEqual(menu, rows)  # the same pages, pictures, names and order
        pictures = [re.search(r'<symbol id="%s"[^>]*>(.*?)</symbol>' % icon, PAGE).group(1) for _, icon, _ in menu]
        self.assertEqual(len(set(pictures)), len(menu))


@needs_node
class TestTheListOfSettings(unittest.TestCase):
    def rows(self, **opened):
        """What each row says, the rows with a dot, the pages with a dot in the menu, and the dot on Settings."""
        return use_page("""
showView('settings'); await wait(0); var said = {}, dots = [];
document.querySelectorAll('.meter[data-goto]').forEach(function (row) {
  if (!shows(row)) return;
  var name = row.getAttribute('data-goto'), dot = row.querySelector('.dot');
  said[name] = [text(row.querySelector('.meter-value')), text(row.querySelector('.meter-sub'))].filter(Boolean).join(', ');
  if (dot && shows(dot)) dots.push(name);
});
out = [said, dots, [].map.call(document.querySelectorAll('#settings_nav .nav-dot.warn'), function (dot) { return dot.parentNode.getAttribute('data-view'); }), el('nav_dot_settings').className];""", **opened)

    def test_every_row_says_what_is_set_and_nothing_is_missing(self):
        said, *dots = self.rows(env={})
        self.assertEqual(said, {
            "speech": "Whisper on this computer, Draft (English)", "controls": "Ctrl + `, press, speak, press again", "ai": "Off, Odicto writes only what you say",
            "polish": "Off, needs the AI", "prompt": "The built-in text", "connections": "None, speech on this computer needs none",
            "appearance": "Forest green", "system": "Reset all settings"})
        self.assertEqual(dots, [[], [], "nav-dot"])

    def test_a_dot_stands_only_where_something_is_missing(self):
        said, *dots = self.rows(env={"STT_PROVIDER": "gemini", "LLM_PROVIDER": "groq", "HOTKEY_TOGGLE": "false", "THEME_COLOR": "ocean"})
        self.assertEqual(said, {
            "speech": "Gemini Transcribe, needs a key", "controls": "Ctrl + `, hold while you speak", "ai": "Groq, needs a key", "polish": "Off, needs the AI",
            "prompt": "The built-in text", "connections": "None", "appearance": "Ocean blue", "system": "Reset all settings"})
        self.assertEqual(dots, [["speech", "ai"], ["speech", "ai"], "nav-dot warn"])

    def test_what_needs_the_ai_is_offered_only_when_the_ai_answers(self):
        for key, home, polish in (("", [["howto_ai_off"], "is not connected yet"], "Polish needs an AI. Connect Groq"),
                                  ("k", [["howto_ai_card", "howto_polish_card"], "the AI answers me"], "Same as AI: openai/gpt-oss-20b")):
            with self.subTest(key=key):
                shown = use_page("""
await wait(0); out = [[['howto_ai_card', 'howto_polish_card', 'howto_ai_off'].filter(function (id) { return shows(el(id)); }), text('#word_ai')]];
showView('polish'); await wait(0); out.push(text('#polish_model_summary'));""", env={"WHISPER_MODEL_SIZE": "small", "LLM_PROVIDER": "groq", "GROQ_API_KEY": key})
                self.assertEqual(shown, [home, polish])


@needs_node
class TestOneThingIsLit(unittest.TestCase):
    """The lit button is the one to press next, so a page lights one at most. Home and Subtitles are tested in every state
    in their own files; the bar with Save and the sheet lie over the page."""

    def test_no_page_lights_two_buttons(self):
        for person, opened in (("new", {"env": {}}), ("in use", {}), ("no keys", {"env": {"STT_PROVIDER": "gemini", "LLM_PROVIDER": "groq"}}),
                               ("managed", {"page": {"managed": True, "sign_in": True, "admin": (True, True)}})):
            with self.subTest(person=person):
                lit = use_page("""
out = {}; for (var view of [].map.call(document.querySelectorAll('.view'), function (view) { return view.id.slice(5); })) {
  showView(view, true); await wait(0); document.querySelectorAll('.view.active details').forEach(function (part) { part.open = true; }); await wait(0);
  out[view] = [].filter.call(document.querySelectorAll('.view.active .btn.primary'), shows).map(text);
}""", **opened)
                self.assertEqual(len(lit), 12)
                self.assertEqual({view: names for view, names in lit.items() if len(names) > 1}, {})

    def test_the_drawn_keyboard_takes_no_click(self):
        # It is drawn in perspective, so its box lies over the main button of Home.
        self.assertIn("pointer-events: none;", css_block("\n.stage"))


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
        self.assertEqual(heading_ids(system), ["h_sign_in", "h_admin", "h_about", "h_reset"])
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


@needs_node
class TestResetDialogBehaviour(unittest.TestCase):
    """The reset that a person asks for, on the whole page."""

    def ask(self, steps: str, answer=None, **browser):
        return use_page("""
showView('system'); await wait(0); await press('#reset_button');
var shown = function () { return shows(el('reset_overlay')); }, asked = function () { return CALLS.filter(function (call) { return /reset|reload/.test(call[0]); }).map(function (call) { return call[0]; }); };
""" + steps, answers={"/reset": answer or {"ok": True, "$after": 300}}, **browser)

    def test_it_opens_on_the_safe_button_and_the_page_behind_stays_where_it_is(self):
        got = self.ask("out = [shown(), focused(), document.body.style.overflow, asked()];")
        self.assertEqual(got, [True, "reset_cancel", "hidden", []])

    def test_cancel_escape_and_a_click_beside_it_close_it_and_reset_nothing(self):
        for way in ("await press('#reset_cancel');", "await key('Escape');", "el('reset_overlay').click(); await wait(0);"):
            with self.subTest(way=way):
                got = self.ask(way + "out = [shown(), focused(), document.body.style.overflow || '', asked()];")
                self.assertEqual(got, [False, "reset_button", "", []])

    def test_tab_stays_inside_the_dialog(self):
        got = self.ask("out = []; await key('Tab'); out.push(focused()); await key('Tab'); out.push(focused()); await key('Tab', { shiftKey: true }); out.push(focused());")
        self.assertEqual(got, ["reset_confirm", "reset_cancel", "reset_confirm"])

    def test_the_danger_button_resets_once_and_opens_the_page_anew(self):
        got = self.ask("""
await press('#reset_confirm'); out = [text('#reset_confirm'), focused()];
await press('#reset_confirm'); await press('#reset_cancel'); await key('Escape'); out.push(shown());
await wait(300); out.push(asked());""")
        self.assertEqual(got, ["Resetting…", "reset_confirm", True, ["/reset", "reload"]])

    def test_a_failed_reset_says_why_and_can_be_asked_for_again(self):
        got = self.ask("""
await press('#reset_confirm'); out = [text('#toast_region .status span'), shown(), focused()];
await press('#reset_button'); out.push(focused(), text('#reset_confirm')); await press('#reset_confirm'); out.push(asked());""",
                       {"ok": False, "message": "Missing .env.example"})
        self.assertEqual(got, ["Missing .env.example", False, "reset_button", "reset_cancel", "Reset everything", ["/reset", "/reset"]])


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
