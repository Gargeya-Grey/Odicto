"""The Graphics card choice never stops Odicto, and Setup offers it only for an NVIDIA card (bug 52).

No real GPU, model, probe or Odicto: the model and the probe are stand-ins.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import config
import setup_web
import transcriber
from config import Config
from tests.test_equivalence import _render_page
from tests.test_setup_lifecycle import _ServerCase
from tests.test_setup_structure import functions, run_node

NOTICE = {"code": "gpu", "view": "speech",
          "message": "Odicto could not use the graphics card, so it uses the processor. "
                     "You can choose Processor on the Speech page."}


class _TheCardSays(unittest.TestCase):
    """A stand-in faster-whisper. The named devices do not load; ``bad_decode`` fails on the card."""

    def load(self, device: str, *, driver: bool = True, not_loading: tuple = (), bad_decode: bool = False,
             size: str = "tiny.en"):
        built = []

        class Model:
            def __init__(self, size, **kwargs):
                if kwargs["device"] in not_loading:
                    raise RuntimeError("Library cublas64_12.dll is not found")
                self.device = kwargs["device"]
                built.append(self.device)

            def transcribe(self, audio, **kwargs):
                if bad_decode and self.device == "cuda":
                    raise RuntimeError("Library cublas64_12.dll is not found")
                return iter(()), None

        Model.__module__ = "faster_whisper.transcribe"
        notices = []
        with mock.patch.object(Config, "WHISPER_DEVICE", device), \
                mock.patch.object(Config, "WHISPER_MODEL_SIZE", size), \
                mock.patch.object(config, "NOTICES", notices), \
                mock.patch.object(transcriber, "WhisperModel", Model), \
                mock.patch.object(transcriber, "CUDA_WAIT_SECONDS", 0.0), \
                mock.patch.object(transcriber, "_probe_cuda_subprocess", return_value=driver), \
                redirect_stdout(io.StringIO()):
            engine = transcriber.WhisperTranscriber()
        return engine.device, built, notices


class TestASavedGraphicsCardThatCannotBeUsed(_TheCardSays):
    def test_no_driver_uses_the_processor_and_says_so(self):
        self.assertEqual(self.load("cuda", driver=False), ("cpu", ["cpu"], [NOTICE]))

    def test_a_model_that_does_not_load_on_the_card_uses_the_processor(self):
        self.assertEqual(self.load("cuda", not_loading=("cuda",)), ("cpu", ["cpu"], [NOTICE]))

    def test_a_card_that_fails_the_first_decode_uses_the_processor(self):
        self.assertEqual(self.load("cuda", bad_decode=True), ("cpu", ["cuda", "cpu"], [NOTICE]))

    def test_automatic_leaves_a_broken_card_too_without_a_notice(self):
        with mock.patch.object(transcriber.sys, "platform", "win32"):
            result = self.load("auto", bad_decode=True, size="small.en")
        self.assertEqual(result, ("cpu", ["cuda", "cpu"], []))

    def test_a_card_that_works_is_used_and_nothing_is_said(self):
        self.assertEqual(self.load("cuda"), ("cuda", ["cuda"], []))

    def test_a_processor_that_fails_is_still_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "cublas"):
            self.load("cuda", not_loading=("cuda", "cpu"))


class TestTheCardCheck(unittest.TestCase):
    def test_a_mac_has_no_nvidia_card_and_is_not_asked(self):
        with mock.patch.object(transcriber.sys, "platform", "darwin"), \
                mock.patch.object(transcriber, "_probe_cuda_subprocess") as probe:
            self.assertFalse(transcriber.nvidia_card_found())
        probe.assert_not_called()

    def test_elsewhere_the_driver_answers(self):
        for answer in (True, False):
            with mock.patch.object(transcriber.sys, "platform", "win32"), \
                    mock.patch.object(transcriber, "_probe_cuda_subprocess", return_value=answer):
                self.assertIs(transcriber.nvidia_card_found(), answer)


def _cuda_option(saved: str, found: bool) -> str:
    with mock.patch.dict(setup_web._GRAPHICS_CARD, {"found": found, "asked": True}):
        page = _render_page({"env": {"WHISPER_DEVICE": saved}})
    return re.search(r'<option value="cuda"[^>]*>', page).group(0)


class TestSetupOffersTheCard(unittest.TestCase):
    def test_no_card_found_no_choice(self):
        self.assertRegex(_cuda_option("auto", False), r" hidden[ >]")

    def test_a_found_card_is_offered(self):
        self.assertNotRegex(_cuda_option("auto", True), r" hidden[ >]")

    def test_a_saved_choice_stays_visible_so_it_can_be_changed(self):
        option = _cuda_option("cuda", False)
        self.assertNotRegex(option, r" hidden[ >]")
        self.assertIn(" selected", option)


class TestTheCheckDoesNotSlowThePage(_ServerCase):
    def test_status_answers_at_once_and_learns_of_the_card_later(self):
        release, asked = threading.Event(), []

        def slow_check():
            asked.append(1)
            release.wait(10)
            return True

        def card():
            return json.loads(self._req("GET", "/status")[2])["graphics_card"]

        with mock.patch.dict(setup_web._GRAPHICS_CARD, {"found": False, "asked": False}), \
                mock.patch.object(transcriber, "nvidia_card_found", slow_check):
            try:
                self.assertEqual([card(), card()], [False, False])  # the check still runs
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while not card() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(card())
        self.assertEqual(len(asked), 1)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's logic")
class TestThePageShowsTheCard(unittest.TestCase):
    def test_a_later_answer_brings_the_choice_back(self):
        from tests.test_setup_home import run

        out = run("""
el('WHISPER_DEVICE_CUDA').hidden = true; var out = [];
renderStatus(status()); out.push(el('WHISPER_DEVICE_CUDA').hidden);
renderStatus(status({ graphics_card: true })); out.push(el('WHISPER_DEVICE_CUDA').hidden);""")
        self.assertEqual(out, [True, False])

    def test_the_menu_leaves_out_a_hidden_choice(self):
        out = run_node("""
function Node_() { this.children = []; }
Node_.prototype.appendChild = function (c) { this.children.push(c); return c; };
Node_.prototype.setAttribute = function () {};
Node_.prototype.addEventListener = function () {};
Node_.prototype.querySelector = function () { return null; };
var document = { createElement: function () { return new Node_(); } };
function optionMatches() { return true; }
function svgIcon() { return new Node_(); }
function option(value, hidden) { return { value: value, textContent: value, hidden: hidden, dataset: {} }; }
var entry = { list: new Node_(), filterInput: null,
  sel: { value: 'auto', options: [option('auto', false), option('cuda', true), option('cpu', false)] } };
""" + functions("renderCustomOptions") + """
renderCustomOptions(entry, false);
console.log(JSON.stringify(entry.visible.map(function (o) { return o.value; })));""")
        self.assertEqual(out, ["auto", "cpu"])


if __name__ == "__main__":
    unittest.main()
