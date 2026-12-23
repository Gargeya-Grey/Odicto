"""Home says what is wrong and has the button that fixes it (bugs 53 and 62).

The page's own markup and script run in Node (tests/page_fakes.py). No browser, server or Odicto.
"""

from __future__ import annotations

import json
import shutil
import unittest
from datetime import datetime

from tests.page_fakes import AMERICAN, CHOSEN, OFF, READY, models, needs_node, use_page
from tests.test_setup_structure import functions, run_node, view

HERO = """
function hero() {
  var start = el('start_button');
  return { title: text('#hero_title'), sub: text('#hero_sub'), main: shows(start) ? text(start) : null, restart: shows(el('restart_button')) };
}
function lit() { return [].map.call(document.querySelectorAll('.cap.lit'), function (cap) { return cap.getAttribute('data-place'); }); }
function become(more) { ANSWERS['/status'] = Object.assign({}, ANSWERS['/status'], more); pollStatus(); return wait(0); }
"""


def home(steps: str, status=None, **page):
    return use_page(HERO + steps, status=status, **page)


def crashed(*when) -> float:
    return datetime(*when).timestamp()


class TestHomeMarkup(unittest.TestCase):
    def test_what_needs_the_person_stands_first(self):
        # Below the hero a notice was outside the first screen of a small window, and nobody saw it.
        page = view("overview")
        self.assertLess(page.index('id="home_notices"'), page.index('id="hero"'))
        self.assertLess(page.index('id="hero"'), page.index('id="permission_guide"'))
        self.assertLess(page.index('id="permission_guide"'), page.index('id="try_dictation"'))
        self.assertIn('id="restart_button"', page)


