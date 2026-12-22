"""The Setup page's Speech view: what it offers is what the app runs, and it says what an engine still needs.

The markup checks read the rendered page; the behaviour checks run the page's own functions in Node.
"""

from __future__ import annotations

import json
import re
import shutil
import unittest

from config import Config, normalize_stt_provider
from tests.test_equivalence import _render_page
from tests.test_setup_structure import PAGE, SCRIPT, functions, heading_ids, run_node, view


def options(name: str) -> list:
    return re.findall(r'<option value="(\w+)"', re.search(r'id="%s".*?</select>' % name, PAGE, re.S).group(0))


def section(heading: str, page: str = PAGE) -> str:
    """One section of the Speech view, by the id of its heading."""
    return next(part for part in view("speech", page).split("<section ")[1:] if 'id="%s"' % heading in part)


class TestTheEnginesOnThePage(unittest.TestCase):
    def test_every_engine_the_page_offers_is_one_the_app_knows(self):
        # Setup offered Cohere for three releases while the app read that word as Whisper.
        for name in ("STT_PROVIDER", "LIVE_STT_PROVIDER"):
            offered = options(name)
            self.assertIn("cohere", offered)
            self.assertEqual([normalize_stt_provider(value) for value in offered], offered, name)

    def test_a_saved_name_in_another_spelling_selects_its_engine(self):
        page = _render_page({"env": {"STT_PROVIDER": "Groq", "LIVE_STT_PROVIDER": "GEMINI"}})
        self.assertIn('<option value="groq" selected>', page)
        self.assertRegex(section("h_live", page), r'<option value="gemini" selected>')


class TestSmartIsAChoice(unittest.TestCase):
    """Smart rewrites what was said, so it is on only when somebody turned it on."""

    def test_a_new_install_keeps_every_word(self):
        smart = section("h_gemini_stt")
        self.assertNotIn("checked", re.search(r'<input type="checkbox" id="stt_mode_toggle"[^>]*>', smart).group(0))
        self.assertIn('id="GEMINI_TRANSCRIBE_MODE" value="verbatim"', smart)

    def test_the_text_says_that_words_can_go(self):
        self.assertIn("can leave words out", section("h_gemini_stt"))


