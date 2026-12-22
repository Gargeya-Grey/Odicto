"""The stop key is often pressed while the last word still sounds: the recording then ends with the word.

The real recorder, voice detector and key handlers run. Time passes only while the app waits: every wait
plays that much of a tape into the microphone callback.
"""
import threading
import time
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import numpy as np

import voice_detector
from app_state import AppState
from config import Config
from recorder import AudioRecorder
from tests.test_reliability import app_fixture
from tests.voice_sounds import RATE, room, typing, voice

VOICE_ENDS = 3.0
SENTENCE = np.concatenate([room(0.4), voice(VOICE_ENDS - 0.4)])


class _Tape(threading.Event):
    """The app's closing event. ``wait`` plays the tape instead of waiting."""

    def __init__(self, recorder, audio):
        super().__init__()
        self.recorder, self.audio, self.at = recorder, audio, 0

    def wait(self, timeout=None):
        block = self.audio[self.at:self.at + round(timeout * RATE)]
        self.at += block.size
        if block.size:
            self.recorder._callback(block.reshape(-1, 1), block.size, None, None)
        return self.is_set()


class TestStopKey(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(Config, "PLAY_AUDIO_CUES", False))
        voice_detector.prewarm().join(30)

    def _seconds_recorded(self, audio, pressed_at, live=False, started_at=0.0, max_seconds=0):
        with patch("recorder.sd.InputStream"):
            recorder = AudioRecorder(sample_rate=RATE, channels=1, max_seconds=max_seconds)
        self.addCleanup(recorder.close)
        app = app_fixture()
        app.recorder, app.state, app.live_active, app._record_started_at = recorder, AppState.RECORDING, live, started_at
        app._keep_history = False
        app.process_and_paste = MagicMock()
        app._finish_live_session = MagicMock()
        self.heard_live = []
        if live:
            app._live_session = MagicMock()
            app._live_session.push_audio = self.heard_live.append
            recorder.add_chunk_listener(app._live_session.push_audio)
        app._closing = _Tape(recorder, audio)
        recorder.start()
        app._closing.wait(pressed_at)
        (app.on_live_toggle if live else app.on_release)()
        self.assertEqual(app.state, AppState.IDLE if started_at else AppState.PROCESSING)
        return app._closing.at / RATE

    def test_the_last_word_is_recorded_to_its_end(self):
        for live in (False, True):
            with self.subTest(live=live):
                recorded = self._seconds_recorded(np.concatenate([SENTENCE, room(3.0)]), VOICE_ENDS - 0.25, live)
                self.assertGreaterEqual(recorded, VOICE_ENDS)
                self.assertLess(recorded, VOICE_ENDS + 0.3)
                if live:  # the captions engine hears the last word too
                    self.assertAlmostEqual(sum(block.size for block in self.heard_live) / RATE, recorded, places=3)

    def test_a_speaker_who_goes_on_is_stopped_after_half_a_second(self):
        recorded = self._seconds_recorded(np.concatenate([SENTENCE, voice(5.0)]), 2.0)
        self.assertAlmostEqual(recorded, 2.5, delta=0.05)

    def test_the_stop_is_immediate_when_nobody_speaks(self):
        for name, ending in (("quiet", room(3.0)), ("typing", typing(3.0))):
            with self.subTest(name):
                pressed_at = VOICE_ENDS + 0.4
                self.assertEqual(self._seconds_recorded(np.concatenate([SENTENCE, ending]), pressed_at), pressed_at)

    def test_an_accidental_tap_is_not_made_longer(self):
        self.assertEqual(self._seconds_recorded(voice(3.0), 1.0, started_at=time.monotonic()), 1.0)

    def test_a_full_recording_has_nothing_to_wait_for(self):
        self.assertEqual(self._seconds_recorded(voice(3.0), 1.5, max_seconds=1.0), 1.5)

    def test_a_detector_that_is_not_loaded_never_delays_the_stop(self):
        with patch.object(voice_detector, "_session", None):
            self.assertEqual(self._seconds_recorded(voice(3.0), 1.0), 1.0)


if __name__ == "__main__":
    unittest.main()