@needs_node
class TestHomeStates(unittest.TestCase):
    def test_stopped_offers_start_and_nothing_else(self):
        self.assertEqual(home("out = [hero(), lit()];", OFF), [
            {"title": "Odicto is off.", "sub": "Start it, then talk in any app.", "main": "Start Odicto", "restart": False}, []])

    def test_a_crash_is_said_with_its_time(self):
        first = home("out = hero();", {**OFF, "crashed_at": crashed(2026, 12, 22, 9, 3)})
        self.assertEqual(first, {"title": "Odicto stopped by itself at 09:03.", "sub": "Start it again.",
                                 "main": "Start Odicto", "restart": False})
        self.assertEqual(home("out = hero().title;", {**OFF, "crashed_at": crashed(2020, 1, 5, 9, 7)}),
                         "Odicto stopped by itself at 09:07 on 5 January.")

    def test_an_odicto_that_came_back_after_a_crash_says_so_in_a_row(self):
        out = home("out = [hero().title, [].map.call(el('home_notices').children, text)];", {
            **READY, "crashed_at": crashed(2026, 12, 22, 9, 3), "notices": [{"code": "ai", "message": "AI is off.", "view": ""}]})
        self.assertEqual(out, ["Press Ctrl ` and speak.",
                               ["Odicto stopped by itself at 09:03 and started again.", "AI is off."]])

    def test_a_shortcut_that_does_not_work_leads_to_other_keys(self):
        out = home("out = [hero()]; await press('#start_button'); out.push(text('#sheet_title'), CALLS.filter(function (c) { return c[0] === '/start'; }));", {
            **OFF, "running": True, "waiting_for": "hotkeys", "waiting_detail": "Another app already uses Ctrl+`."})
        self.assertEqual(out, [{"title": "These keys do not work.", "main": "Choose other keys", "restart": True,
                                "sub": "Another app already uses Ctrl+`. Odicto keeps trying."},
                               "Which keys start Odicto?", []])

    def test_a_missing_microphone_leads_to_the_list_of_microphones(self):
        out = home("out = [hero()]; await press('#start_button'); out.push(CURRENT_VIEW, document.activeElement.closest('.cselect').contains(el('AUDIO_INPUT_DEVICE')));",
                   {**OFF, "running": True, "waiting_for": "mic"})
        self.assertEqual(out, [{"title": "Odicto finds no microphone.", "sub": "Connect one, or choose another.",
                                "main": "Choose a microphone", "restart": True}, "speech", True])

    def test_ready_says_which_keys_and_lights_them(self):
        twice = home("out = [hero(), lit(), shows(el('try_dictation'))];", READY)
        self.assertEqual(twice, [{"title": "Press Ctrl ` and speak.", "main": None, "restart": True,
                                  "sub": "Press them again when you are done. Your words appear where your cursor is."},
                                 ["Backquote", "ControlLeft"], True])
        held = home("out = [hero(), lit()];", READY, env={**CHOSEN, "HOTKEY": "ctrl+cmd", "HOTKEY_TOGGLE": "false"})
        self.assertEqual((held[0]["title"], held[0]["sub"]),
                         ("Hold Ctrl Win and speak.", "Let go when you are done. Your words appear where your cursor is."))
        self.assertEqual(sorted(held[1]), ["ControlLeft", "MetaLeft"])

    def test_only_an_odicto_that_listens_says_that_this_page_can_be_closed(self):
        waiting = {**OFF, "running": True, "waiting_for": "mic"}
        for status, told in ((OFF, ""), (waiting, ""), ({**OFF, "running": True}, ""),
                             (READY, "Odicto is on and listens on USB Microphone. You can close this page."),
                             ({**READY, "admin": True}, "Odicto is on and listens on USB Microphone. You can close this page. It also works in admin windows.")):
            with self.subTest(status):
                self.assertEqual(home("out = text('#hero_foot');", status), told)

    def test_an_edit_that_waits_for_save_does_not_change_the_keys_on_home(self):
        out = home("el('HOTKEY').value = 'ctrl+space'; markDirty(); pollStatus(); await wait(0); out = [hero().title, lit()];", READY)
        self.assertEqual(out, ["Press Ctrl ` and speak.", ["Backquote", "ControlLeft"]])

    def test_keys_that_this_keyboard_does_not_have_are_said_and_nobody_is_asked_to_press_them(self):
        german = {**AMERICAN, "Backquote": "^", "Equal": "\u00b4", "BracketLeft": "\u00fc"}
        out = home("out = [hero(), lit(), shows(el('try_dictation'))]; await press('#start_button'); out.push([].map.call(document.querySelectorAll('.pick-name'), text));",
                   READY, layout=german)
        self.assertEqual(out[:3], [{"title": "Choose your keys.", "main": "Choose other keys", "restart": True,
                                    "sub": "Odicto waits for Ctrl + `, and your keyboard has no ` key of its own."}, [], False])
        self.assertEqual(out[3], ["CtrlWin", "CtrlSpace"])

    def test_a_browser_that_does_not_tell_the_keyboard_is_no_reason_to_doubt_the_keys(self):
        self.assertEqual(home("out = hero().title;", READY, layout=None), "Press Ctrl ` and speak.")

    def test_the_place_of_a_key_is_said_only_when_the_keyboard_has_it_there(self):
        without = {place: sign for place, sign in AMERICAN.items() if sign != "`"}
        top, shift, unknown = "The ` key is at the top left, beside 1.", "The ` key is beside the left Shift key.", "Hold Ctrl and press `."
        for name, layout, language, said in (
                ("American", AMERICAN, "en-US", top), ("a European Mac", {**without, "Backquote": "\u00a7", "IntlBackslash": "`"}, "en-GB", shift),
                ("a key elsewhere", {**without, "Backquote": "^", "BracketRight": "`"}, "en-US", unknown),
                ("a browser that does not tell, with a language of American keyboards", None, "hi-IN", top),
                ("a browser that does not tell, with another", None, "de-DE", unknown)):
            with self.subTest(name):
                self.assertIn(said, home("await press('#word_keys'); out = [].map.call(document.querySelectorAll('.pick-text'), text);",
                                         READY, layout=layout, language=language))

    def test_live_stands_on_home_only_when_what_it_hears_with_is_there(self):
        for downloaded, shown in ((["cohere-nano"], True), ([], False)):
            for settings in ({"STT_PROVIDER": "cohere"}, {"STT_PROVIDER": "whisper", "LIVE_STT_PROVIDER": "cohere"}):
                with self.subTest(downloaded=downloaded, settings=settings):
                    self.assertEqual(use_page("await wait(0); out = shows(el('howto_live_card'));", env={**CHOSEN, **settings}, status=READY,
                                              answers={"/local-models": models(*downloaded)}), shown)

    def test_while_odicto_runs_there_is_no_main_button_only_restart(self):
        out = home("""
out = [[hero().title, hero().main, hero().restart]];
await become({ ready: false }); out.push([hero().title, hero().main, hero().restart]);
await become({ waiting_for: 'speech-download' }); out.push([hero().title, hero().main, hero().restart]);""", READY)
        self.assertEqual(out, [["Press Ctrl ` and speak.", None, True], ["Odicto is starting.", None, True],
                               ["Odicto learns to listen.", None, True]])

    def test_the_same_state_again_changes_nothing_on_the_page(self):
        notice = {"code": "ai", "message": "AI is off.", "view": "ai"}
        for status in (OFF, READY, {**OFF, "running": True, "waiting_for": "hotkeys", "waiting_detail": "Another app already uses F7."},
                       {**READY, "notices": [notice]}):
            self.assertEqual(home("var before = changed(); await become({}); await wait(20000); out = changed() - before;", status), 0)


