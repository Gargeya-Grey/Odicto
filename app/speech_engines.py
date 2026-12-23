"""Registry of the speech engines Subtitles can use, and the one call that runs any of them.

An engine is a place the audio is transcribed: this computer (``local``, whose models live in
``local_models``) or a cloud provider. The Setup page, the worker and the status payload read only
``ENGINES``, so:

* a new cloud engine is one ``Engine`` row below plus one adapter function (``adapter(PartCall)``);
* a new local model or model family is added in ``local_models`` and needs nothing here.

``run_engine`` is the whole pipeline for one recording: it cuts a cloud recording into parts at quiet
moments, keeps each upload under the provider's size limit, calls the adapter, and joins the answers into
one ``TranscribeResult``. No part of it logs what was said or sends a key anywhere but its own provider.

**Every cloud request goes through ``guarded_client``**: one HTTP client that never follows a redirect and
refuses (before a byte leaves) any request whose origin is not the origin the user approved, or is not https.
An adapter has no other way to reach the network, so no adapter can send audio or a key anywhere else, and a
3xx answer is an error (``redirected``), never a hop.
"""
from __future__ import annotations

import base64
import math
import os
import re
import sys
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

import gemini_models
import local_models
from subtitles import (EngineError, Segment, TranscribeResult, Word, _squash, merge_results, spells,
                       spoken_word)

NOT_ENCRYPTED = "This address is not encrypted (https). Odicto does not send audio or keys over it."

SAMPLE_RATE = 16000
FRAME = SAMPLE_RATE // 10  # a cut is placed at the quietest 100 ms
CUT_WINDOW_S = 5.0  # a part ends within this many seconds of its target length
MIN_PART_S = 1.0  # no part is planned shorter than this, and none is split shorter than twice this
MAX_RETRY_AFTER_S = 3600.0
# A provider limit that clears within this long is waited out on the same engine, with the page showing
# the wait; a longer one, or too many in one file, stops the job so the user chooses.
AUTO_WAIT_MAX_S = 90.0
AUTO_WAITS_MAX = 20
_ISO_639_1 = re.compile(r"^[a-z]{2}$")
_LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}$")


# --------------------------------------------------------------------------------------------------
# The engine row
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PartCall:
    """One upload to a cloud engine. ``language`` is "" for automatic; times in the answer are seconds."""

    payload: bytes
    fmt: str  # "flac" | "wav"
    language: str
    model: str
    key: str
    env: Mapping[str, str]
    duration: float  # seconds of audio in this part
    connect_timeout_s: float
    read_timeout_s: float
    approved: str = ""  # the origin the user approved: the only one ``guarded_client`` lets a request reach


@dataclass(frozen=True)
class Engine:
    id: str
    label: str
    kind: str  # "local" | "cloud"
    dictation_provider: str  # the name STT_PROVIDER uses for this engine
    provider: str = ""  # who receives the audio, for the privacy line
    bills: str = ""  # who bills it, one sentence
    pricing_url: str = ""
    default_base: str = ""  # the provider's own API address; "" when the row names no address
    base_setting: str = ""  # the .env key that moves the audio and the key to another address
    base_environ: bool = False  # the provider's SDK also reads ``base_setting`` from the process environment
    key_setting: str = ""  # the .env key that holds this provider's key
    model_setting: str = ""  # the .env key that holds the speech model it uses
    default_model: str = ""
    timing: str = "word"  # "word" | "segment" | "none" | "varies"
    max_payload_bytes: int = 0
    part_seconds: int = 0
    upload_format: str = "wav"
    base64_payload: bool = False  # the provider takes the audio as base64 text: size counts that
    connect_timeout_s: float = 10.0
    read_timeout_s: float = 180.0
    supports_vocabulary: bool = False
    note: str = ""
    adapter: Optional[Callable[[PartCall], TranscribeResult]] = None

    def privacy(self, destination: str = "", default_destination: str = "") -> str:
        """Where the audio goes, in words. An origin that is not the provider's own is named, with the key."""
        if self.kind == "local":
            return "The recording stays on this computer."
        if not destination:
            return "Sends only the audio track to %s, never the video." % self.provider
        if destination != default_destination:
            return ("Sends only the audio track and your %s key to %s, not to %s's own %s, never the video."
                    % (self.provider, destination, self.provider, default_destination))
        return "Sends only the audio track to %s (%s), never the video." % (self.provider, destination)

    def payload_size(self, raw_bytes: int) -> int:
        return int(math.ceil(raw_bytes / 3.0) * 4) if self.base64_payload else raw_bytes

    def normalize_language(self, code: str) -> Optional[str]:
        """The language as this engine wants it: "" for automatic, a code, or None when it cannot take it."""
        code = (code or "auto").strip().lower()
        if code == "auto":
            return ""
        if not _LANGUAGE_CODE.match(code) or (self.kind == "cloud" and not _ISO_639_1.match(code)):
            return None
        return code


