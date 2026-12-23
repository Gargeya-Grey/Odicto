"""Every rule about which keys Odicto takes as a shortcut.

Setup asks ``refusals`` before it keeps a shortcut; the app binds what ``usable`` returns.
No Qt and no platform import, because both of them read it.
"""

from __future__ import annotations

import re
import sys
from typing import NamedTuple

from config import ENV_DEFAULTS, normalize_modifier_name, parse_hold_hotkey


class Refusal(NamedTuple):
    field: str
    value: str
    reason: str


# In the order that decides which of two shortcuts on one key is named.
NAMES = {
    "HOTKEY": "Dictate", "AI_HOTKEY": "Ask AI", "LIVE_HOTKEY": "Live", "POLISH_HOTKEY": "Polish",
    "RECOVER_HOTKEY": "Bring back speech", "RESET_CONTEXT_HOTKEY": "Clear AI memory",
    "CANCEL_HOTKEY": "Cancel", "CTRL_KEEP_CONTEXT_KEYS": "Keep AI memory",
}
FIELDS = tuple(NAMES)
# Setup shows these without a Change button. Each is one key, which Odicto does not take from other apps.
FIXED = ("RESET_CONTEXT_HOTKEY", "CANCEL_HOTKEY", "CTRL_KEEP_CONTEXT_KEYS")
_PAIR = ("HOTKEY", "AI_HOTKEY")
_PARTNER = {"HOTKEY": "AI_HOTKEY", "AI_HOTKEY": "HOTKEY"}

_EVERY = ("win32", "darwin", "linux")
_NOT_MAC = ("win32", "linux")
_TYPES, _EDITS, _OTHER = "types", "edits", "other"
# The keys Odicto can use besides Ctrl, Alt, Shift and Win or Cmd, with the systems whose
# keyboard backend can bind each one. A key that types, edits or moves needs a modifier.
KEYS: dict[str, tuple[str, tuple[str, ...]]] = {
    **{name: (_TYPES, _EVERY) for name in "abcdefghijklmnopqrstuvwxyz0123456789"},
    **{name: (_TYPES, _EVERY) for name in
       ("grave", "-", "=", "[", "]", "\\", ";", "'", ",", ".", "/", "plus", "space")},
    **{name: (_EDITS, _EVERY) for name in
       ("enter", "tab", "backspace", "delete", "up", "down", "left", "right", "home", "end",
        "page_up", "page_down", "esc")},
    "insert": (_EDITS, _NOT_MAC),
    **{f"f{number}": (_OTHER, _EVERY if number <= 20 else _NOT_MAC) for number in range(1, 25)},
    "caps_lock": (_OTHER, _EVERY),
    **{name: (_OTHER, _NOT_MAC) for name in
       ("scroll_lock", "pause", "print_screen", "num_lock", "menu")},
}
# Spellings that a browser, a person or an older Setup wrote.
_SPELLINGS = {
    "+": "plus", "minus": "-", "equal": "=", "comma": ",", "period": ".", "slash": "/",
    "semicolon": ";", "apostrophe": "'", "backslash": "\\", "bracketleft": "[", "bracketright": "]",
    "spacebar": "space", "return": "enter", "escape": "esc", "del": "delete", "ins": "insert",
    "page up": "page_up", "pageup": "page_up", "page down": "page_down", "pagedown": "page_down",
    "caps lock": "caps_lock", "capslock": "caps_lock", "scroll lock": "scroll_lock",
    "scrolllock": "scroll_lock", "print screen": "print_screen", "printscreen": "print_screen",
    "num lock": "num_lock", "numlock": "num_lock", "contextmenu": "menu", "apps": "menu",
}
_CLIPBOARD_AND_UNDO = {"a": "select everything", "c": "copy", "s": "save", "v": "paste",
                       "x": "cut", "z": "undo"}
_LABELS = {"ctrl": "Ctrl", "shift": "Shift", "grave": "`", "plus": "+", "page_up": "Page Up",
           "page_down": "Page Down", "altgraph": "AltGr", "dead": "Accent", "audiovolumeup": "Volume Up",
           "audiovolumedown": "Volume Down", "audiovolumemute": "Mute"}


class _Chord(NamedTuple):
    modifiers: tuple[str, ...]
    key: str

    @property
    def text(self) -> str:
        return "+".join((*self.modifiers, self.key))


def _family(name: str) -> str:
    """The modifier a name stands for, without its side; "" for a key that is no modifier."""
    try:
        family = normalize_modifier_name(name)
    except ValueError:
        return ""
    family = family.removeprefix("left ").removeprefix("right ")
    return "cmd" if family == "windows" else family


def _side(name: str) -> str:
    return next((side for side in ("left", "right") if name.startswith(side + " ")), "")


