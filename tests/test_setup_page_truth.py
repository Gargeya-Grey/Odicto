"""Setup page truth and accessibility: the unsaved bar, the drop-zone line, key names, accessible names.

The logic runs in Node with the page's own functions; the markup checks read the rendered page.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

from tests.test_equivalence import _render_page
from tests.test_setup_page_look import contrast, over, page_tokens, surfaces

TEMPLATE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
SCRIPT = TEMPLATE[TEMPLATE.index("<script>"):]


def functions(*names: str) -> str:
    parts = []
    for name in names:
        match = re.search(r"function %s\(.*?\n}\n" % name, SCRIPT, re.S)
        assert match, name
        parts.append(match.group(0))
    return "\n".join(parts)


def run_node(source: str):
    out = subprocess.run(["node", "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def tags(page: str) -> list:
    parser = _Tags()
    parser.feed(page)
    return parser.tags


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestUnsavedBarIsHonest(unittest.TestCase):
    """The bar shows while a field differs from what the page loaded with, and hides when it is put back."""

    HARNESS = """
var fields = [
  { name: 'LLM_MAX_TOKENS', type: 'number', value: '0', getAttribute: function () { return null; } },
  { name: 'THEME_COLOR', type: 'hidden', value: 'forest', getAttribute: function () { return null; } },
  { name: 'AI_CLIPBOARD_IMAGE', type: 'checkbox', checked: false, value: 'on', getAttribute: function () { return null; } },
  { name: '', type: 'text', value: 'a field with no name', getAttribute: function () { return null; } },
  { name: 'SEARCH', type: 'text', value: '', getAttribute: function (a) { return a === 'data-nodirty' ? 'true' : null; } },
  { name: '_odicto_token', type: 'hidden', value: 'late', getAttribute: function () { return null; } },
  { name: 'HUD_SHAPE', type: 'radio', checked: true, value: 'leaf', getAttribute: function () { return null; } },
  { name: 'HUD_SHAPE', type: 'radio', checked: false, value: 'drop', getAttribute: function () { return null; } },
  { name: 'HUD_SHAPE', type: 'radio', checked: false, value: 'slate', getAttribute: function () { return null; } }
];
var bar = { hidden: true };
function el(id) { return id === 'setupForm' ? { elements: fields } : (id === 'savebar' ? bar : null); }
""" + functions("formState", "formDiffers", "snapshotForm", "markDirty") + "\nvar DIRTY = false; var FORM_BASELINE = null;\n"

    def scenario(self, body: str):
        # ``var`` re-declares are harmless: they come after the functions but before any call.
        return run_node(self.HARNESS + body)

    def test_a_change_shows_the_bar_and_putting_the_value_back_hides_it(self):
        got = self.scenario("""
snapshotForm();
var seen = [];
fields[0].value = '256'; markDirty(); seen.push(bar.hidden);
fields[0].value = '0'; markDirty(); seen.push(bar.hidden);
console.log(JSON.stringify(seen));""")
        self.assertEqual(got, [False, True])

    def test_a_preview_only_choice_counts_while_it_differs(self):
        got = self.scenario("""
snapshotForm();
var seen = [];
fields[1].value = 'ocean'; markDirty(); seen.push(bar.hidden);
fields[1].value = 'forest'; markDirty(); seen.push(bar.hidden);
console.log(JSON.stringify(seen));""")
        self.assertEqual(got, [False, True])

    def test_a_choice_among_pictures_counts_while_it_differs(self):
        got = self.scenario("""
function choose(value) { fields.forEach(function (f) { if (f.type === 'radio') f.checked = f.value === value; }); markDirty(); seen.push(bar.hidden); }
var seen = [];
snapshotForm();
choose('drop'); choose('slate'); choose('leaf');
console.log(JSON.stringify([seen, formState().HUD_SHAPE]));""")
        self.assertEqual(got, [[False, False, True], "leaf"])

    def test_two_changes_need_both_put_back(self):
        got = self.scenario("""