TIMING_TEXT = {"word": "word timings", "segment": "phrase timings", "none": "text only",
               "varies": "timings depend on the model"}


# --------------------------------------------------------------------------------------------------
# Cloud adapters. Each turns one recorded answer shape into a TranscribeResult. Times are clamped to the
# part, so a provider that reports a time past the end of the audio cannot push a cue past its part.
# --------------------------------------------------------------------------------------------------
def _clamp(value, duration: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return None
    return min(max(float(value), 0.0), duration)


def _seconds(value) -> Optional[float]:
    """"0.400s" and "1s" (Gemini offsets), or a plain number."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*s?\s*", str(value or ""))
    return float(match.group(1)) if match else None


def _language_name(value) -> str:
    text = str(value or "").strip()
    return text if len(text) <= 3 else text.capitalize()


def align_words(segments: List[Segment], words: List[Word]) -> List[Segment]:
    """Give each segment the run of words that spells its text, walking both lists in order.

    A provider's flat word list is matched to its segments by text, not by time: a word at a segment boundary
    often carries a time inside the previous segment, so matching by time put it in the wrong one and cost both
    segments their word timing. A segment whose words cannot be found keeps none (``build_cues`` then times it as
    a phrase); its text is never touched. Measured on Groq before this change: 4 of 23 segments kept word timing.
    """
    squashed = [_squash(w.text) for w in words]
    out: List[Segment] = []
    at = 0
    for index, segment in enumerate(segments):
        target = _squash(segment.text)
        run, j = "", at
        while j < len(words) and squashed[j] and target.startswith(run + squashed[j]):
            run += squashed[j]
            j += 1
        if target and run == target:
            out.append(Segment(segment.start, segment.end, segment.text, tuple(words[at:j])))
            at = j
            continue
        out.append(Segment(segment.start, segment.end, segment.text))
        # Find where the next segment's words begin, so one bad segment does not spoil the rest.
        following = _squash(segments[index + 1].text) if index + 1 < len(segments) else ""
        at = j
        while at < len(words) and following and not following.startswith(squashed[at] or "\0"):
            at += 1
    return out


def _verbose_json_result(payload: dict, duration: float, language: str) -> TranscribeResult:
    """The OpenAI-style ``verbose_json`` answer: ``segments[]`` and a separate top-level ``words[]``.

    The provider's own ``text`` is the reference for what was said. Segments or words that do not spell all
    of it are never the only record: the whole text then stays as one phrase spanning the part, which
    ``build_cues`` spreads over cues, so a short word list or a missing segment cannot cost any speech. Whether
    a segment's own words can time it is not decided here: ``build_cues`` applies one rule to every engine.
    """
    words: List[Word] = []
    for raw in payload.get("words") if isinstance(payload.get("words"), list) else []:
        if not isinstance(raw, dict):
            continue
        start, end = _clamp(raw.get("start"), duration), _clamp(raw.get("end"), duration)
        text = raw.get("word") if isinstance(raw.get("word"), str) else ""
        if start is not None and end is not None and text.strip():
            words.append(Word(start, max(start, end), spoken_word(text)))
    segments: List[Segment] = []
    for raw in payload.get("segments") if isinstance(payload.get("segments"), list) else []:
        if not isinstance(raw, dict) or not isinstance(raw.get("text"), str) or not raw["text"].strip():
            continue
        start, end = _clamp(raw.get("start"), duration), _clamp(raw.get("end"), duration)
        if start is not None and end is not None:
            segments.append(Segment(start, max(start, end), raw["text"]))
    text = payload.get("text") if isinstance(payload.get("text"), str) else ""
    found = _language_name(payload.get("language")) or language
    whole = text.strip()
    if whole:
        listed = segments if segments else words  # what the provider gave as the record of the speech
        if listed and not spells(whole, listed):
            return TranscribeResult([Segment(0.0, duration, whole)], whole, "segment", found)
    if words and not segments:
        segments = [Segment(words[0].start, words[-1].end, "".join(w.text for w in words))]
    if words:
        segments = align_words(segments, words)
    plain = whole or " ".join(s.text.strip() for s in segments)
    if any(seg.words for seg in segments):
        return TranscribeResult(segments, plain, "word", found)
    if segments and any(s.end > s.start for s in segments):
        return TranscribeResult(segments, plain, "segment", found)
    return TranscribeResult([], plain, "none", found)


def _retry_after(headers) -> Optional[float]:
    try:
        value = headers.get("retry-after")
        seconds = float(str(value).strip()) if value is not None else None
    except (ValueError, AttributeError):
        return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_S) if seconds is not None and seconds == seconds else None


def _gemini_retry_after(error) -> Optional[float]:
    """Google's wait before the next request ("retryDelay": "21s" or "Please retry in 20.9s")."""
    match = re.search(r'retry(?:Delay)?["\']?\s*(?::|in)\s*["\']?([0-9]+(?:\.[0-9]+)?)s', str(error))
    if not match:
        return None
    return min(max(float(match.group(1)), 0.0), MAX_RETRY_AFTER_S)


def classify_status(status: int, retry_after: Optional[float] = None) -> EngineError:
    if status == 429:
        return EngineError("rate_limited", retry_after)
    if status in (401, 403):
        return EngineError("key_rejected")
    if status == 413:
        return EngineError("part_too_large")
    return EngineError("failed")


class DestinationRefused(Exception):
    """The guard stopped a request (``code``: ``destination_changed`` or ``redirected``). Nothing was sent."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Guard:
    """The two checks every cloud request passes. The request check runs before the client writes a byte."""

    def __init__(self, approved: str) -> None:
        self.approved = approved

    def on_request(self, request) -> None:
        if not self.approved.startswith("https://") or origin_of(str(request.url)) != self.approved:
            raise DestinationRefused("destination_changed")

    def on_response(self, response) -> None:
        if 300 <= response.status_code < 400:
            raise DestinationRefused("redirected")  # the Location is never read, so it is never followed


_GUARDED: Dict[str, object] = {}
_GUARD_LOCK = threading.Lock()


def _transport():
    """The network transport; ``None`` is httpx's own. Tests replace this one function with a recording fake."""
    return None


def guarded_client(approved: str):
    """The one HTTP client for every cloud request: no redirects, only ``approved`` (an https origin). One client
    is kept per origin, so a part after another reuses its connection. The key travels in each request's headers,
    so a client never holds one."""
    import httpx

    from http_clients import KEEPALIVE_SECONDS

    with _GUARD_LOCK:
        client = _GUARDED.get(approved)
        if client is None:
            guard = _Guard(approved)
            client = httpx.Client(follow_redirects=False, transport=_transport(),
                                  limits=httpx.Limits(keepalive_expiry=KEEPALIVE_SECONDS),
                                  event_hooks={"request": [guard.on_request], "response": [guard.on_response]})
            _GUARDED.clear()  # one origin at a time, as with the Gemini client
            _GUARDED[approved] = client
        return client


def _refusal(error: BaseException) -> str:
    """The guard's code if it stopped this call, however deep an SDK wrapped the exception; else ""."""
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, DestinationRefused):
            return error.code
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    return ""