def _key(token: str) -> str:
    """The one spelling of a key that every backend that has it binds; "" when none does."""
    name = " ".join(token.lower().split())
    name = _SPELLINGS.get(name, name)
    if _family(name):
        return normalize_modifier_name(name)
    # A letter of another keyboard layout, such as ü, is a key too.
    return name if name in KEYS or (len(name) == 1 and name.isprintable()) else ""


def _kind(name: str, system: str) -> str:
    """What a key does when it is pressed alone, or "" when this system cannot bind it."""
    if name in KEYS:
        kind, systems = KEYS[name]
        return kind if system in systems else ""
    # X11 has a key name for any character up to U+00FF.
    return _TYPES if system != "linux" or ord(name) < 256 else ""


def _place(name: str, system: str) -> str:
    """The key that a name stands for, whichever side. Windows and Linux find ``plus`` on the = key."""
    return "=" if name == "plus" and system != "darwin" else _family(name) or name


def _system(system: str) -> str:
    return system if system in ("win32", "darwin") else "linux"


def _key_label(token: str, system: str) -> str:
    name = " ".join(token.lower().split())
    name = _SPELLINGS.get(name, name)
    side = next((word for word in ("left ", "right ") if name.startswith(word)), "")
    family = _family(name)
    if family == "cmd":
        word = "Cmd" if system == "darwin" else "Win"
    elif family == "alt":
        word = "Option" if system == "darwin" else "Alt"
    elif name[len(side):] in _LABELS:
        word = _LABELS[name[len(side):]]
    elif len(name) == 1 or re.fullmatch(r"f\d+", name):
        word = name.upper() if len(name.upper()) == len(name) else name  # ß has no capital
    else:
        word = (family or name).replace("_", " ").title()
    return side.title() + word


def _tokens(text: str) -> tuple[str, ...]:
    try:
        modifiers, key = parse_hold_hotkey(text)
    except ValueError:
        return (text,)
    return (*modifiers, key)


def label(value: str, system: str = sys.platform) -> str:
    """A shortcut as a sentence writes it: ``ctrl+grave`` is ``Ctrl+```."""
    return ", ".join(
        "+".join(_key_label(token, _system(system)) for token in _tokens(part))
        for part in value.split(",") if part.strip())


def _parts(field: str, value: str) -> list[str]:
    parts = value.split(",") if field == "CTRL_KEEP_CONTEXT_KEYS" else [value]
    return [part.strip() for part in parts if part.strip()]


def _check_one(field: str, text: str, system: str, taken: dict) -> tuple[_Chord | None, str]:
    """(the chord, "") when this field may use it, else (None, the reason)."""
    name, shown = NAMES[field], label(text, system)
    win = "Cmd" if system == "darwin" else "Win"
    alt = "Option" if system == "darwin" else "Alt"
    *written, last = _tokens(text)
    key = _key(last)
    modifiers = tuple(_key(token) for token in written)
    if not key or (not _family(key) and not _kind(key, system)):
        return None, f"{name} cannot use {shown}, because this computer cannot use that key as a shortcut."
    if not all(modifier and _family(modifier) for modifier in modifiers):
        return None, (f"{name} cannot use {shown}, because a shortcut can have only one key "
                      f"besides Ctrl, {alt}, Shift and {win}.")
    held = {*modifiers, key}
    for one in held:
        if one.startswith("left ") and "right " + one[5:] in held:
            return None, (f"{name} cannot use {shown}, because a shortcut cannot need both "
                          "the left and the right key.")
    chord = _Chord(modifiers, key)
    families = {_family(modifier) for modifier in modifiers}
    if field in FIXED:
        if modifiers:
            return None, f"{name} can use only one key, not {shown}."
    else:
        if _family(key):
            if not families - {_family(key)}:
                return None, f"{name} cannot use {shown} alone, because it needs one more key."
        elif _kind(key, system) != _OTHER and not families - {"shift"}:
            verb = "typing" if _kind(key, system) == _TYPES else "working"
            return None, f"{name} cannot use {shown}, because {shown} would then stop {verb}."
        if field in _PAIR and not modifiers:
            return None, (f"{name} cannot use {shown} alone, because it needs "
                          f"Ctrl, {alt}, Shift or {win}.")
        if families in ({"ctrl"}, {"cmd"}) and key in _CLIPBOARD_AND_UNDO:
            return None, (f"{name} cannot use {shown}, because every app uses {shown} to "
                          f"{_CLIPBOARD_AND_UNDO[key]}.")

    partner = _PARTNER.get(field)
    for other, chords in taken.items():
        if other == "AI_MODIFIER" and field in _PAIR:
            continue
        for theirs in chords:
            if other == partner:
                if theirs.key != key:
                    return None, (f"{name} cannot use {shown}, because it must end with the "
                                  f"same key as {NAMES[other]}.")
                if set(theirs.modifiers) == set(modifiers):
                    return None, f"{name} cannot use {shown}, because {NAMES[other]} already uses it."
            elif _place(theirs.key, system) == _place(key, system):
                # The old AI_MODIFIER setting is the held key of Ask AI.
                return None, (f"{name} cannot use {shown}, because "
                              f"{NAMES.get(other, 'Ask AI')} already uses that key.")
    return chord, ""


