"""Provider error classification and per-provider cooldowns for failover.

Stdlib only. ``classify_provider_error`` turns any SDK or transport exception
into a ``ProviderError``; ``ProviderHealthTracker`` remembers which
``(capability, provider)`` pairs should be skipped for a while.
"""

from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterator, Optional, Sequence

from http_clients import _http_status

RATE_LIMIT = "rate_limit"
QUOTA = "quota"
AUTH = "auth"
MODEL_NOT_FOUND = "model_not_found"
TRANSIENT = "transient"
OTHER = "other"

ERROR_KINDS = (RATE_LIMIT, QUOTA, AUTH, MODEL_NOT_FOUND, TRANSIENT, OTHER)
_FAILOVER_KINDS = frozenset({RATE_LIMIT, QUOTA, AUTH, MODEL_NOT_FOUND, TRANSIENT})

DEFAULT_COOLDOWNS: dict[str, float] = {
    RATE_LIMIT: 45.0,
    QUOTA: 300.0,
    AUTH: 300.0,
    MODEL_NOT_FOUND: 120.0,
    TRANSIENT: 15.0,
    OTHER: 0.0,
}

RETRY_AFTER_MIN = 1.0
RETRY_AFTER_MAX = 600.0
_CAUSE_DEPTH = 4

_RATE_LIMIT_MARKERS = ("resource_exhausted", "rate limit", "rate_limit", "too many requests")
_QUOTA_MARKERS = (
    "insufficient_quota",
    "insufficient credits",
    "payment required",
    "billing",
    "out of credits",
)
_AUTH_MARKERS = ("invalid_api_key", "api_key_invalid", "api key not valid", "unauthorized")
_MODEL_MARKERS = ("model_not_found", "model not found")
_TRANSIENT_STATUSES = frozenset({500, 502, 503, 504})
_TRANSIENT_NAMES = frozenset(
    {"TimeoutError", "TimeoutException", "ConnectError", "ConnectionError", "URLError"}
)
_RETRY_DELAY_RE = re.compile(r"retry_?delay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", re.IGNORECASE)


@dataclass(frozen=True)
class ProviderError:
    kind: str
    status_code: Optional[int] = None
    retry_after_s: Optional[float] = None

    @property
    def is_failover_eligible(self) -> bool:
        return self.kind in _FAILOVER_KINDS


def _chain(exc: BaseException) -> Iterator[BaseException]:
    link: Optional[BaseException] = exc
    for _ in range(_CAUSE_DEPTH + 1):
        if link is None:
            return
        yield link
        link = link.__cause__


def _safe_text(exc: BaseException) -> str:
    parts: list[str] = []
    try:
        parts.append(str(exc))
    except Exception:
        pass
    for attr in ("status", "message"):
        value = getattr(exc, attr, None)
        if isinstance(value, str):
            parts.append(value)
    return " ".join(parts)


def _clamp_retry(seconds: float) -> Optional[float]:
    if not math.isfinite(seconds):
        return None
    return min(RETRY_AFTER_MAX, max(RETRY_AFTER_MIN, seconds))


def parse_retry_after(value: Any, *, now: Optional[datetime] = None) -> Optional[float]:
    """Seconds from a Retry-After value (delta-seconds or HTTP-date), clamped 1..600."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return _clamp_retry(float(text))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    return _clamp_retry((when - current).total_seconds())


def _header(headers: Any, name: str) -> Any:
    if headers is None:
        return None
    try:
        items = headers.items()
    except Exception:
        return None
    try:
        for key, value in items:
            if str(key).lower() == name:
                return value
    except Exception:
        return None
    return None


def _retry_after(links: Sequence[BaseException], text: str) -> Optional[float]:
    for link in links:
        response = getattr(link, "response", None)
        seconds = parse_retry_after(_header(getattr(response, "headers", None), "retry-after"))
        if seconds is not None:
            return seconds
    match = _RETRY_DELAY_RE.search(text)
    return _clamp_retry(float(match.group(1))) if match else None


def _has(text: str, markers: Sequence[str]) -> bool:
    return any(marker in text for marker in markers)


def _is_transient_type(links: Sequence[BaseException]) -> bool:
    for link in links:
        if isinstance(link, (TimeoutError, OSError)):
            return True
        for cls in type(link).__mro__:
            if cls.__name__ in _TRANSIENT_NAMES:
                return True
    return False


def _kind(status: Optional[int], text: str, links: Sequence[BaseException]) -> str:
    if status == 429:
        return QUOTA if _has(text, _QUOTA_MARKERS) else RATE_LIMIT
    if status == 402:
        return QUOTA
    if status in (401, 403):
        return AUTH
    if status == 404:
        return MODEL_NOT_FOUND
    if status in _TRANSIENT_STATUSES:
        return TRANSIENT
    if _has(text, _RATE_LIMIT_MARKERS):
        return RATE_LIMIT
    if _has(text, _QUOTA_MARKERS) or "quota exceeded" in text:
        return QUOTA
    if _has(text, _AUTH_MARKERS):
        return AUTH
    if _has(text, _MODEL_MARKERS):
        return MODEL_NOT_FOUND
    if status is None and _is_transient_type(links):
        return TRANSIENT
    return OTHER


def classify_provider_error(exc: BaseException) -> ProviderError:
    """Map a provider exception (or its ``__cause__`` chain) to a ``ProviderError``."""
    links = list(_chain(exc))
    status: Optional[int] = None
    for link in links:
        try:
            status = _http_status(link)
        except Exception:
            status = None
        if status is not None:
            break
    text = " ".join(_safe_text(link) for link in links).lower()
    kind = _kind(status, text, links)
    return ProviderError(kind=kind, status_code=status, retry_after_s=_retry_after(links, text))


def _key(capability: str, provider: str) -> tuple[str, str]:
    return (str(capability or "").strip().lower(), str(provider or "").strip().lower())


class ProviderHealthTracker:
    """Thread-safe cooldown table keyed by ``(capability, provider)``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until: dict[tuple[str, str], float] = {}

    def record_failure(
        self,
        capability: str,
        provider: str,
        error: ProviderError,
        *,
        now: Optional[float] = None,
    ) -> float:
        seconds = error.retry_after_s
        if seconds is None:
            seconds = DEFAULT_COOLDOWNS.get(error.kind, 0.0)
        if seconds <= 0:
            return 0.0
        moment = time.monotonic() if now is None else now
        key = _key(capability, provider)
        with self._lock:
            self._until[key] = max(self._until.get(key, 0.0), moment + seconds)
        return seconds

    def record_success(self, capability: str, provider: str) -> None:
        with self._lock:
            self._until.pop(_key(capability, provider), None)

    def cooldown_remaining(
        self, capability: str, provider: str, *, now: Optional[float] = None
    ) -> float:
        moment = time.monotonic() if now is None else now
        key = _key(capability, provider)
        with self._lock:
            until = self._until.get(key)
            if until is None:
                return 0.0
            if until <= moment:
                del self._until[key]
                return 0.0
            return until - moment

    def is_available(
        self, capability: str, provider: str, *, now: Optional[float] = None
    ) -> bool:
        return self.cooldown_remaining(capability, provider, now=now) <= 0.0

    def order_candidates(
        self, capability: str, candidates: Sequence[str], *, now: Optional[float] = None
    ) -> list[str]:
        """Available providers in their given order, then cooling ones by soonest recovery."""
        moment = time.monotonic() if now is None else now
        seen: set[str] = set()
        ready: list[str] = []
        cooling: list[tuple[float, str]] = []
        for raw in candidates:
            name = str(raw or "").strip().lower()
            if not name or name in seen:
                continue
            seen.add(name)
            remaining = self.cooldown_remaining(capability, name, now=moment)
            if remaining > 0:
                cooling.append((remaining, name))
            else:
                ready.append(name)
        cooling.sort(key=lambda item: item[0])
        return ready + [name for _, name in cooling]

    def reset(self) -> None:
        with self._lock:
            self._until.clear()