def _post_json(call: PartCall, url: str, **request) -> dict:
    import httpx

    from http_clients import full_timeout

    try:
        response = guarded_client(call.approved).post(
            url, headers={"Authorization": "Bearer " + call.key}, **request,
            timeout=full_timeout(call.connect_timeout_s, call.read_timeout_s))
    except DestinationRefused as refused:
        raise EngineError(refused.code) from None
    except httpx.HTTPError:
        raise EngineError("network") from None
    if response.status_code >= 400:
        raise classify_status(response.status_code, _retry_after(response.headers))
    try:
        body = response.json()
    except ValueError:
        raise EngineError("failed") from None
    if not isinstance(body, dict):
        raise EngineError("failed")
    return body


def origin_of(url: str) -> str:
    """``scheme://host`` plus a non-default port, for an ``http(s)`` address; "" for anything else. Nothing of the
    user name, password, path or query. A destination is an origin, so ``http`` and ``https`` never share one."""
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not host:
        return ""
    if ":" in host:
        host = "[" + host + "]"
    standard = 443 if scheme == "https" else 80
    return "%s://%s%s" % (scheme, host, ":%d" % port if port and port != standard else "")


def resolve_base(engine: "Engine", env: Mapping[str, str]) -> str:
    """The API address the adapter really sends to: the saved setting, else the process environment (for an
    SDK that reads it), else the provider's own address. "" when the row names no address."""
    if not engine.default_base:
        return ""
    chosen = str(env.get(engine.base_setting) or "").strip() if engine.base_setting else ""
    if not chosen and engine.base_environ and engine.base_setting:
        chosen = str(os.environ.get(engine.base_setting) or "").strip()
    return (chosen or engine.default_base).rstrip("/")


