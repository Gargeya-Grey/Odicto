"""Cut a recording at its pauses so each piece can keep its own language.

Whisper picks one language for each 30 s window. When a speaker switches
language inside one recording, the other language comes back translated or
dropped (docs/engineering-notes.md, "Speech keeps the spoken language").
Pieces cut at pauses are transcribed separately, so each one detects its own
language.

A piece must hold enough voice (``voice_detector.voice_meter``): Whisper writes
"Thank you for watching" for a piece of noise, and guesses the language of one
short word. The cut is safe to miss: a recording with no clear pause stays one
piece, which is the old behaviour.
"""

from typing import Callable, List, Optional, Sequence, Tuple

import numpy as np

FRAME_SECONDS = 0.02
# A pause this long is a cut candidate. Pauses inside a sentence are shorter.
MIN_PAUSE_SECONDS = 0.45
# Language detection on less audio is unreliable; Groq also bills 10 s minimum.
MIN_PIECE_SECONDS = 2.5
# Voice, not length: with 1 s of voice Whisper named a wrong language for 29 of 80 real Hindi
# speakers, with 2 s for 8, and more voice helped little.
MIN_PIECE_VOICE_SECONDS = 2.0
# Each piece is one request; the Groq free tier allows 20 requests a minute.
MAX_PIECES = 4
# Loud and quiet frames must differ this much before any frame counts as a pause.
MIN_DYNAMIC_RANGE_DB = 12.0
# Silence threshold, as a share of the way from the quiet floor to the loud level.
PAUSE_LEVEL_SHARE = 0.3
# The quiet floor is the quietest window this long, so one short pause in a long clip counts.
FLOOR_WINDOW_SECONDS = 0.2
# Frames below this are digital silence (padding), not the room's noise floor.
DIGITAL_SILENCE_DB = -90.0

# Scripts written without spaces between words.
_NO_SPACE_RANGES = (
    (0x0E00, 0x0EFF),  # Thai, Lao
    (0x1000, 0x109F),  # Myanmar
    (0x1780, 0x17FF),  # Khmer
    (0x3040, 0x30FF),  # Hiragana, Katakana
    (0x3400, 0x4DBF),  # CJK extension A
    (0x4E00, 0x9FFF),  # CJK unified
    (0xF900, 0xFAFF),  # CJK compatibility
    (0xFF61, 0xFF9F),  # Half-width Katakana (full-width digits and Latin keep their spaces)
)


# Frames measured per block, so a long recording is never copied whole.
_LEVEL_BLOCK_FRAMES = 4096


def _frame_levels_db(audio: np.ndarray, frame: int) -> np.ndarray:
    count = audio.size // frame
    levels = np.empty(count, dtype=np.float64)
    for first in range(0, count, _LEVEL_BLOCK_FRAMES):
        last = min(count, first + _LEVEL_BLOCK_FRAMES)
        block = audio[first * frame : last * frame].astype(np.float64).reshape(last - first, frame)
        levels[first:last] = np.sqrt(np.mean(block * block, axis=1))
    return 20.0 * np.log10(np.maximum(levels, 1e-9))


def _pauses(quiet: np.ndarray, min_frames: int) -> List[Tuple[int, int]]:
    """(start, end) frame runs of quiet frames, not touching either edge."""
    runs: List[Tuple[int, int]] = []
    start = -1
    for i, q in enumerate(quiet):
        if q and start < 0:
            start = i
        elif not q and start >= 0:
            if start > 0 and i - start >= min_frames:
                runs.append((start, i))
            start = -1
    return runs


def _leaves_noise_alone(voice_seconds: Callable[[int, int, float], float], lower: int, cut: int, upper: int) -> bool:
    """True when a cut would leave a side without enough voice.

    No voice on either side means that the detector does not hear this speaker, so it has no say.
    """
    left = voice_seconds(lower, cut, MIN_PIECE_VOICE_SECONDS)
    right = voice_seconds(cut, upper, MIN_PIECE_VOICE_SECONDS)
    return max(left, right) > 0 and min(left, right) < MIN_PIECE_VOICE_SECONDS


def split_at_pauses(
    audio: np.ndarray, sample_rate: int,
    voice_seconds: Optional[Callable[[int, int, float], float]] = None,
) -> List[Tuple[int, int]]:
    """Return contiguous ``(start, end)`` sample ranges that cover ``audio``.

    Cuts fall in the middle of the longest pauses, keep every piece at least
    ``MIN_PIECE_SECONDS`` long, and make at most ``MAX_PIECES`` pieces. No
    sample is dropped. With ``voice_seconds`` every piece also holds at least
    ``MIN_PIECE_VOICE_SECONDS`` of voice.
    """
    total = int(audio.size) if isinstance(audio, np.ndarray) else 0
    whole = [(0, total)]
    rate = int(sample_rate or 0)
    if not isinstance(audio, np.ndarray) or audio.ndim != 1 or rate <= 0:
        return whole
    min_piece = int(MIN_PIECE_SECONDS * rate)
    if total < 2 * min_piece:
        return whole
    frame = max(1, int(FRAME_SECONDS * rate))
    levels = _frame_levels_db(audio, frame)
    if levels.size == 0 or not np.all(np.isfinite(levels)):
        return whole
    window = max(1, int(round(FLOOR_WINDOW_SECONDS / FRAME_SECONDS)))
    if levels.size < window:
        return whole
    kernel = np.ones(window) / window
    digital_frames = levels <= DIGITAL_SILENCE_DB
    smooth = np.convolve(levels, kernel, mode="valid")
    digital = np.convolve(digital_frames.astype(np.float64), kernel, mode="valid")
    heard = smooth[digital < 1e-9]
    if heard.size == 0:
        return whole
    floor = float(heard.min())
    loud = float(np.percentile(levels, 95))
    if loud - floor >= MIN_DYNAMIC_RANGE_DB:
        quiet = (levels < floor + PAUSE_LEVEL_SHARE * (loud - floor)) | digital_frames
    else:
        # A noise-gated microphone: only exact silence marks a pause. Edge padding never
        # forms a cut, because a pause must have sound on both sides.
        quiet = digital_frames
    min_frames = max(1, int(round(MIN_PAUSE_SECONDS / FRAME_SECONDS)))
    runs = _pauses(quiet, min_frames)
    # Longest pause first: long pauses are sentence ends, where switches happen.
    runs.sort(key=lambda run: (run[0] - run[1], run[0]))
    cuts: List[int] = []
    for start, end in runs:
        if len(cuts) + 1 >= MAX_PIECES:
            break
        cut = ((start + end) // 2) * frame
        edges = sorted(cuts + [0, total])
        lower = max(e for e in edges if e < cut)
        upper = min(e for e in edges if e > cut)
        if cut - lower < min_piece or upper - cut < min_piece:
            continue
        if voice_seconds is not None and _leaves_noise_alone(voice_seconds, lower, cut, upper):
            continue
        cuts.append(cut)
    if not cuts:
        return whole
    edges = [0] + sorted(cuts) + [total]
    return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]


def _no_space(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in _NO_SPACE_RANGES)


def join_pieces(texts: Sequence[str]) -> str:
    """Join piece transcripts in order: one space, none between no-space scripts."""
    out = ""
    for text in texts:
        part = (text or "").strip()
        if not part:
            continue
        if out and not (_no_space(out[-1]) and _no_space(part[0])):
            out += " "
        out += part
    return out
