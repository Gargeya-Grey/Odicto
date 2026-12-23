"""The Subtitles page as a person uses it: one thing at a time, the next step lit, the focus where the reading goes on.

The whole page runs in Node (page_fakes.py). The rules behind it are in test_setup_subtitles_page.py.
"""

from __future__ import annotations

import unittest
from unittest import mock

import speech_engines

from tests.page_fakes import model, needs_node, use_page

# What shows, which buttons are lit, and where the focus is.
SEEN = """
var PARTS = { recording: 'sub_file_sect', how: 'sub_engine_sect', question: 'sub_consent_sect', progress: 'sub_progress_sect',
              failure: 'sub_fail_sect', result: 'sub_result_sect' };
var seen = function () {
  return [Object.keys(PARTS).filter(function (part) { return shows(el(PARTS[part])); }),
          [].filter.call(el('view-subtitles').querySelectorAll('.btn.primary'), shows).map(text), focused()];
};
var uploads = function () { return CALLS.filter(function (call) { return call[0] === '/transcribe/upload'; }).map(function (call) { return [call[1].engine, call[1].model, call[1].destination]; }); };
var buttons = function (which) { return [].filter.call(el(which).querySelectorAll('button'), shows).map(text); };
var choose = async function (name, type) { await press('#sub_drop'); await give('#sub_file', name || 'talk.m4a', type || 'audio/mp4'); };
showView('subtitles'); await wait(0);
"""
IDLE = ["recording", "how"]
LINES = [{"start_ms": 0, "end_ms": 1500, "text": "Hello there."}, {"start_ms": 1500, "end_ms": 4000, "text": "We can start."}]


def engines(**saved) -> dict:
    """The list as Setup sends it: these settings, and one model on this computer."""
    with mock.patch.object(speech_engines.local_models, "inventory", return_value=[]):
        env = speech_engines.merge_env(saved)
        states = speech_engines.engine_states(env)
    states[0].update(ready=True, reason="", default_model="small", models=[model("small", "Higher", 484e6, downloaded=True)])
    return {"ok": True, "default": speech_engines.default_engine(env), "engines": states, "vocabulary_count": 0}


def job(state: str, engine: str = "local", **more) -> dict:
    return {"ok": True, "job": "j1", "state": state, "progress": 0, "language": "", "error": "", "engine": engine, "model": "small",
            "part": 1, "parts": 1, "settled": state in ("done", "error", "cancelled"), "cleanup_pending": False, "retry_in": None, **more}


def done(engine: str = "local", cues=LINES, **more) -> dict:
    text = "\n".join(cue["text"] for cue in cues)
    files = {"srt": "1\n", "vtt": "WEBVTT\n", "txt": text} if cues else {"txt": ""}
    return job("done", engine, **{"language": "en", "duration": 4.0, "partial": False, "timing": "word", "cues": cues, "text": text, "files": files, **more})


GROQ = engines(STT_PROVIDER="groq", GROQ_API_KEY="k")
WORKING = job("transcribing", progress=0.25)


@needs_node
class TestTheListSaysWhatDictationUses(unittest.TestCase):
    def test_same_as_dictation_stands_only_beside_the_model_that_dictation_uses(self):
        for used, chips in ((True, ["Same as dictation", "Higher · downloaded"]), (False, ["Higher · downloaded"])):
            with self.subTest(used=used):
                listed = engines()
                listed["engines"][0]["models"][0]["dictation"] = used
                self.assertEqual(use_page("""
showView('subtitles'); await wait(0);
out = [].map.call(document.querySelector('[data-row="local"]').querySelectorAll('.chip'), function (chip) { return chip.textContent; });""",
                                          answers={"/subtitles/engines": listed}), chips)