def _check(field: str, value: str, system: str, taken: dict) -> tuple[list[_Chord], str]:
    """The chords of a value this field may use, or the reason it may not. A blank is off."""
    parts = _parts(field, value)
    if field == "HOTKEY" and not parts:
        return [], "Dictate needs a shortcut."
    chords = []
    for part in parts:
        chord, reason = _check_one(field, part, system, taken)
        if reason:
            return [], reason
        chords.append(chord)
    return chords, ""


def _held_for_ask_ai(values: dict, dictate: str, system: str) -> tuple[str, str]:
    """(key, "") for the old AI_MODIFIER: with this key held, the Dictate chord is Ask AI. ("", reason) when that
    cannot work, and ("", "") without one or when Ask AI has a shortcut of its own."""
    value = (values.get("AI_MODIFIER") or "").strip()
    if not value or values.get("AI_HOTKEY"):
        return "", ""
    key, shown = _key(value), label(value, system)
    if not key or not (_family(key) or _kind(key, system)):
        return "", f"Ask AI cannot use {shown}, because this computer cannot use that key as a shortcut."
    for held in map(_key, _tokens(dictate)):
        # Almost everyone presses the left Ctrl for a Ctrl without a side.
        if _place(held, system) == _place(key, system) and _side(key) in ("", _side(held) or "left"):
            return "", f"Ask AI cannot use {shown}, because Dictate already uses that key."
    return key, ""


def _reserved(values: dict, system: str) -> dict:
    """Keys that are spoken for before any shortcut is checked."""
    key = _held_for_ask_ai(values, values.get("HOTKEY") or "", system)[0]
    return {"AI_MODIFIER": [_Chord((), key)]} if key else {}


def refusals(values: dict, system: str = sys.platform, changed="", keep=()) -> list[Refusal]:
    """Why each shortcut in ``values`` (setting name to its text) cannot be used.

    When two want one key, the one in ``changed`` (a name or names) is refused, else the
    later one in ``FIELDS``. A field in ``keep`` keeps its key against the others.
    """
    system = _system(system)
    changed = {changed} if isinstance(changed, str) else set(changed)
    order = sorted((field for field in FIELDS if field in values),
                   key=lambda field: (field in changed, field not in keep))
    taken = _reserved(values, system)
    found = []
    for field in order:
        chords, reason = _check(field, values[field], system, taken)
        if reason:
            found.append(Refusal(field, values[field], reason))
        else:
            taken[field] = chords
    return found


def _spelled(value: str) -> str:
    """A comparable form of a value: aliases and capitals do not make a new shortcut."""
    return ",".join(
        "+".join(_key(token) or token.lower() for token in _tokens(part))
        for part in value.split(",") if part.strip())


def chosen(field: str, value: str) -> bool:
    """True when the user set this shortcut to something else than the built-in one."""
    return _spelled(value) != _spelled(ENV_DEFAULTS[field])


def usable(values: dict, system: str = sys.platform) -> tuple[dict, list[Refusal]]:
    """What the app binds: ``values`` with every refused shortcut replaced, and the refusals.

    A refused shortcut takes its built-in default when that passes the same check, else it
    is off (""). Keys go in the order of ``FIELDS``, with two that give way: Polish to the
    fixed keys when the user did not choose it, and Bring back speech to every other.
    """
    system = _system(system)
    last = [] if chosen("POLISH_HOTKEY", values.get("POLISH_HOTKEY", "")) else ["POLISH_HOTKEY"]
    last.append("RECOVER_HOTKEY")
    order = [field for field in (*(f for f in FIELDS if f not in last), *last) if field in values]
    result = dict(values)
    taken = _reserved(values, system)
    found, waiting = [], []

    def take(field: str, value: str) -> str:
        chords, reason = _check(field, value, system, taken)
        if not reason:
            taken[field] = chords
            result[field] = ",".join(chord.text for chord in chords)
        return reason

    for field in order:
        reason = take(field, values[field])
        if not reason:
            continue
        found.append(Refusal(field, values[field], reason))
        result[field] = ""
        if field in _PAIR:
            take(field, ENV_DEFAULTS[field])
        else:
            waiting.append(field)
    # After every good value has its key, so a fallback never takes one from the user.
    for field in waiting:
        take(field, ENV_DEFAULTS[field])
    if "AI_MODIFIER" in values:
        result["AI_MODIFIER"], reason = _held_for_ask_ai(values, result["HOTKEY"], system)
        if reason:
            found.append(Refusal("AI_MODIFIER", values["AI_MODIFIER"], reason))
    return result, found
