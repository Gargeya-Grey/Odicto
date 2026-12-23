"""No press loses the keyboard focus on the Setup page.

A browser takes the focus from a control that is hidden, taken out, drawn anew or `disabled`, and then nothing has it: the
next Tab starts at the top of the page and a screen reader falls silent. So a press leaves the focus where the person
goes on. The whole page runs in Node (page_fakes.py), and its fake browser takes the focus away in the same cases.
"""

from __future__ import annotations

import json
import unittest

from tests.page_fakes import OFF, READY, models, needs_node, use_page
from tests.test_setup_subtitles_use import engines

VIEWS = "overview settings speech controls ai polish prompt connections appearance updates system subtitles".split()
NEW = {"env": {}, "status": OFF}
IN_USE = {"status": READY, "page": {"managed": True, "sign_in": True, "admin": (True, False)},
          "env": {"WHISPER_MODEL_SIZE": "small", "LLM_PROVIDER": "groq", "GROQ_API_KEY": "k", "GEMINI_API_KEY": "k",
                  "GEMINI_TRANSCRIBE_LANGUAGE": "English, Hindi", "PERSONAL_VOCABULARY": "Odicto, Tamil"}}
ANSWERS = {"/subtitles/engines": engines(GROQ_API_KEY="k"), "/local-models": models("small"), "/shortcuts/check": {"refusals": {}},
           "/updates": {"ok": True, "state": "current", "available": False, "current": "9.9.9", "latest": "9.9.9", "message": "Up to date."},
           "/start": {"ok": True}, "/restart": {"ok": True}, "/test": {"ok": True, "message": "This key works."}, "/reset": {"ok": False, "message": "No."},
           "/autostart": {"ok": True, "on": True}, "/admin-mode": {"ok": True}, "/page-scheme": {"ok": True}, "/pull-ollama": {"ok": True},
           "/pull-status": {"running": False, "done": True, "exit_code": 0, "log": ""}, "/local-models/download": {"ok": True, "job": {}},
           "/local-models/delete": {"ok": True}}
# Press every control of a view one after the other. Save is no part of it: a good Save loads the page again.
WALK = """
var lost = [], pressed = 0;
var open = async function () {
  showView(%s, true); await wait(0);
  document.querySelectorAll('.view.active details').forEach(function (part) { part.open = true; });
  await wait(0);
};
await open();
var all = [].filter.call(document.querySelectorAll('button, summary, input[type="checkbox"], input[type="radio"], a[href^="#"]'), function (node) {
  return shows(node) && !node.disabled && %s; });
for (var node of all) {
  if (!shows(node) || node.disabled) continue;
  await press(node); pressed++;
  var at = focused();
  await wait(1500);
  if (at === 'body' || focused() === 'body') lost.push(node.id || node.getAttribute('aria-label') || text(node));
  await key('Escape'); await open();
}
out = [lost, pressed];
"""


@needs_node
class TestNoPressLosesTheFocus(unittest.TestCase):
    def test_every_control_of_every_page(self):
        pressed = 0
        for person, opened in (("new", NEW), ("in use", IN_USE)):
            for place in VIEWS + ["the frame of the page"]:
                with self.subTest(person=person, place=place):
                    frame = place not in VIEWS
                    steps = WALK % (json.dumps("overview" if frame else place), "!node.closest('.view')" if frame else "node.closest('.view.active')")
                    lost, count = use_page(steps, answers=ANSWERS, **opened)
                    self.assertEqual(lost, [])
                    pressed += count
        self.assertGreater(pressed, 200)  # so that a page that shows nothing does not pass

    def test_a_choice_in_a_list_gives_the_focus_back_to_its_button(self):
        shown = use_page("""
showView('subtitles'); el('sub_engine_details').open = true; await wait(0); out = [];
var list = el('sub_language').closest('.cselect').querySelector('.cselect-trigger');
var said = function () { out.push([document.activeElement === list, list.getAttribute('aria-expanded'), el('sub_language').value]); };
await press(list); await press([].filter.call(document.querySelectorAll('.cselect-option'), function (option) { return shows(option) && text(option) === 'German'; })[0]); said();
await press(list); await write('input[aria-label="Search options"]', 'hin'); await key('Enter'); said();
await press(list); await key('Escape'); said();""", answers=ANSWERS)
        self.assertEqual(shown, [[True, "false", "de"], [True, "false", "hi"], [True, "false", "hi"]])

    def test_a_choice_that_opens_a_field_puts_the_caret_into_it(self):
        shown = use_page("""
showView('ai'); await wait(0); out = [];
for (var id of ['groq_model_select', 'meta_model_select']) {
  if (!el(id)) continue;
  var list = el(id).closest('.cselect').querySelector('.cselect-trigger');
  if (!shows(list)) continue;
  await press(list); await press([].filter.call(document.querySelectorAll('.cselect-option'), function (option) { return shows(option) && /^Custom/.test(text(option)); })[0]);
  out.push(focused());
}""", answers=ANSWERS, **{**IN_USE, "env": {**IN_USE["env"], "LLM_PROVIDER": "meta", "META_API_KEY": "k"}})
        self.assertEqual(shown, ["meta_model_custom"])

    def test_the_large_prompt_editor_gives_the_focus_back(self):
        shown = use_page("""
showView('prompt'); await wait(0); out = [];
for (var close of [() => press('#prompt_overlay_close'), () => key('Escape')]) {
  await press('#prompt_expand'); out.push(focused());
  await close(); out.push(focused());
}""")
        self.assertEqual(shown, ["SYSTEM_PROMPT", "prompt_expand"] * 2)


