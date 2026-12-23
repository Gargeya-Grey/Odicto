"""Setup page truth and accessibility: the unsaved bar, the drop-zone line, key names, accessible names.

The logic runs in Node with the page's own functions; the markup checks read the rendered page.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from dotenv import dotenv_values

import config
import setup_web
import shortcuts
from tests.page_fakes import CHOSEN, models, needs_node, use_page
from tests.test_equivalence import _render_page
from tests.test_polish_upgrade import private_config
from tests.test_setup_structure import SCRIPT, TEMPLATE, functions, run_node
from tests.test_shortcuts import SetupServer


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
  { name: 'OPENROUTER_REASONING_EFFORT', type: 'hidden', value: 'high', getAttribute: function () { return null; } },
  { name: 'HUD_SHAPE', type: 'radio', checked: true, value: 'leaf', getAttribute: function () { return null; } },
  { name: 'HUD_SHAPE', type: 'radio', checked: false, value: 'drop', getAttribute: function () { return null; } },
  { name: 'HUD_SHAPE', type: 'radio', checked: false, value: 'slate', getAttribute: function () { return null; } }
];
var bar = { hidden: true };
function el(id) { return id === 'setupForm' ? { elements: fields } : (id === 'savebar' ? bar : null); }
""" + functions("formState", "formDiffers", "snapshotForm", "changedFields", "markDirty") + "\nvar DIRTY = false; var FORM_BASELINE = null; var RUN = { renewed: false };\n"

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
        self.assertIn("bar.hidden = !DIRTY || RUN.renewed;", SCRIPT)

    def test_what_a_loader_puts_in_a_field_is_no_edit(self):
        # The OpenRouter list arrives after the page has opened, or fails, and changes an effort that the model does not allow.
        for ok in ("true", "false"):
            for before, after, unsaved in (
                    ("", "", {}),
                    ("fields[6].value = 'max'; markDirty();", "", {"OPENROUTER_REASONING_EFFORT": "none"}),
                    ("fields[6].value = 'none'; snapshotForm(); fields[6].value = 'max'; markDirty();", "", {}),
                    # Unsaved work in another field stays, and Save sends only that.
                    ("fields[0].value = '9'; markDirty();", "", {"LLM_MAX_TOKENS": "9"}),
                    ("fields[0].value = '9'; markDirty();", "fields[0].value = '0'; markDirty();", {}),
                    # A shortcut is empty while a new one is being recorded.
                    ("fields[1].value = '';", "fields[1].value = 'forest'; markDirty();", {})):
                with self.subTest(ok=ok, before=before, after=after):
                    self.assertEqual(run_node(self.HARNESS + functions("withoutEdit", "loadOpenrouterCatalog") + """
var MODEL_CATALOGS = {}, OPENROUTER_REASONING;
function openrouterFreeCount() {}
function initModelSelects() {}
function refreshPolishModels() {}
function initEffortSelects() {}
function filterOpenrouterEffort() { fields[6].value = 'none'; }
function fetch() { return Promise.resolve({ ok: %s, json: function () { return { ok: true }; } }); }
snapshotForm();
%s
loadOpenrouterCatalog();
setTimeout(function () { %s console.log(JSON.stringify([changedFields(), DIRTY])); }, 0);""" % (ok, before, after)),
                                     [unsaved, bool(unsaved)])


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
        for engine in ("null", "{ready: false, kind: 'cloud', provider: 'Groq'}"):
            self.assertEqual(self.hint(engine, "false"), "First choose below how Odicto listens.")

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
        self.assertIn('for="LLM_MAX_TOKENS">Longest answer <span class="hint">· in tokens, about three quarters of a word each</span></label>', self.page)
        self.assertNotIn("Maximum output tokens", self.page)
        self.assertIn("0 leaves it to the service.", self.page)

    def test_the_status_card_is_a_button_to_home(self):
        card = self.by_id("run_card")
        self.assertEqual([t for t, a in self.tags if a.get("id") == "run_card"], ["button"])
        self.assertIn("showView('overview')", card.get("onclick", ""))

    def test_the_polish_nav_item_can_carry_a_warning_ring(self):
        self.by_id("nav_dot_polish")


def shown(page: str) -> dict:
    """What each named field of the form holds when the page opens."""
    values, select = {}, ""
    for tag, attrs in tags(page):
        if tag == "input" and attrs.get("name") and (attrs.get("type") != "radio" or "checked" in attrs):
            values[attrs["name"]] = attrs.get("value") or ""
        elif tag == "select":
            select = attrs.get("name") or ""
        elif tag == "option" and select and (select not in values or "selected" in attrs):
            values[select] = attrs.get("value") or ""
    return values