def base_problem(engine: "Engine", env: Mapping[str, str]) -> str:
    """Why the address the adapter would use cannot be used, or "". Audio and keys travel over https only."""
    if not engine.default_base:
        return ""
    origin = origin_of(resolve_base(engine, env))
    if not origin:
        return "The saved %s address is not a usable web address." % engine.provider
    if not origin.startswith("https://"):
        return NOT_ENCRYPTED
    return ""


def destination(engine: "Engine", env: Mapping[str, str]) -> Tuple[str, str]:
    """``(origin the audio and key go to, the provider's own origin)``. ``("", "")`` for a row with no address,
    and ``("", own origin)`` when the saved address cannot be used (not a web address, or not https)."""
    if not engine.default_base:
        return "", ""
    own = origin_of(engine.default_base)
    return ("" if base_problem(engine, env) else origin_of(resolve_base(engine, env))), own


def _groq(call: PartCall) -> TranscribeResult:
    data: dict = {"model": call.model, "response_format": "verbose_json",
                  "timestamp_granularities[]": ["segment", "word"]}
    if call.language:
        data["language"] = call.language
    prompt = vocabulary_prompt(call.env)
    if prompt:
        data["prompt"] = prompt
    url = resolve_base(GROQ, call.env) + "/audio/transcriptions"
    body = _post_json(call, url, data=data,
                      files={"file": ("audio." + call.fmt, call.payload, "audio/" + call.fmt)})
    return _verbose_json_result(body, call.duration, call.language)


def _openrouter(call: PartCall) -> TranscribeResult:
    request: dict = {"model": call.model, "response_format": "verbose_json",
                     "timestamp_granularities": ["segment", "word"],
                     "input_audio": {"data": base64.b64encode(call.payload).decode("ascii"), "format": call.fmt}}
    if call.language:
        request["language"] = call.language
    url = resolve_base(OPENROUTER, call.env) + "/audio/transcriptions"
    body = _post_json(call, url, json=request)
    return _verbose_json_result(body, call.duration, call.language)


def _gemini_result(response, duration: float, language: str) -> TranscribeResult:
    """``candidates[].content.parts[].audio_transcription`` with ``words[]`` (offsets like "0.400s")."""
    segments: List[Segment] = []
    texts: List[str] = []
    untimed, weakest = False, "word"
    for candidate in getattr(response, "candidates", None) or []:
        for part in getattr(getattr(candidate, "content", None), "parts", None) or []:
            heard = getattr(part, "audio_transcription", None)
            if heard is None:
                if getattr(part, "text", None):  # a model that answers in plain text
                    texts.append(str(part.text))
                    untimed = True
                continue
            text = str(getattr(heard, "text", "") or "")
            words = []
            for item in getattr(heard, "words", None) or []:
                start = _clamp(_seconds(getattr(item, "start_offset", None)), duration)
                end = _clamp(_seconds(getattr(item, "end_offset", None)), duration)
                word = str(getattr(item, "word", "") or "")
                if start is not None and end is not None and word.strip():
                    words.append(Word(start, max(start, end), spoken_word(word)))
            if words and (not text.strip() or spells(text, words)):
                text = text or "".join(w.text for w in words)
                segments.append(Segment(words[0].start, words[-1].end, text, tuple(words)))
            elif words:  # the words spell only part of the text: keep all of the text, timed as a phrase
                # The span is the provider's own when it gave one. Otherwise the words say nothing about where
                # the unlisted ones fall, so the whole part is the honest span.
                start = _clamp(_seconds(getattr(heard, "start_offset", None)), duration)
                end = _clamp(_seconds(getattr(heard, "end_offset", None)), duration)
                if start is None or end is None:
                    start, end = 0.0, duration
                segments.append(Segment(start, max(start, end), text))
                weakest = "segment"
            elif text.strip():
                start = _clamp(_seconds(getattr(heard, "start_offset", None)), duration)
                end = _clamp(_seconds(getattr(heard, "end_offset", None)), duration)
                if start is not None and end is not None and end > start:
                    segments.append(Segment(start, end, text))
                    weakest = "segment"
                else:
                    untimed = True
            if text.strip():
                texts.append(text)
    joined = " ".join(t.strip() for t in texts if t.strip())
    if not joined:
        return TranscribeResult([], "", "word", language)
    if untimed:
        return TranscribeResult([], joined, "none", language)
    return TranscribeResult(segments, joined, weakest, language)


