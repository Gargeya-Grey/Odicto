"""Subtitle cues from timed speech, and the SRT, WebVTT and plain-text files made from them.

Pure: no Qt, no Whisper, no I/O. The file transcription worker turns faster-whisper output into
``Segment`` values; this module groups the words into cues a viewer can read, and formats them.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence

MAX_LINE_CHARS = 42
MAX_LINES = 2
MAX_CUE_CHARS = 80  # two lines of MAX_LINE_CHARS always fit this, even when a space is badly placed
MAX_CUE_SECONDS = 6.0
PAUSE_SECONDS = 0.7  # a silence this long between two words starts a new cue
MIN_SENTENCE_CUE_SECONDS = 1.0  # a sentence end closes a cue only when the cue has lasted this long
MIN_CUE_MS = 300  # a zero-length word still shows for this long, unless the next cue starts first

_SENTENCE_END = tuple(".?!…。？！")
_CLAUSE_END = tuple(",;:，、；：")


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str
    words: tuple = ()


# How exactly an engine timed its words. Ordered: a result is only as good as its weakest part.
TIMING_RANK = {"none": 0, "segment": 1, "word": 2}


@dataclass(frozen=True)
class TranscribeResult:
    """What one engine heard in one stretch of audio.

    ``segments`` are timed from the start of that stretch. ``timing`` says how finely: ``word`` (every
    word has times), ``segment`` (only phrases do) or ``none`` (text only; ``segments`` is empty and
    ``plain_text`` holds the words). Both local families and cloud adapters return this one shape.
    """

    segments: List[Segment] = field(default_factory=list)
    plain_text: str = ""
    timing: str = "word"
    language: str = ""


class EngineError(Exception):
    """A speech engine could not finish. ``code`` is one of ``ENGINE_ERROR_CODES``.

    ``retry_after`` is the seconds a rate-limited provider asked us to wait, when it said. The
    message is the code only: an exception message from a provider can quote the audio's words.
    """

    def __init__(self, code: str, retry_after: Optional[float] = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after
        self.partial: Optional["TranscribeResult"] = None  # what finished parts heard, when some did


ENGINE_ERROR_CODES = frozenset({
    "rate_limited", "key_rejected", "key_missing", "part_too_large", "network", "engine_unavailable",
    "model_download", "model_load", "bad_option", "destination_changed", "redirected", "failed"})


def observed_timing(segments: Sequence[Segment]) -> str:
    """How finely ``segments`` are really timed, whatever the engine claimed: ``word`` only when EVERY segment that
    has text has usable words (they spell it), ``segment`` when at least one of them has a time span, else ``none``.
    A result is only as good as its weakest part, so one phrase-timed segment makes the label ``segment``."""
    texted = [seg for seg in segments if clean_text(seg.text)]
    if not texted:
        return "none"
    if all(usable_words(seg) for seg in texted):
        return "word"
    if any(seg.end > seg.start for seg in texted):
        return "segment"
    return "none"


def _weakest(first: str, second: str) -> str:
    return first if TIMING_RANK[first] <= TIMING_RANK[second] else second


def merge_results(parts: Sequence[tuple]) -> TranscribeResult:
    """One result from ``(offset_seconds, TranscribeResult)`` parts, in order.

    Times are shifted by each part's offset. The merged timing is the weakest part that has words: a
    single text-only part makes the whole job text only, because cues cannot be built across it. A part is
    as fine as its weakest segment (``observed_timing``), so a mix of word-timed and phrase-timed
    segments is labelled ``segment``.
    """
    segments: List[Segment] = []
    texts: List[str] = []
    timing, language = "word", ""
    for offset, result in parts:
        text = clean_text(result.plain_text) or clean_text(" ".join(s.text for s in result.segments))
        has_words = bool(text)
        declared = result.timing if result.timing in TIMING_RANK else "none"
        part_timing = _weakest(declared, observed_timing(result.segments))
        if has_words and TIMING_RANK[part_timing] < TIMING_RANK[timing]:
            timing = part_timing
        language = language or result.language
        if text:
            texts.append(text)
        for seg in result.segments:
            segments.append(Segment(
                seg.start + offset, seg.end + offset, seg.text,
                tuple(Word(w.start + offset, w.end + offset, w.text) for w in seg.words)))
    if not texts:
        return TranscribeResult([], "", "word", language)  # silence is not "no timings"
    if timing == "none":
        return TranscribeResult([], " ".join(texts), "none", language)
    return TranscribeResult(segments, " ".join(texts), timing, language)


@dataclass(frozen=True)
class Cue:
    """One subtitle. ``text`` is one line as spoken; the SRT and VTT writers wrap it for the screen."""

    start_ms: int
    end_ms: int
    text: str


def clean_text(text: str) -> str:
    """One line of printable text: control characters removed, runs of white space made one space."""
    text = str(text or "").replace("\t", " ").replace("\n", " ")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cc")
    return " ".join(text.split())


def _split_long(word: Word) -> List[Word]:
    """A token longer than one line becomes line-sized pieces with times shared out by length."""
    text = word.text
    body = text.strip()
    if len(body) <= MAX_LINE_CHARS:
        return [word]
    lead = " " if text[:1].isspace() else ""
    pieces = [body[i:i + MAX_LINE_CHARS] for i in range(0, len(body), MAX_LINE_CHARS)]
    return _spread(word.start, word.end, [lead + pieces[0]] + pieces[1:])


def _spread(start: float, end: float, texts: Sequence[str]) -> List[Word]:
    """Words that share ``start``..``end`` in proportion to their length."""
    total = sum(max(1, len(t.strip())) for t in texts) or 1
    out, at = [], start
    for text in texts:
        share = (end - start) * max(1, len(text.strip())) / total
        out.append(Word(at, at + share, text))
        at += share
    return out


# Scripts written without spaces between words: Thai, Lao, Myanmar, Khmer, Japanese kana,
# CJK ideographs, Hangul syllables and full-width forms.
_UNSPACED_RANGES = ((0x0E00, 0x0EFF), (0x1000, 0x109F), (0x1780, 0x17FF), (0x3040, 0x30FF),
                    (0x3400, 0x9FFF), (0xAC00, 0xD7AF), (0xF900, 0xFAFF), (0xFF00, 0xFFEF))


def _unspaced_script(text: str) -> bool:
    return any(low <= ord(ch) <= high for ch in text for low, high in _UNSPACED_RANGES)


def spoken_word(text: str) -> str:
    """A bare word from a cloud answer, with the leading space cues are joined by (none in unspaced scripts)."""
    body = str(text or "").strip()
    if not body or text[:1].isspace() or _unspaced_script(body):
        return str(text or body)
    return " " + body


def _squash(text) -> str:
    """``text`` with every kind of white space removed and nothing else changed: case, punctuation and symbols stay."""
    return "".join(unicodedata.normalize("NFC", str(text or "")).split())


def spells(text: str, parts: Iterable) -> bool:
    """The one rule for whether a list of timed words (or segments) records ALL of ``text``: joined, they
    reproduce it exactly, apart from white space. Case, punctuation and symbols count ("$10.50." is not "1050"),
    and a missing word never passes. Every engine, local and cloud, goes through this one test."""
    spoken = _squash(text)
    return bool(spoken) and spoken == "".join(_squash(getattr(p, "text", p)) for p in parts)


def usable_words(segment: Segment) -> tuple:
    """The segment's word timings, or ``()`` when they cannot be trusted: they are used only when they spell the
    segment's own text. A segment with no text of its own is the words (a provider that sent only words)."""
    words = tuple(w for w in (segment.words or ()) if clean_text(w.text))
    if not words:
        return ()
    if not clean_text(segment.text) or spells(segment.text, words):
        return words
    return ()