class TestThePageAndOdictoAgree(unittest.TestCase):
    """Save sends only what was changed on the page. That is safe while a field shows what Odicto uses, and while a
    Save leaves every setting that it does not get as Odicto uses it. Older files have other lines and other words."""

    FILES = (
        {"LLM_MODEL": "old/model"},  # one line for every AI service
        {"LLM_REASONING_EFFORT": "high"},
        {"LLM_MODEL": "old/model", "LLM_REASONING_EFFORT": "low", "GEMINI_MODEL": "own", "META_REASONING_EFFORT": "High"},
        {"LLM_REASONING_EFFORT": "high", "META_REASONING_EFFORT": "fast", "GEMINI_THINKING_LEVEL": "fast",
         "OPENROUTER_REASONING_EFFORT": "fast", "OPENROUTER_PROVIDER_SORT": "fast"},  # words that no list has
        {"LLM_REASONING_EFFORT": "fast", "OPENROUTER_PROVIDER_SORT": "Price"},
        {"LLM_MAX_TOKENS": "300", "GEMINI_MAX_OUTPUT_TOKENS": "200"},  # no line for the model at all
        {"STT_PROVIDER": "local", "LIVE_STT_PROVIDER": "google_api", "HOTKEY_TOGGLE": "on", "AI_CLIPBOARD_IMAGE": "yes"},
        {"LLM_REASONING_EFFORT": "xhigh"},  # a word that one service has and the line for every service does not
        {"HOTKEY_TOGGLE": "Y", "AI_CLIPBOARD_IMAGE": "enabled", "LOCAL_SPEECH_BACKUP": "On"},
        {"LLM_MAX_TOKENS": "many", "LLM_NUM_CTX": "100", "HUD_SIZE": "2x", "WHISPER_DEVICE": "CUDA"},
        {"HUD_WAVEFORM": "bars", "HUD_SHAPE": "Drop"},
        {"LLM_MAX_TOKENS": "-5", "LLM_NUM_CTX": "4k", "GEMINI_TRANSCRIBE_MODE": "Smart", "THEME_COLOR": "Pink"},
        {"AI_HOTKEY": "", "LIVE_HOTKEY": "", "RESET_CONTEXT_HOTKEY": "", "CTRL_KEEP_CONTEXT_KEYS": ""},  # off by hand
    )

    def files(self):
        for saved in self.FILES:
            for service in ("none", "ollama", "openrouter", "meta", "gemini", "groq", "google", "Meta-API"):
                yield {**saved, "LLM_PROVIDER": service}

    def odicto(self, saved: dict):
        with contextlib.redirect_stdout(io.StringIO()):
            return private_config({name: value or "" for name, value in saved.items()}).Config

    def used(self, saved: dict) -> list:
        config = self.odicto(saved)
        with contextlib.redirect_stdout(io.StringIO()):
            return [(row["label"], row["value"]) for row in config.explain()]

    def test_a_save_leaves_the_rest_as_odicto_uses_it(self):
        for saved in self.files():
            with self.subTest(saved), tempfile.TemporaryDirectory() as folder:
                file = Path(folder, ".env")
                file.write_text("".join(f"{name}={value}\n" for name, value in saved.items()), encoding="utf-8")
                with mock.patch.object(setup_web, "ENV_PATH", str(file)):
                    setup_web.merge_env({"THEME_COLOR": "ocean"})
                self.assertEqual(self.used(dotenv_values(file)), self.used({**saved, "THEME_COLOR": "ocean"}))

    def test_a_model_that_was_cleared_on_the_page_is_the_standard_one(self):
        for service, name in config.Config._MODEL_ATTR.items():
            with self.subTest(service), tempfile.TemporaryDirectory() as folder:
                file = Path(folder, ".env")
                file.write_text(f"LLM_PROVIDER={service}\nLLM_MODEL=old/model\n", encoding="utf-8")
                with mock.patch.object(setup_web, "ENV_PATH", str(file)):
                    setup_web.merge_env({name: ""})
                self.assertEqual(self.odicto(dotenv_values(file)).effective_llm_model(),
                                 self.odicto({"LLM_PROVIDER": service}).effective_llm_model())

    def test_a_field_shows_what_odicto_uses(self):
        for saved in self.files():
            with self.subTest(saved):
                config, page = self.odicto(saved), _render_page({"env": saved})
                fields = shown(page)
                standard = json.loads(re.search(r"var MODEL_DEFAULTS = (.*?);", page).group(1))
                service = config.LLM_PROVIDER
                blank_names_the_standard = {*config._MODEL_ATTR.values(), *config._REASONING_ATTR.values(),
                                            "OPENROUTER_PROVIDER_SORT"}
                without_effect = {"POLISH_DICTATION"}
                same = {name for name in fields if hasattr(config, name)} - blank_names_the_standard - without_effect
                self.assertLess(25, len(same))
                used = {name: getattr(config, name) for name in same}
                self.assertEqual({name: fields[name] for name in same},
                                 {name: str(value).lower() if isinstance(value, bool) else str(value)
                                  for name, value in used.items()})
                if service in config._MODEL_ATTR:  # an empty field names the standard model beside it
                    self.assertEqual(fields[config._MODEL_ATTR[service]] or standard[service], config.effective_llm_model())
                if service in config._REASONING_ATTR:
                    name = config._REASONING_ATTR[service]
                    self.assertEqual(fields[name] or setup_web.ENV_DEFAULTS[name], config.effective_reasoning_effort())
                name = "OPENROUTER_PROVIDER_SORT"
                self.assertEqual(fields[name] or setup_web.ENV_DEFAULTS[name], config.openrouter_provider_sort())


