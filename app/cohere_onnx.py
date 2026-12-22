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
CHUNK_SECONDS = 28.0  # the most the model hears at once
CUT_SECONDS = 3.0  # a longer recording is cut at the quietest moment this near to 25 s


def cohere_folder(repo_id: str = COHERE_NANO_REPO) -> Path:
    """The model's folder in the local Hugging Face cache. Raises when it is not there: this never downloads."""
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(repo_id, local_files_only=True))


def cohere_weights_cached(repo_id: str = COHERE_NANO_REPO) -> bool:
    """True when every required ONNX file is already in the local Hugging Face cache."""
    try:
        from huggingface_hub import constants

        if not Path(constants.HF_HUB_CACHE, "models--" + repo_id.replace("/", "--")).is_dir():
            return False  # the tray menu asks too: the look below loads 13 MB
        folder = cohere_folder(repo_id)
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
        return self._text_of(out_ids)

    def _text_of(self, ids: List[int]) -> str:
        """Pieces to text, without the marks. A letter with no piece of its own comes as its UTF-8 bytes."""
        out = bytearray()
        for piece in (self._id_to_piece.get(i, "") for i in ids):
            if piece.startswith("<0x"):
                out.append(int(piece[3:5], 16))
            elif not piece.startswith("<|") and piece not in ("<unk>", "<pad>"):
                out += piece.encode("utf-8")
        return out.decode("utf-8", "ignore").replace("\u2581", " ").strip()

    def transcribe(
        self,
        audio: np.ndarray,
        *,
        language: str = "",
        clean: bool = True,
        max_tokens: int = 384,
    ) -> str:
        """Transcribe mono 16 kHz float32 audio.

        A clip longer than 28 s is cut in a pause, and no window is a short rest: the model
        invents a word for 100 ms of sound and refuses 5 ms.
        """
        arr = np.asarray(audio, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=1, dtype=np.float32)
        arr = arr.reshape(-1)
        if arr.size < SAMPLE_RATE // 10 or not np.any(arr):
            return ""
        windows = [(0, arr.size)]
        if arr.size > CHUNK_SECONDS * SAMPLE_RATE:
            from speech_engines import plan_parts

            windows = plan_parts(arr, CHUNK_SECONDS - CUT_SECONDS, CUT_SECONDS)
        parts: List[str] = []
        with self._lock:
            for start, end in windows:
                text = self._decode_chunk(arr[start:end], language, clean, max_tokens)
                if text:
                    parts.append(text)
        return " ".join(parts).strip()

    def close(self) -> None:
        with self._lock:
            self._pre = None
            self._enc = None
            self._dec = None