@needs_node
class TestHomeNotices(unittest.TestCase):
    def test_each_notice_has_its_sentence_and_the_button_of_its_page(self):
        out = home("""
var found = el('home_notices').querySelectorAll('button');
out = [shows(el('home_notices')), [].map.call(el('home_notices').children, text), [].map.call(found, function (b) { return b.type; })];
await press(found[0]); out.push(CURRENT_VIEW);""", {**READY, "notices": [
            {"code": "gpu", "message": "The graphics card is not used.", "view": "speech"},
            {"code": "other", "message": "Just so you know.", "view": ""}]})
        self.assertEqual(out, [True, ["The graphics card is not used. Open Speech", "Just so you know."], ["button"], "speech"])

    def test_a_missing_key_opens_the_questions_about_the_ai(self):
        out = home("out = [text('#home_notices')]; await press('#home_notices button'); out.push(shows(el('sheet')), CURRENT_VIEW);", {
            **READY, "notices": [{"code": "ai_key", "message": "AI answers are off until you add your Groq key.", "view": "connections"}]},
                   env={**CHOSEN, "LLM_PROVIDER": "groq"})
        self.assertEqual(out, ["AI answers are off until you add your Groq key. Connect the AI", True, "overview"])

    def test_the_rows_stay_the_same_nodes_until_the_notices_change(self):
        out = home("""
var row = el('home_notices').children[0]; await become({}); var same = el('home_notices').children[0] === row;
await become({ notices: [] }); out = [same, el('home_notices').children.length, el('home_notices').hidden];""",
                   {**READY, "notices": [{"code": "ai", "message": "AI is off.", "view": "ai"}]})
        self.assertEqual(out, [True, 0, True])


@needs_node
class TestHomeLeaf(unittest.TestCase):
    """Bug 60: the leaf on Home shows Odicto's state, not always Listening. What it draws, and when it moves, is in
    tests/test_leaf_preview.py."""

    LEAF = "LEAF.hero = { leaf: { state: 'check', turns: 0, to: function (s) { this.state = s; this.turns += 1; } } };"

    def test_the_leaf_and_its_spoken_text_say_the_state(self):
        out = home(self.LEAF + """
out = []; function leaf() { out.push([LEAF_WORDS[LEAF.hero.leaf.state], el('hero_leaf').getAttribute('aria-label')]); }
await become({ running: true }); leaf(); await become({ waiting_for: 'mic' }); leaf(); await become({ waiting_for: '', ready: true, state: 'IDLE' }); leaf();
await become({ state: 'RECORDING' }); leaf(); await become({ state: 'PROCESSING' }); leaf(); await become({ running: false, ready: false, state: '' }); leaf();""", OFF)
        self.assertEqual(out, [
            ["Starting", "The Odicto leaf: starting"], ["Waiting", "The Odicto leaf: waiting"],
            ["Ready", "The Odicto leaf: ready"], ["Listening", "The Odicto leaf: listening"],
            ["Transcribing", "The Odicto leaf: transcribing"], ["Off", "The Odicto leaf: off"]])

    def test_the_same_state_again_does_not_restart_the_leaf(self):
        out = home(self.LEAF + "await become({ state: 'RECORDING' }); await become({}); await wait(9000); out = LEAF.hero.leaf.turns;", READY)
        self.assertEqual(out, 1)


