"""Unit tests for Cohere Transcribe 2 Nano (ONNX) and local live captions."""

from __future__ import annotations

import os
import sys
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
from config import Config  # noqa: E402
from local_live import LocalLiveSession  # noqa: E402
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
        self.assertIn("dictation", family.delete_warning(row, {"STT_PROVIDER": "cohere"}).lower())

    def test_config_accepts_cohere_provider(self):
        self.assertTrue(Config.stt_has_credentials("cohere"))
        with mock.patch.object(Config, "STT_PROVIDER", "cohere"):
            self.assertEqual(Config.effective_stt_provider(), "cohere")
            self.assertEqual(Config.stt_model_label(), "Cohere Transcribe 2 Nano")
        with mock.patch.object(Config, "LIVE_STT_PROVIDER", "cohere"):
            self.assertEqual(Config.effective_live_stt_provider(), "cohere")

    def test_transcriber_lazy_load_and_release(self):
        fake_model, _ = _make_fake_model([[250, 251, 3]])
        with mock.patch("cohere_onnx.download_cohere_weights", return_value=Path("/fake")), \
             mock.patch("cohere_onnx.CohereOnnxModel", return_value=fake_model):
            t = CohereTranscriber(idle_release=False)
            self.assertIsNone(t._model)
            out = t.transcribe(np.full(16000, 0.2, dtype=np.float32), mode="smart")
            self.assertEqual(out, "Hello world.")
            self.assertIs(t._model, fake_model)
            t.release()
            self.assertIsNone(t._model)


class TestLocalLiveSession(unittest.TestCase):
    def test_vad_emits_interim_and_final_on_stop(self):
        interims: list[str] = []
        finals: list[str] = []

        session = LocalLiveSession(
            transcribe_fn=lambda audio: "hello live",
            on_interim=interims.append,
            on_final=finals.append,
        )
        session.start()
        # Feed 0.4 s of speech (loud sine-like signal)
        speech = np.full(1600, 0.25, dtype=np.float32)
        for _ in range(4):
            session.push_audio(speech)
            time.sleep(0.03)
        final_text = session.stop(timeout=2.0)
        self.assertEqual(final_text, "hello live")
        self.assertTrue(len(finals) >= 1)
        self.assertEqual(finals[-1], "hello live")


if __name__ == "__main__":
    unittest.main()