@dataclass(frozen=True)
class _Piece(Word):
    """A word as ``build_cues`` uses it. ``glued`` is true when the segment's own text has no space between this
    piece and the one before it (the ``50`` of ``$10.50``, listed as its own word): a cue may not start here."""

    glued: bool = False


def _word_starts(text: str, words: Sequence[Word]) -> List[int]:
    """Where each word begins in ``text``. ``spells(text, words)`` holds, so the words, joined, are the non-space
    characters of ``text`` in order; walk those characters. ``text`` must be in NFC (the form ``spells`` compares)."""
    starts, at, size = [], 0, len(text)
    for word in words:
        while at < size and text[at].isspace():
            at += 1
        starts.append(at)
        left = len(_squash(word.text))
        while left > 0 and at < size:
            if not text[at].isspace():
                left -= 1
            at += 1
    return starts


def _timed_pieces(segment: Segment, words: Sequence[Word]) -> List[_Piece]:
    """The segment's own text cut at its word boundaries: the words give the times and nothing else. Whatever
    spacing, digits and symbols the segment has stay as written, however a provider split them into words."""
    text = unicodedata.normalize("NFC", segment.text)
    starts = _word_starts(text, words)
    if not clean_text(text) or len(starts) != len(words):
        return [_Piece(float(w.start), float(w.end), w.text) for w in words]
    first = text[starts[0]:starts[0] + 1]
    # Segments are joined by a space, as the words of a spaced script always were (an unspaced script has none).
    lead = "" if _unspaced_script(first) else " "
    ends = starts[1:] + [len(text)]
    pieces: List[_Piece] = []
    for i, (word, begin, end) in enumerate(zip(words, starts, ends)):
        cut = text[0 if i == 0 else begin:end]
        glued = i > 0 and begin > 0 and not text[begin - 1].isspace() \
            and not _unspaced_script(text[begin - 1]) and not _unspaced_script(text[begin])
        if i == 0 and not cut[:1].isspace():
            cut = lead + cut
        pieces.append(_Piece(float(word.start), float(word.end), cut, glued))
    return pieces