@needs_node
class TestAControlThatWorks(unittest.TestCase):
    """It is off for a second press, says so to a screen reader, and keeps the focus. `disabled` would lose it."""

    def test_it_takes_no_second_press_until_the_answer_is_there(self):
        shown = use_page("""
showView('updates'); await wait(0); out = [];
var button = el('check_updates'), said = function () { out.push([focused(), button.getAttribute('aria-disabled'), CALLS.filter(function (call) { return call[0] === '/updates'; }).length]); };
CALLS.length = 0; await press(button); said(); await press(button); await key('Enter'); said(); await wait(900); said(); await press(button); said();""",
                         answers={**ANSWERS, "/updates": {**ANSWERS["/updates"], "$after": 800}}, **IN_USE)
        self.assertEqual(shown, [["check_updates", "true", 1], ["check_updates", "true", 1], ["check_updates", None, 1], ["check_updates", "true", 2]])

    def test_a_switch_that_works_does_not_turn_back(self):
        shown = use_page("""
showView('system'); await wait(0); var box = el('admin_toggle');
await press(box); out = [[box.checked, focused(), box.getAttribute('aria-disabled')]];
await press(box); out.push([box.checked, focused(), CALLS.filter(function (call) { return call[0] === '/admin-mode'; }).length]);""",
                         answers={**ANSWERS, "/admin-mode": {"ok": True, "$after": 800}}, **IN_USE)
        self.assertEqual(shown, [[True, "admin_toggle", "true"], [True, "admin_toggle", 1]])


@needs_node
class TestAListThatIsDrawnAnew(unittest.TestCase):
    OPEN = "showView('speech'); el('lm_details').open = true; await wait(0); var rows = function () { return [].slice.call(el('lm_list').children); };"

    def job(self, name: str, done: float) -> dict:
        return models("small", job={"state": "downloading", "model": name, "bytes": done, "total": 145e6})

    def test_a_download_moves_only_its_numbers(self):
        # A list that is drawn anew every second swallows a click whose press and release fall on two different rows.
        shown = use_page(self.OPEN + """
var before = rows(), says = function () { return text(el('lm_list').querySelector('[role="progressbar"]').nextElementSibling); };
out = [says()]; await wait(1000); out.push(says(), rows().every(function (row, at) { return row === before[at]; }));""",
                         answers={**ANSWERS, "/local-models": [self.job("base", 30e6), self.job("base", 60e6)]})
        self.assertEqual(shown[0].split(".")[0], "30 MB of about 145 MB")
        self.assertEqual((shown[1].split(".")[0], shown[2]), ("60 MB of about 145 MB", True))

    def test_the_focus_stays_in_its_place_of_the_row(self):
        # The server of this test: a download runs until it is cancelled or the test ends it.
        server = """
var LISTED = ANSWERS['/local-models'], RUNNING = {};
ANSWERS['/local-models'] = function () { return Object.assign({}, LISTED, { job: RUNNING }); };
ANSWERS['/local-models/download'] = function (asked) { RUNNING = { state: 'downloading', model: asked.model, bytes: 0, total: 145e6 }; return { ok: true }; };
ANSWERS['/local-models/cancel'] = function () { RUNNING = {}; return { ok: true }; };"""
        shown = use_page(self.OPEN + """
var at = function () { return document.activeElement.getAttribute('aria-label') || text(document.activeElement); }, button = function (name) {
  return [].filter.call(el('lm_list').querySelectorAll('button'), function (one) { return one.getAttribute('aria-label') === name; })[0]; };
await press(button('Download Standard, 145 MB')); out = [at()];
await press(button('Cancel the download of Standard')); out.push(at());
await press(button('Delete Higher')); out.push(at()); await press(button('Keep Higher')); out.push(at());
await press(button('Download Standard, 145 MB')); await press(button('Delete Higher')); button('Delete Higher, frees 484 MB').focus();
RUNNING = {}; await wait(1100); out.push(rows().every(function (row) { return !row.querySelector('[role="progressbar"]'); }), at());
out.push(CALLS.filter(function (call) { return call[0] === '/local-models/cancel'; }).map(function (call) { return call[1]; }));""",
                         answers=ANSWERS, answers_code=server)
        self.assertEqual(shown, ["Cancel the download of Standard", "Download Standard, 145 MB", "Keep Higher", "Delete Higher",
                                 True, "Delete Higher, frees 484 MB", [{"model": "base"}]])


if __name__ == "__main__":
    unittest.main()