snapshotForm();
var seen = [];
fields[0].value = '9'; fields[2].checked = true; markDirty(); seen.push(bar.hidden);
fields[0].value = '0'; markDirty(); seen.push(bar.hidden);
fields[2].checked = false; markDirty(); seen.push(bar.hidden);
console.log(JSON.stringify(seen));""")
        self.assertEqual(got, [False, False, True])

    def test_fields_that_are_not_settings_never_raise_the_bar(self):
        got = self.scenario("""
snapshotForm();
fields[3].value = 'changed'; fields[4].value = 'typed in a search box'; fields[5].value = 'other token';
markDirty();
console.log(JSON.stringify([bar.hidden, DIRTY]));""")
        self.assertEqual(got, [True, False])

    def test_the_page_says_the_bar_only_hides_after_it_compares(self):
        self.assertIn("if (!DIRTY) snapshotForm();", SCRIPT)
        self.assertIn("bar.hidden = !DIRTY;", SCRIPT)

    def test_a_loader_that_fills_a_field_after_load_moves_the_baseline_when_nothing_is_unsaved(self):
        # The OpenRouter catalog and the microphone list set a value after the page opened. Typing then putting
        # the value back must hide the bar: "as loaded" is what the field held once the loader had finished.
        got = run_node(self.HARNESS + functions("rebaseIfClean") + """
snapshotForm();
fields[0].value = '2048';            // a loader normalised the field after the first snapshot
rebaseIfClean();                      // nothing unsaved: this is the new baseline
var seen = [];
fields[0].value = '9'; markDirty(); seen.push(bar.hidden);
fields[0].value = '2048'; markDirty(); seen.push(bar.hidden);
console.log(JSON.stringify(seen));""")
        self.assertEqual(got, [False, True])

    def test_a_loader_does_not_hide_a_change_the_user_already_made(self):
        got = run_node(self.HARNESS + functions("rebaseIfClean") + """
