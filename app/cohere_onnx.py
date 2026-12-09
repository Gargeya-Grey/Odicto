"""Local Cohere Transcribe 2 Nano inference via ONNX Runtime (zero PyTorch / transformers).

Runs ``AugmentedHearing/cohere-transcribe-2.0-nano-onnx`` (Apache 2.0) using the
``onnxruntime``, ``numpy``, and ``huggingface_hub`` packages Odicto already ships.
Supports 14 languages (ar, de, el, en, es, fr, it, ja, ko, nl, pl, pt, vi, zh) and both
clean (smart) and verbatim transcription modes.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

COHERE_NANO_REPO = "AugmentedHearing/cohere-transcribe-2.0-nano-onnx"
COHERE_LANGUAGES: Tuple[str, ...] = (
    "ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh",
)
COHERE_REQUIRED_FILES: Tuple[str, ...] = (
    "preprocessor.onnx",
    "encoder.int8.onnx",
    "decoder.int8.onnx",
    "vocab.txt",
)
SAMPLE_RATE = 16000
CHUNK_SECONDS = 28.0


def cohere_weights_cached(repo_id: str = COHERE_NANO_REPO) -> bool:
    """True when every required ONNX file is already in the local Hugging Face cache."""
    try:
        from huggingface_hub import snapshot_download

        folder = Path(snapshot_download(repo_id, local_files_only=True))
        return all((folder / name).is_file() for name in COHERE_REQUIRED_FILES)
    except Exception:
        return False


def download_cohere_weights(repo_id: str = COHERE_NANO_REPO) -> Path:
    """Ensure the ONNX snapshot is present in the Hugging Face cache and return its folder."""
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(repo_id))


def _load_vocab(path: Path) -> Tuple[Dict[str, int], Dict[int, str]]:
    vocab: Dict[str, int] = {}
    id_to_piece: Dict[int, str] = {}
    with open(path, "r", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if not line:
                continue
            piece, idx_str = line.rsplit(" ", 1)
            idx = int(idx_str)
            vocab[piece] = idx
            id_to_piece[idx] = piece
    return vocab, id_to_piece


def _language_token(language: str, vocab: Dict[str, int]) -> str:
    code = (language or "").strip().lower().split("-")[0].split("_")[0]
    if code in COHERE_LANGUAGES:
        tok = f"<|{code}|>"
        if tok in vocab:
            return tok
    return "<|unklang|>"


class CohereOnnxModel:
    """Thread-safe ONNX Runtime wrapper for Cohere Transcribe 2 Nano (CPU)."""

    def __init__(self, repo_dir: Path, cpu_threads: Optional[int] = None) -> None:
        import onnxruntime as ort

        self._dir = Path(repo_dir)
        self._lock = threading.Lock()
        self._vocab, self._id_to_piece = _load_vocab(self._dir / "vocab.txt")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, cpu_threads or min(4, os.cpu_count() or 4))
        providers = ["CPUExecutionProvider"]
        self._pre = ort.InferenceSession(str(self._dir / "preprocessor.onnx"), opts, providers=providers)
        self._enc = ort.InferenceSession(str(self._dir / "encoder.int8.onnx"), opts, providers=providers)
        self._dec = ort.InferenceSession(str(self._dir / "decoder.int8.onnx"), opts, providers=providers)

    def _decode_chunk(self, chunk: np.ndarray, language: str, clean: bool, max_tokens: int) -> str:
        wf = np.asarray(chunk, dtype=np.float32).reshape(1, -1)
        if wf.size == 0 or not np.any(wf):
            return ""
        feats = self._pre.run(None, {"waveform": wf})[0]
        cross_k, cross_v, _word_starts = self._enc.run(None, {"features": feats})
        mode_tok = "<|clean|>" if clean else "<|verbatim|>"
        lang_tok = _language_token(language, self._vocab)
        prompt_toks = ["\u2581", "<|startofcontext|>", "<|startoftranscript|>", "<|pnc|>", mode_tok, lang_tok]
        prompt_ids = [self._vocab[t] for t in prompt_toks if t in self._vocab]
        past_k = np.zeros((4, 1, 4, 0, 128), dtype=np.float32)
        past_v = np.zeros((4, 1, 4, 0, 128), dtype=np.float32)
        eos = self._vocab.get("<|endoftext|>", 3)
        nospeech = self._vocab.get("<|nospeech|>", 1)
        cur = np.array([prompt_ids], dtype=np.int64)
        out_ids: List[int] = []
        for _ in range(max_tokens):
            logits, past_k, past_v = self._dec.run(None, {
                "input_ids": cur,
                "past_k": past_k,
                "past_v": past_v,
                "cross_k": cross_k,
                "cross_v": cross_v,
            })
            nxt = int(np.argmax(logits[0]))
            if nxt == eos:
                break
            if nxt == nospeech and not out_ids:
                return ""
            out_ids.append(nxt)
            cur = np.array([[nxt]], dtype=np.int64)
        pieces = [
            self._id_to_piece.get(i, "")
            for i in out_ids
            if not self._id_to_piece.get(i, "").startswith("<|")
        ]
        return "".join(pieces).replace("\u2581", " ").strip()

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str = "",
        clean: bool = True,
        max_tokens: int = 384,
    ) -> str:
        """Transcribe mono 16 kHz float32 audio. Splits clips longer than 28 s."""
        arr = np.asarray(audio, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1, dtype=np.float32)
        arr = arr.reshape(-1)
        if arr.size == 0 or not np.any(arr):
            return ""
        chunk_samples = int(CHUNK_SECONDS * SAMPLE_RATE)
        parts: List[str] = []
        with self._lock:
            for start in range(0, arr.size, chunk_samples):
                text = self._decode_chunk(arr[start : start + chunk_samples], language, clean, max_tokens)
                if text:
                    parts.append(text)
        return " ".join(parts).strip()

    def close(self) -> None:
        with self._lock:
            self._pre = None
            self._enc = None
            self._dec = None