@needs_node
class TestHomeStart(unittest.TestCase):
    """A press on Start answers at once, and ends where the person can try it."""

    START = """
var go; ANSWERS['/start'] = function () { return new Promise(function (answer) { go = answer; }); };
function starts() { return CALLS.filter(function (call) { return call[0] === '/start'; }).length; }
"""

    def test_it_says_at_once_that_it_starts_and_asks_only_once(self):
        out = home(self.START + "await press('#start_button'); out = [hero(), focused()]; el('start_button').click(); await wait(0); out.push(starts());", OFF)
        self.assertEqual(out, [{"title": "Odicto is starting.", "sub": "This takes a moment.", "main": "Starting\u2026", "restart": False},
                               "start_button", 1])

    def test_when_it_is_ready_the_caret_stands_where_the_person_can_try_it(self):
        out = home(self.START + """
await press('#start_button'); go({ ok: true, message: 'Odicto started.' }); await become(%s);
out = [hero().title, focused()]; await press('#dictation_sample'); el('restart_button').focus(); await become({}); out.push(focused());""" % json.dumps(READY), OFF)
        self.assertEqual(out, ["Press Ctrl ` and speak.", "dictation_sample", "restart_button"])

    def test_the_caret_stays_with_a_person_who_went_on(self):
        out = home(self.START + """
await press('#start_button'); showView('system', true); await wait(0); var there = focused();
go({ ok: true, message: 'Odicto started.' }); await become(%s); out = [there === focused(), CURRENT_VIEW];""" % json.dumps(READY), OFF)
        self.assertEqual(out, [True, "system"])

    def test_a_start_that_fails_gives_its_reason_and_the_button_back(self):
        out = home(self.START + "await press('#start_button'); go({ ok: false, message: 'Odicto did not start. The disk is full.' }); await wait(0); out = [hero(), text('#setup_result')];", OFF)
        self.assertEqual(out, [{"title": "Odicto is off.", "sub": "Start it, then talk in any app.", "main": "Start Odicto", "restart": False},
                               "Odicto did not start. The disk is full."])


@needs_node
class TestHomeRestart(unittest.TestCase):
    def test_one_restart_at_a_time_and_home_says_it_is_restarting(self):
        out = home("""
var go; ANSWERS['/restart'] = function () { return new Promise(function (answer) { go = answer; }); };
await press('#restart_button'); restartOdicto(); await become(%s);   // the owner is gone for a moment
out = [hero(), text('#restart_button'), focused(), CALLS.filter(function (c) { return c[0] === '/restart'; }).length];
go({ ok: true, message: 'Odicto restarted.' }); await wait(0); out.push(text('#restart_button'), text('#toast_region'));""" % json.dumps(
            {"running": False, "ready": False}), READY)
        self.assertEqual(out, [{"title": "Odicto is restarting.", "sub": "This takes a moment.", "main": None, "restart": True},
                               "Restarting\u2026", "restart_button", 1, "", "Odicto restarted."])

    def test_a_restart_that_fails_is_an_error_that_stays(self):
        out = home("ANSWERS['/restart'] = { ok: false, message: 'Odicto did not restart. Try again.' }; await press('#restart_button'); await wait(60000); out = text('#toast_region p, #toast_region div');", READY)
        self.assertIn("Odicto did not restart. Try again.", out)