def _segment_words(segment: Segment) -> List[Word]:
    words = usable_words(segment)
    if not words:
        text = segment.text or ""
        if not clean_text(text):
            return []
        if " " in text.strip():
            texts = [" " + t for t in text.split()]
            return _spread(float(segment.start), float(segment.end), texts)
        whole = _spread(float(segment.start), float(segment.end), [text.strip()])[0]
        # A segment in a script written without spaces (Chinese, Japanese, Thai) is a sentence, not
        # a word: cut it into line-sized pieces so it can spread over several cues. Anything else
        # with no space (a web address) is one word and stays whole.
        return _split_long(whole) if _unspaced_script(whole.text) else [whole]
    # A real word, however long (a web address), stays whole so the text file never breaks it. The text is the
    # segment's own: word times never rewrite it (a segment with no text of its own is its words).
    if not clean_text(segment.text):
        return [Word(float(w.start), float(w.end), w.text) for w in words]
    return _timed_pieces(segment, words)


def wrap(text: str) -> str:
    """At most two lines of at most ``MAX_LINE_CHARS``, split at the most balanced space."""
    if len(text) <= MAX_LINE_CHARS:
        return text
    best = None
    for i, ch in enumerate(text):
        if ch != " ":
            continue
        top, bottom = text[:i], text[i + 1:]
        if len(top) <= MAX_LINE_CHARS and len(bottom) <= MAX_LINE_CHARS:
            score = abs(len(top) - len(bottom))
            if best is None or score < best[0]:
                best = (score, top, bottom)
    if best is not None:
        return best[1] + "\n" + best[2]
    if len(text) <= 2 * MAX_LINE_CHARS:
        middle = (len(text) + 1) // 2
        return text[:middle].rstrip() + "\n" + text[middle:].lstrip()
    # Only one unbroken token this long reaches here: more lines, none over the limit.
    return "\n".join(text[i:i + MAX_LINE_CHARS] for i in range(0, len(text), MAX_LINE_CHARS))


def _joined(words: Sequence[Word]) -> str:
    return clean_text("".join(w.text for w in words))


def _group(words: Sequence[Word]) -> List[List[Word]]:
    groups: List[List[Word]] = []
    current: List[Word] = []
    closing = False  # the last word ended a sentence or a clause: close the cue before the next word, unless glued
    for word in words:
        if current:
            pause = word.start - current[-1].end
            too_long = word.end - current[0].start > MAX_CUE_SECONDS
            too_wide = len(_joined(current + [word])) > MAX_CUE_CHARS
            glued = getattr(word, "glued", False)  # no space before it in the segment's text: never start a cue here
            if too_wide or (not glued and (closing or pause >= PAUSE_SECONDS or too_long)):
                groups.append(current)
                current = []
        current.append(word)
        tail = word.text.rstrip()
        lasted = current[-1].end - current[0].start
        closing = (tail.endswith(_SENTENCE_END) and lasted >= MIN_SENTENCE_CUE_SECONDS) \
            or (tail.endswith(_CLAUSE_END) and len(_joined(current)) >= MAX_LINE_CHARS)
    if current:
        groups.append(current)
    return groups