_singleton_lock = threading.Lock()
_singleton: Optional[ProviderHealthTracker] = None


def provider_health() -> ProviderHealthTracker:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = ProviderHealthTracker()
        return _singleton


def reset_provider_health() -> None:
    with _singleton_lock:
        if _singleton is not None:
            _singleton.reset()


_DISPLAY_NAMES = {
    "groq": "Groq",
    "gemini": "Gemini",
    "openrouter": "OpenRouter",
    "meta": "Meta",
    "ollama": "Ollama",
    "whisper": "Local speech",
}


def provider_display_name(provider: str) -> str:
    key = str(provider or "").strip().lower()
    return _DISPLAY_NAMES.get(key, key.title())


_NO_ANSWER_NAMES = _TRANSIENT_NAMES | {"TransportError", "APIConnectionError", "Timeout"}
WRONG_KEY = "This key does not work. Copy the whole key and paste it again."


def can_be_key(text: str) -> bool:
    """A key travels in a header, so it has no space and no letter or sign outside plain ASCII."""
    return re.fullmatch(r"[!-~]+", text) is not None


def _message_in(value: Any) -> str:
    """The sentence in the body of an error, however the service packs it."""
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        return next(filter(None, (_message_in(value.get(key)) for key in ("error", "message", "detail"))), "")
    return value.strip() if isinstance(value, str) else ""


def _own_words(links: Sequence[BaseException], key: str) -> str:
    """The sentence that the service itself wrote into a JSON answer, or nothing. Any other text of an error is written
    for a programmer or a browser: it can be a page of HTML, or name an address with its password."""
    for link in links:
        body = getattr(link, "body", None)
        if not isinstance(body, (dict, list)):
            try:
                body = getattr(link, "response").json()
            except Exception:
                continue
        said = _message_in(body)
        if said and not re.search(r"<[a-z!/]", said, re.IGNORECASE):
            return said.replace(key, "\N{HORIZONTAL ELLIPSIS}") if key else said
    return ""


def connection_problem(exc: BaseException, provider: str, key: str = "") -> str:
    """Why the test of a service failed, in words for a person who has never heard of an API key.

    The status that the service gave decides. Its own sentence only adds what the status does not say, because the same
    words and numbers stand in very different answers. The text of an exception is never shown.
    """
    links = list(_chain(exc))
    name = "Google" if provider == "gemini" else provider_display_name(provider)
    error = classify_provider_error(exc)
    status = error.status_code
    if status is None and any(cls.__name__ in _NO_ANSWER_NAMES for link in links for cls in type(link).__mro__):
        if provider == "ollama":
            return "Ollama does not answer. Open it on this computer, then try again."
        return f"Odicto could not reach {name}. Check your internet connection, then try again."
    if status == 401 or status == 400 and error.kind == AUTH:   # Google calls a wrong key a bad request
        return WRONG_KEY
    if status == 402:
        other = "model" if provider == "openrouter" else "service"
        return f"{name} says that this account has not enough credit. Add credit there, or choose another {other}."
    if status == 429:
        return f"{name} says that this account has reached its limit. Try again later, or choose another service."
    if status is not None and status >= 500:
        return f"{name} has a problem at the moment. Try again in a few minutes."
    if status is None:
        return f"The test did not work ({type(exc).__name__}). Try again, or choose another service."
    said = _own_words(links, key)[:200]
    return f"{name} answered: {said}" if said else f"{name} refused the test ({status}). Try again later, or choose another service."
