"""Setup page clarity: every shortcut is listed, vocabulary is chips, key names read right.

Markup checks read the rendered page; the keycap names and the vocabulary budget run the page's own
functions in Node and are compared with the Python rule in app/speech_engines.py.
"""

from __future__ import annotations

import json
import unicodedata
import os
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

from speech_engines import vocabulary_prompt, vocabulary_terms
from tests.page_fakes import needs_node, use_page
from tests.test_equivalence import _render_page

TEMPLATE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")

EDITABLE = ("HOTKEY", "AI_HOTKEY", "LIVE_HOTKEY", "POLISH_HOTKEY", "RECOVER_HOTKEY")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sections = []
        self.named = {}      # input name -> views it sits in
        self.ids = {}        # element id -> attrs
        self.record_buttons = []   # (target, views)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section":
            self.sections.append(attrs.get("id", ""))
        if "id" in attrs:
            self.ids[attrs["id"]] = attrs
        if tag in ("input", "textarea", "select") and attrs.get("name"):
            self.named.setdefault(attrs["name"], []).append(list(self.sections))
        if attrs.get("data-record-for"):
            self.record_buttons.append((attrs["data-record-for"], list(self.sections)))

    def handle_endtag(self, tag):
        if tag == "section":
            self.sections.pop()


def parse(env=None) -> tuple:
    page = _render_page({"env": env or {}})
    parser = _Page()
    parser.feed(page)
    return page, parser


class TestEveryShortcutIsListed(unittest.TestCase):
    def test_all_eight_shortcuts_have_a_row_on_the_shortcuts_page(self):
        page, parser = parse()
        for name in ("hotkey", "ai", "live", "polish", "recover", "cancel", "keep", "reset"):
            self.assertIn("keycaps_row_" + name, parser.ids, name)
        controls = page[page.index('id="view-controls"'):page.index('id="view-appearance"')]
        for name in ("hotkey", "ai", "live", "polish", "recover", "cancel", "keep", "reset"):
            self.assertIn('id="keycaps_row_%s"' % name, controls, name)

    def test_the_five_editable_keys_post_once_and_polish_only_from_shortcuts(self):
        _, parser = parse()
        for key in EDITABLE:
            self.assertEqual(len(parser.named.get(key, [])), 1, key)
            self.assertIn("view-controls", parser.named[key][0], key)
        records = {target: views for target, views in parser.record_buttons}
        for key in EDITABLE:
            self.assertIn("view-controls", records[key])
        self.assertNotIn("view-polish", [v for views in records.values() for v in views])

    def test_polish_view_points_at_shortcuts_with_a_button(self):
        page, _ = parse()
        polish = page[page.index('id="view-polish"'):page.index('id="view-speech"')]
        self.assertIn("showView('controls')", polish)
        self.assertIn('id="keycaps_polish_pointer"', polish)
        self.assertNotIn('name="POLISH_HOTKEY"', polish)

    def test_cancel_keep_and_clear_are_shown_from_the_live_config_and_never_posted(self):
        page, parser = parse()
        for key in ("CANCEL_HOTKEY", "CTRL_KEEP_CONTEXT_KEYS", "RESET_CONTEXT_HOTKEY"):
            self.assertNotIn(key, parser.named, key)
        for chords, default in (("cancel", "esc"), ("keep", "f6"), ("reset", "f5")):
            self.assertRegex(page, r'id="keycaps_row_%s" data-chords="%s"' % (chords, default))
        page, _ = parse({"CANCEL_HOTKEY": "f11", "CTRL_KEEP_CONTEXT_KEYS": "f6,f4", "RESET_CONTEXT_HOTKEY": ""})
        self.assertIn('id="keycaps_row_cancel" data-chords="f11"', page)
        self.assertIn('id="keycaps_row_keep" data-chords="f6,f4"', page)
        self.assertIn('id="keycaps_row_reset" data-chords=""', page)

    def test_shown_keys_follow_a_process_override_when_nothing_is_saved(self):
        from unittest import mock

        with mock.patch.dict(os.environ, {"CANCEL_HOTKEY": "f11", "RESET_CONTEXT_HOTKEY": "f10"}):
            page, _ = parse()
        self.assertIn('id="keycaps_row_cancel" data-chords="f11"', page)
        self.assertIn('id="keycaps_row_reset" data-chords="f10"', page)

    def test_no_placeholder_is_left_behind(self):
        page, _ = parse()
        self.assertNotRegex(page, r"__[A-Z_]+__")

    def test_home_says_what_every_key_does(self):
        # Dictate is the headline of Home. The seven others have a line each (which one shows: test_setup_home).
        page, _ = parse()
        home = page[page.index('id="view-overview"'):page.index('id="view-settings"')]
        for name in ("live", "ai", "polish", "recover", "cancel", "keep", "reset"):
            self.assertRegex(home, r'<li class="recipe" id="[a-z_]+"><span class="keycaps" id="keycaps_%s"></span><p><strong>' % name)


