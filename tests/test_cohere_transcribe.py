"""Unit tests for Cohere Transcribe 2 Nano (ONNX) and local live captions."""

from __future__ import annotations

import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import cohere_onnx  # noqa: E402
import local_models  # noqa: E402
from config import Config, normalize_stt_provider  # noqa: E402
from local_live import LocalLiveSession  # noqa: E402
from tests.test_reliability import app_fixture  # noqa: E402
from transcriber import CohereTranscriber  # noqa: E402


class _FakeOrtSession:
    """Minimal ONNX Runtime InferenceSession stand-in."""

    def __init__(self, handler):
        self._handler = handler

    def run(self, _outputs, inputs):
        return self._handler(inputs)


def _make_fake_model(tokens_per_chunk: list[list[int]]):
    """Build a CohereOnnxModel backed by fake ORT sessions (no weights on disk)."""
    vocab = ["<|pad|>"] * 300
    vocab[1] = "<|nospeech|>"
    vocab[3] = "<|endoftext|>"
    vocab[4] = "<|startoftranscript|>"
    vocab[5] = "<|pnc|>"
    vocab[7] = "<|startofcontext|>"
    vocab[21] = "<|unklang|>"
    vocab[50] = "<|en|>"
    vocab[221] = "<|verbatim|>"
    vocab[222] = "<|clean|>"
    vocab[250] = "\u2581Hello"
    vocab[251] = "\u2581world."
    vocab[2] = "<unk>"
    vocab[260:263] = "<0xE3>", "<0x82>", "<0xA5>"  # one Japanese letter that has no piece of its own

    prompts_seen: list[list[int]] = []
    chunk_idx = [0]
    step_idx = [0]

    def pre_run(inputs):
        samples = inputs["waveform"].shape[1]
        return [np.zeros((1, max(1, samples // 160), 128), dtype=np.float32)]

    def enc_run(inputs):
        frames = inputs["features"].shape[1]
        ck = np.zeros((4, 1, 8, max(1, frames // 4), 128), dtype=np.float32)
        cv = np.zeros_like(ck)
        ws = np.zeros((1, frames), dtype=np.float32)
        step_idx[0] = 0
        return [ck, cv, ws]

    def dec_run(inputs):
        ids = inputs["input_ids"][0].tolist()
        if len(ids) > 1:
            prompts_seen.append(ids)
        seq = tokens_per_chunk[min(chunk_idx[0], len(tokens_per_chunk) - 1)]
        tok = seq[step_idx[0]] if step_idx[0] < len(seq) else 3
        step_idx[0] += 1
        if tok == 3:
            chunk_idx[0] += 1
        logits = np.full((1, len(vocab)), -10.0, dtype=np.float32)
        logits[0, tok] = 10.0
        past_len = inputs["past_k"].shape[3] + len(ids)
        pk = np.zeros((4, 1, 4, past_len, 128), dtype=np.float32)
        pv = np.zeros_like(pk)
        return [logits, pk, pv]

    model = cohere_onnx.CohereOnnxModel.__new__(cohere_onnx.CohereOnnxModel)
    model._dir = Path("/fake")
    model._vocab = {tok: idx for idx, tok in enumerate(vocab) if tok != "<|pad|>"}
    model._id_to_piece = {idx: tok for idx, tok in enumerate(vocab) if tok != "<|pad|>"}
    model._lock = __import__("threading").Lock()
    model._pre = _FakeOrtSession(pre_run)
    model._enc = _FakeOrtSession(enc_run)
    model._dec = _FakeOrtSession(dec_run)
    return model, prompts_seen


class TestCohereOnnxModel(unittest.TestCase):
    def test_transcribe_clean_and_verbatim_prompts(self):
        model, prompts = _make_fake_model([[250, 251, 3], [250, 251, 3]])
        audio = np.full(16000, 0.2, dtype=np.float32)
        text_clean = model.transcribe(audio, language="en", clean=True)
        text_verbatim = model.transcribe(audio, language="", clean=False)
        self.assertEqual(text_clean, "Hello world.")
        self.assertEqual(text_verbatim, "Hello world.")
        # Clean + en
        self.assertEqual(prompts[0], [7, 4, 5, 222, 50])
        # Verbatim + unklang
        self.assertEqual(prompts[1], [7, 4, 5, 221, 21])

    def test_silence_returns_empty(self):
        model, prompts = _make_fake_model([[250, 3]])
        silent = np.zeros(16000, dtype=np.float32)
        self.assertEqual(model.transcribe(silent), "")
        self.assertEqual(prompts, [])

    def test_nospeech_token_returns_empty(self):
        model, _ = _make_fake_model([[1, 3]])
        audio = np.full(16000, 0.2, dtype=np.float32)
        self.assertEqual(model.transcribe(audio), "")

    def test_long_audio_splits_into_28s_chunks(self):
        model, prompts = _make_fake_model([[250, 3], [251, 3]])
        audio = np.full(16000 * 35, 0.2, dtype=np.float32)
        text = model.transcribe(audio, language="en")
        self.assertEqual(text, "Hello world.")
        self.assertEqual(len(prompts), 2)

    def _windows(self, audio):
        """What the model is asked to hear, one array for each question."""
        model, _ = _make_fake_model([[250, 3]])
        heard, run = [], model._pre.run
        model._pre.run = lambda names, inputs: heard.append(inputs["waveform"][0]) or run(names, inputs)
        model.transcribe(audio)
        return heard

    def test_no_window_is_a_short_rest(self):
        # The real model refused a rest of 5 ms, which lost the whole dictation, and wrote "Yeah," for 100 ms.
        for rest in (1, 80, 1600, 8000):
            with self.subTest(rest=rest):
                audio = np.full(28 * 16000 + rest, 0.2, dtype=np.float32)
                sizes = [window.size for window in self._windows(audio)]
                self.assertEqual(sum(sizes), audio.size)
                self.assertGreaterEqual(min(sizes), 16000)
                self.assertLessEqual(max(sizes), 28 * 16000)

    def test_a_long_recording_is_cut_in_a_pause(self):
        audio = np.full(40 * 16000, 0.2, dtype=np.float32)
        pause = slice(int(24.0 * 16000), int(24.4 * 16000))
        audio[pause] = 0.001
        first, second = self._windows(audio)
        self.assertTrue(pause.start < first.size < pause.stop, first.size / 16000)

    def test_a_recording_of_28_s_is_heard_whole(self):
        self.assertEqual(len(self._windows(np.full(28 * 16000, 0.2, dtype=np.float32))), 1)

    def test_a_blink_of_sound_is_no_speech(self):
        self.assertEqual(self._windows(np.full(80, 0.2, dtype=np.float32)), [])

    def test_a_rare_letter_is_written_as_the_letter(self):
        model, _ = _make_fake_model([[250, 260, 261, 262, 2, 251, 3]])
        self.assertEqual(model.transcribe(np.full(16000, 0.2, dtype=np.float32)), "Hello\u30a5 world.")

    def test_close_releases_sessions(self):
        model, _ = _make_fake_model([[250, 3]])
        model.close()
        self.assertIsNone(model._pre)
        self.assertIsNone(model._enc)
        self.assertIsNone(model._dec)


class TestCohereConfigAndRegistry(unittest.TestCase):
    def test_cohere_registered_in_local_models(self):
        row = local_models.get_model("cohere-nano")
        self.assertIsNotNone(row)
        self.assertEqual(row.family, "cohere-onnx")
        family = local_models.FAMILIES[row.family]
        self.assertEqual(len(family.languages(row)), 14)
        self.assertIn("en", family.languages(row))
        self.assertNotIn("hi", family.languages(row))
        self.assertIn("idle", family.memory_note(row, {"STT_PROVIDER": "cohere"}))
        self.assertIn("transcribing a file", family.memory_note(row, {"STT_PROVIDER": "whisper"}))
        self.assertTrue(family.used_by_dictation(row, {"STT_PROVIDER": "cohere"}))
        self.assertFalse(family.used_by_dictation(row, {"STT_PROVIDER": "whisper"}))
        warning = family.delete_warning(row, {"STT_PROVIDER": "cohere"})
        self.assertIn("Dictation uses this model", warning)
        self.assertNotIn("download it again", warning)  # a dictation never downloads it
        # Only F7 uses it: nothing fails, and nothing goes to a service.
        self.assertEqual(family.delete_warning(row, {"STT_PROVIDER": "groq", "LIVE_STT_PROVIDER": "cohere"}),
                         "Live dictation uses this model. Without it, Whisper on this computer takes over.")

    def test_whisper_is_no_part_of_dictation_while_cohere_runs(self):
        row = local_models.get_model("tiny.en")
        family = local_models.FAMILIES[row.family]
        env = {"STT_PROVIDER": "cohere", "WHISPER_MODEL_SIZE": "tiny.en"}
        with mock.patch("cohere_onnx.cohere_weights_cached", return_value=True):
            self.assertFalse(family.used_by_dictation(row, env))
            self.assertEqual(family.delete_warning(row, env), "")
        with mock.patch("cohere_onnx.cohere_weights_cached", return_value=False):
            self.assertTrue(family.used_by_dictation(row, env))  # Whisper stands in for the missing model

    def test_a_saved_cohere_choice_is_read(self):
        # Setup writes this word. It used to be read as Whisper, without a message.
        self.assertEqual(normalize_stt_provider("cohere"), "cohere")
        self.assertEqual(normalize_stt_provider(" Cohere ", default="auto"), "cohere")

    def test_cohere_runs_when_its_model_is_on_this_computer(self):
        with mock.patch("cohere_onnx.cohere_weights_cached", return_value=True):
            self.assertTrue(Config.stt_has_credentials("cohere"))
            with mock.patch.object(Config, "STT_PROVIDER", "cohere"):
                self.assertEqual(Config.effective_stt_provider(), "cohere")
                self.assertEqual(Config.stt_model_label(), "Cohere Transcribe 2 Nano")
            with mock.patch.object(Config, "LIVE_STT_PROVIDER", "cohere"):
                self.assertEqual(Config.effective_live_stt_provider(), "cohere")

    def test_cohere_without_its_model_gives_way_to_whisper(self):
        """Somebody who chose an engine on this computer has not agreed to send the recording anywhere."""
        with mock.patch("cohere_onnx.cohere_weights_cached", return_value=False), \
             mock.patch.object(Config, "GROQ_API_KEY", "gsk-test"):
            with mock.patch.object(Config, "STT_PROVIDER", "cohere"):
                self.assertEqual(Config.effective_stt_provider(), "whisper")
            with mock.patch.object(Config, "LIVE_STT_PROVIDER", "cohere"), \
                 mock.patch.object(Config, "STT_PROVIDER", "groq"):
                self.assertEqual(Config.effective_live_stt_provider(), "whisper")

    def test_a_dictation_never_downloads_the_model(self):
        downloads = []

        def hub(_repo, *, local_files_only=False, **_):
            if not local_files_only:
                downloads.append(1)
            raise FileNotFoundError("not in the cache")

        with mock.patch("huggingface_hub.snapshot_download", hub), self.assertRaises(FileNotFoundError):
            CohereTranscriber(idle_release=False).transcribe(np.full(16000, 0.2, dtype=np.float32))
        self.assertEqual(downloads, [])

    def test_transcriber_lazy_load_and_release(self):
        fake_model, _ = _make_fake_model([[250, 251, 3]])
        with mock.patch("cohere_onnx.cohere_folder", return_value=Path("/fake")), \
             mock.patch("cohere_onnx.CohereOnnxModel", return_value=fake_model):
            t = CohereTranscriber(idle_release=False)
            self.assertIsNone(t._model)
            out = t.transcribe(np.full(16000, 0.2, dtype=np.float32), mode="smart")
            self.assertEqual(out, "Hello world.")
            self.assertIs(t._model, fake_model)
            t.release()
            self.assertIsNone(t._model)

    def test_a_dictation_keeps_every_word_whatever_the_gemini_switch_says(self):
        # "Clean" drops "you know" and repeated words, and Setup shows that switch only for Gemini.
        fake_model, prompts = _make_fake_model([[250, 251, 3]])
        with mock.patch("cohere_onnx.cohere_folder", return_value=Path("/fake")), \
             mock.patch("cohere_onnx.CohereOnnxModel", return_value=fake_model), \
             mock.patch.object(Config, "GEMINI_TRANSCRIBE_MODE", "smart"):
            CohereTranscriber(idle_release=False).transcribe(np.full(16000, 0.2, dtype=np.float32))
        self.assertIn(221, prompts[0])  # <|verbatim|>

    def test_the_model_loads_while_the_user_speaks(self):
        loaded = threading.Event()
        with mock.patch("cohere_onnx.cohere_folder", return_value=Path("/fake")), \
             mock.patch("cohere_onnx.CohereOnnxModel", side_effect=lambda *_: loaded.set() or mock.MagicMock()):
            t = CohereTranscriber(idle_release=False)
            t.prewarm()
            self.assertTrue(loaded.wait(3.0))


SPEECH = np.repeat(np.float32([0.25, 0.001]), 512)  # loud and quiet by turns, as speech is
SILENCE = np.zeros(1024, dtype=np.float32)


class TestLocalLiveSession(unittest.TestCase):
    """The captions of an engine on this computer. The recording itself makes the text."""

    def _session(self, hear):
        self.captions, self.sentences = [], []
        session = LocalLiveSession(transcribe_fn=hear, on_interim=self.captions.append,
                                   on_final=self.sentences.append)
        self.addCleanup(session.stop)
        session.start()
        return session

    def _until(self, happened, seconds=3.0):
        end = time.monotonic() + seconds
        while not happened() and time.monotonic() < end:
            time.sleep(0.005)
        return happened()

    def test_words_show_while_the_user_speaks_and_settle_after_a_pause(self):
        session = self._session(lambda audio: "hello live")
        for _ in range(8):
            session.push_audio(SPEECH)
        self.assertTrue(self._until(lambda: self.captions))
        for _ in range(17):  # a pause of just over a second ends the sentence
            session.push_audio(SILENCE)
        self.assertTrue(self._until(lambda: self.sentences))
        self.assertEqual((self.captions[0], self.sentences), ("hello live", ["hello live"]))

    def test_a_slow_computer_hears_all_it_missed_at_once(self):
        """One caption for each block fell further behind with every word."""
        heard, first, go_on = [], threading.Event(), threading.Event()

        def hear(audio):
            heard.append(audio.size)
            first.set()
            go_on.wait(3.0)
            return "words"

        session = self._session(hear)
        for _ in range(8):
            session.push_audio(SPEECH)
        self.assertTrue(first.wait(3.0))
        for _ in range(40):  # spoken while the first caption is made
            session.push_audio(SPEECH)
        time.sleep(0.4)  # the next caption is due
        go_on.set()
        self.assertTrue(self._until(lambda: len(heard) > 1))
        self.assertEqual(heard[1], 48 * 1024)

    def test_stop_waits_for_nothing_and_asks_for_nothing_more(self):
        asked, busy, release = [], threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hear(audio):
            asked.append(audio.size)
            busy.set()
            release.wait(5.0)
            return "too late"

        session = self._session(hear)
        for _ in range(30):
            session.push_audio(SPEECH)
        self.assertTrue(busy.wait(3.0))
        started = time.monotonic()
        self.assertEqual(session.stop(timeout=4.0, final_wait_s=2.5), "")  # the call main.py makes
        self.assertLess(time.monotonic() - started, 1.0)
        release.set()
        session._thread.join(3.0)
        self.assertEqual(len(asked), 1)

    def test_f7_inserts_the_words_of_the_whole_recording(self):
        """F7 stop ended in an error with this engine, and the words were gone. A caption can also hold
        words nobody said: the real model wrote some for a cough."""
        app = app_fixture()
        app.live_preview = "caption words"
        app.transcriber = mock.MagicMock(spec=["transcribe"])
        app.transcriber.transcribe.return_value = "the whole recording"
        session = self._session(lambda audio: "caption words")
        with mock.patch.object(Config, "effective_stt_provider", return_value="cohere"), \
             mock.patch.object(Config, "effective_live_stt_provider", return_value="cohere"), \
             mock.patch("main.paste_text") as paste:
            app._finish_live_session(session, np.full(32000, 0.2, dtype=np.float32), app._live_epoch)
        self.assertEqual([call.args[0] for call in paste.call_args_list], ["the whole recording"])


if __name__ == "__main__":
    unittest.main()