class TestThePageAndOdictoKnowTheSameWords(unittest.TestCase):
    """The page's lists are typed by hand. A word that only one side knows would count as the default, unsaid."""

    def test_every_list_holds_the_words_of_odicto(self):
        lists, open_list = {}, ""
        for tag, attrs in tags(_render_page({"env": {}})):
            if tag in ("select", "datalist"):
                open_list = attrs["id"]
            elif tag == "option" and attrs.get("value"):
                lists.setdefault(open_list, set()).add(attrs["value"])
            elif "data-stt" in attrs:
                lists.setdefault("speech engine cards", set()).add(attrs["data-stt"])
            elif tag == "button" and "provider-card" in attrs.get("class", ""):
                lists.setdefault("AI service cards", set()).add(attrs["data-value"])
        speech, words = config.STT_PROVIDER_NAMES, config.AI_CHOICES
        for name, known in (("STT_PROVIDER", speech), ("LIVE_STT_PROVIDER", speech), ("speech engine cards", speech),
                            ("AI service cards", config.LLM_PROVIDER_NAMES),
                            ("meta_reasoning_select", words["META_REASONING_EFFORT"]),
                            ("gemini_thinking_select", words["GEMINI_THINKING_LEVEL"]),
                            ("openrouter_reasoning_select", words["OPENROUTER_REASONING_EFFORT"]),
                            ("openrouter_sort_select", words["OPENROUTER_PROVIDER_SORT"])):
            with self.subTest(name):
                self.assertEqual(lists[name], set(known))

    def test_the_lists_in_the_script_too(self):
        chosen_on_the_page = [name for name in shortcuts.FIELDS if name not in shortcuts.FIXED]
        for name, known in (("OPENROUTER_ALL_EFFORTS", list(config.AI_CHOICES["OPENROUTER_REASONING_EFFORT"])),
                            ("SHORTCUT_IDS", chosen_on_the_page)):
            with self.subTest(name):
                written = re.search(rf"^var {name} = (\[.*?\]);$", SCRIPT, re.M).group(1)
                self.assertEqual(json.loads(written.replace("'", '"')), known)


@needs_node
class TestALostAnswerProvesNothing(unittest.TestCase):
    """Setup can end after it did the work and before it answers. The page then says that it does not know."""

    UNKNOWN = "Setup did not answer. Reload the page to see whether this changed."
    MESSAGE, MODELS = "#toast_region .status span", "showView('speech'); el('lm_details').open = true; await wait(0); "
    REQUESTS = (
        ("/autostart", "showView('system'); await press('#sign_in_toggle');", MESSAGE, UNKNOWN),
        ("/admin-mode", "showView('system'); await press('#admin_toggle');", "#admin_note_text", UNKNOWN),
        ("/reset", "showView('system'); await press('#reset_button'); await press('#reset_confirm');", MESSAGE, UNKNOWN),
        ("/local-models/download", MODELS + """await press('[aria-label="Download Standard, 145 MB"]');""", MESSAGE, UNKNOWN),
        ("/local-models/delete", MODELS + """await press('[aria-label="Delete Higher"]');
           await press('[aria-label="Delete Higher, frees 484 MB"]');""", MESSAGE, UNKNOWN),
        ("/page-scheme", "showView('appearance'); await press('[data-scheme-choice=\"dark\"]');", MESSAGE,
         "This page changed, but Setup may not remember the choice."),
    )

    def test_every_request_that_changes_something(self):
        for route, steps, place, said in self.REQUESTS:
            with self.subTest(route):
                self.assertEqual(use_page(steps + """
await wait(0); out = [CALLS.filter(function (call) { return call[0] === '%s'; }).length, text('%s')];""" % (route, place),
                                          page={"managed": True, "admin": (True, False)}, answers={route: None, "/local-models": models("small")}),
                                 [1, said])


