"""Speech that no service could transcribe yet, kept in RAM so the user never speaks twice.

Pure bookkeeping: no I/O, no Qt, no clock of its own (callers pass ``now``, a
``time.monotonic()`` value). Audio lives only in memory and is dropped after
``KEEP_SECONDS``, at ``clear()``, or when the store is full.
"""

import threading
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

KEEP_SECONDS = 600.0
MAX_KEPT = 5


@dataclass(eq=False)
class KeptSpeech:
    audio: Optional[np.ndarray]
    kept_at: float
    seq: int = 0  # monotonic capture order shared with spoken entries
    claimed: bool = False
    gap: bool = False  # the microphone had a gap: the HUD warns when the text arrives
    live: bool = False  # an F7 capture: its text keeps F7's clipboard behaviour


class SpeechKeeper:
    """Kept captures, oldest first. Thread-safe; a claimed item has one owner at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: List[KeptSpeech] = []

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def count(self, now: float) -> int:
        """Non-expired captures still in memory."""
        with self._lock:
            self._expire(now)
            return sum(1 for item in self._items if now - item.kept_at < KEEP_SECONDS)

    def keep(self, audio: np.ndarray, now: float, seq: int = 0,
             gap: bool = False, live: bool = False) -> KeptSpeech:
        item = KeptSpeech(audio=audio, kept_at=now, seq=seq, gap=gap, live=live)
        with self._lock:
            self._expire(now)
            self._items.append(item)
            while len(self._items) > MAX_KEPT:
                _forget(self._items.pop(0))
        return item

    def remaining(self, item: KeptSpeech, now: float) -> float:
        """Seconds left before ``item`` expires; 0.0 when cleared, evicted, or expired."""
        with self._lock:
            if item not in self._items:
                return 0.0
            return max(0.0, KEEP_SECONDS - (now - item.kept_at))

    def consume(self, item: KeptSpeech, now: float) -> bool:
        """Remove ``item`` and free its audio; True only when still present and unexpired.

        False when cleared, evicted, or past ``KEEP_SECONDS``: callers must discard any
        transcript produced from it.
        """
        with self._lock:
            if item not in self._items:
                return False
            expired = (now - item.kept_at) >= KEEP_SECONDS
            self._items.remove(item)
            _forget(item)
            return not expired

    def release(self, item: KeptSpeech, now: Optional[float] = None) -> None:
        """Return an undelivered item for another try; drops it if it expired while claimed."""
        with self._lock:
            item.claimed = False
            if now is not None:
                self._expire(now)

    def clear(self) -> None:
        with self._lock:
            for item in self._items:
                _forget(item)
            self._items.clear()

    def newest_seq(self, now: float) -> Optional[int]:
        """Sequence number of the newest non-expired kept capture (even if claimed), or None."""
        with self._lock:
            self._expire(now)
            for item in reversed(self._items):
                if now - item.kept_at < KEEP_SECONDS:
                    return item.seq
            return None

    def claim_newest(self, now: float, min_seq: int = 0) -> Tuple[Optional[KeptSpeech], bool]:
        """Claim the newest non-expired capture whose ``seq >= min_seq``.

        Returns ``(item, busy)``:
        - ``(item, False)``: claimed the newest kept capture.
        - ``(None, True)``: the newest kept capture qualifies, but another retry holds it
          (never skips to an older capture).
        - ``(None, False)``: no kept capture qualifies.
        """
        with self._lock:
            self._expire(now)
            for item in reversed(self._items):
                if now - item.kept_at >= KEEP_SECONDS:
                    continue
                if item.seq < min_seq:
                    return None, False
                if item.claimed:
                    return None, True
                item.claimed = True
                return item, False
            return None, False

    def _expire(self, now: float) -> None:
        for item in [i for i in self._items if now - i.kept_at >= KEEP_SECONDS and not i.claimed]:
            self._items.remove(item)
            _forget(item)


def _forget(item: KeptSpeech) -> None:
    item.audio = None
    item.claimed = False
