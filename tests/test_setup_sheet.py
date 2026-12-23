"""The questions that Setup asks: the first minute, the words of the letter on Home, and the way to a key.

A person who knows nothing about speech engines answers them, so each test is what such a person does, on the page's own
markup and script (tests/page_fakes.py). What Odicto itself decides (which engine runs, which keys it can use, which
language a word names) is asked of Odicto's own functions, so the page can never promise something else.
"""

from __future__ import annotations

import itertools
import json
import unittest
from unittest import mock

import config
import shortcuts
import spoken_languages
from tests.page_fakes import CHOSEN, OFF, READY, models, needs_node, use_page

SAVED = {"saved": True, "message": "Settings saved. Odicto is ready with the new settings.", "kind": "ok", "shortcuts": {}}
STEPS = """
function sheet() { return { open: shows(el('sheet')), title: text('#sheet_title'), step: text('#sheet_step'), says: text('#sheet_err'),
  yes: shows(el('sheet_yes')) ? text('#sheet_yes') : null, focus: focused() }; }
function cards() { return [].map.call(document.querySelectorAll('.pick-card'), text); }
function pick(words) {
  var card = [].filter.call(document.querySelectorAll('.pick-card'), function (one) { return text(one).indexOf(words) >= 0; })[0];
  card.click(); return wait(0);
}
function asked(path) { return CALLS.filter(function (call) { return call[0] === path; }).map(function (call) { return call[1]; }); }
var yes = '#sheet_yes';
"""


LOADS = {"state": "downloading", "model": "cohere-nano", "bytes": 10e6, "total": 722e6}
STARTED = {"/local-models/download": {"ok": True, "started": True, "job": LOADS}}


def sheet(steps: str, answers=None, **page):
    return use_page(STEPS + steps, answers={"/save": SAVED, "/test": {"ok": True, "message": "OK"}, **STARTED,
                                            "/local-models/cancel": {"ok": True, "job": {}}, **(answers or {})}, **page)