@needs_node
class TestTheOllamaDownloadEnds(unittest.TestCase):
    RUNS = {"running": True, "done": False, "exit_code": None, "log": "pulling 40%"}

    def after(self, *answers):
        """What the button and the line under it say a while after the press, and whether the button works again."""
        return use_page("""
            showView('ai', true); await press('#pull_button'); await wait(20000);
            out = [text('#pull_button'), el('pull_button').getAttribute('aria-disabled') === 'true', text('#pull_status')];
        """, env={"LLM_PROVIDER": "ollama"}, answers={"/pull-ollama": {"ok": True}, "/pull-status": list(answers)})

    def test_it_ends_when_setup_is_gone_or_was_started_again(self):
        fresh = {"running": False, "done": False, "exit_code": None, "log": ""}
        for name, last in (("Setup is gone", None), ("a new Setup knows of no download", fresh)):
            with self.subTest(name):
                self.assertEqual(self.after(self.RUNS, last), [
                    "Download again", False, "Setup lost sight of the download. Press Download again. What is on the disk already is used."])

    def test_short_silences_are_no_end(self):
        done = {"running": False, "done": True, "exit_code": 0, "log": ""}
        label, dead, says = self.after(self.RUNS, None, None, self.RUNS, None, None, done)
        self.assertEqual((label, dead), ("Download complete", False))
        self.assertIn("The model is ready", says)


@needs_node
class TestAConnectionTest(unittest.TestCase):
    def test_it_says_once_what_came_out_and_why_when_it_did_not_work(self):
        self.assertEqual(use_page("""
showView('ai'); await wait(0); out = [];
var test = async function (answer) {
  ANSWERS['/test'] = answer; await press('#test_button');
  out.push([text('#test_tag'), text('#status'), text('#toast_region'), el('test_button').getAttribute('aria-disabled')]);
};
await test({ ok: true, message: 'Connected successfully.' });
await test({ ok: false, message: 'This key does not work. Copy the whole key and paste it again.' });
await test(null);
await test({ ok: true, message: 'Connected successfully.', $after: 900 }); await wait(1000); out.push([text('#test_tag'), text('#status')]);""",
                                  env={"LLM_PROVIDER": "groq", "GROQ_API_KEY": "k", "WHISPER_MODEL_SIZE": "small"}),
                         [["Connected", "", "", None],
                          ["Failed", "This key does not work. Copy the whole key and paste it again.", "", None],
                          ["Failed", "Setup did not answer. Reload the page to see whether this changed.", "", None],
                          ["Testing", "", "", "true"], ["Connected", ""]])

    def test_a_service_that_takes_too_long(self):
        for service, name, way in (("groq", "Groq", "Check your internet connection, then try again."), ("ollama", "Ollama", "Open it on this computer, then try again.")):
            with self.subTest(service=service):
                self.assertEqual(use_page("showView('ai'); await wait(0); await press('#test_button'); await wait(31000); out = text('#status');",
                                          env={"LLM_PROVIDER": service, "GROQ_API_KEY": "k", "WHISPER_MODEL_SIZE": "small"},
                                          answers={"/test": {"ok": True, "message": "OK", "$after": 60000}}),
                                 f"{name} did not answer in 30 seconds. {way}")


@needs_node
class TestWhatThePageLeavesToThePerson(unittest.TestCase):
    def test_openrouter_is_asked_only_when_it_is_the_chosen_ai(self):
        asked = "var asked = function () { return CALLS.filter(function (call) { return call[0] === '/openrouter-models'; }).length; };"
        self.assertEqual(use_page(asked + """
out = [asked()];
showView('ai'); await press('.provider-card[data-value="openrouter"]'); out.push(asked());
await press('.provider-card[data-value="groq"]'); await press('.provider-card[data-value="openrouter"]'); out.push(asked());"""), [0, 1, 1])
        self.assertEqual(use_page(asked + "out = asked();", env={**CHOSEN, "LLM_PROVIDER": "openrouter", "OPENROUTER_API_KEY": "x"}), 1)

    def test_live_polish_and_bring_back_can_be_turned_off(self):
        self.assertEqual(use_page("""
showView('controls'); out = [];
for (const [name, row] of [['Live', 'live'], ['Polish', 'polish'], ['Bring back speech', 'recover']]) {
  await press('[aria-label="Turn off the ' + name + ' shortcut"]'); out.push(text('#keycaps_row_' + row));
}
out.push(changedFields());"""), ["Not set"] * 3 + [{"LIVE_HOTKEY": "", "POLISH_HOTKEY": "", "RECOVER_HOTKEY": ""}])


