"""The Setup page's Speech view: what it offers is what the app runs, and it says what an engine still needs.

The markup checks read the rendered page; the behaviour checks open the page in Node (tests/page_fakes.py).
"""

from __future__ import annotations

import json
import re
import unittest
from unittest import mock

from config import Config, normalize_stt_provider
from tests.page_fakes import CHOSEN, OFF, models, needs_node, use_page
from tests.test_equivalence import _render_page
from tests.test_setup_structure import PAGE, heading_ids, view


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
        # Near the top, with the microphone: these two decide more than the engine does, and everybody can answer them.
        self.assertEqual(heading_ids(view("speech"))[:3], ["h_mic", "h_languages", "h_engine"])
        self.assertIn('name="GEMINI_TRANSCRIBE_LANGUAGE"', section("h_languages"))
        self.assertNotIn("hidden", section("h_languages").split(">")[0])

    @needs_node
    def test_the_page_points_at_the_words_that_the_app_leaves_out(self):
        typed = "English, hindi; hi-IN, xx, Hinglish, Mandarin, Haitian Creole, E, 123, français,"
        got = use_page("showView('speech'); await write('#GEMINI_TRANSCRIBE_LANGUAGE', %s); out = [text('#lang_unknown')];"
                       "el('vocab_input').focus(); out.push(unknownLanguages(), text('#lang_unknown'));" % json.dumps(typed))
        self.assertEqual(got[:2], ["", ["Hinglish", "E", "123", "français"]])  # half a word is not a mistake yet
        self.assertTrue(all(word in got[2] for word in got[1]), got[2])
        with mock.patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", typed):
            self.assertEqual(Config._language_words(), ["English", "hindi", "hi-IN", "xx", "Mandarin", "Haitian Creole"])

    @needs_node
    def test_choose_opens_the_question_with_the_languages_that_are_there(self):
        got = use_page("showView('speech'); await press(document.querySelector('#view-speech .ctl-row input[name]').nextElementSibling);"
                       "out = [text('#sheet_title'), SHEET.words];",
                       env={**CHOSEN, "GEMINI_TRANSCRIBE_LANGUAGE": "English, Hindi"})
        self.assertEqual(got, ["Which languages do you speak?", ["English", "Hindi"]])