class TestVocabularyChips(unittest.TestCase):
    def test_the_saved_field_stays_a_hidden_textarea_in_the_form(self):
        page, parser = parse({"GEMINI_TRANSCRIBE_VOCABULARY": '"Odicto\\nGargeya"'})
        self.assertEqual(len(parser.named["GEMINI_TRANSCRIBE_VOCABULARY"]), 1)
        self.assertIn("view-speech", parser.named["GEMINI_TRANSCRIBE_VOCABULARY"][0])
        self.assertRegex(page, r'<textarea name="GEMINI_TRANSCRIBE_VOCABULARY"[^>]*class="visually-hidden"')
        self.assertIn('id="vocab_chips"', page)
        self.assertNotIn("name=", re.search(r'<input type="text" id="vocab_input"[^>]*>', page).group(0))

    @needs_node
    def test_a_word_becomes_a_chip_that_can_be_removed_and_waits_for_save(self):
        out = use_page("""
var state = () => [text('#vocab_count'), [].map.call(el('vocab_chips').querySelectorAll('.vocab-term'), text), el('GEMINI_TRANSCRIBE_VOCABULARY').value, !el('savebar').hidden];
showView('speech'); out = [state()];
await write('#vocab_input', 'Odicto'); out.push(state()); await key('Enter'); out.push(state(), el('vocab_input').value);
await write('#vocab_input', 'odicto, Kiran'); await key('Enter'); out.push(state());
await press('[aria-label="Remove Odicto"]'); out.push(state(), document.activeElement === el('vocab_chips').querySelector('button'));
await press('[aria-label="Remove Kiran"]'); out.push(state(), focused());""")
        self.assertEqual(out, [
            ["No words yet", [], "", False], ["No words yet", [], "", False],  # a half-typed word is no change yet
            ["1 word", ["Odicto"], "Odicto", True], "", ["2 words", ["Kiran", "Odicto"], "Odicto, Kiran", True],
            ["1 word", ["Kiran"], "Kiran", True], True, ["No words yet", [], "", False], "vocab_input"])


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's helpers")
class TestPageScriptRunsInNode(unittest.TestCase):
    def functions(self, *names):
        parts = []
        for name in names:
            match = re.search(r"function %s\(.*?\n}\n" % name, TEMPLATE, re.S)
            self.assertIsNotNone(match, name)
            parts.append(match.group(0))
        return "\n".join(parts)

    def node(self, source):
        out = subprocess.run(["node", "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout.strip().splitlines()[-1])

    def key_names(self, is_mac):
        line = re.search(r"^var KEY_NAMES = .*$", TEMPLATE, re.M).group(0)
        helpers = self.functions("keyName", "keyLabel")
        return self.node("var IS_MAC = %s;\n%s\n%s\nconsole.log(JSON.stringify([keyLabel('ctrl+cmd'), keyLabel('cmd+shift+grave'), keyLabel('ctrl+command'), keyLabel('ctrl+alt+f9')]));"
                         % ("true" if is_mac else "false", line, helpers))

    def test_cmd_reads_win_off_the_mac_and_cmd_on_it(self):
        self.assertEqual(self.key_names(False), ["Ctrl + Win", "Win + Shift + `", "Ctrl + Win", "Ctrl + Alt + F9"])
        self.assertEqual(self.key_names(True), ["Ctrl + Cmd", "Cmd + Shift + `", "Ctrl + Cmd", "Ctrl + Option + F9"])

    def test_vocabulary_budget_matches_the_python_rule(self):
        samples = [
            "Odicto, Gargeya, Edudojo",
            "A" * 100 + ", " + "B" * 100 + ", short, " + "C" * 40,
            ", ".join("Term%d" % i for i in range(120)),
            "語" * 74 + ", x, " + "語" * 5,
            "Odicto, odicto, Café, CAFÉ",
        ]
        samples += ["Straße, STRASSE, Example", "ΣΊΣΥΦΟΣ, σίσυφος, Odicto"]  # Python folds case further than lower()
        helpers = ("\n".join(re.findall(r"^var VOCAB_(?:FOLD|EDGE_SPACE).*;$", TEMPLATE, re.M)) + "\n"
                   + self.functions("vocabKey", "vocabHas", "vocabSplit", "vocabBytes", "vocabStatus"))
        for text in samples:
            terms = vocabulary_terms({"GEMINI_TRANSCRIBE_VOCABULARY": text})
            fit = vocabulary_prompt({"GEMINI_TRANSCRIBE_VOCABULARY": text})
            body = ("var VOCAB = {terms: []};\n" + helpers
                    + "\nvocabSplit(%s).forEach(function (t) { if (!vocabHas(t)) VOCAB.terms.push(t); });"
                    "\nvar s = vocabStatus(VOCAB.terms);"
                    "\nconsole.log(JSON.stringify({all: VOCAB.terms.filter(function (t, i) { return s[i] === 'all'; }),"
                    " gemini: VOCAB.terms.filter(function (t, i) { return s[i] !== 'unused'; }).length}));"
                    % json.dumps(text))
            result = self.node(body)
            self.assertEqual(", ".join(result["all"]), fit, text[:30])
            self.assertEqual(result["gemini"], len(terms), text[:30])

    def test_vocabulary_key_is_python_casefold(self):
        # The page must merge exactly the terms the engines merge: no more (Turkish dotless i, characters only a
        # newer Unicode knows), no fewer (ẞ, ß). Every code point; the page does not normalise (see vocabSplit).
        import sys as _sys
        import unicodedata

        tables = "\n".join(re.findall(r"^var VOCAB_(?:FOLD|EDGE_SPACE).*;$", TEMPLATE, re.M))
        words = ["Diyarbakır", "Diyarbakir", "Straße", "STRAẞE", "STRASSE", "ΣΊΣΥΦΟΣ", "σίσυφος", "ﬁle", "İstanbul"]
        body = (tables + "\n" + self.functions("vocabKey")
                + "\nvar changed = [];"
                "\nfor (var c = 0; c <= 0x10FFFF; c++) { if (c >= 0xD800 && c <= 0xDFFF) continue;"
                " var ch = String.fromCodePoint(c), k = vocabKey(ch); if (k !== ch) changed.push([c, k]); }"
                "\nconsole.log(JSON.stringify({changed: changed, words: %s.map(vocabKey)}));" % json.dumps(words))
        out = self.node(body)
        want = {}
        for c in range(_sys.maxunicode + 1):
            if 0xD800 <= c <= 0xDFFF:
                continue
            if chr(c).casefold() != chr(c):
                want[c] = chr(c).casefold()
        got = {c: k for c, k in out["changed"]}
        self.assertEqual(sorted(set(got) ^ set(want))[:10], [], "code points folded on one side only")
        self.assertEqual([c for c in want if got[c] != want[c]][:10], [], "code points folded differently")
        self.assertEqual(out["words"], [w.casefold() for w in words])
        self.assertNotEqual(out["words"][0], out["words"][1], "Diyarbakır and Diyarbakir are different terms")

    def test_the_page_never_merges_terms_the_engines_keep(self):
        # Browser NFC (newer Unicode) and trim() differ from Python's; the page uses neither, so it can only
        # keep more spellings than the engines, never fewer.
        samples = ["x\u0315\u0897, x\u0897\u0315", "\ufeffOdicto, Odicto", "Caf\u00e9, Cafe\u0301", "A\u001c, A",
                   "Straße, STRASSE"]
        tables = "\n".join(re.findall(r"^var VOCAB_(?:FOLD|EDGE_SPACE).*;$", TEMPLATE, re.M))
        helpers = tables + "\n" + \
            self.functions("vocabKey", "vocabHas", "vocabSplit")
        for text in samples:
            out = self.node("var VOCAB = {terms: []};\n" + helpers
                            + "\nvocabSplit(%s).forEach(function (t) { if (!vocabHas(t)) VOCAB.terms.push(t); });"
                            "\nconsole.log(JSON.stringify(VOCAB.terms));" % json.dumps(text))
            engines = vocabulary_terms({"GEMINI_TRANSCRIBE_VOCABULARY": text})
            self.assertGreaterEqual(len(out), len(engines), text)
            kept = {unicodedata.normalize("NFC", t.strip()).casefold() for t in out}
            self.assertTrue({t.casefold() for t in engines} <= kept, text)

    def test_chips_sort_a_to_z_ignoring_case_but_keep_entry_order_for_status(self):
        helpers = self.functions("vocabBytes", "vocabStatus", "vocabSorted")
        out = self.node(helpers + "\nconsole.log(JSON.stringify(vocabSorted(['zeta','Odicto','alpha','Beta']).map(function (r) { return [r.term, r.index]; })));")
        self.assertEqual(out, [["alpha", 2], ["Beta", 3], ["Odicto", 1], ["zeta", 0]])


class TestMicrophonePickerScript(unittest.TestCase):
    def test_picker_suffix_redraw_and_prototype_free_names(self):
        self.assertIn("' \\u00b7 system default'", TEMPLATE)
        self.assertNotIn("(system default)", TEMPLATE)
        body = TEMPLATE[TEMPLATE.index("function loadAudioDevices"):TEMPLATE.index("function loadLocalModels")]
        self.assertIn("var seen = Object.create(null);", body)  # a device named "constructor" is still missing
        self.assertIn("refreshCustomSelect(sel);", body)


if __name__ == "__main__":
    unittest.main()