@needs_node
class TestTheFirstMinute(unittest.TestCase):
    """Nothing is chosen yet: two questions, then Odicto works."""

    def first(self, steps: str, answers=None, **page):
        return sheet("await press('#first_go');\n" + steps, answers, env={}, **page)

    def test_home_offers_the_two_questions_and_nothing_else(self):
        out = sheet("out = [text('#hero_title'), text('#hero_sub'), [].filter.call(el('hero').querySelectorAll('button'), shows).map(text), shows(el('try_dictation')), shows(document.querySelector('.letter'))];", env={})
        self.assertEqual(out, ["Talk instead of typing.", "Two questions, then you can start.", ["Get started", "Skip"], False, False])

    def test_skip_shows_home_and_it_is_not_asked_again(self):
        out = sheet("await press('#first_skip'); out = [text('#hero_title'), shows(document.querySelector('.letter')), focused() === 'body', localStorage.getItem(SKIPPED)];", env={})
        self.assertEqual(out, ["Odicto is off.", True, False, "1"])
        again = sheet("out = text('#hero_title');", env={}, local={"odicto.first-minute.skipped": "1"})
        self.assertEqual(again, "Odicto is off.")

    def test_a_person_who_has_chosen_before_never_sees_it(self):
        for env in (CHOSEN, {"GROQ_API_KEY": "gsk_x"}, {"STT_PROVIDER": "gemini"}, {"GEMINI_TRANSCRIBE_LANGUAGE": "Hindi"}):
            self.assertEqual(sheet("out = [text('#hero_title'), shows(el('first_minute'))];", env=env), ["Odicto is off.", False], env)

    def test_english_on_this_computer_from_the_first_click_to_the_first_words(self):
        out = self.first("""
out = [sheet(), SHEET.words.slice()];
await press(yes); out.push(sheet(), cards());
ANSWERS['/local-models'] = %s; await press(yes); out.push(sheet(), text('#sheet_download_text'), asked('/save'));
ANSWERS['/local-models'] = %s; await wait(1100); out.push(asked('/local-models/download'), asked('/save'), CALLS[CALLS.length - 1][0], sessionStorage.getItem('odicto_first_words'));
""" % (json.dumps(models(job={"state": "downloading", "model": "cohere-nano", "bytes": 361e6, "total": 722e6})), json.dumps(models("cohere-nano"))))
        self.assertEqual(out[0], {"open": True, "title": "Which languages do you speak?", "step": "Question 1 of 2", "says": "",
                                  "yes": "Next", "focus": "sheet_title"})
        self.assertEqual(out[1], ["English"])
        self.assertEqual(out[2], {"open": True, "title": "Where should Odicto listen?", "step": "Question 2 of 2", "says": "",
                                  "yes": "Download and use it", "focus": "sheet_title"})
        self.assertEqual([("Best for you" in card, card.split(" online")[0][:16]) for card in out[3]],
                         [(True, "On this computer"), (False, "Google Gemini,"), (False, "Groq,")])
        self.assertIn("Private and free. Your voice stays here. One download of 722 MB.", out[3][0])
        self.assertEqual(out[4], {"open": True, "title": "Odicto learns to listen", "step": "Last step", "says": "", "yes": None,
                                  "focus": "sheet_title"})
        self.assertEqual(out[5:7], ["361 MB of about 722 MB.", []])
        self.assertEqual(out[7:], [[{"model": "cohere-nano"}], [{"GEMINI_TRANSCRIBE_LANGUAGE": "English", "STT_PROVIDER": "cohere"}],
                                   "reload", "1"])

    def test_after_the_save_the_caret_waits_in_the_field_for_the_first_words(self):
        out = use_page("out = [text('#hero_title'), focused(), text('#toast_region')];", status=READY,
                       env={**CHOSEN, "GEMINI_TRANSCRIBE_LANGUAGE": "English"}, session={"odicto_first_words": "1"})
        self.assertEqual(out, ["Press Ctrl ` and speak.", "dictation_sample", ""])

    def test_the_first_own_words_are_noticed(self):
        out = use_page("""
el('sign_in_start').hidden = false; await press('#dictation_sample'); ANSWERS['/status'] = %s; await wait(700); ANSWERS['/status'] = %s; await wait(700);
out = [shows(el('try_done'))]; var field = el('dictation_sample'); field.value = 'I can write with my voice.';
var paste = document.createEvent('HTMLEvents'); paste.initEvent('input', true); paste.inputType = 'insertFromPaste'; field.dispatchEvent(paste);
out.push(shows(el('try_done')), shows(el('try_next')));""" % (json.dumps({**READY, "state": "RECORDING"}), json.dumps(READY)), status=READY)
        self.assertEqual(out, [False, True, True])

    def test_two_languages_are_never_sent_to_an_engine_that_knows_only_one(self):
        # English and Hindi was once offered the model of this computer that does not know Hindi.
        out = self.first("await write('#sheet_find', 'hin'); out = [[].filter.call(el('sheet_tongues').children, shows).map(text)];"
                         "await key('Enter'); out.push(SHEET.words.slice(), el('sheet_find').value); await press(yes);"
                         "out.push(cards()); await press('#sheet_back'); out.push(sheet().title);")
        self.assertEqual(out[0], ["Hindi"], "a name that begins so, not Chinese")
        self.assertEqual(out[1:3], [["English", "Hindi"], ""])
        best = [card for card in out[3] if "Best for you" in card]
        self.assertEqual([card[:13] for card in best], ["Google Gemini"])
        self.assertIn("One download of 484 MB. It hears Hindi less well than the online services.", out[3][0])
        self.assertEqual(out[4], "Which languages do you speak?")

    def test_what_listens_on_this_computer_for_every_language(self):
        """What a person chose for this computer stays while it knows the languages. Only a draft gives way to a better one."""
        cohere = set(next(row for row in models()["models"] if row["id"] == "cohere-nano")["languages"])
        spoken = [[], *([code] for code in ("en", "de", "ja", "hi", "ta", "ur")),
                  *(list(pair) for pair in itertools.combinations(("en", "de", "ja", "hi", "ta", "ur"), 2))]
        small, large, own = ["whisper", "small"], ["whisper", "large-v3-turbo"], ["cohere", ""]
        for name, env, stays, english_only in (
                ("nothing chosen", {}, False, False), ("a draft", {"WHISPER_MODEL_SIZE": "base"}, False, False),
                ("Higher", {"WHISPER_MODEL_SIZE": "small"}, small, False),
                ("Best", {"WHISPER_MODEL_SIZE": "large-v3-turbo"}, large, False),
                ("Best, and Groq now", {"WHISPER_MODEL_SIZE": "large-v3-turbo", "STT_PROVIDER": "groq", "GROQ_API_KEY": "gsk_x"}, large, False),
                ("Best for English", {"WHISPER_MODEL_SIZE": "medium.en"}, ["whisper", "medium.en"], True),
                ("Cohere", {"STT_PROVIDER": "cohere"}, own, False)):
            out = sheet("openSheet('listen'); await SHEET.models; out = %s.map(function (codes) { var here = listenHere(codes); return [here.engine, here.size || '']; });"
                        % json.dumps(spoken), {"/local-models": models("cohere-nano")}, env=env)
            for codes, found in zip(spoken, out):
                knows = set(codes) <= (cohere if stays == own else {"en"} if english_only else set(codes))
                expected = stays if stays and knows else own if codes and set(codes) <= cohere else small
                self.assertEqual(found, expected, (name, codes))

    def test_no_language_is_asked_for_and_nothing_goes_on(self):
        out = self.first("el('sheet_tongues').children[0].click(); await press(yes); out = sheet();")
        self.assertEqual((out["title"], out["says"], out["focus"]),
                         ("Which languages do you speak?", "Choose at least one language.", "sheet_find"))

    def test_a_language_that_nobody_knows_is_said(self):
        self.assertEqual(self.first("await write('#sheet_find', 'klingon'); await key('Enter'); out = [text('#sheet_no_tongue'), SHEET.words.slice()];"),
                         ["No language has this name.", ["English"]])

    def test_closing_it_saves_nothing_and_stops_the_download(self):
        out = self.first("""
ANSWERS['/local-models'] = %s;
await press(yes); await press(yes); await wait(1500); await key('Escape'); await wait(0);
out = [sheet().open, focused(), asked('/local-models/cancel').length, asked('/save'), DIRTY, el('STT_PROVIDER').value];"""
                         % json.dumps(models(job=LOADS)))
        self.assertEqual(out, [False, "first_go", 1, [], False, "whisper"])

    def test_a_download_that_fails_says_so_and_can_be_tried_again(self):
        out = self.first("""
await press(yes);
ANSWERS['/local-models'] = %s; await press(yes); out = [sheet()];
ANSWERS['/local-models'] = %s; await press(yes); out.push(sheet().says, asked('/local-models/download').length);""" % (
            json.dumps(models(job={"state": "error", "model": "cohere-nano", "error": "x"})), json.dumps(models(job=LOADS))))
        self.assertEqual((out[0]["says"], out[0]["yes"]),
                         ("The download did not finish. Check your internet connection, then try again.", "Try again"))
        self.assertEqual(out[1:], ["", 2])

    def test_the_sheet_stops_only_the_download_that_it_started(self):
        """The Speech page or another window can have started the same download. Closing a question must not end that one."""
        loads = {**models(job=LOADS), "$after": 5}
        for name, reply, cancels in (("started here", {"ok": True, "started": True, "job": LOADS}, [{"model": "cohere-nano"}]),
                                     ("started elsewhere", {"ok": True, "started": False, "job": LOADS}, []),
                                     ("refused", {"ok": False, "message": "Another model is downloading. Wait for it, or cancel it."}, []),
                                     ("no answer", None, [{"model": "cohere-nano"}])):
            for leave in ("await key('Escape');", "await press('#sheet_close');", "await press('#sheet_back');"):
                with self.subTest(name=name, leave=leave):
                    out = self.first("await press(yes); ANSWERS['/local-models'] = %s; ANSWERS['/local-models/download'] = %s; await press(yes); await wait(1500);"
                                     "%s await wait(100); out = asked('/local-models/cancel');" % (json.dumps(loads), json.dumps(reply), leave))
                    self.assertEqual(out, cancels)

    def test_a_download_whose_start_is_answered_after_the_person_left_is_stopped_too(self):
        out = self.first("""
await press(yes); ANSWERS['/local-models/download'] = { $after: 2000, ok: true, started: true, job: %s }; await press(yes);
await key('Escape'); await wait(100); out = [asked('/local-models/cancel')]; await wait(3000); out.push(asked('/local-models/cancel'));""" % json.dumps(LOADS))
        self.assertEqual(out, [[], [{"model": "cohere-nano"}]])

    def test_back_and_again_waits_for_the_end_of_the_first_download(self):
        """The first was still ending, so the second was refused or taken for the first, and the sheet waited for ever."""
        out = self.first("""
var job = {}, order = [];
ANSWERS['/local-models'] = function () { return Object.assign(%s, { job: job }); };
ANSWERS['/local-models/download'] = function () { order.push('start'); job = %s; return { ok: true, started: true, job: job }; };
ANSWERS['/local-models/cancel'] = async function () { order.push('stop'); await new Promise(function (done) { setTimeout(done, 2500); }); job = {}; order.push('gone'); return { ok: true, job: job }; };
await press(yes); await press(yes); await wait(1200); await press('#sheet_back'); await press(yes); await wait(100); out = [order.slice(), sheet().title];
await wait(4000); out.push(order, shows(el('sheet_bar')), sheet().says);
job = {}; ANSWERS['/local-models'] = %s; await wait(1100); out.push(asked('/save').length);""" % (json.dumps(models()), json.dumps(LOADS), json.dumps(models("cohere-nano"))))
        self.assertEqual(out, [["start", "stop"], "Odicto learns to listen", ["start", "stop", "gone", "start"], True, "", 1])

    def test_a_download_that_ends_elsewhere_says_so_and_can_go_on(self):
        out = self.first("""
ANSWERS['/local-models'] = %s; await press(yes); await press(yes); await wait(1500);
ANSWERS['/local-models'] = %s; await wait(1100); out = [sheet().says, sheet().yes, shows(el('sheet_bar')), sheet().open];""" % (
            json.dumps(models(job=LOADS)), json.dumps(models())))
        self.assertEqual(out, ["The download was stopped.", "Try again", False, True])

    def test_a_setup_that_is_gone_does_not_leave_a_bar_that_never_moves(self):
        out = self.first("""
ANSWERS['/local-models'] = %s; await press(yes); await press(yes); await wait(1500);
ANSWERS['/local-models'] = null; await wait(9000); out = [sheet().says, sheet().yes, shows(el('sheet_bar'))];
ANSWERS['/local-models'] = %s; await wait(4000); out.push(sheet().says, sheet().yes, shows(el('sheet_bar')));""" % (
            json.dumps(models(job=LOADS)), json.dumps(models(job=LOADS))))
        self.assertEqual(out, ["Setup does not answer. Open Odicto Setup again.", "Try again", False, "", None, True])

    def test_a_setup_that_was_opened_again_ends_the_wait_with_a_way_on(self):
        """The new Setup refuses the token of this page, and the bar stood still for ever."""
        out = self.first("""
ANSWERS['/local-models'] = %s; await press(yes); await press(yes); await wait(1500);
ANSWERS['/local-models'] = { $status: 403, ok: false }; ANSWERS['/status'] = Object.assign({}, ANSWERS['/status'], { run: 'two' });
await wait(9000); out = [sheet().says, sheet().yes, shows(el('sheet_bar')), asked('reload').length]; await press(yes); out.push(asked('reload').length);"""
                         % json.dumps(models(job=LOADS)), status={**OFF, "run": "one"})
        self.assertEqual(out, ["Setup was opened again. Reload the page to go on.", "Reload the page", False, 0, 1])

    def test_one_answer_that_got_lost_ends_no_download(self):
        out = self.first("""
ANSWERS['/local-models'] = %s; await press(yes); await press(yes); await wait(1500);
ANSWERS['/local-models'] = [null, %s]; await wait(1200); out = [sheet().says, shows(el('sheet_bar'))];""" % ((json.dumps(models(job=LOADS)),) * 2))
        self.assertEqual(out, ["", True])

    def test_a_save_that_fails_after_the_download_keeps_its_reason(self):
        out = self.first("""
ANSWERS['/local-models'] = %s; await press(yes); await press(yes);
ANSWERS['/save'] = { saved: false, message: 'Not saved.', kind: 'err', shortcuts: {} }; ANSWERS['/local-models'] = %s; await wait(1100); out = [sheet().says, sheet().yes];
await loadLocalModels(); await wait(0); out.push(sheet().says, sheet().yes);
ANSWERS['/save'] = { saved: true, message: '', kind: 'ok', shortcuts: {} }; await press(yes); out.push(asked('reload').length);""" % (
            json.dumps(models(job=LOADS)), json.dumps(models("cohere-nano"))))
        self.assertEqual(out, ["Not saved.", "Try again", "Not saved.", "Try again", 1])

    def test_a_download_says_how_long_it_still_takes(self):
        busy = {"state": "downloading", "model": "cohere-nano", "total": 722e6}
        out = self.first("""
await press(yes); var bytes = 0;
ANSWERS['/local-models'] = function () { bytes += 2e6; return Object.assign(%s, { job: Object.assign(%s, { bytes: bytes }) }); };
await press(yes); out = [text('#sheet_download_text')]; await wait(5000); out.push(text('#sheet_download_text')); bytes = 700e6; await wait(1100); out.push(text('#sheet_download_text'));"""
                         % (json.dumps(models()), json.dumps(busy)))
        self.assertRegex(out[0], r"^\d MB of about 722 MB\.$")
        self.assertRegex(out[1], r"^\d+ MB of about 722 MB\. About [67] minutes left\.$")
        self.assertRegex(out[2], r"^702 MB of about 722 MB\. Less than a minute left\.$")