@needs_node
class TestWhatAnEngineStillNeeds(unittest.TestCase):
    """Cohere runs only once its model is on this computer. The page says so, and offers the download there."""

    def page(self, stt: str, steps: str, live: str = "auto", local=None, **env):
        return use_page("""
function row() { return [el('meter_speech_value').textContent, el('meter_speech_sub').textContent, !el('meter_speech_dot').hidden]; }
function chip(engine) { return el('stt_state_' + engine).textContent; }
function buttons(where) { return [].map.call(el(where).querySelectorAll('button'), function (one) { return one.getAttribute('aria-label') || text(one); }); }
showView('speech');
""" + steps, env={**CHOSEN, "STT_PROVIDER": stt, "LIVE_STT_PROVIDER": live, **env}, answers={"/local-models": local or models()})

    def test_cohere_without_its_model_says_so_and_offers_the_download(self):
        got = self.page("cohere", "out = [chip('cohere'), row(), shows(el('stt-cohere-fields')), shows(el('stt_engine_model_note')), buttons('stt_engine_model')];")
        self.assertEqual(got, ["Not downloaded", ["Cohere Transcribe 2 Nano", "not downloaded", True], True, True,
                               ["Download Cohere Transcribe 2 Nano, 722 MB"]])

    def test_cohere_with_its_model_is_ready(self):
        got = self.page("cohere", "out = [chip('cohere'), row(), shows(el('stt_engine_model_note'))];", local=models("cohere-nano"))
        self.assertEqual(got, ["", ["Cohere Transcribe 2 Nano", "on this computer", False], False])

    def test_the_section_follows_both_choices(self):
        shown = "out = shows(el('stt-cohere-fields'));"
        self.assertFalse(self.page("groq", shown))
        self.assertTrue(self.page("groq", shown, live="cohere"))

    def test_a_cloud_engine_still_asks_for_its_key(self):
        ask = "out = [chip('groq'), row()];"
        self.assertEqual(self.page("groq", ask), ["Needs a key", ["Groq Whisper", "needs a key", True]])
        self.assertEqual(self.page("groq", ask, GROQ_API_KEY="gsk_x"), ["", ["Groq Whisper", "whisper-large-v3-turbo", False]])

    def test_only_the_chosen_engine_is_a_problem(self):
        # Four amber labels in a list of six say that something is wrong with a page where nothing is.
        got = self.page("groq", "out = [].map.call(document.querySelectorAll('.choice .chip.warn'), text);")
        self.assertEqual(got, ["Needs a key"])
        self.assertEqual(self.page("whisper", "out = document.querySelectorAll('.choice .chip.warn').length;"), 0)

    def test_settings_says_in_words_what_gemini_and_automatic_do(self):
        for stt, env, words in (("gemini", {"GEMINI_API_KEY": "x"}, ["Gemini Transcribe", "word for word", False]),
                                ("auto", {"GEMINI_API_KEY": "x", "GEMINI_TRANSCRIBE_MODE": "smart"}, ["Automatic", "smart transcription", False]),
                                ("auto", {}, ["Automatic", "Whisper until a Gemini key is saved", False])):
            self.assertEqual(self.page(stt, "out = row();", **env), words)

    def test_a_finished_download_offers_the_save_that_starts_the_engine(self):
        # The running Odicto took another engine while the model was missing, so it must start again.
        got = self.page("cohere", """
var early = [text('#toast_region'), DIRTY]; ANSWERS['/local-models'] = %s; await wait(1000);
out = [early, text('#toast_region'), DIRTY, changedFields()];""" % json.dumps(models("cohere-nano")),
                        local=models(job={"state": "downloading", "model": "cohere-nano", "bytes": 1e6, "total": 722e6}))
        self.assertEqual(got, [["", False], "Cohere Transcribe 2 Nano is ready. Save to use it.", True, {"STT_PROVIDER": "cohere"}])


@needs_node
class TestTheTrayChangedTheEngine(unittest.TestCase):
    """The tray can switch the engine while this page is open. A later Save must not put the old one back."""

    def after(self, change: str, engine="gemini"):
        """What the page holds once the status says that the tray has chosen this engine."""
        return use_page("""
showView('speech'); %s
await wait(5000); out = [el('STT_PROVIDER').value, DIRTY, changedFields(), document.querySelector('.choice[aria-checked="true"]').getAttribute('data-stt')];"""
                        % change, env={**CHOSEN, "STT_PROVIDER": "groq", "GROQ_API_KEY": "gsk_x"},
                        status=[{**OFF, "speech_engine": "groq"}, {**OFF, "speech_engine": engine}])

    def test_the_page_follows_and_stays_clean(self):
        self.assertEqual(self.after(""), ["gemini", False, {}, "gemini"])

    def test_a_choice_made_on_the_page_wins_and_stays_unsaved(self):
        self.assertEqual(self.after("await press('.choice[data-stt=\"whisper\"]');"),
                         ["whisper", True, {"STT_PROVIDER": "whisper"}, "whisper"])

    def test_nothing_happens_while_the_saved_engine_is_the_same(self):
        for engine in ("groq", None):
            self.assertEqual(self.after("", engine), ["groq", False, {}, "groq"])

    def test_save_sends_an_engine_only_when_it_was_chosen_here(self):
        # The page looks every 4 s, and less often in the background: until then it holds the engine from before.
        self.assertEqual(self.after("el('LIVE_HOTKEY').value = 'f10'; markDirty();"), ["gemini", True, {"LIVE_HOTKEY": "f10"}, "gemini"])


if __name__ == "__main__":
    unittest.main()