_GEMINI_CLIENTS: Dict[Tuple[str, str, str], object] = {}
_GEMINI_LOCK = threading.Lock()


def _gemini_client(key: str, base: str, approved: str = ""):
    """The client for Subtitles, built here and not shared with dictation. It is always the Gemini API (never
    Vertex or enterprise mode, which the SDK would switch to from ``GOOGLE_GENAI_USE_*`` in the environment and
    which calls another host) and always calls ``base``, the address the page disclosed. Its HTTP is
    ``guarded_client(approved)``, so it never follows a redirect and never reaches an origin the user did not
    approve. One client at a time is kept per key and address, so a part after another reuses its connection."""
    with _GEMINI_LOCK:
        client = _GEMINI_CLIENTS.get((key, base, approved))
        if client is not None:
            return client
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(vertexai=False, api_key=key, http_options=types.HttpOptions(
                base_url=base, httpx_client=guarded_client(approved),
                retry_options=types.HttpRetryOptions(attempts=0)))
        except Exception:
            return None
        _GEMINI_CLIENTS.clear()
        _GEMINI_CLIENTS[(key, base, approved)] = client
        return client


def _gemini(call: PartCall) -> TranscribeResult:
    from google.genai import errors, types

    client = _gemini_client(call.key, resolve_base(GEMINI, call.env), call.approved)
    if client is None:
        raise EngineError("engine_unavailable")
    settings = {"mode": types.AudioTranscriptionConfigMode.VERBATIM, "word_timestamp": True}
    if call.language:
        settings["language_codes"] = [call.language]
    vocab = vocabulary_terms(call.env)
    if vocab:
        settings["custom_vocabulary"] = vocab
    mime = "audio/flac" if call.fmt == "flac" else "audio/wav"
    try:
        response = client.models.generate_content(
            model=call.model,
            contents=[types.Part.from_bytes(data=call.payload, mime_type=mime)],
            config=types.GenerateContentConfig(
                audio_transcription_config=types.AudioTranscriptionConfig(**settings),
                http_options=types.HttpOptions(timeout=int(call.read_timeout_s * 1000))))
    except errors.APIError as error:
        code = getattr(error, "code", 0)
        if code == 400 and "api key" in str(error).lower():
            raise EngineError("key_rejected") from None
        code = code if isinstance(code, int) else 0
        raise classify_status(code, _gemini_retry_after(error) if code == 429 else None) from None
    except Exception as error:
        refused = _refusal(error)
        raise EngineError(refused or "network") from None
    return _gemini_result(response, call.duration, call.language)


# --------------------------------------------------------------------------------------------------
# The registry. A new cloud engine: one row here and one adapter above.
# --------------------------------------------------------------------------------------------------
LOCAL = Engine(
    id="local", label="On this computer", kind="local", dictation_provider="whisper",
    bills="Free.", timing="word",
    default_model=local_models.DEFAULT_MODEL_ID,
    note="Runs on the processor, so the time it takes depends on your computer.")
GROQ = Engine(
    id="groq", label="Groq Whisper", kind="cloud", dictation_provider="groq", provider="Groq",
    bills="Billed by your Groq account.", pricing_url="https://groq.com/pricing",
    default_base="https://api.groq.com/openai/v1", base_setting="GROQ_API_BASE",
    key_setting="GROQ_API_KEY", model_setting="GROQ_STT_MODEL", default_model="whisper-large-v3-turbo",
    timing="word", max_payload_bytes=24_000_000, part_seconds=600, upload_format="flac",
    supports_vocabulary=True, adapter=_groq)
