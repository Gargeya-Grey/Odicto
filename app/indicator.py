"""
Odicto floating status HUD: the "leaf".

The look is one pure painter, hud_leaf.LeafPainter. This module owns what the painter
does not: the state (GuiState and the stem it maps to), the clock, the label width spring,
the voice envelope, the F7 caption text and the window.

  - Each tick the widget builds one hud_leaf.LeafFrame and the painter draws all of it.
    With F7 the same leaf opens long: the voice stays left of the stem and the words are
    written right of it. A second line makes the leaf one line taller; its bottom edge
    and the newest line never move.
  - Instrument Sans (shipped in assets/fonts), Segoe UI Variable as fallback
  - Motion: the label width follows a critically damped spring (no bounce); the entry and
    the exit are the painter's timelines; every rate is per second, so the look is the
    same at any frame interval
  - Click-through, no focus steal, always on top, bottom-center
"""

from __future__ import annotations

import dataclasses
import math
import threading
import os
import subprocess
import sys
import time
from enum import Enum, auto
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from PySide6.QtCore import (
    QPointF,
    QRectF,
    QTextBoundaryFinder,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QFontMetricsF,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

import hud_leaf as hl
import managed_updates
from config import Config
from hud_leaf import STEM_FOR_ORB, HudStyle, LeafFrame, LeafPainter, VoiceEnvelope
from hud_voices import field_for
from platforms import apply_window_exstyles
from paths import ROOT
from version import app_version


# The Odicto logo, tried in order: the vector first, then the raster copy.
_LOGO_FILES = ("odicto-icon.svg", "odicto-icon-256.png")


def logo_icon(root: Optional[Path] = None) -> QIcon:
    """The Odicto logo as a QIcon, read from ``<install root>/assets``.

    The root is ``paths.ROOT`` (never the working directory). A file counts only
    if it really renders: a missing Qt SVG plugin or a damaged file moves on to
    the next one. Returns a null icon when none loads. Needs a QGuiApplication.
    """
    base = Path(ROOT if root is None else root) / "assets"
    for name in _LOGO_FILES:
        path = base / name
        try:
            if not path.is_file():
                continue
            icon = QIcon(str(path))
            if not icon.isNull() and not icon.pixmap(32, 32).isNull():
                return icon
        except Exception:
            continue
    return QIcon()


# The brand face, shared with the setup page and Odicto Mobile.
BRAND_FONT_FAMILY = "Instrument Sans"
_BRAND_FONT_FILE = Path("assets") / "fonts" / "InstrumentSans-VF.ttf"
# Used, in order, when the brand font cannot be loaded.
_FALLBACK_FAMILIES = (
    "Segoe UI Variable Display",
    "Segoe UI Variable",
    "Segoe UI",
    "SF Pro Display",
    "Inter",
    "Ubuntu",
    "Noto Sans",
    "DejaVu Sans",
)


def load_brand_font(root: Optional[Path] = None) -> Optional[str]:
    """Register Instrument Sans from ``<install root>/assets/fonts``; return its family.

    Returns None when the file is missing or Qt rejects it, so the caller falls
    back to a system face. Registering the same file again is harmless. The
    variable font registers real 400/500/600/700 instances (not faux bold).
    Needs a QGuiApplication.
    """
    path = Path(ROOT if root is None else root) / _BRAND_FONT_FILE
    try:
        if not path.is_file():
            return None
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            return None
        families = QFontDatabase.applicationFontFamilies(font_id)
    except Exception:
        return None
    if BRAND_FONT_FAMILY in families:
        return BRAND_FONT_FAMILY
    return families[0] if families else None


class GuiState(Enum):
    HIDDEN = auto()
    BOOTING = auto()
    RECORDING = auto()
    PROCESSING = auto()
    SUCCESS = auto()
    ERROR = auto()
    RESET = auto()


# --------------------------------------------------------------------------- theme
class _Theme:
    """Odicto Mobile tokens (Odicto-Mobile repo: apps/mobile/src/voice.css, VoiceControlView.kt).

    The setup page carries the same values; TestBrandLook keeps the two equal, and
    tests/test_hud_leaf.py keeps the painter's greens (hud_leaf.JADE, MOON, WARN, DANGER, INK)
    equal to them. The widget itself uses ``muted`` and ``action`` (the F7 prompt and the tray
    fallback icon); the rest are the shared tokens, kept so the three stay equal.
    """

    text = QColor(0xE7, 0xE5, 0xDF)
    muted = QColor(0xB2, 0xB5, 0xB5)
    accent = QColor(0x8E, 0xDC, 0xBB)           # pale jade
    action = QColor(0x2A, 0x74, 0x5D)           # jade action fill
    action_hi = QColor(0x2C, 0x78, 0x60)
    on_action = QColor(0xF4, 0xF6, 0xF1)
    raised = QColor(0x30, 0x34, 0x38)
    ink = QColor(0x17, 0x19, 0x1C)              # dark glyph on a light surface
    warn = QColor(0xF2, 0xC2, 0x7A)
    danger = QColor(0xF2, 0xA3, 0x9B)


# Window. The leaf is drawn inside a fixed canvas, as high as the tallest leaf (F7, two lines).
# Outside the leaf the painter draws its shadow up to 28 px away, and the entry starts the
# leaf 12 px low.
_BLEED = 32                 # canvas margin on every side; a shape that is higher than its bar adds to it
_BOTTOM_GAP = 64            # work area bottom to the leaf's bottom edge, as the pill had it

# The F7 words: one line, then two, newest at the bottom. The leaf is drawn by the painter;
# the words are laid out and written here.
_CAPTION_PX = 15            # 22.5 device px at 150 %: readable at a glance
_CAPTION_LINE = hl.CAPTION_LINE
_CAPTION_LINES = 2
_CAPTION_OLD_ALPHA = 0.7   # the older line recedes but stays readable
_CAPTION_WORK_ALPHA = 0.8  # after the second tap the words settle, and light runs over them
_CAPTION_WIPE = 18.0       # px: a new word is written from left to right behind this soft edge
_CAPTION_SHARE_S = 0.14    # the words and the label trade places over this long
_CAPTION_WORDS_PER_S = 9.0 # at least this fast, so a chunk of words never lags behind speech
_CAPTION_CATCHUP_S = 0.18  # a larger backlog is caught up faster: ~63 % of it in this time
_CAPTION_SCROLL_TAU = 0.07 # a new line slides up into place

# Motion, in seconds. The entry and the exit are hud_leaf.ENTER_S and LEAVE_S.
_SIZE_OMEGA = 20.5         # size spring, critically damped: within 1 % in ~0.33 s
_STEM_SETTLE_S = 1.4       # the stem's timeline: morph 0.28 s, glyph to 0.38 s, seed to 1.32 s
_DROOP_S = 0.5             # the tip droop eases over this long after a stem change
_SWEEP_END_S = hl.ENTER_S * 1.1   # the painter's vein sweep lasts until here
_VOICE_REST = 1e-3         # below this a fading voice is cleared (alpha under 1/255 per pixel)
_DT_MAX = 0.05             # a stalled tick never jumps an animation
_SUCCESS_HOLD_MS = 1200
# Paint interval while the leaf animates, and while it only holds a finished,
# unchanging frame (a standing error such as "Mic unavailable").
_ANIM_TICKS_MS = (16, 33, 50, 100)   # 60 frames a second, or 30, 20, 10 (see _Pace)
_STATIC_TICK_MS = 250
_CORE_SHARE = 0.2          # the frames may take this much of one processor core


class _Pace:
    """How long the leaf waits between two frames, so that it does not burden the computer.

    It is the shortest wait for which the frames fit into ``_CORE_SHARE`` of one core. On a slow
    computer, or on a busy one, there are fewer frames, but never fewer than ten a second. All
    motion is in seconds, so it gets coarser and not slower. A shorter wait must fit with room to
    spare, or it would change all the time.
    """

    def __init__(self) -> None:
        self.ms = _ANIM_TICKS_MS[0]
        self.cost = 0.0             # ms that one frame takes, over the last two seconds

    def spent(self, seconds: float) -> None:
        """One frame took this long."""
        self.cost += (1000.0 * seconds - self.cost) * self.ms / 2000.0
        fits = (ms for ms in _ANIM_TICKS_MS if self.cost <= _CORE_SHARE * ms * (0.9 if ms < self.ms else 1.0))
        self.ms = next(fits, _ANIM_TICKS_MS[-1])


def cubic_bezier(x1: float, y1: float, x2: float, y2: float) -> Callable[[float], float]:
    """A CSS ``cubic-bezier(x1, y1, x2, y2)`` easing on 0..1, clamped, exact at the ends."""

    def curve(t: float) -> float:
        if t <= 0.0:
            return 0.0
        if t >= 1.0:
            return 1.0
        lo, hi = 0.0, 1.0
        u = t
        for _ in range(24):  # bisection on x(u) = t: 2^-24 is far below a pixel
            u = (lo + hi) * 0.5
            x = 3 * (1 - u) * (1 - u) * u * x1 + 3 * (1 - u) * u * u * x2 + u * u * u
            if x < t:
                lo = u
            else:
                hi = u
        return 3 * (1 - u) * (1 - u) * u * y1 + 3 * (1 - u) * u * u * y2 + u * u * u

    return curve


# The Odicto easing (setup page and phone: --ease) and Material's standard accelerate.
ease_standard = cubic_bezier(0.2, 0.0, 0.0, 1.0)
ease_accelerate = cubic_bezier(0.3, 0.0, 1.0, 1.0)


def _pieces(text: str, boundary: QTextBoundaryFinder.BoundaryType) -> Iterator[str]:
    """``text`` cut at every boundary of this kind. Qt counts in units of UTF-16, Python in characters."""
    finder, units, start = QTextBoundaryFinder(boundary, text), text.encode("utf-16-le", "replace"), 0
    while (end := finder.toNextBoundary()) >= 0:
        yield units[2 * start:2 * end].decode("utf-16-le")
        start = end


def caption_words(text: str, width: Callable[[str], float], room: float) -> list[str]:
    """``text`` cut at every place where a line may break.

    Unicode's rules say where: after a space, after a hyphen, between two Chinese characters. A word wider than a line
    (``room``) is cut where it fills one, so every word fits and none has to be shortened. A word that has a space before
    it starts with one, and so does the first word.
    """
    words, space = [], " "
    for piece in _pieces(text, QTextBoundaryFinder.BoundaryType.Line):
        word = piece.strip()
        if not word:
            continue
        if width(word) > room:
            part = ""
            for sign in _pieces(word, QTextBoundaryFinder.BoundaryType.Grapheme):
                if part and width(part + sign) > room:
                    words.append(space + part)
                    part = space = ""
                part += sign
            word = part
        words.append(space + word)
        space = " " if piece != piece.rstrip() else ""
    return words


def wrap_words(words: list[str], width: Callable[[str], float], room: float) -> list[tuple[int, int]]:
    """Greedy word wrap: one ``(first, end)`` word range per line. A line starts without the space of its first word.

    It measures the line as it will be drawn, never the sum of its words: between two Hindi words Qt takes the space of
    another font than for a space alone. More words at the end leave the lines before them as they are.
    """
    lines: list[tuple[int, int]] = []
    start, line = 0, ""
    for i, word in enumerate(words):
        if i > start and width(line + word) > room:
            lines.append((start, i))
            start, line = i, ""
        line = line + word if line else word.lstrip()
    if words:
        lines.append((start, len(words)))
    return lines


class _Spring:
    """One value that follows its target as a damped spring, in closed form.

    Exact for any time step (a 16 ms tick, timer jitter, or one 250 ms jump all
    land on the same value), keeps velocity when retargeted mid-flight, and
    snaps to the target once within a fraction of a pixel, so ``done`` becomes
    exactly true and a finished frame is static. The API matches the old tween:
    ``value(now)``, ``done(now)``, ``to(target, now)``, ``snap(value)``, ``b``, ``t0``.
    """

    __slots__ = ("x", "v", "b", "t", "t0", "w", "z")

    _EPS = 0.05        # px
    _EPS_V = 2.0       # px per second

    def __init__(self, value: float, omega: float = _SIZE_OMEGA, zeta: float = 1.0) -> None:
        self.x = self.b = float(value)
        self.v = 0.0
        self.t: Optional[float] = None
        self.t0 = 0.0
        self.w = omega
        self.z = zeta

    def _advance(self, now: float) -> None:
        if self.t is None:
            self.t = now
        dt = now - self.t
        if dt <= 0.0:
            return  # never rewinds; repeated calls at one instant agree
        self.t = now
        d = self.x - self.b
        if d == 0.0 and self.v == 0.0:
            return
        w, z, v = self.w, self.z, self.v
        if z >= 1.0 - 1e-6:
            e = math.exp(-w * dt)
            c = v + w * d
            self.x = self.b + e * (d + c * dt)
            self.v = e * (v - w * c * dt)
        else:
            wd = w * math.sqrt(1.0 - z * z)
            e = math.exp(-z * w * dt)
            cs, sn = math.cos(wd * dt), math.sin(wd * dt)
            c2 = (v + z * w * d) / wd
            self.x = self.b + e * (d * cs + c2 * sn)
            self.v = e * ((-z * w * d + wd * c2) * cs + (-z * w * c2 - wd * d) * sn)
        if abs(self.x - self.b) < self._EPS and abs(self.v) < self._EPS_V:
            self.x, self.v = self.b, 0.0

    def value(self, now: float) -> float:
        self._advance(now)
        return self.x

    def done(self, now: float) -> bool:
        self._advance(now)
        return self.x == self.b and self.v == 0.0

    def to(self, target: float, now: float) -> None:
        self._advance(now)
        self.b = float(target)
        self.t0 = now

    def snap(self, value: float) -> None:
        self.x = self.b = float(value)
        self.v = 0.0


# Text was inserted, with a caveat the user should see.
SUCCESS_NOTICE_LABELS = {
    "polished": "Polished",
    "copy_ready": "Text ready - copy to insert",
    "ai_fallback": "AI failed · raw text",
    "ai_timeout": "AI timed out · raw text",
    "stt_fallback": "Cloud slow · local speech",
    "mic_gap": "Mic gap · check text",
    "clipboard_not_restored": "Clipboard not restored",
    # 1.9.0 provider notices. app.last_notice_detail may name the providers instead.
    "stt_rate_limited": "Cloud limit · local speech",
    "stt_key_rejected": "Speech key rejected · local",
    "stt_failover": "Backup speech used",
    "ai_rate_limited": "AI limit hit · raw text",
    "ai_key_rejected": "AI key rejected · Setup",
    "ai_failover": "Backup AI used",
    # Kept speech was transcribed later and pasted.
    "speech_recovered": "Speech recovered",
}
SUCCESS_STATUSES = ("success",) + tuple(SUCCESS_NOTICE_LABELS)
# Nothing was inserted. "init_error" stays up until init succeeds.
ERROR_STATUS_LABELS = {
    "polish_fallback": "Polish unavailable - text kept",
    "polish_no_selection": "Select text to polish",
    "polish_target": "Selection changed - text kept",
    "polish_unchanged": "Already polished - text kept",
    "empty": "No speech",
    "cancelled": "Cancelled",
    "stt_timeout": "Speech timed out",
    # The AI step failed and a paste would have replaced the selection: nothing inserted.
    "ai_kept_selection": "AI failed · text kept",
    "polish_rate_limited": "Polish limit hit · try again",
    "polish_key_rejected": "Polish key rejected · Setup",
    # Every speech service failed: the audio is kept in RAM (app.last_notice_detail names the key).
    "speech_kept": "Speech failed · audio kept",
    "speech_ready": "Text ready · see tray",
    "nothing_to_recover": "Nothing to bring back",
}
ERROR_STATUSES = ("error", "init_error", "preflight") + tuple(ERROR_STATUS_LABELS)
# News of the tray's speech engine switch. It comes between two dictations, and
# app.last_notice_detail holds its words ("Loading Cohere", "Speech · Gemini").
ENGINE_STATES = {
    "engine_loading": GuiState.BOOTING,
    "engine_switched": GuiState.SUCCESS,
    "engine_failed": GuiState.ERROR,
}
# Notices whose label app.last_notice_detail may replace with provider names.
DETAIL_NOTICES = frozenset({
    "stt_rate_limited", "stt_key_rejected", "stt_failover",
    "ai_rate_limited", "ai_key_rejected", "ai_failover", "ai_kept_selection",
    "polish_rate_limited", "polish_key_rejected", "speech_kept", "speech_ready",
    *ENGINE_STATES,
})
_NOTICE_DETAIL_MAX = 40


def notice_detail_label(last_status: Optional[str], detail: Any) -> Optional[str]:
    """The provider-specific label for a detail notice, or None to use the fixed label."""
    if last_status not in DETAIL_NOTICES or not isinstance(detail, str):
        return None
    text = " ".join(detail.split())
    if not text:
        return None
    return text if len(text) <= _NOTICE_DETAIL_MAX else text[:_NOTICE_DETAIL_MAX - 1] + "…"
# Shown while recording, when the F7 live captions cannot run. The leaf says only that the
# captions are off (a leaf with no F7 session); the F7 side of the leaf says why and that the
# text still arrives.
LIVE_FAILURE_LABELS = {
    "live_key_rejected": "Captions off",
    "live_unavailable": "Captions off",
}
# What serves the text when the captions are off (Config.live_key_rejected_stt_provider).
_SPEECH_SERVICE_NAMES = {"groq": "Groq", "openrouter": "OpenRouter", "cohere": "Cohere Nano", "whisper": "local Whisper"}


def _format_hotkey_label(chord: str, fallback: str = "F7") -> str:
    """Format a configured hotkey string for HUD notices (e.g. 'alt+l' -> 'Option+L' on macOS)."""
    raw = (chord or "").strip()
    if not raw:
        return fallback
    is_mac = sys.platform == "darwin"
    names = {
        "ctrl": "Ctrl", "control": "Ctrl",
        "shift": "Shift",
        "alt": "Option" if is_mac else "Alt", "option": "Option",
        "cmd": "Cmd", "command": "Cmd", "win": "Win", "windows": "Win", "super": "Cmd" if is_mac else "Super",
        "grave": "`", "space": "Space", "esc": "Esc", "enter": "Enter", "tab": "Tab",
        "page_up": "PgUp", "page_down": "PgDn", "caps_lock": "Caps",
    }
    parts = []
    for tok in raw.split("+"):
        t = tok.strip().lower()
        if not t:
            continue
        if t in names:
            parts.append(names[t])
        elif len(t) == 1 or (t.startswith("f") and t[1:].isdigit()):
            parts.append(t.upper())
        else:
            parts.append(t.replace("_", " ").title())
    return "+".join(parts) if parts else fallback


def hotkey_label(chord: str) -> str:
    """A configured shortcut as the HUD writes it (``ctrl+f9`` -> ``Ctrl+F9``); "" when blank."""
    return _format_hotkey_label(chord, fallback="")


def live_failure_message(status: Optional[str], provider: str, live_hotkey: Optional[str] = None,
                         recover_hotkey: Optional[str] = None) -> str:
    """What F7 says when the Live call fails; empty for any other status.

    ``recover_hotkey``: the recovery shortcut that bound ("" none); None reads the config.
    """
    key_label = _format_hotkey_label(Config.LIVE_HOTKEY if live_hotkey is None else live_hotkey)
    if status == "live_key_rejected":
        if not provider:
            recover = hotkey_label(Config.RECOVER_HOTKEY if recover_hotkey is None
                                   else recover_hotkey)
            # Kept audio lives in RAM only, so the restart a Setup save does drops it.
            kept = f"{recover} retries your kept words" if recover else "Your words are kept"
            return f"Gemini key rejected. {kept}; saving in Setup restarts Odicto and drops them."
        service = _SPEECH_SERVICE_NAMES.get(provider, _SPEECH_SERVICE_NAMES["whisper"])
        return f"Gemini key rejected. Your text still goes through {service} when you tap {key_label}."
    if status == "live_unavailable":
        return f"Live captions failed. Your text still arrives when you tap {key_label}."
    return ""
# Short reasons for "init_error" / "preflight" (app.status_detail holds the code).
INIT_REASON_LABELS = {
    "mic": "Mic unavailable",
    "speech": "Speech engine failed",
    "hotkeys": "Hotkeys failed",
    "linux_not_root": "Needs root · see log",
    "linux_missing_clipboard_tool": "Clipboard tool missing",
    "linux_missing_portaudio": "PortAudio missing",
    "macos_accessibility": "Allow Accessibility",
    "macos_input_monitoring": "Allow Input Monitoring",
}
_INIT_REASON_DEFAULT = "Not ready · see log"


def status_label(state: GuiState, use_llm: bool = False, last_status: Optional[str] = None,
                 detail: Optional[str] = None, notice_detail: Optional[str] = None) -> str:
    """Pure label map (unit-testable without Qt paint).

    ``detail`` is the init/preflight reason code; ``notice_detail`` is the
    provider text for a DETAIL_NOTICES status (app.last_notice_detail).
    """
    if state == ENGINE_STATES.get(last_status):
        return notice_detail_label(last_status, notice_detail) or "Speech engine"
    if state == GuiState.BOOTING:
        return "Starting"
    if state == GuiState.RECORDING:
        # Live captions failed. Recording goes on and the text is made at the end.
        return LIVE_FAILURE_LABELS.get(last_status, "Listening")
    if state == GuiState.PROCESSING:
        if last_status in ("polishing", "finalizing"):
            return last_status.capitalize()
        return "Thinking" if use_llm else "Transcribing"
    if state == GuiState.SUCCESS:
        named = notice_detail_label(last_status, notice_detail) if last_status in SUCCESS_NOTICE_LABELS else None
        return named or SUCCESS_NOTICE_LABELS.get(last_status, "Done")
    if state == GuiState.ERROR:
        named = notice_detail_label(last_status, notice_detail) if last_status in ERROR_STATUS_LABELS else None
        if named:
            return named
        if last_status in ("init_error", "preflight"):
            return INIT_REASON_LABELS.get(detail, _INIT_REASON_DEFAULT) if isinstance(
                detail, str) else _INIT_REASON_DEFAULT
        return ERROR_STATUS_LABELS.get(last_status, "Failed")
    if state == GuiState.RESET:
        return "Context cleared"
    return ""


def orb_kind(state: GuiState, last_status: Optional[str] = None) -> str:
    """Which of the six kinds a state shows; hud_leaf.STEM_FOR_ORB maps each to a stem."""
    if state == GuiState.RECORDING:
        return "listen"
    if state in (GuiState.BOOTING, GuiState.PROCESSING):
        return "wait"
    if state == GuiState.SUCCESS:
        return "notice" if last_status in SUCCESS_NOTICE_LABELS else "done"
    if state == GuiState.ERROR:
        return "error"
    if state == GuiState.RESET:
        return "reset"
    return "wait"


def hud_screen():
    """The screen under the mouse pointer, else the primary screen (None headless)."""
    try:
        screen = QGuiApplication.screenAt(QCursor.pos())
    except Exception:
        screen = None
    return screen or QGuiApplication.primaryScreen()


_RECENT_PREVIEW_MAX = 48
_RECENT_MODE_TAGS = {"dictation": "Dictation", "ai": "AI", "live": "Live", "polish": "Polish",
                     "spoken": "Spoken"}


def recent_entry_label(entry: Any) -> str:
    """One tray line for a recent dictation: a single-line preview and its mode."""
    text = entry.get("text", "") if isinstance(entry, dict) else ""
    line = " ".join(str(text or "").split())
    if len(line) > _RECENT_PREVIEW_MAX:
        line = line[:_RECENT_PREVIEW_MAX - 1].rstrip() + "…"
    mode = entry.get("mode", "") if isinstance(entry, dict) else ""
    tag = _RECENT_MODE_TAGS.get(mode, str(mode or "").title())
    # A menu "&" marks a shortcut letter; "&&" shows one ampersand.
    line = line.replace("&", "&&")
    return f"{line}  ·  {tag}" if tag else line


def tray_tooltip(mic_name: str = "") -> str:
    """'Odicto · Groq speech · Gemini AI' (plus active mic when known). Never raises."""
    try:
        from provider_health import provider_display_name

        speech = str(Config.effective_stt_provider() or "whisper").strip().lower()
        ai = str(getattr(Config, "LLM_PROVIDER", "none") or "none").strip().lower()
        parts = ["Odicto",
                 "Local speech" if speech == "whisper" else f"{provider_display_name(speech)} speech"]
        if ai not in ("", "none"):
            parts.append(f"{provider_display_name(ai)} AI")
        line = " · ".join(parts)
        mic = " ".join(str(mic_name or "").split())
        if mic:
            if len(mic) > 48:
                mic = mic[:47].rstrip() + "…"
            return f"{line}\nMic: {mic}"
        return line
    except Exception:
        return "Odicto"


def _show_ai_chip(state: GuiState, use_llm: bool) -> bool:
    """The AI mark (the pixel "AI" and the moon accent): recording and processing with AI."""
    return use_llm and state in (GuiState.RECORDING, GuiState.PROCESSING)


def _opening_max(a: hl.Opening, b: hl.Opening) -> hl.Opening:
    """Field by field, the larger of two openings (the entry that resumes a closing leaf)."""
    return hl.Opening(**{f.name: max(getattr(a, f.name), getattr(b, f.name))
                         for f in dataclasses.fields(hl.Opening)})


def _launch_setup_page() -> None:
    """Start Setup outside this owner's process tree.

    Setup's Save restarts Odicto, and the restart stops this owner with its tree. A plain
    child would be inside that tree, so a Setup opened here would end its own Save.

    An elevated owner (Windows admin mode) starts Setup with the desktop shell's normal-rights
    token: an elevated Setup refuses model downloads, deletes and recordings. If that fails,
    Setup still opens, elevated, and says what it cannot do there.
    """
    args = [sys.executable, os.path.join(str(ROOT), "odicto.py"), "setup"]
    try:
        from windows_admin import ShellLaunchUncertain, caller_is_elevated, spawn_independent_as_shell_user

        if caller_is_elevated():
            try:
                spawn_independent_as_shell_user(args)
                return
            except ShellLaunchUncertain as e:
                # The normal-rights launcher may still start Setup; a second, elevated one would race it.
                print(f"Warning: Setup is slow to open ({e}); not starting another copy.", flush=True)
                return
            except Exception as e:
                print(f"Warning: Setup opens as administrator ({type(e).__name__}: {e}); "
                      "model files and Subtitles stay locked there.", flush=True)
        from platforms.base import spawn_independent

        spawn_independent(args)
    except Exception as e:
        print(f"Warning: could not open setup page: {e}", flush=True)


class DictationIndicator(QWidget):
    """Bottom-center always-on-top HUD for the dictation service."""

    # Thread-safe wake-ups from keyboard / worker threads
    _copy_result = Signal(str, str)
    _image_request = Signal(object)
    _wake = Signal()
    _news = Signal(str)
    _hide_req = Signal()
    _reset_flash = Signal()

    def __init__(self, app: Any) -> None:
        # Ensure a single QApplication exists before any QWidget.
        self._qt_app = QApplication.instance()
        if self._qt_app is None:
            QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
                Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
            self._qt_app = QApplication(sys.argv if hasattr(sys, "argv") else [])
            self._qt_app.setApplicationName("Odicto")
            self._qt_app.setQuitOnLastWindowClosed(False)
            if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
                try:
                    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
                    NSApplication.sharedApplication().setActivationPolicy_(
                        NSApplicationActivationPolicyAccessory
                    )
                except Exception:
                    pass

        super().__init__(None)

        self._copy_result.connect(self._show_copy_result)
        self._polish_dialog = None
        self._result_dialogs = set()
        self._image_request.connect(self._read_clipboard_image)
        self.app = app
        self.gui_state: GuiState = GuiState.BOOTING
        self.last_app_state: Any = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide_indicator)
        self._last_tick: Optional[float] = None

        # The style choices and the theme colour, read once (a change applies after the restart
        # that setup Save does). Config checks them; a bad one still must not stop the HUD.
        try:
            self._style = HudStyle(waveform=Config.HUD_WAVEFORM, texture=Config.HUD_TEXTURE,
                                   edge=Config.HUD_EDGE, shape=Config.HUD_SHAPE,
                                   size=Config.HUD_SIZE, theme=Config.THEME_COLOR)
        except ValueError as e:
            print(f"[HUD] HUD style not used, default leaf drawn: {e}", flush=True)
            self._style = HudStyle()
        # The size scales the whole HUD: the window and the canvas margin grow by it; every
        # layout number stays in design pixels and the painter scales the drawing.
        self._scale = self._style.scale
        self._bleed = round((_BLEED + hl.overhang(self._style.shape)) * self._scale)

        # Live caption: the words arrive in chunks; they are revealed smoothly.
        self._cap_text = ""                    # the preview that these words come from
        self._cap_words: list[str] = []        # caption_words of it
        self._cap_spans: list[tuple[int, int]] = []       # wrap_words of them: the words of each line
        self._cap_shown = 0.0                  # words revealed so far (the fraction fades one in)
        self._cap_lines: list[str] = []        # laid-out lines of the revealed words, oldest first
        self._cap_fading = ""                  # the word that is fading in at the end of the last line
        self._cap_fading_x = 0.0               # px from the start of that line
        self._cap_fade = 0.0
        self._cap_last_first: Optional[int] = None  # index of the newest line's first word
        self._cap_prev_len: Optional[int] = None  # words on screen in the last frame
        self._cap_visible_from = 0             # index of the first word on the older of the two read lines
        self._cap_scroll = 0.0                 # px the lines are still below their place
        self._cap_share = 0.0                  # who has the text side: 0 the label, 1 the F7 words
        self._cap_widths: dict[str, float] = {}
        self._cap_notice: list[str] = []       # the lines in the place of the words (_caption_notice)
        self._fail_text: tuple[Optional[str], str] = (None, "")   # (status, message)
        self._voice = VoiceEnvelope()          # smoothed band levels; the painter reads it
        self._field = field_for(self._style)   # water, fire, silk or ripple; None for the pixel rows
        self._appear_target: float = 1.0
        # Timeline: hidden -> entering -> open -> leaving -> hidden. The window never
        # scales; the painter draws the leaf's opening (enter_opening / leave_opening).
        # _phase_t0 is when the entry began (entering, open) or the exit began (leaving).
        self._phase: str = "hidden"
        self._phase_t0: float = 0.0
        self._enter_at: float = 0.0            # when the last entry began (read during the exit)
        # Entry-clock time already gone when this entry began: 0 from hidden; when a show
        # resumes a closing leaf, the time since its first entry, so the vein sweep never
        # plays twice. The painter's since_enter is now - (_phase_t0 - _entry_offset).
        self._entry_offset: float = 0.0
        self._enter_base: Optional[hl.Opening] = None  # set when a show resumes a closing leaf
        self._leave_base: hl.Opening = hl.OPEN  # the opening the exit started from
        # The stem (hud_leaf.Stem) the state maps to, and its timeline: 0..1 over
        # _STEM_SETTLE_S, restarted whenever the stem changes. It is also the clock of the tip
        # droop. (The name is from the old status disc; tests/test_resource_use.py sets it.)
        self._stem: hl.Stem = hl.Stem.WORK
        self._glyph_fade: float = 1.0
        self._droop_from: float = hl.DROOP
        self._shown_state: GuiState = GuiState.BOOTING  # painted while leaving
        self._label_cache: str = ""
        self._dpr: float = 1.0          # device pixels per design pixel (device ratio x size), per paint
        self._success_since: float = 0.0

        # --- Geometry ---
        # _label_target / _pill_h are the layout target; the springs are what is painted.
        self._label_target: float = 90.0     # width of the text side (a label, or the F7 words)
        self._pill_h: float = hl.LEAF_H      # leaf height: one line, or two of F7
        self._w_tw = _Spring(self._label_target)
        self._h_tw = _Spring(self._pill_h)
        self._canvas_w, self._canvas_h = self._canvas_size(self._label_target)

        self._setup_window()
        self._setup_font()
        self._sync_geometry()
        self._setup_tray()

        self._wake.connect(self._sync_from_app, Qt.ConnectionType.QueuedConnection)
        self._news.connect(self._show_news, Qt.ConnectionType.QueuedConnection)
        self._hide_req.connect(self._do_hide, Qt.ConnectionType.QueuedConnection)
        self._reset_flash.connect(
            self._do_flash_reset, Qt.ConnectionType.QueuedConnection
        )

        self._pace = _Pace()
        self._work_s = 0.0          # what this frame has cost so far: its tick, then its paint
        self._tick = QTimer(self)
        self._tick.setInterval(self._pace.ms)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()
        self._stem_now()

        self.last_app_state = getattr(app, "state", None)
        # Always paint during the entrance, then pause once hidden.
        self._begin_show(time.monotonic())

    # ------------------------------------------------------------------ window
    def _setup_tray(self) -> None:
        """Tray/status menu: recent dictations, the speech engine, the log, Setup and Quit.

        Optional: if the system has no tray (some Linux desktops), the HUD-only
        behaviour is unchanged. Recent texts come from app memory only.
        """
        self._tray = None
        self._tray_menu = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self._make_tray_icon()
        if icon.isNull():
            return
        self._tray = QSystemTrayIcon(icon, self)
        self._tray_menu = self._build_tray_menu()
        self._tray.setContextMenu(self._tray_menu)
        self._tray.activated.connect(self._on_tray_click)
        self._refresh_tray()
        self._tray.show()

    def _on_tray_click(self, reason) -> None:
        """A normal click opens the menu too. macOS does that itself."""
        if reason == QSystemTrayIcon.ActivationReason.Trigger and sys.platform != "darwin":
            self._tray_menu.popup(QCursor.pos())
            self._tray_menu.activateWindow()  # or a click elsewhere leaves it open

    def _build_tray_menu(self) -> QMenu:
        menu = QMenu()
        self._copy_last_action = QAction("Copy last dictation", self)
        self._copy_last_action.triggered.connect(lambda _=False: self._copy_recent(0))
        menu.addAction(self._copy_last_action)

        self._recent_menu = QMenu("Recent dictations", menu)
        menu.addMenu(self._recent_menu)

        menu.addSeparator()
        self._engine_menu = QMenu("Speech engine", menu)
        self._engine_group = QActionGroup(self._engine_menu)  # one of them has the mark
        menu.addMenu(self._engine_menu)

        open_log = QAction("Open log", self)
        open_log.triggered.connect(self._open_log)
        menu.addAction(open_log)

        self._update_action = QAction(self)  # shown while a downloaded release waits
        self._update_action.setVisible(False)
        self._update_action.triggered.connect(self._install_update)
        menu.addAction(self._update_action)

        setup_action = QAction("Setup…", self)
        setup_action.triggered.connect(self._open_setup_page)
        menu.addAction(setup_action)

        menu.addSeparator()

        quit_action = QAction("Quit Odicto", self)
        quit_action.triggered.connect(self._quit_app)
        menu.addAction(quit_action)

        menu.aboutToShow.connect(self._refresh_tray)
        return menu

    def _recent_entries(self) -> list:
        read = getattr(self.app, "recent_dictations", None)
        try:
            entries = read() if callable(read) else []
        except Exception:
            return []
        return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []

    def _active_mic_name(self) -> str:
        reader = getattr(self.app, "active_mic_name", None)
        try:
            return str(reader() or "").strip() if callable(reader) else ""
        except Exception:
            return ""

    def _refresh_tray(self) -> None:
        """Tooltip, recent list and speech engines, read again each time the menu opens."""
        if self._tray is not None:
            self._tray.setToolTip(tray_tooltip(self._active_mic_name()))
        menu = getattr(self, "_recent_menu", None)
        if menu is None:
            return
        self._refresh_engines()
        self._refresh_update()
        entries = self._recent_entries()
        kept = self._kept_speech_count() > 0  # audio kept for a retry is history too
        self._copy_last_action.setEnabled(bool(entries))
        menu.clear()
        menu.setEnabled(bool(entries) or kept)
        for index, entry in enumerate(entries[:10]):
            action = QAction(recent_entry_label(entry), menu)
            action.triggered.connect(lambda _=False, i=index: self._copy_recent(i))
            menu.addAction(action)
        if entries or kept:
            if entries:
                menu.addSeparator()
            if kept:  # audio that still waits for text: retry it now; the text lands here
                retry = QAction("Retry kept speech", menu)
                retry.triggered.connect(self._retry_kept_speech)
                menu.addAction(retry)
            clear = QAction("Clear history", menu)
            clear.triggered.connect(self._clear_recent)
            menu.addAction(clear)

    def _refresh_engines(self) -> None:
        """The speech engines that can run now, with the mark on the one that does."""
        menu = self._engine_menu
        read = getattr(self.app, "speech_engines", None)
        try:
            engines = read() if callable(read) else []
        except Exception as e:
            print(f"Warning: could not list the speech engines: {type(e).__name__}", flush=True)
            engines = []
        menu.clear()
        menu.setEnabled(bool(engines))
        for engine in engines:
            action = QAction(engine["label"], menu)
            action.setCheckable(True)
            action.setChecked(engine["running"])
            action.triggered.connect(lambda _=False, name=engine["id"]: self.app.use_speech_engine(name))
            self._engine_group.addAction(action)
            menu.addAction(action)
        menu.addSeparator()
        more = QAction("Add an engine in Setup…", menu)
        more.triggered.connect(self._open_setup_page)
        menu.addAction(more)

    def _retry_kept_speech(self) -> None:
        retry = getattr(self.app, "retry_kept_speech_now", None)
        try:
            if callable(retry):
                retry()
        except Exception as e:
            print(f"Warning: could not retry kept speech: {type(e).__name__}", flush=True)

    def _kept_speech_count(self) -> int:
        count = getattr(self.app, "kept_speech_count", None)
        try:
            return int(count()) if callable(count) else 0
        except Exception:
            return 0

    def _copy_recent(self, index: int) -> bool:
        copy = getattr(self.app, "copy_recent_dictation", None)
        try:
            return bool(copy(index)) if callable(copy) else False
        except Exception as e:
            print(f"Warning: could not copy a recent dictation: {type(e).__name__}", flush=True)
            return False

    def _clear_recent(self) -> None:
        clear = getattr(self.app, "clear_recent_dictations", None)
        try:
            if callable(clear):
                clear()
        except Exception:
            pass
        self._refresh_tray()

    def _open_log(self) -> None:
        """Open dictation.log (or its folder) in the system viewer. Never raises."""
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices
            from paths import DATA_ROOT

            log = Path(str(DATA_ROOT)) / "dictation.log"
            target = log if log.exists() else Path(str(DATA_ROOT))
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        except Exception as e:
            print(f"Warning: could not open the log: {type(e).__name__}", flush=True)

    def _make_tray_icon(self) -> QIcon:
        """The Odicto logo; a plain jade square only if no logo file loads."""
        icon = logo_icon()
        if not icon.isNull():
            return icon
        pm = QPixmap(24, 24)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_Theme.action)
        painter.drawRoundedRect(QRectF(4, 4, 16, 16), 5, 5)
        painter.end()
        fallback = QIcon()
        fallback.addPixmap(pm)
        return fallback

    def _refresh_update(self) -> None:
        home = os.environ.get("ODICTO_MANAGED_HOME")
        waiting = managed_updates.waiting_release(home, app_version()) if home else None
        offered = waiting is not None and not waiting[1]  # not one that was rolled back
        if offered:
            self._update_action.setText(f"Install update {waiting[0]}")
        self._update_action.setVisible(offered)

    def _install_update(self) -> None:
        def start() -> None:
            try:
                managed_updates.install(os.environ["ODICTO_MANAGED_HOME"])
            except (OSError, RuntimeError, subprocess.SubprocessError):
                self.show_news("Odicto could not start the update. Open Setup and try again there.")

        # Off the GUI thread, like Setup: the short-lived launcher takes a moment.
        threading.Thread(target=start, daemon=True, name="odicto-install-update").start()

    def show_news(self, message: str) -> None:
        """Thread-safe: a tray message, where the system has a tray."""
        self._news.emit(message)

    def _show_news(self, message: str) -> None:
        if self._tray is not None:
            self._tray.showMessage("Odicto", message)

    def _open_setup_page(self) -> None:
        # Off the GUI thread: the short-lived launcher takes a moment to start.
        threading.Thread(target=_launch_setup_page, daemon=True, name="odicto-open-setup").start()

    def _quit_app(self) -> None:
        self._tray.hide() if self._tray is not None else None
        self._qt_app.quit()

    def _setup_window(self) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFixedSize(self._canvas_w, self._canvas_h)
        self._reposition_bottom_center()

    def _setup_font(self) -> None:
        family = load_brand_font()
        if family is None:
            families = set(QFontDatabase.families())
            family = next((name for name in _FALLBACK_FAMILIES if name in families),
                          self.font().family())
        # Pixel sizes: the label is 13 px on every DPI, like the setup page's body text.
        self._font = hl.label_font(family)
        self._painter = LeafPainter(self._font)

        self._font_caption = QFont(family)
        self._font_caption.setPixelSize(_CAPTION_PX)
        self._font_caption.setWeight(QFont.Weight.Medium)  # Normal is too thin on the grain
        # Full hinting rounds advances and makes paint and fit metrics disagree.
        self._font_caption.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
        self._font_caption.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        # Metrics are fixed per font: build them once, not on every frame.
        self._fm = QFontMetricsF(self._font)
        self._fm_caption = QFontMetricsF(self._font_caption)
        self._half_cap = self._fm_caption.capHeight() * 0.5

    def _label_for(self, state: GuiState, use_llm: bool) -> str:
        """The label painted now. While leaving, the last shown label stays."""
        if self.gui_state == GuiState.HIDDEN:
            return self._label_cache
        label = status_label(state, use_llm, getattr(self.app, "last_status", None),
                             getattr(self.app, "status_detail", None),
                             getattr(self.app, "last_notice_detail", None))
        self._label_cache = label
        return label

    def _vis_state(self) -> GuiState:
        """The state to draw: the last shown state while the exit plays."""
        return self._shown_state if self.gui_state == GuiState.HIDDEN else self.gui_state

    def _stem_now(self) -> hl.Stem:
        """The stem to draw; it stays the last shown stem while the exit plays.

        Any change of stem restarts its timeline, whatever caused it: a state change, the
        reset flash, or a notice status set while still processing. The tip droop carries on
        from where it is. From fully hidden, _begin_show restarts it anyway.
        """
        if self.gui_state != GuiState.HIDDEN:
            stem = STEM_FOR_ORB[orb_kind(self.gui_state, getattr(self.app, "last_status", None))]
            if stem is not self._stem:
                self._droop_from = self._droop_now()
                self._stem = stem
                self._glyph_fade = 0.0
                self._wake_tick()
        return self._stem

    def _droop_goal(self) -> float:
        return hl.DROOP_ERROR if self._stem is hl.Stem.ERROR else hl.DROOP

    def _droop_now(self) -> float:
        """The tip droop: it eases from where it was to the stem's value over _DROOP_S.

        A function of the stem's timeline, so it is the same at any frame rate and equals
        the end value exactly once the timeline is past _DROOP_S.
        """
        goal = self._droop_goal()
        k = min(1.0, self._glyph_fade) * _STEM_SETTLE_S / _DROOP_S
        if k >= 1.0:
            return goal
        return self._droop_from + (goal - self._droop_from) * ease_standard(k)

    def _is_live_layout(self) -> bool:
        return (getattr(self.app, "live_active", False) is True or
                (self.gui_state == GuiState.PROCESSING and bool(getattr(self.app, "live_preview", ""))))

    def _layout_target(self) -> tuple[float, float]:
        """(width of the text side, leaf height) that fits what the current state shows."""
        if self._is_live_layout():
            # Full width at once, so the words never move sideways while they arrive.
            return float(hl.CAPTION_W), self._caption_height()
        state = self.gui_state
        use_llm = bool(getattr(self.app, "use_llm", False))
        label = self._label_for(state, use_llm)
        stem = STEM_FOR_ORB[orb_kind(state, getattr(self.app, "last_status", None))]
        w = hl.label_width(self._fm, label, _show_ai_chip(state, use_llm), stem)
        return w, float(hl.LEAF_H)

    def _canvas_size(self, label_w: float) -> tuple[int, int]:
        """Window size that holds the leaf with the painter's shadow around it.

        Sizes round up to a multiple of 4 px, so the centre falls on a whole device pixel
        at 1x, 1.5x and 2x. At 1.25x it can fall on a half pixel; the painter snaps the
        stem and the label to whole device pixels, so nothing blurs. The margin is whole
        pixels (``_bleed``), so the leaf's bottom edge lands on a whole pixel too.
        """
        cw, ch = (-(-(int(math.ceil(v * self._scale)) + self._bleed * 2) // 4) * 4
                  for v in (hl.leaf_width(label_w, self._style.shape), hl.CAPTION_H))
        return cw, ch

    def _sync_geometry(self) -> None:
        """Retarget the width of the text side and the leaf height to the current state.

        From hidden, the leaf opens at the new size. While it is open, the springs ease
        the change; the window is resized once, up front, when it must grow, and once
        more after the springs have settled when it can shrink.
        """
        if self.gui_state == GuiState.HIDDEN:
            return  # keep the shown size while the exit plays
        w, h = self._layout_target()
        if w == self._label_target and h == self._pill_h:
            return
        now = time.monotonic()
        hidden = self._phase == "hidden"
        if w != self._label_target:
            self._label_target = w
            if hidden:
                self._w_tw.snap(w)
            else:
                self._w_tw.to(w, now)
        if h != self._pill_h:
            self._pill_h = h
            if hidden:
                self._h_tw.snap(h)
            else:
                self._h_tw.to(h, now)
        self._fit_canvas()

    def _fit_canvas(self, shrink: bool = False) -> None:
        """Resize the window to hold the target layout (one resize, not per frame)."""
        cw, _ = self._canvas_size(self._label_target)
        if not shrink:
            cw = max(cw, self._canvas_w)
        if cw == self._canvas_w:
            return
        self._canvas_w = cw
        self.setFixedSize(cw, self._canvas_h)
        self._reposition_bottom_center()

    def _opening(self, now: float) -> hl.Opening:
        """How far the entry or the exit has come at ``now`` (the painter's timelines)."""
        if self._phase in ("entering", "open"):
            elapsed = now - self._phase_t0
            opening = hl.enter_opening(elapsed)
            base = self._enter_base
            if base is not None:   # a show that resumed a closing leaf never goes back down
                opening = dataclasses.replace(
                    _opening_max(base, opening), fade=min(1.0, base.fade + max(0.0, elapsed) / 0.1))
            return opening
        if self._phase == "leaving":
            return hl.leave_opening(now - self._phase_t0, self._leave_base)
        return hl.leave_opening(hl.LEAVE_S)

    def _begin_show(self, now: float) -> None:
        """Play the entry from hidden; from an exit in progress, open again from where it is."""
        if self._phase in ("hidden", "leaving"):
            if self._phase == "leaving":
                self._enter_base = self._opening(now)
                self._entry_offset = now - self._enter_at
            else:
                self._enter_base = None
                self._entry_offset = 0.0
                self._glyph_fade = 0.0
                self._droop_from = self._droop_goal()
                self._w_tw.snap(self._label_target)
                self._h_tw.snap(self._pill_h)
                self._cap_share = 1.0 if self._is_live_layout() else 0.0
                if self._field is not None:
                    self._field.clear()
                # A fresh show picks the screen under the pointer again.
                self._hud_screen_choice = None
                self._fit_canvas(shrink=True)
            self._phase, self._phase_t0 = "entering", now
        self._appear_target = 1.0
        self._reposition_bottom_center()
        self.setWindowOpacity(1.0)
        self.show()
        self._apply_win32_exstyles()
        if sys.platform != "darwin":
            self.raise_()

    def _begin_leave(self, now: float) -> None:
        """Play the exit from the opening on screen, so an exit in the entry never grows."""
        if self._phase in ("hidden", "leaving"):
            return
        self._leave_base = self._opening(now)
        self._enter_at = self._phase_t0 - self._entry_offset
        self._enter_base = None
        self._phase, self._phase_t0 = "leaving", now

    def _advance_phase(self, now: float) -> None:
        el = now - self._phase_t0
        if self._phase == "entering":
            if el >= hl.ENTER_S:
                self._phase = "open"
                self._enter_base = None
        elif self._phase == "open":
            # Shrink the window once, after a shrink animation has finished.
            if self._w_tw.done(now):
                self._fit_canvas(shrink=True)
        elif self._phase == "leaving":
            if el >= hl.LEAVE_S:
                self._phase = "hidden"
                if self.isVisible() and self.gui_state == GuiState.HIDDEN:
                    self.hide()
                self._sync_tick()

    def _reposition_bottom_center(self) -> None:
        """Bottom-centre of the work area; the leaf's bottom edge keeps its distance from it.
        The screen is the one under the mouse pointer when the leaf appears (where the
        user works); it stays for that show, so a resize never moves monitors."""
        screen = getattr(self, "_hud_screen_choice", None)
        if screen is None or screen not in QGuiApplication.screens():
            screen = hud_screen()
            self._hud_screen_choice = screen
        if screen is None:
            self.move(100, 100)
            return
        geo = screen.availableGeometry()
        x = geo.x() + (geo.width() - self._canvas_w) // 2
        y = geo.y() + geo.height() - _BOTTOM_GAP - (self._canvas_h - self._bleed)
        self.move(x, y)

    def _apply_win32_exstyles(self) -> None:
        """Apply platform-specific window styles (topmost/non-activating)."""
        apply_window_exstyles(self)

    # -------------------------------------------------------------- public API
    def _present_result(self, dialog):
        self._result_dialogs.add(dialog)
        self._polish_dialog = dialog
        dialog.finished.connect(lambda _: self._clear_polish_dialog(dialog))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _clear_polish_dialog(self, dialog):
        self._result_dialogs.discard(dialog)
        if self._polish_dialog is dialog:
            self._polish_dialog = next(iter(self._result_dialogs), None)

    def show_copy_result(self, text, explanation):
        self._copy_result.emit(text, explanation)

    def _show_copy_result(self, text, explanation):
        from polish_result import PolishResultDialog
        dialog = PolishResultDialog(None, text, title="Odicto · Text ready", explanation=explanation)
        self._present_result(dialog)

    def capture_clipboard_image(self):
        """Worker request; Qt clipboard access executes only on the GUI thread."""
        request = {"done": threading.Event(), "image": None}
        self._image_request.emit(request)
        return request["image"] if request["done"].wait(0.35) else None

    def _read_clipboard_image(self, request) -> None:
        from typer import get_clipboard_image
        try:
            request["image"] = get_clipboard_image()
        finally:
            request["done"].set()

    def notify_state_changed(self) -> None:
        """Thread-safe: request a UI refresh on the Qt main thread."""
        self._wake.emit()

    def hide_indicator(self) -> None:
        """Fade the HUD out (thread-safe; may be called from worker threads)."""
        self._hide_req.emit()

    def flash_reset_notice(self) -> None:
        """Thread-safe: briefly show a 'Context cleared' notice (hotkey reset)."""
        self._reset_flash.emit()

    def _do_flash_reset(self) -> None:
        self.gui_state = self._shown_state = GuiState.RESET
        self._stem_now()  # restarts the stem's timeline from the stem on screen
        self._sync_geometry()
        self._begin_show(time.monotonic())
        self._hide_timer.start(1200)
        self._sync_tick()
        print("[HUD] Context cleared", flush=True)

    def _do_hide(self) -> None:
        self._appear_target = 0.0
        self.gui_state = GuiState.HIDDEN
        self._begin_leave(time.monotonic())
        self._sync_tick()
        try:
            from app_state import AppState

            last_status = getattr(self.app, "last_status", None)
            if getattr(self.app, "state", None) == AppState.IDLE and last_status in (
                "success", *ENGINE_STATES) + ERROR_STATUSES and last_status != "init_error":
                self.app.last_status = None
        except Exception:
            pass

    def start(self) -> None:
        """Run the Qt event loop (blocks until quit)."""
        # When a person signs out, Windows ends the process right after this signal. Nothing after exec() runs.
        self._qt_app.aboutToQuit.connect(self.app.remove_pid_file)
        try:
            self._qt_app.exec()
        except KeyboardInterrupt:
            pass

    # ----------------------------------------------------------------- sync
    def _sync_from_app(self) -> None:
        from app_state import AppState

        self._wake_tick()  # the app changed something: animate at full speed again
        app_state = self.app.state
        last_status = getattr(self.app, "last_status", None)
        ready = bool(getattr(self.app, "ready", False))
        prev_app_state = self.last_app_state

        target: Optional[GuiState] = None

        if app_state == AppState.RECORDING:
            target = GuiState.RECORDING
        elif app_state == AppState.PROCESSING:
            # The text is in the target app; only the clipboard wait remains.
            # `is True`: a MagicMock app attribute is truthy but never True.
            delivered = getattr(self.app, "paste_delivered", False) is True
            target = GuiState.SUCCESS if delivered else GuiState.PROCESSING
        elif app_state == AppState.IDLE:
            came_from_processing = prev_app_state == AppState.PROCESSING
            if not ready and last_status is None:
                target = GuiState.BOOTING
            elif last_status in ENGINE_STATES:
                target = ENGINE_STATES[last_status]
            elif last_status in SUCCESS_STATUSES and came_from_processing:
                target = GuiState.SUCCESS
            elif last_status in ERROR_STATUSES:
                target = GuiState.ERROR
            else:
                target = GuiState.HIDDEN
        else:
            name = getattr(app_state, "name", None)
            if name == "RECORDING":
                target = GuiState.RECORDING
            elif name == "PROCESSING":
                target = GuiState.PROCESSING
            elif name == "IDLE":
                target = GuiState.HIDDEN if ready else GuiState.BOOTING

        if target is None:
            print(f"[HUD] sync skipped; unrecognized state={app_state!r}", flush=True)
            return

        if last_status == "engine_switched":
            self._refresh_tray()  # the tooltip names the engine
        if target != self.gui_state or app_state != prev_app_state or last_status in ENGINE_STATES:
            self._transition_to(target)
        else:
            self._sync_geometry()

        self.last_app_state = app_state
        self.update()

    def _transition_to(self, new_state: GuiState) -> None:
        self._hide_timer.stop()
        now = time.monotonic()

        if new_state == GuiState.HIDDEN:
            self._appear_target = 0.0
            self.gui_state = GuiState.HIDDEN
            self._begin_leave(now)
            self._sync_tick()
            return

        prev = self.gui_state
        # Done shown at delivery stays put when the cycle reaches IDLE: no
        # replayed check, only an eased width change if a notice replaces it.
        kept_success = new_state == prev == GuiState.SUCCESS
        self.gui_state = self._shown_state = new_state
        self._sync_geometry()
        self._stem_now()
        if new_state == GuiState.RECORDING and prev != GuiState.RECORDING:
            self._voice.clear()   # a new recording starts with a clean voice
        if new_state == GuiState.SUCCESS and not kept_success:
            self._success_since = now
        # The entry plays only from hidden; an open leaf stays one leaf.
        self._begin_show(now)

        last_status = getattr(self.app, "last_status", None)
        app_state = getattr(self.app, "state", None)
        still_processing = getattr(app_state, "name", None) == "PROCESSING"
        if new_state == GuiState.ERROR and last_status == "init_error":
            pass  # not ready: stay visible until init succeeds (no auto-hide)
        elif new_state == GuiState.SUCCESS:
            # Done shows at delivery; hiding waits for IDLE (the clipboard wait
            # still runs), then keeps Done up ~1.2 s in total.
            if not still_processing:
                hold_ms = _SUCCESS_HOLD_MS - (now - self._success_since) * 1000.0
                if last_status != "success":
                    hold_ms = _SUCCESS_HOLD_MS  # a notice that just replaced Done
                self._hide_timer.start(max(0, int(hold_ms)))
        elif new_state == GuiState.ERROR:
            # A preflight problem gets time to be read; it explains silent hotkeys.
            self._hide_timer.start(6000 if last_status == "preflight" else 1500)
        elif new_state == GuiState.RESET:
            self._hide_timer.start(1200)

        self._sync_tick()
        print(f"[HUD] -> {new_state.name}", flush=True)

    def _sync_tick(self) -> None:
        """Pause the 60 FPS paint timer while fully hidden; resume otherwise.

        The timer also stays active during the exit (HIDDEN while leaving)
        so the last frames render, then it stops at the actual hide().
        """
        active = (
            self.gui_state != GuiState.HIDDEN
            or self._phase != "hidden"
            or self._appear_target > 0.0
        )
        if active and not self._tick.isActive():
            self._last_tick = None  # the paused time is not animation time
            self._tick.start()
        elif not active and self._tick.isActive():
            self._tick.stop()
        if active:
            self._wake_tick()

    def _wake_tick(self) -> None:
        if self._tick.interval() == _STATIC_TICK_MS:
            self._tick.setInterval(self._pace.ms)
            self._last_tick = None  # the wait at the slow interval is not animation time

    def _is_static(self, now: float) -> bool:
        """True when every following frame would be pixel-identical to this one.

        Only a finished check, cross or notice qualifies: the entry (and its vein sweep),
        the stem's timeline (check, cross, seed), the width and height springs, the voice
        and the F7 words have all stopped, and nothing in the frame is driven by the clock.
        The tip droop is a function of the stem's timeline, so it has stopped too.
        """
        return (
            self._phase == "open"
            and self.gui_state in (GuiState.SUCCESS, GuiState.ERROR, GuiState.RESET)
            and now - self._phase_t0 + self._entry_offset >= _SWEEP_END_S
            and self._glyph_fade >= 1.0
            and self._w_tw.done(now)
            and self._h_tw.done(now)
            and self._voice_peak() == 0.0
            and self._cap_share == 0.0
            and (self._field is None or self._field.at_rest)
        )

    # ----------------------------------------------------------------- tick
    def _on_tick(self) -> None:
        began = time.perf_counter()
        now = time.monotonic()
        # Real time since the last tick, capped so a stall never jumps an animation. A wait may end late.
        longest = max(_DT_MAX, 0.0015 * self._pace.ms)
        dt = 0.016 if self._last_tick is None else min(max(now - self._last_tick, 0.0), longest)
        self._last_tick = now

        try:
            app_state = getattr(self.app, "state", None)
            if app_state is not None and app_state != self.last_app_state:
                self._sync_from_app()
        except Exception:
            pass

        self._advance_phase(now)
        self._advance_caption(dt)
        # The text can change with no state change (Finalizing -> Transcribing, a second line of
        # F7 words): refit the leaf, or the longer word is clipped. An equal target returns at once.
        if self._phase in ("entering", "open"):
            self._sync_geometry()

        self._stem_now()
        self._advance_stem(dt)
        self._advance_voice(dt)
        if self._field is not None:
            self._field.advance(dt, self._leaf_frame(now))

        if self._phase != "hidden" or self._appear_target > 0:
            self.update()

        # A finished, unchanging leaf (a standing "Mic unavailable") needs no
        # 60 FPS repaint. Any app change or state change wakes the tick again.
        interval = _STATIC_TICK_MS if self._is_static(now) else self._pace.ms
        if self._tick.interval() != interval:
            self._tick.setInterval(interval)
        self._work_s = time.perf_counter() - began

    def _advance_stem(self, dt: float) -> None:
        self._glyph_fade = min(1.0, self._glyph_fade + dt / _STEM_SETTLE_S)

    def _advance_voice(self, dt: float) -> None:
        """Feed the voice envelope the five spectral bands of the newest audio.

        ``recorder.get_bands`` lists the lowest band first; row 0 is the top pixel row and
        shows the highest band, so the list is reversed. A recorder that is missing,
        raises or returns another length reads as silence, and so does anything outside
        recording: the envelope then decays, and a voice too faint to see is cleared, so a
        finished frame can go static.
        """
        bands = [0.0] * hl.ROWS
        recorder = getattr(self.app, "recorder", None)
        recording = self.gui_state == GuiState.RECORDING
        if recorder is not None and recording:
            try:
                got = list(recorder.get_bands(hl.ROWS))
                if len(got) == hl.ROWS:
                    bands = list(reversed([min(1.0, max(0.0, float(x))) for x in got]))   # not a number: 0
            except Exception:
                bands = [0.0] * hl.ROWS
        self._voice.advance(dt, bands)
        peak = self._voice_peak()
        if not recording and 0.0 < peak < _VOICE_REST:
            self._voice.clear()

    def _voice_peak(self) -> float:
        """The largest value the painter could still show: the level, the rows, the history."""
        v = self._voice
        return max(v.level, *v.rows, *(x for column in v.hist for x in column))

    def _caption_height(self) -> float:
        """The leaf height the F7 rows need: one line until a second one comes."""
        rows = min(_CAPTION_LINES, len(self._cap_lines or self._caption_notice()))
        return float(hl.LEAF_H + (rows - 1) * _CAPTION_LINE)

    def _text_width(self, text: str) -> float:
        """px of a word or a line as the F7 words are drawn. The only measure of them."""
        width = self._cap_widths.get(text)
        if width is None:
            if len(self._cap_widths) > 8000:
                self._cap_widths.clear()
            width = self._cap_widths[text] = self._fm_caption.horizontalAdvance(text)
        return width

    def _live_failure_text(self) -> str:
        """Why the captions are off, while the recording goes on; empty when they work."""
        if self._vis_state() != GuiState.RECORDING:
            return ""
        status = getattr(self.app, "last_status", None)
        if self._fail_text[0] != status:
            bound = getattr(self.app, "recover_hotkey", None)
            message = live_failure_message(status, Config.live_key_rejected_stt_provider(),
                                           recover_hotkey=bound if isinstance(bound, str) else None)
            self._fail_text = (status, message)
        return self._fail_text[1]

    def _caption_notice(self) -> list[str]:
        """The muted lines when there are no words to show: why the captions are off, or the prompt.

        One line, or two of about the same length. What does not fit on the second is elided. They stay as they are
        while the leaf goes on to something else.
        """
        if not self._is_live_layout():
            return self._cap_notice
        key_label = _format_hotkey_label(getattr(Config, "LIVE_HOTKEY", "f7"))
        text = self._live_failure_text() or f"Speak, then tap {key_label} to insert"
        self._cap_notice = [text]
        if self._text_width(text) > hl.CAPTION_W:
            words = text.split()
            cuts = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
            self._cap_notice = [self._fm_caption.elidedText(line, Qt.TextElideMode.ElideRight, hl.CAPTION_W)
                                for line in min(cuts, key=lambda two: max(map(self._text_width, two)))]
        return self._cap_notice

    def _reset_caption(self) -> None:
        self._cap_text, self._cap_words, self._cap_spans = "", [], []
        self._cap_lines, self._cap_fading = [], ""
        self._cap_shown = self._cap_fade = self._cap_fading_x = self._cap_scroll = 0.0
        self._cap_last_first = None
        self._cap_prev_len = None
        self._cap_visible_from = 0

    @staticmethod
    def _preview_head_dropped(old: list[str], new: list[str]) -> int:
        """How many words the preview lost at its front (0 if it did not slide).

        A service that keeps only its newest words sends ``old[d:]`` plus more. Without
        this, the revealed count would point d words too far on.
        """
        if not old or not new or new[:len(old)] == old:  # nothing changed, or only a longer text
            return 0
        for d in range(1, len(old)):
            if old[d].lstrip() != new[0].lstrip():
                continue
            n = min(len(old) - d, len(new))
            if n >= 3 and old[d + 1:d + n] == new[1:n]:  # three words in a row: not by chance
                return d
        return 0

    def _advance_caption(self, dt: float) -> None:
        """Reveal the live words a little at a time, and lay out the revealed lines.

        The service sends a few words about once a second, so showing each update at
        once makes the caption jump. The words appear at a steady pace instead, and a
        bigger backlog is caught up faster, so the caption never trails the speech.
        """
        if self.gui_state == GuiState.HIDDEN:
            return                       # the exit plays with the words that were there
        live = self._is_live_layout()
        step = dt / _CAPTION_SHARE_S
        self._cap_share = (min(1.0, self._cap_share + step) if live
                           else max(0.0, self._cap_share - step))
        if not live and self._cap_share > 0.0:
            return                       # the words stay as they are while they fade
        preview = getattr(self.app, "live_preview", "")
        text = preview if live and isinstance(preview, str) and not self._live_failure_text() else ""
        old = self._cap_words
        words = old if text == self._cap_text else caption_words(text, self._text_width, hl.CAPTION_W)
        if not words:
            if old:
                self._reset_caption()
            return
        if text != self._cap_text:
            dropped = self._preview_head_dropped(old, words)
            if dropped:  # the preview slid: the words already shown moved to the front
                old = words[:1] + old[dropped + 1:]
                self._cap_shown = max(0.0, self._cap_shown - dropped)
                self._cap_visible_from = max(0, self._cap_visible_from - dropped)
                if self._cap_prev_len is not None:
                    self._cap_prev_len = max(0, self._cap_prev_len - dropped)
            # Find the changed stretch: the words before it and after it are the same in
            # both. A change that ends above the two lines on screen cannot be seen, so the
            # caption keeps its place, moved by the words added or removed there. A change
            # that reaches the lines on screen is revealed again from where it is visible.
            # A longer text just carries on, and a word that got longer keeps the part that is
            # written.
            limit = min(len(old), len(words))
            head = 0
            while head < limit and old[head] == words[head]:
                head += 1
            tail = 0
            while tail < limit - head and old[-1 - tail] == words[-1 - tail]:
                tail += 1
            if head < len(old) and len(old) - tail <= self._cap_visible_from:
                moved = len(words) - len(old)
                self._cap_shown = max(0.0, self._cap_shown + moved)
                self._cap_visible_from = max(0, self._cap_visible_from + moved)
                if self._cap_prev_len is not None:
                    self._cap_prev_len = max(0, self._cap_prev_len + moved)
            elif self._cap_shown > (again := max(head, self._cap_visible_from)):
                written = 0.0
                if again == head < len(words) and words[head].startswith(old[head]):
                    before, after = (self._text_width(w.lstrip()) + _CAPTION_WIPE for w in (old[head], words[head]))
                    written = min(1.0, self._cap_shown - head) * before / after
                self._cap_shown = again + written
            self._cap_text, self._cap_words = text, words
            self._cap_spans = wrap_words(words, self._text_width, hl.CAPTION_W)
        total = float(len(words))
        step = max(_CAPTION_WORDS_PER_S * dt,
                   (total - self._cap_shown) * (1.0 - math.exp(-dt / _CAPTION_CATCHUP_S)))
        self._cap_shown = min(total, self._cap_shown + step)
        self._cap_fade = self._cap_shown % 1.0
        shown = math.ceil(self._cap_shown)
        # The lines are those of the whole text, from its first word on, so a line keeps its place while the words are
        # written; a window that slid would re-flow every line and fake a new one.
        spans = [(a, min(b, shown)) for a, b in self._cap_spans if a < shown]
        lines = ["".join(words[a:b]).lstrip() for a, b in spans[-(_CAPTION_LINES + 1):]]
        self._cap_fading = words[shown - 1].lstrip() if self._cap_fade > 0.0 else ""
        if self._cap_fading:   # it ends where the whole line will end
            self._cap_fading_x = self._text_width(lines[-1]) - self._text_width(self._cap_fading)
            lines[-1] = "".join(words[spans[-1][0]:shown - 1]).lstrip()
        self._cap_lines = lines
        # The oldest kept line only leaves the screen; the two after it are what is read.
        self._cap_visible_from = spans[-_CAPTION_LINES][0] if len(spans) >= _CAPTION_LINES else 0
        first = spans[-1][0] if spans else 0
        # A line is new when it starts at a word that was not on screen in the last frame.
        # A line that merely moved (words dropped from the front) is not.
        if self._cap_prev_len is not None and first >= self._cap_prev_len and len(spans) > _CAPTION_LINES:
            # Everything slides up. One row is all there is room for, so a burst of lines (a
            # big backlog caught up) does not stack past it. The second line does not slide:
            # it rises with the leaf, which grows by exactly one line (_paint_caption's drop).
            self._cap_scroll = min(self._cap_scroll + _CAPTION_LINE, float(_CAPTION_LINE))
        self._cap_prev_len = shown
        self._cap_last_first = first
        self._cap_scroll *= math.exp(-dt / _CAPTION_SCROLL_TAU)
        if self._cap_scroll < 0.05:
            self._cap_scroll = 0.0

    # ----------------------------------------------------------------- paint
    def _snap(self, v: float) -> float:
        """Round to a whole device pixel (crisp baselines at any scale)."""
        return round(v * self._dpr) / self._dpr

    def _leaf_frame(self, now: float) -> LeafFrame:
        """Everything the painter needs for this instant."""
        state = self._vis_state()
        use_llm = bool(getattr(self.app, "use_llm", False))
        if self._phase in ("entering", "open"):
            entered = self._phase_t0 - self._entry_offset
        else:
            entered = self._enter_at
        return LeafFrame(
            cx=self._canvas_w / 2.0 / self._scale,
            bottom=(self._canvas_h - self._bleed) / self._scale,
            label_w=self._w_tw.value(now),
            opening=self._opening(now),
            stem=self._stem,
            ai=_show_ai_chip(state, use_llm),
            label=self._label_for(state, use_llm),
            since_state=min(1.0, self._glyph_fade) * _STEM_SETTLE_S,
            since_enter=max(0.0, now - entered),
            now=now,
            voice=self._voice,
            droop=self._droop_now(),
            height=self._h_tw.value(now),
            caption=self._cap_share,
            field=self._field,
        )

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        began = time.perf_counter()
        now = time.monotonic()
        frame = self._leaf_frame(now)
        opening = frame.opening
        if opening.fade <= 0.0:
            return

        self._dpr = hl.pixel_ratio(self.devicePixelRatioF() or 1.0, self._style)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        self._painter.paint(p, frame, self._style)
        if frame.caption > 0.5 and opening.content > 0.001:
            self._paint_words(p, frame)
        p.end()
        if self._phase == "open":   # the entry and the exit draw every layer anew, and are over at once
            self._pace.spent(self._work_s + time.perf_counter() - began)

    def _paint_words(self, p: QPainter, frame: LeafFrame) -> None:
        """The F7 words on the leaf, right of the stem, in the place the label has."""
        geo = self._painter.geometry(frame, self._style, self._dpr)
        o = frame.opening
        # The newest row keeps its place above the leaf's bottom edge, whatever the height.
        newest = geo.cy + (frame.height - hl.LEAF_H) / 2.0
        left = self._snap(geo.stem_x + hl.TEXT_GAP - (1.0 - o.content) * 4.0)
        rect = QRectF(left, newest + _CAPTION_LINE / 2.0 - _CAPTION_LINES * _CAPTION_LINE,
                      hl.CAPTION_W, _CAPTION_LINES * _CAPTION_LINE)
        p.save()
        p.scale(self._scale, self._scale)
        p.setClipPath(hl.leaf_path(geo))   # words never leave the leaf
        # A leaf that still grows for its second line carries both lines up with its top edge.
        words = max(0.0, 2.0 * frame.caption - 1.0)   # the label has the other half of the share
        self._paint_caption(p, rect, o.fade * o.content * words,
                            drop=max(0.0, self._pill_h - frame.height), now=frame.now)
        p.restore()

    def _baseline(self, cy: float) -> float:
        """Baseline that centres capital letters on ``cy`` (the font box is not symmetric)."""
        return self._snap(cy + self._half_cap)

    def _paint_caption(self, p: QPainter, rect: QRectF, opacity: float = 1.0, drop: float = 0.0,
                       now: float = 0.0) -> None:
        """The words in ``rect``, the room of two rows, newest at the bottom.

        ``drop`` is how far (px) every row still is below its place. The older row recedes, and
        the words the service sent last are written from left to right.
        """
        left = self._snap(rect.left())
        working = self._stem is hl.Stem.WORK
        lines, notice = self._cap_lines, False
        if not lines:
            lines, notice = self._caption_notice(), True
        below = self._cap_scroll + drop
        slide = min(1.0, below / _CAPTION_LINE)
        p.save()
        p.setFont(self._font_caption)
        for index, line in enumerate(lines):
            row = index - len(lines) + _CAPTION_LINES   # the newest line is row 1; before it, row 0
            alpha = 1.0
            if not notice and row < 1:
                alpha = _CAPTION_OLD_ALPHA * slide      # row -1 leaves at the top
                if row == 0:
                    alpha = _CAPTION_OLD_ALPHA + (1.0 - _CAPTION_OLD_ALPHA) * slide
            if alpha <= 0.01 or row < -1:
                continue
            baseline = self._baseline(rect.top() + (row + 0.5) * _CAPTION_LINE + below)
            p.setOpacity(opacity * alpha * (_CAPTION_WORK_ALPHA if working else 1.0))
            p.setPen(_Theme.muted if notice else QColor(*hl.INK))
            if line:
                p.drawText(QPointF(left, baseline), line)
            if row == 1 and self._cap_fading and not notice:
                self._write_word(p, self._cap_fading, left + self._cap_fading_x, baseline)
            elif working and line:
                p.setOpacity(opacity * alpha)
                self._painter.paint_shimmer(p, line, left, baseline, rect.width(), now,
                                            self._style.palette.jade, self._style.palette, reach=70.0)
        p.restore()

    def _write_word(self, p: QPainter, word: str, x: float, baseline: float) -> None:
        """The word that is arriving: ink up to a soft, lit edge that moves right."""
        edge = x + self._cap_fade * (self._text_width(word) + _CAPTION_WIPE)
        pal = self._style.palette
        ink = QLinearGradient(edge - _CAPTION_WIPE, 0.0, edge, 0.0)
        ink.setColorAt(0.0, QColor(*hl.INK))
        ink.setColorAt(0.5, QColor(*pal.jade, 200))
        ink.setColorAt(1.0, QColor(*pal.jade, 0))
        p.setPen(QPen(QBrush(ink), 1.0))
        p.drawText(QPointF(x, baseline), word)