snapshotForm();
fields[0].value = '9'; markDirty();   // the user edited
fields[1].value = 'ocean';            // a loader then changed another field
rebaseIfClean();                      // unsaved work: the baseline must not move
fields[0].value = '0'; markDirty();
console.log(JSON.stringify([bar.hidden, DIRTY]));""")
        self.assertEqual(got, [False, True])  # the loader's own change still differs, so the bar stays

    def test_the_loaders_that_set_fields_call_it(self):
        for name in ("loadOpenrouterCatalog", "loadAudioDevices"):
            body = re.search(r"function %s\(.*?\n}\n" % name, SCRIPT, re.S).group(0)
            self.assertIn("rebaseIfClean();", body, name)
        catalog = re.search(r"function loadOpenrouterCatalog\(.*?\n}\n", SCRIPT, re.S).group(0)
        self.assertEqual(catalog.count("rebaseIfClean();"), 2)  # when it loads and when it fails


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestDropZoneLineFollowsTheEngine(unittest.TestCase):
    def hint(self, engine: str, consented: str) -> str:
        return run_node(functions("subDropHint", "subRecipient") + "\nconsole.log(JSON.stringify(subDropHint(%s, %s)));" % (engine, consented))

    def test_local_stays_on_this_computer(self):
        self.assertEqual(self.hint("{ready: true, kind: 'local'}", "false"), "Stays on this computer.")

    def test_cloud_names_the_provider_and_the_confirmation(self):
        self.assertEqual(self.hint("{ready: true, kind: 'cloud', provider: 'Groq'}", "false"),
                         "Audio goes to Groq after you confirm. Video never leaves this computer.")

    def test_a_custom_address_is_named_instead_of_the_provider(self):
        self.assertEqual(self.hint("{ready: true, kind: 'cloud', provider: 'Groq', destination: 'https://proxy.example', destination_custom: true}", "false"),
                         "Audio goes to proxy.example after you confirm. Video never leaves this computer.")

    def test_a_confirmed_cloud_engine_does_not_promise_a_question_that_will_not_come(self):
        self.assertEqual(self.hint("{ready: true, kind: 'cloud', provider: 'Google'}", "true"),
                         "Audio goes to Google. Video never leaves this computer.")

    def test_no_engine_and_a_blocked_engine_say_what_to_do(self):
        self.assertEqual(self.hint("null", "false"), "Choose a speech engine above.")
        self.assertEqual(self.hint("{ready: false, kind: 'cloud', provider: 'Groq'}", "false"),
                         "Choose an engine that is ready to start.")

    def test_the_static_privacy_claim_is_gone(self):
        self.assertNotIn("stays private in your chosen engine", TEMPLATE)

    def test_the_line_is_redrawn_with_the_engines(self):
        render = functions("subRenderEngines")
        self.assertIn("subRenderDropHint();", render)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestKeysHaveHumanNames(unittest.TestCase):
    def test_keycaps_are_named_in_words_not_in_tooltip_codes(self):
        names = TEMPLATE[TEMPLATE.index("var KEY_NAMES"):TEMPLATE.index("(function() {\n  var note = el('hotkey_foot_note');")]
        spoken = TEMPLATE[TEMPLATE.index("var KEY_SPOKEN"):TEMPLATE.index("function keyLabel(")]
        source = ("var IS_MAC = false;\n" + names + functions("keyName") + spoken
                  + "\nconsole.log(JSON.stringify(['grave', 'ctrl', 'esc', 'up', 'f6', 'x', 'page_up'].map(keySpoken)));")
        self.assertEqual(run_node(source), ["Backtick", "Control", "Escape", "Up arrow", "F6", "X", "Page Up"])

    def test_the_spoken_name_is_the_key_on_the_keycap_on_every_system(self):
        names = TEMPLATE[TEMPLATE.index("var KEY_NAMES"):TEMPLATE.index("(function() {\n  var note = el('hotkey_foot_note');")]
        spoken = TEMPLATE[TEMPLATE.index("var KEY_SPOKEN"):TEMPLATE.index("function keyLabel(")]
        for is_mac, cap, word in (("false", "Win", "Windows"), ("true", "Cmd", "Command")):
            source = ("var IS_MAC = %s;\n" % is_mac + names + functions("keyName") + spoken
                      + "\nconsole.log(JSON.stringify(['cmd', 'command'].map(function (k) { return [keyName(k), keySpoken(k)]; })));")
            self.assertEqual(run_node(source), [[cap, word], [cap, word]])

    def test_every_keycap_goes_through_one_builder(self):
        self.assertEqual(len(re.findall(r"createElement\('kbd'\)", SCRIPT)), 1)


class TestPageMarkup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = _render_page({})
        cls.tags = tags(cls.page)

    def by_id(self, ident: str) -> dict:
        for _tag, attrs in self.tags:
            if attrs.get("id") == ident:
                return attrs
        self.fail("no element with id " + ident)

    def test_a_skip_link_is_the_first_focusable_thing(self):
        focusable = [(t, a) for t, a in self.tags if t in ("a", "button", "input", "select", "textarea") and "hidden" not in a]
        self.assertEqual(focusable[0][0], "a")
        self.assertEqual(focusable[0][1].get("id"), "skip_link")
        self.assertIn('id="main_content"', self.page)

    def test_the_key_buttons_name_their_provider(self):
        for provider, key in (("Groq", "GROQ_API_KEY"), ("Gemini", "GEMINI_API_KEY"),
                              ("OpenRouter", "OPENROUTER_API_KEY"), ("Meta", "META_API_KEY")):
            button = [a for t, a in self.tags if t == "button" and a.get("data-reveal") == key]
            self.assertEqual(button[0].get("aria-label"), "Show %s key" % provider)

    def test_the_change_buttons_name_their_shortcut(self):
        labels = {a.get("data-record-for"): a.get("aria-label") for t, a in self.tags if t == "button" and a.get("data-record-for")}
        self.assertEqual(labels["HOTKEY"], "Change Dictate shortcut")
        self.assertEqual(labels["AI_HOTKEY"], "Change Ask AI shortcut")
        self.assertEqual(labels["LIVE_HOTKEY"], "Change Live shortcut")
        self.assertTrue(all(labels.values()), labels)

    def test_the_prompt_has_one_visible_label_and_no_duplicate_region_name(self):
        area = self.by_id("SYSTEM_PROMPT")
        self.assertEqual(area.get("aria-labelledby"), "prompt_label")
        self.assertRegex(self.page, r'<label[^>]*id="prompt_label"[^>]*>Instructions</label>')
        self.assertEqual(self.page.count('aria-label="Prompt editor"'), 1)

    def test_status_and_recorder_have_live_regions(self):
        self.assertEqual(self.by_id("sub_stage").get("role"), "status")
        self.assertEqual(self.by_id("sub_live").get("role"), "status")
        self.assertEqual(self.by_id("hotkey_live").get("role"), "status")

    def test_the_answer_limit_is_the_longest_answer_everywhere(self):
        self.assertIn(">Longest answer</label>", self.page)
        self.assertNotIn("Maximum output tokens", self.page)
        self.assertIn("Leave at 0 to use the provider’s limit.", self.page)

    def test_the_status_card_is_a_button_to_home(self):
        card = self.by_id("run_card")
        self.assertEqual([t for t, a in self.tags if a.get("id") == "run_card"], ["button"])
        self.assertIn("showView('overview')", card.get("onclick", ""))

    def test_the_polish_nav_item_can_carry_a_warning_ring(self):
        self.by_id("nav_dot_polish")


class TestControlBordersAreVisible(unittest.TestCase):
    """WCAG 1.4.11: the edge of a control needs 3:1 against what it sits on."""

    def test_the_control_border_reaches_three_to_one_on_every_surface(self):
        match = re.search(r"--border-ctl:\s*color-mix\(in srgb, var\(--text\) (\d+)%, transparent\)", TEMPLATE)
        self.assertIsNotNone(match)
        share = int(match.group(1)) / 100
        for hue, k in ((165, 1.0), (232, 1.0), (318, 0.95), (32, 1.0), (230, 0.12)):
            tokens = page_tokens(hue, k)
            ground = surfaces(tokens)
            for name in ("canvas", "glass", "well", "float"):
                ring = over(tokens["text"][0], share, ground[name])
                self.assertGreaterEqual(contrast(ring, ground[name]), 3.0, (hue, k, name))


class TestRefusedSave(unittest.TestCase):
    def save(self, fields, merge_env=None):
        import http.client
        import os
        import tempfile
        import threading
        import urllib.parse
        from http.server import ThreadingHTTPServer
        from unittest import mock

        import setup_web

        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            with mock.patch.object(setup_web, "ENV_PATH", env_path), \
                    mock.patch.object(setup_web, "merge_env", merge_env or setup_web.merge_env), \
                    mock.patch.object(setup_web, "restart_odicto") as restart:
                server = ThreadingHTTPServer(("127.0.0.1", 0), setup_web._Handler)
                server.odicto_token = "tok"
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
                    conn.request("POST", "/save", urllib.parse.urlencode(fields).encode(), {
                        "Host": "127.0.0.1:%d" % server.server_address[1], "X-Odicto-Token": "tok",
                        "Content-Type": "application/x-www-form-urlencoded"})
                    body = conn.getresponse().read().decode("utf-8")
                    conn.close()
                finally:
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=5)
                restart.assert_not_called()
        return body

    def test_a_bad_limit_is_refused_in_the_words_the_page_uses(self):
        body = self.save({"LLM_MAX_TOKENS": "-5"})
        self.assertIn("Enter zero or a positive whole number for the longest answer.", body)
        self.assertNotIn("maximum output tokens", body)

    def test_a_save_that_cannot_write_the_file_says_so(self):
        def busy(updates):
            raise TimeoutError("the settings file is in use")

        self.assertIn("Not saved (the settings file is in use). Try again.", self.save({"HUD_SIZE": "1x"}, merge_env=busy))


if __name__ == "__main__":
    unittest.main()