class TestLanguages(unittest.TestCase):
    def test_the_list_serves_every_engine_so_it_has_its_own_section(self):
        order = heading_ids(view("speech"))
        self.assertEqual(order[order.index("h_live") + 1], "h_languages")
        self.assertIn('name="GEMINI_TRANSCRIBE_LANGUAGE"', section("h_languages"))
        self.assertNotIn("hidden", section("h_languages").split(">")[0])

    @unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
    def test_the_page_points_at_the_words_that_the_app_leaves_out(self):
        typed = "English, hindi; hi-IN, xx, Hinglish, Mandarin, Haitian Creole, E, 123, français,"
        got = run_node("""
var field = { value: %s };
function el(id) { return field; }
%s
%s
console.log(JSON.stringify(unknownLanguages()));""" % (
            json.dumps(typed), re.search(r"var LANGUAGE_WORDS = .*?;\n", PAGE).group(0), functions("unknownLanguages")))
        self.assertEqual(got, ["Hinglish", "E", "123", "français"])
        with unittest.mock.patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", typed):
            self.assertEqual(Config._language_words(), ["English", "hindi", "hi-IN", "xx", "Mandarin", "Haitian Creole"])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestWhatAnEngineStillNeeds(unittest.TestCase):
    """Cohere runs only once its model is on this computer. The page says so, and offers the download there."""

    HARNESS = r"""
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this._text = ''; this.hidden = false; this.value = ''; this.style = {}; }
Node_.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.getAttribute = function (k) { return this.attrs[k]; };
Node_.prototype.addEventListener = function () {};
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this._text = String(v); this.children = []; }
});
var nodes = {}, meter = null, toasts = [], replies = [];
function el(id) { return nodes[id] || (nodes[id] = new Node_('div')); }
var choices = ['whisper', 'cohere', 'groq', 'gemini', 'openrouter', 'auto'].map(function (name) { var n = new Node_('button'); n.attrs['data-stt'] = name; return n; });
var document = { querySelectorAll: function () { return choices; }, createElement: function (t) { return new Node_(t); },
  createTextNode: function (t) { var n = new Node_('#text'); n._text = t; return n; } };
var LM = { data: null, timer: 0, confirm: '', opened: false }, KEY_LABELS = {}, PROVIDER_LABELS = {}, MODEL_DEFAULTS = {};
var FORM_BASELINE = { STT_PROVIDER: 'cohere' }, bars = 0;
function markDirty() { bars += FORM_BASELINE.STT_PROVIDER !== el('STT_PROVIDER').value ? 1 : 0; }
function toast(kind, text) { toasts.push(text); }
function postJson() { return Promise.resolve(replies.shift()); }
function providerKeySaved(name) { return !!el(STT_KEYS[name]).value; }
function keyLabel() { return ''; } function updateProviderCards() {}
function setMeter(name, value, sub, tone) { if (name === 'speech') meter = [value, sub, tone]; }
function buttons(n) { return (n.tag === 'button' ? [n.attrs['aria-label']] : []).concat.apply(n.tag === 'button' ? [n.attrs['aria-label']] : [], n.children.map(buttons)); }
function models(downloaded, job) { return { ok: true, bytes_on_disk: 0, downloaded: 0, job: job || {}, models: [
  { id: 'tiny', engine: '', label: 'Draft', family: 'Whisper', approx_bytes: 75e6, bytes_on_disk: 0, downloaded: false, available: true, memory_note: '' },
  { id: 'nano', engine: 'cohere', label: 'Cohere Nano', family: 'Cohere', approx_bytes: 722e6, bytes_on_disk: 0, downloaded: downloaded, available: true, memory_note: '' }] }; }
function seen() { return { chip: el('stt_state_cohere').textContent, meter: meter, section: !el('stt-cohere-fields').hidden, note: !el('stt_engine_model_note').hidden, buttons: buttons(el('stt_engine_model')) }; }
"""
    PARTS = ("mk", "fmtBytes", "lmRow", "renderLocalModels", "engineModel", "renderEngineModel", "drawModels", "loadLocalModels",
             "sttMissing", "syncSttProvider", "updateMeters")

    def page(self, stt: str, body: str, live: str = "auto"):
        keys = re.search(r"var STT_KEYS = .*?;\n", SCRIPT).group(0)
        return run_node(self.HARNESS + keys + functions(*self.PARTS)
                        + "el('STT_PROVIDER').value = %r; el('LIVE_STT_PROVIDER').value = %r;\n" % (stt, live) + body)

    def test_cohere_without_its_model_says_so_and_offers_the_download(self):
        got = self.page("cohere", "LM.data = models(false); drawModels(); console.log(JSON.stringify(seen()));")
        self.assertEqual(got, {"chip": "Not downloaded", "meter": ["Cohere Transcribe 2 Nano", "not downloaded", "warn"],
                               "section": True, "note": True, "buttons": ["Download Cohere Nano, 722 MB"]})

    def test_cohere_with_its_model_is_ready(self):
        got = self.page("cohere", "LM.data = models(true); drawModels(); console.log(JSON.stringify(seen()));")
        self.assertEqual((got["chip"], got["meter"], got["note"]), ("", ["Cohere Transcribe 2 Nano", "On this computer", "ok"], False))

    def test_the_section_follows_both_choices(self):
        body = "LM.data = models(false); drawModels(); console.log(JSON.stringify(seen().section));"
        self.assertFalse(self.page("groq", body))
        self.assertTrue(self.page("groq", body, live="cohere"))

    def test_a_cloud_engine_still_asks_for_its_key(self):
        got = self.page("groq", """syncSttProvider(); var first = [el('stt_state_groq').textContent, meter];
el('GROQ_API_KEY').value = 'saved'; el('GROQ_STT_MODEL').value = 'whisper-large-v3-turbo'; syncSttProvider();
console.log(JSON.stringify([first, [el('stt_state_groq').textContent, meter]]));""")
        self.assertEqual(got, [["Needs a key", ["Groq Whisper", "needs a key", "warn"]],
                               ["", ["Groq Whisper", "whisper-large-v3-turbo", "ok"]]])

    def test_home_says_in_words_what_gemini_and_automatic_do(self):
        body = """el('GEMINI_API_KEY').value = %s; el('GEMINI_TRANSCRIBE_MODE').value = %s; syncSttProvider(); console.log(JSON.stringify(meter));"""
        self.assertEqual(self.page("gemini", body % ("'saved'", "'verbatim'")), ["Gemini Transcribe", "Word for word", "ok"])
        self.assertEqual(self.page("auto", body % ("'saved'", "'smart'")), ["Automatic", "Smart transcription", "ok"])
        self.assertEqual(self.page("auto", body % ("''", "'verbatim'")), ["Automatic", "Whisper until a Gemini key is saved", "ok"])

    def test_a_finished_download_offers_the_save_that_starts_the_engine(self):
        # The running Odicto took another engine while the model was missing, so it must start again.
        got = self.page("cohere", """
replies = [models(false, { state: 'downloading', model: 'nano' }), models(true)];
loadLocalModels();
setTimeout(function () { clearTimeout(LM.timer); var early = [toasts.length, bars]; loadLocalModels();
  setTimeout(function () { console.log(JSON.stringify([early, toasts, bars])); }, 5); }, 5);""")
        self.assertEqual(got, [[0, 0], ["Cohere Nano is ready. Save to use it."], 1])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestTheTrayChangedTheEngine(unittest.TestCase):
    """The tray can switch the engine while this page is open. A later Save must not put the old one back."""

    def status(self, body: str):
        return run_node("""
var select = { value: 'groq' }, model = { value: 'a' }, synced = 0, DIRTY = false;
var FORM_BASELINE = { STT_PROVIDER: 'groq', MODEL: 'a' }, SAVED_ENGINE = 'groq';
function el(id) { return select; }
function formState() { return { STT_PROVIDER: select.value, MODEL: model.value }; }
function markDirty() { DIRTY = JSON.stringify(FORM_BASELINE) !== JSON.stringify(formState()); }
function syncSttProvider() { synced += 1; }
%s
%s
console.log(JSON.stringify([select.value, DIRTY, synced]));""" % (functions("followSavedEngine"), body))

    def test_the_page_follows_and_stays_clean(self):
        self.assertEqual(self.status("followSavedEngine('gemini');"), ["gemini", False, 1])

    def test_a_choice_made_on_the_page_wins_and_stays_unsaved(self):
        self.assertEqual(self.status("select.value = 'whisper'; followSavedEngine('gemini');"), ["whisper", True, 0])

    def test_nothing_happens_while_the_saved_engine_is_the_same(self):
        self.assertEqual(self.status("select.value = 'whisper'; followSavedEngine('groq'); followSavedEngine(undefined);"),
                         ["whisper", False, 0])

    def test_save_sends_an_engine_only_when_it_was_chosen_here(self):
        # The page looks every 4 s, and less often in the background: until then it holds the engine from before.
        for chosen, sent in (("groq", False), ("whisper", True)):
            with self.subTest(chosen):
                got = run_node("""
var SAVED_ENGINE = 'groq', form = new Map([['STT_PROVIDER', '%s'], ['GROQ_API_KEY', 'key']]);
%s
sendOnlyAChosenEngine({ formData: form });
console.log(JSON.stringify([form.has('STT_PROVIDER'), form.has('GROQ_API_KEY')]));""" % (
                    chosen, functions("sendOnlyAChosenEngine")))
                self.assertEqual(got, [sent, True])
        self.assertIn("form.addEventListener('formdata', sendOnlyAChosenEngine);", functions("initDirtyTracking"))

    def test_the_status_poll_asks_for_it(self):
        self.assertIn("followSavedEngine(s.speech_engine);", re.search(r"function pollStatus\(.*?\n}\n", SCRIPT, re.S).group(0))


if __name__ == "__main__":
    unittest.main()
