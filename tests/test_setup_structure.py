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
    return page[start:end if end > 0 else len(page)]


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
    return re.findall(r'<h2 id="(h_[a-z_]+)"', markup)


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
        parts = [re.search(r"function %s\(.*?\n}\n" % n, SCRIPT, re.S).group(0) for n in ("mk", "fmtBytes", "renderLocalModels")]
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