TOAST_FAKE = r"""
var TIMERS = [], CLOCK = 0;
function setTimeout(fn, ms) { TIMERS.push({ at: CLOCK + ms, fn: fn, on: true }); return TIMERS.length; }
function clearTimeout(id) { if (id && TIMERS[id - 1]) TIMERS[id - 1].on = false; }
function wait(ms) {
  var end = CLOCK + ms;
  for (;;) {
    var due = TIMERS.filter(function (t) { return t.on && t.at <= end; }).sort(function (a, b) { return a.at - b.at; })[0];
    if (!due) break;
    due.on = false; CLOCK = due.at; due.fn();
  }
  CLOCK = end;
}
function Node_(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = ''; this._text = ''; this.listeners = {}; this.parentNode = null; }
Node_.prototype.appendChild = function (c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.children.push(c); return c; };
Node_.prototype.removeChild = function (c) { this.children.splice(this.children.indexOf(c), 1); c.parentNode = null; return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
Node_.prototype.addEventListener = function (type, fn) { this.listeners[type] = fn; };
Node_.prototype.contains = function (n) { return n === this || this.children.some(function (c) { return c.contains(n); }); };
Node_.prototype.focus = function () { document.activeElement = this; };
Object.defineProperty(Node_.prototype, 'classList', { get: function () {
  var node = this;
  function all() { return node.className.split(' ').filter(Boolean); }
  return { contains: function (c) { return all().indexOf(c) >= 0; }, add: function (c) { if (all().indexOf(c) < 0) node.className = all().concat(c).join(' '); } };
} });
Object.defineProperty(Node_.prototype, 'textContent', {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(''); },
  set: function (v) { this._text = String(v); this.children = []; }
});
var document = { createElement: function (t) { return new Node_(t); }, activeElement: null };
var region = new Node_('div');
function el(id) { return id === 'toast_region' ? region : null; }
var CURRENT_VIEW = 'overview';
function focusViewHeading(name) { document.activeElement = 'heading of ' + name; }
function shown() { return region.children.map(function (n) { return n.children[0].textContent; }); }
"""


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestMessages(unittest.TestCase):
    """Bug 63: an error stays until it is closed."""

    def run_toasts(self, steps: str):
        return run_node(TOAST_FAKE + functions("mk", "dismissLater", "closeToast", "settleToast", "toast",
                                               "closeNewestError") + steps + "\nconsole.log(JSON.stringify(out));")

    def test_an_error_stays_and_ok_leaves_after_seven_seconds(self):
        out = self.run_toasts("""
toast('err', 'Could not save.'); toast('ok', 'Saved.');
wait(6999); var early = shown(); wait(300); var late = shown(); wait(3600000);
var out = [early, late, shown()];""")
        self.assertEqual(out, [["Could not save.", "Saved."], ["Could not save."], ["Could not save."]])

    def test_an_error_is_an_alert_with_a_named_close_button(self):
        out = self.run_toasts("""
toast('err', 'Could not save.');
var node = region.children[0], close = node.children[1];
var out = { role: node.getAttribute('role'), tag: close.tag, type: close.type, name: close.getAttribute('aria-label') };
close.focus(); close.listeners.click(); wait(200); out.left = shown(); out.focus = document.activeElement;""")
        self.assertEqual(out, {"role": "alert", "tag": "button", "type": "button", "name": "Close message",
                               "left": [], "focus": "heading of overview"})

    def test_the_same_error_twice_gives_one_toast(self):
        out = self.run_toasts("""
toast('err', 'Could not save.'); toast('err', 'Another thing.'); toast('err', 'Could not save.');
var out = shown();""")
        self.assertEqual(out, ["Another thing.", "Could not save."])

    def test_escape_closes_the_newest_error_first(self):
        out = self.run_toasts("""
toast('err', 'First.'); toast('err', 'Second.'); toast('ok', 'Saved.');
closeNewestError(); wait(200); var one = shown(); closeNewestError(); wait(200);
var out = [one, shown()];""")
        self.assertEqual(out, [["First.", "Saved."], ["Saved."]])

    def test_ok_waits_while_the_pointer_or_the_focus_is_on_it(self):
        out = self.run_toasts("""
toast('ok', 'Saved.'); var node = region.children[0];
node.listeners.mouseenter(); wait(60000); var held = shown().length;
node.listeners.focusin(); node.listeners.mouseleave(); wait(60000); var focused = shown().length;
node.listeners.focusout(); wait(7300);
var out = [held, focused, shown().length, node.tabIndex];""")
        self.assertEqual(out, [1, 1, 0, 0])