class TestRefusedSave(unittest.TestCase):
    """A Save or a Reset that answers no leaves both files as they were: the settings and the AI prompt."""

    def test_a_bad_limit_is_refused_in_the_words_the_page_uses(self):
        for name, values, needs in (
                ("LLM_MAX_TOKENS", ("-5", "2k"), "zero or a positive whole number for the longest answer"),
                ("LLM_NUM_CTX", ("8k", "100", "-1"), "a whole number of 256 or more for the context window")):
            for value in values:
                with self.subTest(f"{name}={value}"):
                    server = SetupServer(self)
                    answer = server.post("/save", {name: value})[1]
                    self.assertEqual((answer["saved"], answer["message"]), (False, f"Nothing was saved. Enter {needs}."))
                    server.restart.assert_not_called()

    def test_a_good_limit_is_saved(self):
        for name, value in (("LLM_MAX_TOKENS", "0"), ("LLM_MAX_TOKENS", " 2048 "), ("LLM_NUM_CTX", "256")):
            with self.subTest(f"{name}={value}"):
                server = SetupServer(self)
                self.assertIs(server.post("/save", {name: value})[1]["saved"], True)
                self.assertEqual(dotenv_values(server.env)[name], value.strip())

    def test_a_save_that_cannot_write_the_file_says_so(self):
        server = SetupServer(self)
        with mock.patch.object(setup_web, "merge_env", side_effect=TimeoutError("the settings file is in use")):
            answer = server.post("/save", {"HUD_SIZE": "1x"})[1]
        self.assertEqual((answer["saved"], answer["message"]), (
            False, "Not saved (the settings file is in use). Try again."))
        server.restart.assert_not_called()

    def test_a_settings_file_that_cannot_be_read_is_left_alone(self):
        for prompt in ({}, {"SYSTEM_PROMPT": "another prompt"}):
            with self.subTest(prompt=prompt):
                server = SetupServer(self, "HUD_SIZE=1.3x\n")
                with mock.patch.object(setup_web, "read_env_raw", side_effect=PermissionError(13, "Permission denied")):
                    self.assert_refused(server, "/save", {"LIVE_HOTKEY": "f7", **prompt}, None)

    def test_settings_that_cannot_be_written_leave_the_prompt(self):
        for prompt in (b"my own prompt\r\n\r\nwith a second line", None):
            for path, fields in (("/save", {"SYSTEM_PROMPT": "another prompt"}), ("/save", {"SYSTEM_PROMPT": ""}),
                                 ("/reset", {})):
                with self.subTest(prompt=prompt, path=path, fields=fields):
                    server = SetupServer(self, "HUD_SIZE=1.3x\n")
                    if prompt is not None:
                        server.prompt.write_bytes(prompt)
                    server.env.with_name(".env.tmp").mkdir()
                    self.assert_refused(server, path, fields, prompt)

    def test_a_prompt_that_cannot_be_changed_leaves_the_settings(self):
        for path, fields, in_the_way in (("/save", {"SYSTEM_PROMPT": "another prompt"}, "prompt.txt.tmp"),
                                         ("/save", {"SYSTEM_PROMPT": ""}, "prompt.txt"), ("/reset", {}, "prompt.txt")):
            with self.subTest(path=path, fields=fields):
                server = SetupServer(self, "HUD_SIZE=1.3x\n")
                server.env.with_name(in_the_way).mkdir()
                self.assert_refused(server, path, fields, None)

    def assert_refused(self, server, path, fields, prompt):
        answer = server.post(path, {**fields, "HUD_SIZE": "1.5x"} if fields else fields)[1]
        self.assertFalse(answer["saved" if path == "/save" else "ok"])
        self.assertRegex(answer["message"], r"^(Not saved|Nothing was reset) \([^/\\]+\)\. Try again\.$")
        self.assertEqual(server.env.read_text(encoding="utf-8"), "HUD_SIZE=1.3x\n")
        self.assertEqual(server.prompt.read_bytes() if server.prompt.is_file() else None, prompt)
        server.restart.assert_not_called()


if __name__ == "__main__":
    unittest.main()