def _fix_times(cues: List[Cue]) -> List[Cue]:
    """Ordered cues that each last at least 1 ms and never overlap; a later cue trims the earlier."""
    cues = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
    timed = [[c.start_ms, max(c.end_ms, c.start_ms + (MIN_CUE_MS if c.end_ms <= c.start_ms else 0)), c.text]
             for c in cues]
    for i in range(len(timed) - 1):
        current, following = timed[i], timed[i + 1]
        if current[1] > following[0]:
            current[1] = max(following[0], current[0] + 1)
        if following[0] < current[1]:
            following[0] = current[1]
            following[1] = max(following[1], following[0] + 1)
    return [Cue(start, end, text) for start, end, text in timed]


def build_cues(segments: Iterable[Segment]) -> List[Cue]:
    """Readable subtitle cues: two short lines, a few seconds each, split at pauses and sentence ends."""
    words: List[Word] = []
    for segment in segments:
        words.extend(_segment_words(segment))
    cues = []
    for group in _group(words):
        text = _joined(group)
        if text:
            start = round(group[0].start * 1000)
            # A lone word Whisper stretched over a pause would otherwise stay on screen too long.
            end = min(round(group[-1].end * 1000), start + int(MAX_CUE_SECONDS * 1000))
            cues.append(Cue(start, end, text))
    return _fix_times(cues)


def _timestamp(ms: int, separator: str) -> str:
    ms = max(0, int(ms))
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return "%02d:%02d:%02d%s%03d" % (hours, minutes, seconds, separator, millis)


def _lines(text: str) -> List[str]:
    """The cue as screen lines: wrapped to two lines of ``MAX_LINE_CHARS``."""
    return [line for line in wrap(clean_text(text)).split("\n") if line]


def format_srt(cues: Sequence[Cue]) -> str:
    """SubRip: numbered blocks, comma milliseconds. Players read tags in SRT, so angle brackets are swapped."""
    blocks = []
    for number, cue in enumerate(cues, 1):
        body = "\n".join(line.replace("<", "‹").replace(">", "›") for line in _lines(cue.text))
        blocks.append("%d\n%s --> %s\n%s" % (
            number, _timestamp(cue.start_ms, ","), _timestamp(cue.end_ms, ","), body))
    return "\n\n".join(blocks) + "\n" if blocks else ""


def format_vtt(cues: Sequence[Cue]) -> str:
    """WebVTT: a header, dot milliseconds, and HTML escapes for ``&``, ``<`` and ``>``."""
    blocks = []
    for cue in cues:
        body = "\n".join(
            line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") for line in _lines(cue.text))
        blocks.append("%s --> %s\n%s" % (_timestamp(cue.start_ms, "."), _timestamp(cue.end_ms, "."), body))
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n" if blocks else "WEBVTT\n"


def format_txt(cues: Sequence[Cue]) -> str:
    """The words alone, one cue per line, never wrapped (wrapping can split a long word)."""
    lines = [clean_text(cue.text) for cue in cues]
    return "\n".join(line for line in lines if line) + "\n" if lines else ""


def _clock(ms: int) -> str:
    total = (max(0, int(ms)) + 500) // 1000
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return "%d:%02d:%02d" % (hours, minutes, seconds) if hours else "%02d:%02d" % (minutes, seconds)


def format_timed_txt(cues: Sequence[Cue]) -> str:
    """One cue per line with its start time, e.g. ``[00:04] Hello there.``"""
    lines = ["[%s] %s" % (_clock(cue.start_ms), text) for cue in cues if (text := clean_text(cue.text))]
    return "\n".join(lines) + "\n" if lines else ""


def cues_to_dicts(cues: Sequence[Cue]) -> List[dict]:
    return [{"start_ms": c.start_ms, "end_ms": c.end_ms, "text": c.text} for c in cues]


def cues_from_dicts(items: Iterable[dict]) -> List[Cue]:
    """Cues from the worker's JSON. Anything that is not a well-formed cue is skipped."""
    out = []
    for item in items or ():
        try:
            start, end, text = int(item["start_ms"]), int(item["end_ms"]), str(item["text"])
        except (KeyError, TypeError, ValueError):
            continue
        if end > start >= 0 and text.strip():
            out.append(Cue(start, end, text))
    return out