@needs_node
class TestMoreYouCanDo(unittest.TestCase):
    """Below the first shortcut, Home says what else there is. It shows only what works now."""

    WITH_AI = {**CHOSEN, "LLM_PROVIDER": "groq", "GROQ_API_KEY": "gsk_x"}

    def shown(self, env: dict) -> list:
        return use_page("""
out = [].filter.call(el('view-overview').querySelectorAll('.recipe'), shows)
  .map(function (card) { return [[].map.call(card.querySelectorAll('kbd, button'), text).join('+'), text(card.querySelector('strong'))]; });""", env=env)

    def test_with_the_ai_and_an_engine_that_shows_words_early_every_key_is_there(self):
        self.assertEqual(self.shown({**self.WITH_AI, "STT_PROVIDER": "gemini", "GEMINI_API_KEY": "x"}), [
            ["F7", "See your words while you speak."], ["Ctrl+Shift+`", "Ask the AI."], ["F8", "Fix my text."],
            ["F9", "Bring my words back."], ["Esc", "Stop."], ["F6", "Go on with the AI."], ["F5", "Start again with the AI."],
            ["Open", "Write down a recording."]])

    def test_without_the_ai_its_keys_are_not_there_and_one_button_turns_it_on(self):
        self.assertEqual(self.shown(CHOSEN), [
            ["F9", "Bring my words back."], ["Esc", "Stop."], ["Turn on", "Let an AI help."], ["Open", "Write down a recording."]])

    def test_a_key_that_is_switched_off_is_not_there(self):
        self.assertEqual(self.shown({**self.WITH_AI, "POLISH_HOTKEY": "", "RECOVER_HOTKEY": "", "CANCEL_HOTKEY": "", "RESET_CONTEXT_HOTKEY": ""}), [
            ["Ctrl+Shift+`", "Ask the AI."], ["F6", "Go on with the AI."], ["Open", "Write down a recording."]])

    def test_words_while_you_speak_need_the_key_of_their_service(self):
        for env, there in (({"STT_PROVIDER": "gemini"}, False), ({"STT_PROVIDER": "whisper", "LIVE_STT_PROVIDER": "gemini", "GEMINI_API_KEY": "x"}, True),
                           ({"STT_PROVIDER": "groq", "GROQ_API_KEY": "x"}, False)):
            with self.subTest(env):
                self.assertEqual(["F7", "See your words while you speak."] in self.shown({**CHOSEN, **env}), there)

    def test_on_a_mac_it_says_how_to_reach_the_keys_from_f1_to_f12(self):
        off = {name: "" for name in ("RECOVER_HOTKEY", "RESET_CONTEXT_HOTKEY", "CTRL_KEEP_CONTEXT_KEYS", "LIVE_HOTKEY", "POLISH_HOTKEY")}
        for platform, env, said in (("MacIntel", CHOSEN, True), ("Win32", CHOSEN, False), ("MacIntel", {**CHOSEN, **off}, False)):
            with self.subTest(platform=platform, env=env):
                self.assertEqual(use_page("out = shows(el('fn_note')) ? text('#fn_note') : '';", env=env, platform=platform),
                                 "On a MacBook, hold Fn while you press a key from F1 to F12." if said else "")


if __name__ == "__main__":
    unittest.main()