@needs_node
class TestAKey(unittest.TestCase):
    """The way to an account and its key, one step at a time."""

    TO_THE_KEY = "openSheet('languages', true); await wait(0); await press(yes); await pick('Google Gemini'); await press(yes);\n"

    def test_the_key_is_tried_before_it_is_saved(self):
        out = sheet(self.TO_THE_KEY + """
out = [sheet(), el('sheet_key_page').textContent, text('#sheet_key_note')];
await press(yes); out.push(sheet().says, asked('/test').length);
ANSWERS['/test'] = { ok: false, message: 'This key does not work. Copy the whole key and paste it again.' };
await write('#sheet_key', ' AIza-wrong '); await press(yes); out.push(sheet().says, focused(), asked('/save'));
ANSWERS['/test'] = { ok: true, message: 'OK' }; await write('#sheet_key', 'AIza-right'); await press(yes);
out.push(asked('/test')[1], asked('/save'));""", env={})
        self.assertEqual((out[0]["title"], out[0]["yes"], out[0]["step"]), ("Connect Google Gemini", "Use this key", "Last step"))
        self.assertEqual(out[1], "Open Google AI Studio")
        self.assertEqual(out[2], "Odicto keeps the key on this computer and sends it only to Google.")
        self.assertEqual(out[3:5], ["Paste the key first.", 0])
        self.assertEqual(out[5:8], ["This key does not work. Copy the whole key and paste it again.", "sheet_key", []])
        self.assertEqual(out[8], {"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "AIza-right"})
        self.assertEqual(out[9], [{"GEMINI_TRANSCRIBE_LANGUAGE": "English", "STT_PROVIDER": "gemini", "GEMINI_API_KEY": "AIza-right"}])

    def test_a_key_that_is_there_already_is_not_asked_again(self):
        out = sheet("openSheet('listen'); await wait(0); await pick('Groq'); out = [sheet().yes]; await press(yes); out.push(asked('/save'));",
                    env={**CHOSEN, "GROQ_API_KEY": "gsk_x"})
        self.assertEqual(out, ["Use this", [{"STT_PROVIDER": "groq"}]])

    def test_get_a_key_and_the_ai_page_lead_through_the_same_step(self):
        out = sheet("""
showView('connections'); await press(keyPage('groq')); out = [sheet().title]; await key('Escape'); await wait(0);
showView('ai'); el('LLM_PROVIDER').value = 'gemini'; updateProviderCards(); out.push(text('#connect_note'), shows(el('sec-ai')));
await press('#connect_button'); out.push(sheet().title);""")
        self.assertEqual(out[0], "Connect Groq")
        self.assertEqual(out[1:3], ["Google Gemini is not connected yet. It needs a key from your account there. Odicto shows you how, step by step. Connect Google Gemini", False])
        self.assertEqual(out[3:], ["Connect Google Gemini"])

    def test_with_a_held_key_the_link_stays_a_link(self):
        out = sheet("showView('connections'); var link = keyPage('groq'), event = document.createEvent('HTMLEvents'); event.initEvent('click', true); event.metaKey = true;"
                    "out = [link.dispatchEvent(event), sheet().open, link.href.indexOf('https://') === 0];")
        self.assertEqual(out, [True, False, True])

    def test_a_connected_service_shows_its_model_and_options(self):
        out = sheet("showView('ai'); out = [shows(el('connect_note')), shows(el('sec-ai'))];", env={**CHOSEN, "LLM_PROVIDER": "groq", "GROQ_API_KEY": "gsk_x"})
        self.assertEqual(out, [False, True])

    # Every service, from every place that leads to its key: has it a page for keys, and is an account free?
    SERVICES = (("groq", "Groq", True, True), ("gemini", "Google Gemini", True, True), ("openrouter", "OpenRouter", True, True),
                ("meta", "Meta", False, False))

    def test_every_service_is_connected_in_the_same_step(self):
        steps = "[].filter.call(document.querySelectorAll('[data-step=\"account\"] > li'), shows).map(text)"
        for service, name, page, free in self.SERVICES:
            saved = {**CHOSEN, "LLM_PROVIDER": service}
            ways = {"the AI page": (saved, "showView('ai'); await press('#connect_button');"),
                    "the letter": (saved, "await press('#word_ai'); out.text = cards(); await press(yes);")}
            if page:
                ways["Get a key"] = (CHOSEN, f"showView('connections'); await press(keyPage('{service}'));")
            if service in ("groq", "gemini"):
                ways["what listens"] = (CHOSEN, f"openSheet('listen'); await wait(0); await pick('{name}'); await press(yes);")
            for way, (env, there) in ways.items():
                with self.subTest(service=service, way=way):
                    out = sheet("out = {}; " + there + f"""
Object.assign(out, sheet(), {{ steps: {steps}, link: shows(el('sheet_key_page')) && el('sheet_key_page').href }});
await write('#sheet_key', 'a-key'); await press(yes); out.asked = asked('/test'); out.saved = asked('/save');""", env=env)
                    self.assertEqual((out["title"], len(out["steps"]), bool(out["link"])), (f"Connect {name}", 3 if page else 1, page))
                    self.assertEqual("An account is free." in " ".join(out["steps"]), free)
                    self.assertEqual(out["asked"], [{"LLM_PROVIDER": service, f"{service.upper()}_API_KEY": "a-key"}])
                    self.assertEqual([one[f"{service.upper()}_API_KEY"] for one in out["saved"]], ["a-key"])
                    if way == "the letter":
                        self.assertEqual("Free account." in next(card for card in out["text"] if card.startswith(name)), free)


@needs_node
class TestTheWordsOfTheLetter(unittest.TestCase):
    """Each underlined word on Home opens its question. Nothing changes before the last answer is saved."""

    def test_the_letter_says_what_is_saved(self):
        out = sheet("out = text('.letter-text');", env={**CHOSEN, "GEMINI_TRANSCRIBE_LANGUAGE": "English, Hindi", "STT_PROVIDER": "groq", "GROQ_API_KEY": "gsk_x"})
        self.assertIn("When I press Ctrl + `", out)
        self.assertIn("English and Hindi", out)
        self.assertIn("with Groq", out)
        self.assertIn("The AI is off", out)

    def test_other_keys_take_ask_ai_along(self):
        out = sheet("await press('#word_keys'); out = [sheet().title, cards()]; await pick('Two keys at the bottom left'); await press('#sheet_style button[data-twice=\"false\"]'); await press(yes); out.push(asked('/save'));")
        self.assertEqual(out[0], "Which keys start Odicto?")
        self.assertEqual(out[2], [{"HOTKEY": "ctrl+cmd", "AI_HOTKEY": "ctrl+shift+cmd", "HOTKEY_TOGGLE": "false"}])

    def test_a_save_that_takes_long_says_that_odicto_starts(self):
        slow = {"/save": {"$after": 60000, "saved": True, "kind": "ok", "message": "Settings saved."}}
        for change, button in (("el('LIVE_HOTKEY').value = 'f10'; markDirty();", "#save_button"),
                               ("await press('#word_keys'); await pick('long key at the bottom');", "#sheet_yes")):
            with self.subTest(button=button):
                out = sheet(f"{change} await press('{button}'); out = [text('{button}')]; await wait(3100); out.push(text('{button}'));"
                            "await wait(60000); out.push(asked('/save').length, asked('reload').length);", slow)
                self.assertEqual(out, ["Saving", "Starting Odicto", 1, 1])

    def test_nothing_changed_saves_nothing(self):
        out = sheet("await press('#word_keys'); await press(yes); await wait(0); out = [sheet().open, asked('/save'), focused()];")
        self.assertEqual(out, [False, [], "word_keys"])

    def test_a_refused_shortcut_keeps_the_question_open_with_its_reason(self):
        out = sheet("await press('#word_keys'); await pick('long key at the bottom'); await press(yes); out = [sheet(), asked('/save').length, asked('reload').length];",
                    {"/save": {"saved": False, "message": "Not saved.", "kind": "err", "shortcuts": {"HOTKEY": "Dictate cannot use Ctrl+Space, because Polish already uses that key."}}})
        self.assertEqual((out[0]["open"], out[0]["says"]), (True, "Dictate cannot use Ctrl+Space, because Polish already uses that key."))
        self.assertEqual(out[1:], [1, 0])

    def test_a_lost_answer_to_the_save_is_not_told_as_a_result(self):
        out = sheet("ANSWERS['/save'] = new Error('gone'); await press('#word_keys'); await pick('long key at the bottom'); await press(yes); out = [sheet().open, sheet().says, SAVING];")
        self.assertEqual(out, [True, "Setup did not answer, so your changes may not be saved. Try again, or open Setup again.", False])

    def test_the_sheet_stays_until_its_save_has_an_answer(self):
        """A second Escape closed it in Chrome, and nobody heard that nothing was saved."""
        slow = {"/save": {"$after": 2000, "saved": False, "message": "Not saved.", "kind": "err", "shortcuts": {}}}
        start = "await press('#word_keys'); await pick('long key at the bottom'); await press(yes);"
        out = sheet(start + "await key('Escape'); await key('Escape'); await press('#sheet_close'); out = [sheet().open, sheet().yes]; await wait(2100); out.push(sheet().says);"
                    "await key('Escape'); await wait(0); out.push(sheet().open);", slow)
        self.assertEqual(out, [True, "Saving", "Not saved.", False])
        gone = sheet(start + "el('sheet').close(); await wait(4000); out = [sheet().open, text('#toast_region'), SAVING];", slow)
        self.assertEqual((gone[0], gone[2]), (False, False))
        self.assertIn("Not saved.", gone[1])

    def test_a_sheet_that_is_closed_while_it_thinks_changes_nothing(self):
        for steps in ("await press('#word_languages'); ANSWERS['/local-models'] = { $after: 900, ok: true, models: [], job: {} }; SHEET.models = loadLocalModels(); el('sheet_yes').click();",
                      "openSheet('account', false, 'groq'); await write('#sheet_key', 'gsk_x'); ANSWERS['/test'] = { $after: 900, ok: false, message: 'x' }; await press(yes);"):
            with self.subTest(steps=steps):
                out = sheet(steps + "await key('Escape'); await wait(1500); out = [sheet().open, asked('/save'), text('#toast_region')];")
                self.assertEqual(out, [False, [], ""])

    def test_other_edits_that_wait_for_save_go_along(self):
        out = sheet("el('POLISH_HOTKEY').value = ''; markDirty(); await press('#word_keys'); await pick('long key at the bottom'); await press(yes); out = asked('/save');")
        self.assertEqual(out, [{"POLISH_HOTKEY": "", "HOTKEY": "ctrl+space", "AI_HOTKEY": "ctrl+shift+space"}])

    def test_a_language_that_the_engine_does_not_know_leads_to_a_choice_with_its_reason(self):
        out = sheet("await press('#word_languages'); await write('#sheet_find', 'hindi'); await key('Enter'); await press(yes); out = [sheet().title, text('#sheet_lede'), asked('/save')];",
                    {"/local-models": models("cohere-nano")}, env={"STT_PROVIDER": "cohere", "GEMINI_TRANSCRIBE_LANGUAGE": "English"},
                    answers_code="")
        self.assertEqual(out, ["Where should Odicto listen?", "What listens now does not know Hindi. Choose again.", []])

    def test_what_works_already_asks_for_no_download_and_no_account(self):
        """Odicto runs, so its model is there, also when the list of the files does not show it."""
        out = sheet("await press('#word_listen'); out = [cards(), sheet().yes];", env={**CHOSEN, "GROQ_API_KEY": "gsk_x"})
        cards = {card.split(".")[0]: card for card in out[0]}
        self.assertNotIn("download", " ".join(out[0]))
        self.assertEqual(out[1], "Use this")
        self.assertEqual([name for name in ("Google Gemini", "Groq") if "Free account." in next(card for title, card in cards.items() if title.startswith(name))],
                         ["Google Gemini"])

    def test_what_listens_now_stays_when_it_is_chosen_again(self):
        """Cohere runs and no language is listed. The first card once meant another model: a download of 484 MB that nobody asked for."""
        out = sheet("await press('#word_listen'); out = [cards()[0], sheet().yes]; await press(yes); await wait(0); out.push(sheet().open, asked('/save'));",
                    {"/local-models": models("cohere-nano")}, env={"STT_PROVIDER": "cohere"})
        self.assertEqual(out, ["On this computerBest for youPrivate and free. Your voice stays here.", "Use this", False, []])

    def test_a_list_of_models_that_does_not_come_changes_no_choice(self):
        out = sheet("await press('#word_listen'); await press(yes); await wait(0); out = [sheet().open, asked('/save')];",
                    {"/local-models": None}, env={"STT_PROVIDER": "cohere"})
        self.assertEqual(out, [False, []])

    def test_the_same_languages_are_no_change_however_they_were_written(self):
        out = sheet("await press('#word_languages'); await press(yes); await wait(0); out = [sheet().open, asked('/save')];",
                    env={**CHOSEN, "GEMINI_TRANSCRIBE_LANGUAGE": "hi,en"})
        self.assertEqual(out, [False, []])

    def test_an_answer_counts_in_a_window_that_is_older_than_the_settings(self):
        """Another window saved meanwhile, so the same answer as before is news to Odicto. What the question did not show
        (the AI shortcut, the size of the model) is no answer: this window holds an older value of it."""
        for word, answer in (("languages", {"GEMINI_TRANSCRIBE_LANGUAGE": "English"}), ("listen", {"STT_PROVIDER": "whisper"}),
                             ("keys", {"HOTKEY_TOGGLE": "true", "HOTKEY": "ctrl+grave"}), ("ai", {"LLM_PROVIDER": "none"})):
            steps = f"await press('#word_{word}'); if ('{word}' === 'ai') await pick('No AI'); await press(yes); await wait(0); out = asked('/save');"
            env = {**CHOSEN, "GEMINI_TRANSCRIBE_LANGUAGE": "English"}
            with self.subTest(word=word):
                self.assertEqual(sheet(steps, status={**OFF, "settings": "1"}, env=env), [])
                self.assertEqual(sheet("ANSWERS['/status'] = Object.assign({}, ANSWERS['/status'], { settings: '2' }); await wait(5000);" + steps,
                                       status={**OFF, "settings": "1"}, env=env), [answer])

    def test_a_click_on_the_mode_of_this_page_is_no_news(self):
        out = sheet("ANSWERS['/page-scheme'] = function () { ANSWERS['/status'].settings = '2'; return { ok: true }; };"
                    "showView('appearance'); await press('[data-scheme-choice=\"dark\"]'); await wait(5000); showView('home');"
                    "await press('#word_languages'); await press(yes); await wait(0); out = [SETTINGS.seen, asked('/save')];",
                    status={**OFF, "settings": "1"}, env={**CHOSEN, "GEMINI_TRANSCRIBE_LANGUAGE": "English"})
        self.assertEqual(out, ["2", []])

    def test_the_ai_is_connected_or_turned_off_here(self):
        out = sheet("""
await press('#word_ai'); out = [sheet().title, sheet().yes]; await press(yes); out.push(sheet().title);
await write('#sheet_key', 'AIza-right'); await press(yes); out.push(asked('/save'));""")
        self.assertEqual(out, ["Should an AI help you?", "Next", "Connect Google Gemini", [{"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "AIza-right"}]])
        off = sheet("await press('#word_ai'); await pick('No AI'); await press(yes); out = asked('/save');", env={**CHOSEN, "LLM_PROVIDER": "groq", "GROQ_API_KEY": "gsk_x"})
        self.assertEqual(off, [{"LLM_PROVIDER": "none"}])

    def test_any_other_keys_are_recorded_on_the_shortcuts_page(self):
        out = sheet("await press('#word_keys'); otherKeys(); await wait(0); out = [sheet().open, CURRENT_VIEW, document.activeElement.getAttribute('data-record-for')];")
        self.assertEqual(out, [False, "controls", "HOTKEY"])

    def test_a_click_beside_the_sheet_keeps_it(self):
        out = sheet("await press('#word_keys'); el('sheet').click(); await wait(0); out = sheet().open;")
        self.assertTrue(out)


@needs_node
class TestThePageAndOdictoAgree(unittest.TestCase):
    def test_every_key_set_that_is_offered_can_be_used_on_its_system(self):
        for platform, system in (("Win32", "win32"), ("MacIntel", "darwin"), ("Linux x86_64", "linux")):
            for asked in ("ctrl+shift+grave", "ctrl+shift+space", "ctrl+alt+grave", "ctrl+shift+cmd"):
                out = sheet("out = keySets().map(function (set) { return [set.keys, askKeysFor(set.keys, %s)]; });" % json.dumps(asked), platform=platform)
                self.assertGreaterEqual(len(out), 2, platform)
                for dictate, ask in out:
                    values = {**{field: config.ENV_DEFAULTS[field] for field in shortcuts.FIELDS}, "HOTKEY": dictate, "AI_HOTKEY": ask}
                    self.assertEqual(shortcuts.refusals(values, system), [], (platform, dictate, ask))

    def test_the_engine_that_home_names_is_the_one_that_odicto_uses(self):
        keys = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
        for chosen in config.STT_PROVIDER_NAMES:
            for saved, cohere in itertools.product((True, False), repeat=2):
                env = {**CHOSEN, "STT_PROVIDER": chosen, **({key: "x" for key in keys.values()} if saved else {})}
                shown = sheet("await loadLocalModels(); out = engineInUse();", {"/local-models": models(*(["cohere-nano"] if cohere else []))}, env=env)
                with mock.patch.multiple(config.Config, STT_PROVIDER=chosen, **{key: "x" if saved else "" for key in keys.values()}), \
                        mock.patch("cohere_onnx.cohere_weights_cached", return_value=cohere):
                    self.assertEqual(shown, config.Config.effective_stt_provider(), (chosen, saved, cohere))

    def test_a_word_names_the_same_language_on_the_page_and_in_odicto(self):
        words = [*spoken_languages.CODES, *spoken_languages.NAMES.values(), "hi-IN", "HI", " Hindi ", "zh-Hant-TW", "en-GB", "klingon", "", "x1", "pt_BR"]
        out = sheet("out = %s.map(function (word) { return languageCode(word.trim()); });" % json.dumps(words))
        self.assertEqual(out, [spoken_languages.code_of(word) for word in words])


if __name__ == "__main__":
    unittest.main()