GEMINI = Engine(
    id="gemini", label="Gemini Transcribe", kind="cloud", dictation_provider="gemini", provider="Google",
    bills="Billed by your Google account. On the free tier, Google may use the audio to improve its products.",
    pricing_url="https://ai.google.dev/gemini-api/docs/pricing",
    default_base="https://generativelanguage.googleapis.com", base_setting="GOOGLE_GEMINI_BASE_URL",
    base_environ=True, key_setting="GEMINI_API_KEY", model_setting="GEMINI_TRANSCRIBE_MODEL", default_model=gemini_models.TRANSCRIBE_MODEL,
    timing="word", max_payload_bytes=18_000_000, part_seconds=300, upload_format="flac", base64_payload=True,
    supports_vocabulary=True, adapter=_gemini)
OPENROUTER = Engine(
    id="openrouter", label="OpenRouter", kind="cloud", dictation_provider="openrouter", provider="OpenRouter",
    bills="Billed by your OpenRouter account, at the price of the model you chose.",
    pricing_url="https://openrouter.ai/models?fmt=cards&output_modalities=transcription",
    default_base="https://openrouter.ai/api/v1", base_setting="OPENROUTER_API_BASE",
    key_setting="OPENROUTER_API_KEY", model_setting="OPENROUTER_STT_MODEL", default_model="openai/whisper-large-v3",
    timing="varies", max_payload_bytes=24_000_000, part_seconds=300, upload_format="wav", base64_payload=True,
    adapter=_openrouter)
ENGINES: Tuple[Engine, ...] = (LOCAL, GROQ, GEMINI, OPENROUTER)


def get_engine(engine_id: str) -> Optional[Engine]:
    return next((e for e in ENGINES if e.id == engine_id), None)


# --------------------------------------------------------------------------------------------------
# Settings: read at call time, never at import, because Setup runs for hours and the owner edits .env.
# --------------------------------------------------------------------------------------------------
def merge_env(saved: Optional[Mapping[str, Optional[str]]]) -> Dict[str, str]:
    """Built-in defaults overlaid by the saved ``.env`` values (blank saved values still count as blank)."""
    from config import ENV_DEFAULTS

    values = dict(ENV_DEFAULTS)
    for key, value in (saved or {}).items():
        if value is not None:
            values[str(key)] = str(value)
    return values


def read_env(path=None) -> Dict[str, str]:
    from paths import DATA_ROOT
    import settings_file

    try:
        return merge_env(settings_file.values(settings_file.read_text(path or (DATA_ROOT / ".env"))))
    except OSError:
        return merge_env({})