@needs_node
class TestAPersonMakesSubtitles(unittest.TestCase):
    def use(self, steps: str, *statuses: dict, listed: dict | None = None, **browser):
        return use_page(SEEN + steps, answers={
            "/subtitles/engines": listed or engines(), "/transcribe/upload": {"ok": True, "job": "j1"},
            "/transcribe/status": list(statuses) or WORKING, "/transcribe/cancel": {"ok": True, "job": "j1"}}, **browser)

    def test_a_recording_becomes_subtitles_and_every_step_stands_alone(self):
        idle, working, ready, saved, again, sent = self.use("""
out = [seen()];
await choose(); out.push(seen());
await wait(800); out.push(seen());
await press('#sub_save_srt'); out.push(SAVED.slice());
await press('#sub_new'); out.push(seen(), uploads());
""", WORKING, done())
        self.assertEqual(idle[:2], [IDLE, []])
        self.assertEqual(working, [["progress"], [], "sub_stage_head"])
        self.assertEqual(ready, [["result"], ["Save subtitles"], "h_sub_result"])
        self.assertEqual(saved, ["talk.srt"])
        self.assertEqual(again, [IDLE, [], "sub_drop"])
        self.assertEqual(sent, [["local", "small", ""]])

    def test_a_service_is_asked_about_once_and_nothing_goes_before_yes(self):
        question, words, no, sent_none, yes, sent, second = self.use("""
await choose(); out = [seen(), text('#sub_consent_sect .row')];
await press(document.querySelector('#sub_consent_sect .btn:not(.primary)')); out.push(seen(), uploads());
await choose(); await press('#sub_consent_yes'); out.push(seen(), uploads());
await wait(800); await press('#sub_new'); await choose(); out.push(seen()[0]);
""", job("transcribing", "groq"), done("groq"), job("transcribing", "groq"), listed=GROQ)
        self.assertEqual(question, [["question"], ["Send the audio"], "sub_consent_head"])
        self.assertIn("Send the audio to Groq?", words)
        self.assertIn("Billed by your Groq account.", words)
        self.assertIn("https://api.groq.com", words)
        self.assertEqual((no, sent_none), ([IDLE, [], "sub_drop"], []))
        self.assertEqual((yes, sent), ([["progress"], [], "sub_stage_head"], [["groq", "", "https://api.groq.com"]]))
        self.assertEqual(second, ["progress"])

    def test_the_wait_says_how_far_it_is_and_cancel_brings_the_recording_back(self):
        working, cancelled, told = self.use("""
await choose(); out = [[text('#sub_stage'), text('#sub_pct'), el('sub_bar').getAttribute('aria-valuenow'), buttons('sub_progress_sect')]];
await press('#sub_cancel'); await wait(600); out.push(seen(), text('#toast_region .status span'));
""", WORKING, job("cancelled"))
        self.assertEqual(working, ["Transcribing", "25%", "25", ["Cancel"]])
        self.assertEqual(cancelled, [IDLE, [], "sub_drop"])
        self.assertEqual(told, "Transcription cancelled.")

    def test_text_without_times_offers_the_text_and_names_what_gives_subtitles(self):
        ready, words, head, note = self.use("""
el('sub_engine_details').open = true; await press('[data-engine="openrouter"]');
await choose(); await press('#sub_consent_yes'); await wait(800);
out = [seen(), text('#sub_plain'), text('#h_sub_result'), text('#sub_download_note')];
""", job("transcribing", "openrouter"), done("openrouter", timing="none", cues=[], text="Hello there."),
            listed=engines(GROQ_API_KEY="k", OPENROUTER_API_KEY="k"))
        self.assertEqual(ready, [["result"], ["Save text"], "h_sub_result"])
        self.assertEqual((words, head), ("Hello there.", "Your text"))
        self.assertEqual(note, "This service gives text without times, so there are no subtitles. "
                               "For subtitles, run the recording again on this computer or with Groq Whisper.")

    def test_a_recording_without_words_offers_nothing_to_save(self):
        ready, head, offered = self.use("""
await choose(); await wait(800); out = [seen(), text('#h_sub_result'), buttons('sub_result_sect')];
""", WORKING, done(cues=[]))
        self.assertEqual((ready, head), ([["result"], [], "h_sub_result"], "No speech found"))
        self.assertEqual(offered, ["New recording"])

    def test_a_failure_says_what_to_do_and_another_way_is_one_press_away(self):
        failed, words, offered, rerun, sent = self.use("""
await choose(); await press('#sub_consent_yes');
out = [seen(), text('#sub_fail_group'), buttons('sub_fail_group')];
await press([].filter.call(el('sub_fail_group').querySelectorAll('button'), function (button) { return text(button) === 'Use this computer'; })[0]);
out.push(seen(), uploads());
""", job("error", "groq", error="network"), WORKING, listed=GROQ)
        self.assertEqual((failed[0], failed[1]), (["failure"], ["Try again"]))
        self.assertIn("Groq Whisper could not finish Odicto could not reach the service. Check your internet connection, then try again. Nothing was kept.", words)
        self.assertIn("Run it again on this computer", words)
        self.assertEqual(offered, ["Try again", "Use this computer", "New recording"])
        self.assertEqual(rerun, [["progress"], [], "sub_stage_head"])
        self.assertEqual([one[0] for one in sent], ["groq", "local"])

    def test_the_reader_lands_on_the_failure(self):
        focus = self.use("await choose(); await wait(800); out = text(document.activeElement);", WORKING, job("error", error="no_audio"))
        self.assertEqual(focus, "Odicto could not finish")

    def test_a_refused_key_is_not_tried_again_and_the_finished_parts_can_be_saved(self):
        offered, words, saved = self.use("""
await choose(); await press('#sub_consent_yes'); out = [buttons('sub_fail_group'), text('#sub_fail_group')];
await press([].filter.call(el('sub_fail_group').querySelectorAll('button'), function (button) { return text(button) === 'Save subtitles'; })[0]);
out.push(SAVED);
""", job("error", "groq", error="key_rejected", part=2, parts=3, partial_cues=LINES, partial_files={"srt": "1\n", "vtt": "WEBVTT\n", "txt": "Hello there."}), listed=GROQ)
        self.assertEqual(offered, ["Use this computer", "Save subtitles", "Save as VTT", "Save text", "New recording"])
        self.assertIn("Groq Whisper stopped at part 2 of 3", words)
        self.assertIn("What finished before it stopped is kept below.", words)
        self.assertEqual(saved, ["talk.srt"])


if __name__ == "__main__":
    unittest.main()
