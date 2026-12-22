"""The recording ends shortly after the last voice, and every doubt keeps the whole recording.

Whisper invents a phrase when it must write seconds of noise. These tests run the real voice
detector on made sounds (tests/voice_sounds.py).
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import transcriber
import voice_detector
from config import Config
from tests.voice_sounds import RATE, breath, room, typing, voice, whisper

APP = Path(__file__).resolve().parent.parent / "app"


def _join(*parts):
    return np.concatenate(parts)


class TestCutAfterVoice(unittest.TestCase):
    def assertCutAfter(self, audio, voice_end):
        cut = voice_detector.cut_after_voice(audio, RATE)
        self.assertAlmostEqual(cut.size / RATE, voice_end + voice_detector.KEEP_SECONDS, delta=0.2)
        np.testing.assert_array_equal(cut, audio[: cut.size])

    def test_a_long_ending_with_no_voice_is_cut(self):
        for name, ending in (("quiet", room(6.0)), ("typing", typing(6.0)), ("breath", breath(6.0))):
            with self.subTest(name):
                self.assertCutAfter(_join(room(0.4), voice(3.0), ending), 3.4)

    def test_a_long_recording_is_cut_too(self):
        # The search goes back from the end in steps, so the voice can be several steps away.
        self.assertCutAfter(_join(room(0.4), voice(4.0), typing(27.0)), 4.4)

    def test_a_short_word_after_a_long_pause_is_kept(self):
        for syllables, length in ((1, 0.4), (2, 0.2)):
            with self.subTest(syllables=syllables):
                word = voice(0.4, syllable=length)
                audio = _join(room(0.4), voice(3.0), typing(4.0), word, typing(4.0, seed=1))
                kept = voice_detector.cut_after_voice(audio, RATE).size / RATE
                self.assertGreater(kept, 7.8 + 0.5)  # the word and what follows it
                self.assertLess(kept, 7.8 + 1.5)

    def test_a_short_ending_is_left_alone(self):
        for seconds in (0.0, 0.5, 1.8):
            with self.subTest(seconds):
                audio = _join(room(0.4), voice(3.0), typing(seconds))
                self.assertIs(voice_detector.cut_after_voice(audio, RATE), audio)

    def test_a_whispered_ending_keeps_the_recording_whole(self):
        # The detector hears no voice in a whisper, and even less right after a loud voice.
        for level in (0.005, 0.01, 0.02):
            with self.subTest(level):
                said = whisper(3.0, level) + room(3.0, seed=2)
                audio = _join(room(0.4), voice(3.0), room(1.0, seed=1), said, room(3.0, seed=3))
                self.assertEqual(voice_detector.voice_meter(said, RATE)(0, said.size, 9.0), 0.0)
                self.assertIs(voice_detector.cut_after_voice(audio, RATE), audio)

    def test_a_recording_without_a_voice_is_left_alone(self):
        # A very soft speaker can sound like this to the detector: never drop the words.
        audio = typing(8.0)
        self.assertIs(voice_detector.cut_after_voice(audio, RATE), audio)

    def test_other_input_is_left_alone(self):
        clip = _join(voice(3.0), room(6.0))
        cases = (("a path", "clip.wav", RATE), ("nothing", None, RATE), ("empty", np.zeros(0, np.float32), RATE),
                 ("two channels", np.stack([clip, clip], axis=1), RATE), ("another rate", clip, 44100))
        for name, audio, rate in cases:
            with self.subTest(name):
                self.assertIs(voice_detector.cut_after_voice(audio, rate), audio)

    def test_without_a_working_detector_the_recording_is_left_alone(self):
        audio = _join(voice(3.0), room(6.0))

        def broken(*_args):
            raise RuntimeError("no model")

        with patch.object(voice_detector, "_session", None), patch.object(voice_detector, "_open", broken):
            self.assertIs(voice_detector.cut_after_voice(audio, RATE), audio)
        with patch.object(voice_detector, "_chances", broken):
            self.assertIs(voice_detector.cut_after_voice(audio, RATE), audio)
        answers = [voice_detector._chances(voice_detector._load(), audio), RuntimeError("no memory")]
        with patch.object(voice_detector, "_chances", side_effect=answers):  # it fails after it found the voice
            self.assertIs(voice_detector.cut_after_voice(audio, RATE), audio)


class TestLocalWhisperFilter(unittest.TestCase):
    """faster-whisper removes the parts without a voice from a recording of 8 s or more."""

    def _filtered(self, audio, forced=False):
        asked = []

        def decode(_audio, **options):
            asked.append(options["vad_filter"])
            return iter([SimpleNamespace(text=" ok")]), None

        whisper = transcriber.WhisperTranscriber.__new__(transcriber.WhisperTranscriber)
        whisper._idle_release, whisper.model = False, SimpleNamespace(transcribe=decode)
        with patch.object(Config, "WHISPER_VAD", forced):
            whisper.transcribe(audio)
        return asked

    def test_a_whispered_recording_is_not_filtered(self):
        said = whisper(9.0) + room(9.0)
        self.assertEqual(self._filtered(said), [False])
        self.assertEqual(self._filtered(_join(voice(0.3), said)), [False])  # one word aloud

    def test_every_other_long_recording_is(self):
        for name, audio in (("voice", _join(voice(4.0), typing(6.0))), ("quiet", room(9.0)), ("typing", typing(9.0))):
            with self.subTest(name):
                self.assertEqual(self._filtered(audio), [True])

    def test_the_setting_wins(self):
        self.assertEqual(self._filtered(whisper(9.0), forced=True), [True])


class TestVoiceHeard(unittest.TestCase):
    def test_one_short_word_is_a_voice(self):
        for seconds in (0.25, 1.0):
            self.assertTrue(voice_detector.voice_heard(_join(room(0.6), voice(seconds), room(12.0)), RATE))

    def test_other_sounds_are_not(self):
        for name, audio in (("quiet", room(12.0)), ("typing", typing(4.0)), ("breath", breath(4.0)),
                            ("a path", "clip.wav"), ("nothing", None), ("empty", np.zeros(0, np.float32))):
            with self.subTest(name):
                self.assertFalse(voice_detector.voice_heard(audio, RATE))


class TestVoiceMeter(unittest.TestCase):
    def test_it_counts_the_voice_between_two_samples(self):
        audio = _join(room(1.0), voice(3.0), typing(12.0), voice(2.0))
        seconds = voice_detector.voice_meter(audio, RATE)
        self.assertAlmostEqual(seconds(0, audio.size, 99.0), 5.0, delta=0.4)
        self.assertAlmostEqual(seconds(0, 6 * RATE, 99.0), 3.0, delta=0.3)
        self.assertLess(seconds(int(5.5 * RATE), 15 * RATE, 99.0), 0.1)
        self.assertGreaterEqual(seconds(0, audio.size, 1.0), 1.0)

    def test_without_a_detector_it_hears_nothing(self):
        def broken(*_args):
            raise RuntimeError("no model")

        audio = _join(voice(3.0), room(3.0))
        with patch.object(voice_detector, "_session", None), patch.object(voice_detector, "_open", broken):
            self.assertEqual(voice_detector.voice_meter(audio, RATE)(0, audio.size, 1.0), 0.0)
        self.assertEqual(voice_detector.voice_meter("clip.wav", RATE)(0, 10, 1.0), 0.0)


class TestCost(unittest.TestCase):
    def test_a_cloud_only_install_loads_no_whisper(self):
        code = ("import json, sys; sys.path[:0] = [%r, %r]\n"
                "import numpy as np, voice_detector\n"
                "from tests.voice_sounds import RATE, room, voice\n"
                "clip = np.concatenate([voice(3.0), room(6.0)])\n"
                "cut = voice_detector.cut_after_voice(clip, RATE)\n"
                "print(json.dumps([cut.size < clip.size, sorted({'faster_whisper', 'ctranslate2', 'av'} & set(sys.modules))]))"
                % (str(APP), str(APP.parent)))
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                              env=dict(os.environ))
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        self.assertEqual(json.loads(done.stdout.strip().splitlines()[-1]), [True, []])

    def test_importing_the_module_loads_no_runtime(self):
        code = "import sys; sys.path.insert(0, %r)\nimport voice_detector\nprint('onnxruntime' in sys.modules)" % str(APP)
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.stdout.strip(), "False", done.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