def _secret(env: Mapping[str, str], key: str) -> str:
    value = str(env.get(key) or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def has_key(engine: Engine, env: Mapping[str, str]) -> bool:
    return engine.kind == "local" or bool(_secret(env, engine.key_setting))


def configured_model(engine: Engine, env: Mapping[str, str]) -> str:
    saved = str(env.get(engine.model_setting) or "").strip() if engine.model_setting else ""
    if engine.id == "gemini":
        saved = gemini_models.upgrade(saved)
    return saved or engine.default_model


def vocabulary_terms(env: Mapping[str, str]) -> List[str]:
    """Personal vocabulary terms from ``env`` (at most 100, NFC, case-insensitively deduplicated)."""
    raw = str(env.get("GEMINI_TRANSCRIBE_VOCABULARY") or "").strip()
    if not raw:
        return []
    terms: List[str] = []
    seen = set()
    for tok in re.split(r"[,\uff0c\r\n]+", raw):
        term = unicodedata.normalize("NFC", tok.strip())
        if term and term.casefold() not in seen:
            seen.add(term.casefold())
            terms.append(term)
        if len(terms) >= 100:
            break
    return terms


def vocabulary_prompt(env: Mapping[str, str]) -> str:
    """Whole personal vocabulary terms within Whisper's conservative 224-byte UTF-8 budget."""
    terms: List[str] = []
    for term in vocabulary_terms(env):
        if len(", ".join(terms + [term]).encode("utf-8")) <= 224:
            terms.append(term)
    return ", ".join(terms)


def default_engine(env: Mapping[str, str]) -> str:
    """The engine dictation uses (what "same as dictation" means), by the rule Config uses."""
    from config import normalize_stt_provider

    chosen = normalize_stt_provider(str(env.get("STT_PROVIDER") or "whisper"))
    if chosen == "auto":
        chosen = "gemini"
    engine = next((e for e in ENGINES if e.dictation_provider == chosen), LOCAL)
    return engine.id if has_key(engine, env) else LOCAL.id


def engine_states(env: Mapping[str, str]) -> List[dict]:
    """What the page needs to draw every engine. Booleans and labels only: never a key."""
    states = []
    for engine in ENGINES:
        host, own_host = destination(engine, env)
        state = {"id": engine.id, "label": engine.label, "kind": engine.kind, "provider": engine.provider,
                 "destination": host, "destination_custom": bool(host and host != own_host),
                 "privacy": engine.privacy(host, own_host),
                 "bills": engine.bills, "pricing_url": engine.pricing_url, "timing": engine.timing,
                 "timing_text": TIMING_TEXT.get(engine.timing, ""), "note": engine.note,
                 "part_minutes": engine.part_seconds // 60 if engine.kind == "cloud" else 0,
                 "same_as_dictation": False, "languages": None, "models": [], "model": ""}
        if engine.kind == "local":
            rows = local_models.inventory(env)
            state["models"] = [{
                "id": row.model.id, "label": row.model.label, "family": row.family_label,
                "note": row.model.note, "approx_bytes": row.model.approx_bytes,
                "bytes_on_disk": row.bytes_on_disk, "downloaded": row.downloaded, "dictation": row.used_by_dictation,
                "available": row.family_available,
                "languages": list(row.languages) if row.languages is not None
                else None} for row in rows]
            usable = [r for r in rows if r.family_available]
            state.update(ready=bool(usable), reason="" if usable else (rows[0].family_reason if rows else
                                                                       "No local model is available."),
                         needs_key=False, default_model=engine.default_model,
                         supports_vocabulary=any(
                             getattr(local_models.family_of(r.model), "supports_prompt", False) for r in usable))
        else:
            problem = base_problem(engine, env)
            ready = has_key(engine, env) and not problem
            model = configured_model(engine, env)
            reason = "" if ready else (problem or "No key saved.")
            state.update(ready=ready, reason=reason, needs_key=not has_key(engine, env),
                         model=model, default_model=model, supports_vocabulary=engine.supports_vocabulary)
        states.append(state)
    default = default_engine(env)
    for state in states:
        state["same_as_dictation"] = state["id"] == default
    return states


# --------------------------------------------------------------------------------------------------
# Running an engine on one recording
# --------------------------------------------------------------------------------------------------
def _quietest(samples, lo: int, hi: int, target: int) -> int:
    """The middle of the quietest 100 ms frame in ``samples[lo:hi]``; the one nearest ``target`` when tied."""
    import numpy as np

    lo, hi = max(0, lo), min(len(samples), hi)
    frames = (hi - lo) // FRAME
    if frames <= 0:
        return min(max(target, lo), max(lo, hi))
    block = np.asarray(samples[lo:lo + frames * FRAME], dtype=np.float64).reshape(frames, FRAME)
    energy = (block * block).mean(axis=1)
    quiet = np.flatnonzero(energy <= energy.min() + 1e-12)
    centres = lo + quiet * FRAME + FRAME // 2
    return int(centres[np.argmin(np.abs(centres - target))])


def plan_parts(samples, part_seconds: float, window_s: float = CUT_WINDOW_S) -> List[Tuple[int, int]]:
    """Contiguous ``(start, end)`` sample ranges that cover the recording with no gap and no overlap.

    Each cut falls at the quietest 100 ms within ``window_s`` of ``part_seconds``, so it rarely lands
    inside a word. The last part is never shorter than ``MIN_PART_S``.
    """
    total, size = len(samples), max(int(part_seconds * SAMPLE_RATE), FRAME)
    window, tail = int(window_s * SAMPLE_RATE), int(MIN_PART_S * SAMPLE_RATE)
    cuts, pos = [], 0
    while total - pos > size:
        target = pos + size
        lo, hi = max(pos + size // 2, target - window), min(target + window, total - tail)
        cut = _quietest(samples, lo, hi, target) if hi > lo else min(target, total - tail)
        cut = min(max(cut, pos + 1), total - 1)
        cuts.append(cut)
        pos = cut
    edges = [0] + cuts + [total]
    return list(zip(edges[:-1], edges[1:]))


def split_part(samples, start: int, end: int) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Two halves, cut at the quietest 100 ms of the middle half."""
    middle, quarter = (start + end) // 2, (end - start) // 4
    cut = _quietest(samples, middle - quarter, middle + quarter, middle)
    cut = min(max(cut, start + 1), end - 1)
    return (start, cut), (cut, end)


def _encode(engine: Engine, samples, start: int, end: int) -> Tuple[bytes, str]:
    from transcriber import encode_upload_audio

    data, fmt = encode_upload_audio(samples[start:end], SAMPLE_RATE, prefer_flac=engine.upload_format == "flac")
    return data, fmt


def run_engine(engine: Engine, model_id: str, samples, language: str, env: Mapping[str, str],
               on_progress: Callable[..., None], approved: str = "") -> TranscribeResult:
    """Transcribe all of ``samples`` (mono, 16 kHz, float) on ``engine``.

    ``on_progress(stage, fraction, language="", part=0, parts=0)`` is told about each step. On a failure after
    some parts finished (an ``EngineError``, or any other exception, which becomes ``failed``), the error's
    ``partial`` holds what they heard. For an engine with an address, ``approved`` is the origin the user
    approved: the engine refuses (``destination_changed``) before it sends a byte or a key to any other.
    """
    wanted = engine.normalize_language(language)
    if wanted is None:
        raise EngineError("bad_option")
    if engine.kind == "local":
        model = local_models.get_model(model_id)
        family = local_models.family_of(model) if model else None
        if model is None or family is None:
            raise EngineError("bad_option")
        if wanted and not local_models.supports_language(model, wanted):
            raise EngineError("bad_option")
        if not family.available()[0]:
            raise EngineError("engine_unavailable")
        prompt = vocabulary_prompt(env) if getattr(family, "supports_prompt", False) else ""
        progress_cb = lambda stage, fraction, lang="": on_progress(stage, fraction, lang, 1, 1)
        result = (family.transcribe(model, samples, wanted, progress_cb, initial_prompt=prompt)
                  if prompt else family.transcribe(model, samples, wanted, progress_cb))
        return merge_results([(0.0, result)])  # the same join as a cloud recording: one timing rule for all
    if engine.adapter is None or (engine.default_base and not destination(engine, env)[0]):
        raise EngineError("engine_unavailable")
    if engine.default_base and approved != destination(engine, env)[0]:
        raise EngineError("destination_changed")
    key = _secret(env, engine.key_setting)
    if not key:
        raise EngineError("key_missing")
    model = configured_model(engine, env)
    queue = deque(plan_parts(samples, engine.part_seconds))
    total_parts = len(queue)
    waits, network_retried = 0, False
    done: List[tuple] = []
    detected = ""
    on_progress("transcribing", 0.0, "", 1, total_parts)
    try:
        while queue:
            start, end = queue.popleft()
            payload, fmt = _encode(engine, samples, start, end)
            if engine.payload_size(len(payload)) > engine.max_payload_bytes:
                if end - start < 2 * MIN_PART_S * SAMPLE_RATE:
                    raise EngineError("part_too_large")
                first, second = split_part(samples, start, end)
                queue.extendleft([second, first])
                total_parts += 1
                continue
            call = PartCall(payload, fmt, wanted, model, key, env, (end - start) / SAMPLE_RATE,
                            engine.connect_timeout_s, engine.read_timeout_s, approved)
            result = None
            while result is None:
                if engine.default_base and approved != destination(engine, env)[0]:
                    raise EngineError("destination_changed")  # checked again before every upload
                try:
                    result = engine.adapter(call)
                except EngineError as error:
                    part_no, fraction = min(len(done) + 1, total_parts), len(done) / total_parts
                    if error.code == "network" and not network_retried:
                        network_retried = True  # one more try for a dropped connection
                    elif (error.code == "rate_limited" and error.retry_after is not None
                          and error.retry_after <= AUTO_WAIT_MAX_S and waits < AUTO_WAITS_MAX):
                        waits += 1
                        on_progress("waiting", fraction, detected, part_no, total_parts, wait=error.retry_after)
                        time.sleep(error.retry_after + 1.0)
                        on_progress("transcribing", fraction, detected, part_no, total_parts)
                    else:
                        raise
            network_retried = False
            done.append((start / SAMPLE_RATE, result))
            detected = detected or result.language
            on_progress("transcribing", len(done) / total_parts, detected, min(len(done) + 1, total_parts),
                        total_parts)
        return merge_results(done)
    except EngineError as error:
        if done:
            error.partial = merge_results(done)
        raise
    except Exception as surprise:
        if not done:
            raise
        # What finished is kept: the type name is all that is logged (a message can quote the audio's words).
        sys.stderr.write("speech engine failed: %s\n" % type(surprise).__name__)
        error = EngineError("failed")
        error.partial = merge_results(done)
        raise error from None
