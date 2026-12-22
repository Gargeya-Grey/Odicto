"""Local setup web page for Odicto.

Serves a single self-contained HTML form on 127.0.0.1 so a user can pick an
LLM provider, enter API keys/model ids, test the connection, and write the
result back into ``.env``. Keys are masked on re-render and never logged.

The server is stdlib-only and deliberately binds to loopback. It lives only as
long as the page: the page says goodbye when its tab closes, and an idle server
stops by itself, so nothing keeps listening while Odicto runs.
"""

from __future__ import annotations

import contextlib
import errno
import html
import json
import os
import posixpath
from pathlib import Path
from paths import ROOT, DATA_ROOT
import re
import subprocess
import hmac
import secrets
import shlex
import socket
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import parse_qs, quote, unquote

import shortcuts
import managed_autostart
import managed_updates
import spoken_languages
from state_lock import StateLease
from theme import DEFAULT_THEME, PRESETS as THEME_PRESETS, hud_palette, page_theme, parse_theme, theme_hue_k
from version import app_version
from config import (
    AI_CHOICES,
    OPENROUTER_FALLBACK_MODEL,
    DEFAULT_SYSTEM_PROMPT,
    ENV_DEFAULTS,
    HUD_CHOICES,
    SETUP_SCHEMES,
    Config,
    PROMPT_LIVE_NAME,
    ai_key_setting,
    ai_off_sentence,
    is_standard_prompt,
    normalize_llm_provider,
    normalize_stt_provider,
    normalize_transcribe_mode,
    parse_bool,
    prompt_live_path,
    setup_port,
)

try:
    from dotenv import dotenv_values
except Exception:  # pragma: no cover
    dotenv_values = None

ENV_PATH = os.path.join(str(DATA_ROOT), ".env")
ENV_EXAMPLE_PATH = os.path.join(str(ROOT), ".env.example")

_TOKEN_RE = re.compile(r"__[A-Z0-9_]+__")

# The page markup lives in assets/setup_template.html so it can be edited with
# HTML/CSS/JS tooling rather than as an f-string. That f-string's {{ }} doubling once broke
# the whole script (see test_setup_web_page_js_parses); moving the markup out removes the
# hazard class. Read once, then cached.
_TEMPLATE_CACHE = None


def _load_template() -> str:
    """The setup page markup, read from assets/setup_template.html."""
    global _TEMPLATE_CACHE
    if _TEMPLATE_CACHE is None:
        path = os.path.join(str(ROOT), "assets", "setup_template.html")
        with open(path, "r", encoding="utf-8") as handle:
            _TEMPLATE_CACHE = handle.read()
    return _TEMPLATE_CACHE


# Keys the page is allowed to write. The merge writer expects every editable key
# to have a positioned line in .env.example; missing ones would be appended.
EDITABLE_KEYS = {
    "LLM_PROVIDER",
    "OLLAMA_MODEL",
    "OLLAMA_MODEL_HISTORY",
    "LLM_MAX_TOKENS",
    "LLM_NUM_CTX",
    "LLM_API_BASE",
    "META_API_KEY",
    "META_MODEL",
    "META_MODEL_HISTORY",
    "META_REASONING_EFFORT",
    "OPENROUTER_API_KEY",
    "OPENROUTER_MODEL",
    "OPENROUTER_MODEL_HISTORY",
    "OPENROUTER_API_BASE",
    "OPENROUTER_PROVIDER_SORT",
    "OPENROUTER_REASONING_EFFORT",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "GEMINI_MODEL_HISTORY",
    "GEMINI_THINKING_LEVEL",
    "WHISPER_MODEL_SIZE",
    "WHISPER_DEVICE",
    "AUDIO_INPUT_DEVICE",
    "STT_PROVIDER",
    "LIVE_STT_PROVIDER",
    "GROQ_API_KEY",
    "GROQ_API_BASE",
    "GROQ_STT_MODEL",
    "GROQ_MODEL",
    "POLISH_DICTATION",
    "POLISH_MODEL",
    "POLISH_PROMPT_ENCODED",
    "POLISH_HOTKEY",
    "AI_CLIPBOARD_IMAGE",
    "LOCAL_SPEECH_BACKUP",
    "OPENROUTER_STT_MODEL",
    "GEMINI_TRANSCRIBE_MODE",
    "GEMINI_TRANSCRIBE_MODEL",
    "GEMINI_TRANSCRIBE_LIVE_MODEL",
    "GEMINI_TRANSCRIBE_LANGUAGE",
    "GEMINI_TRANSCRIBE_VOCABULARY",
    "LIVE_HOTKEY",
    "RECOVER_HOTKEY",
    "HOTKEY",
    "AI_HOTKEY",
    "HOTKEY_TOGGLE",
    "SYSTEM_PROMPT",
    "SYSTEM_PROMPT_FILE",
    "HUD_WAVEFORM",
    "HUD_TEXTURE",
    "HUD_EDGE",
    "HUD_SHAPE",
    "HUD_SIZE",
    "THEME_COLOR",
    "SETUP_SCHEME",
}

_MASKED = "••••••••••••••••"

# Background "ollama pull" state (started on demand from the setup page).
_PULL_LOCK = threading.Lock()
_PULL_PROC = None
_PULL_LOG = ""
_PULL_DONE = False


def _mask_key(key: str) -> bool:
    return key in (
        "META_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
    )


def _strip_secret_quotes(value: str) -> str:
    """One layer of matching surrounding quotes, with whitespace."""
    v = value.strip()
    if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
        return v[1:-1].strip()
    return v


_SECRET_KEYS = frozenset({
    "META_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
})

# A blank effort is the automatic option shown in the selector, and a blank shortcut is a
# disabled one. Retain them across partial form saves, even when .env.example ships a value.
_EMPTY_SETTINGS = {*(name for name in shortcuts.FIELDS if name != "HOTKEY"), "AUDIO_INPUT_DEVICE",
                   "META_REASONING_EFFORT", "GEMINI_THINKING_LEVEL",
                   "OPENROUTER_REASONING_EFFORT", "OPENROUTER_PROVIDER_SORT"}

# A line for one AI service wins over the line that an older file can have for all of them.
_FOR_EVERY_SERVICE = {**dict.fromkeys(Config._MODEL_ATTR.values(), "LLM_MODEL"),
                      **dict.fromkeys(Config._REASONING_ATTR.values(), "LLM_REASONING_EFFORT")}

# faster-whisper size ids, with the plain name the Local models list uses for the same model. The label is
# "<name> · <download size>" (the size comes from the Local models registry, so the two lists agree); the
# second line of the open menu keeps the raw id and the GPU memory. GPU figures are approximate peak memory for
# this app's float16 GPU load, including the ~1 GB CUDA runtime. On device=auto, tiny and base stay on the CPU
# and do not take that GPU memory. Bigger GPU use is slower to transcribe (OpenAI's published table, versus large-v3).
_WHISPER_MODEL_CHOICES = (
    ("tiny.en", "Draft (English)", "fastest, least accurate", "about 1 GB"),
    ("tiny", "Draft", "fastest, many languages", "about 1 GB"),
    ("base.en", "Standard (English)", "fast, good for clear speech", "about 1 GB"),
    ("base", "Standard", "fast, many languages", "about 1 GB"),
    ("small.en", "Higher (English)", "slower, more accurate", "about 2 GB"),
    ("small", "Higher", "slower, many languages", "about 2 GB"),
    ("distil-small.en", "Higher, faster (English)", "faster than small", "about 2 GB"),
    ("medium.en", "Medium (English)", "slow, heavy on a 4 GB laptop", "about 3 GB"),
    ("medium", "Medium", "slow, many languages, heavy on a 4 GB laptop", "about 3 GB"),
    ("distil-medium.en", "Medium, faster (English)", "faster than medium", "about 2 GB"),
    ("large-v3-turbo", "Best", "much faster than large-v3", "about 2.5 GB"),
    ("distil-large-v3", "Large, faster (English)", "faster than large-v3", "about 2.5 GB"),
    ("large-v3", "Largest", "slowest, most accurate, fills a 4 GB laptop", "about 4 GB"),
    ("large-v2", "Largest (older)", "slow, older large model", "about 4 GB"),
)


def _registry_name(model_id: str) -> str:
    """The Local models list's name for a model it knows, so the two lists can never name one model twice."""
    try:
        import local_models

        model = local_models.get_model(model_id)
    except Exception:  # the label must never stop the page
        return ""
    return model.label if model is not None else ""


def _download_size_text(model_id: str) -> str:
    """"75 MB" or "1.6 GB" for a model of the Local models registry, else an empty string."""
    try:
        import local_models

        model = local_models.get_model(model_id)
    except Exception:  # the label must never stop the page
        return ""
    if model is None:
        return ""
    size = int(model.approx_bytes)
    return "%.1f GB" % (size / 1e9) if size >= 1_000_000_000 else "%d MB" % max(1, round(size / 1e6))


def _whisper_model_options(current: str) -> str:
    """Select options for the local Whisper size, including a saved custom id."""
    chosen = (current or "").strip()
    known = {row[0] for row in _WHISPER_MODEL_CHOICES}
    lines = []
    if chosen and chosen not in known:
        safe = html.escape(chosen)
        lines.append(f'<option value="{safe}" selected>{safe}</option>')
    for value, name, note, gpu in _WHISPER_MODEL_CHOICES:
        name = _registry_name(value) or name
        selected = " selected" if value == chosen else ""
        size = _download_size_text(value)
        label = f"{name} \u00b7 {size}" if size else name
        detail = f"{value} \u00b7 {note} \u00b7 {gpu} of GPU memory"
        lines.append(
            f'<option value="{html.escape(value)}" data-detail="{html.escape(detail)}"{selected}>{html.escape(label)}</option>'
        )
    return "\n".join(lines)


def _valid_hud_choice(key: str, value: str):
    """The allowed value for a HUD appearance key (stripped, lowercased), else None.

    Anything else, including a value with an embedded newline, is never written to .env.
    """
    candidate = (value or "").strip().lower()
    return candidate if candidate in HUD_CHOICES[key] else None


def _clean_submitted_value(key: str, value: str) -> str:
    """Trim secrets' pasted quotes; leave everything else as plain strip."""
    v = value.strip()
    if key in _SECRET_KEYS:
        return _strip_secret_quotes(v)
    return v


def validate_provider_requirements(provider: str, updates: dict, merged: dict) -> str:
    """Return '' when satisfied, otherwise what the missing key switches off.

    Extracted so unit tests exercise it without a live HTTP handler.
    """
    provider = (provider or "none").strip().lower()
    env_key = ai_key_setting(provider)
    if not env_key:
        return ""
    src = updates.get(env_key)
    if src == _MASKED:
        return ""
    key = src if src is not None else merged.get(env_key, "")
    return "" if (key or "").strip() else ai_off_sentence(provider)


_ENV_WRITE_LOCK = threading.RLock()
_ENV_LOCK_SECONDS = 5.0


@contextlib.contextmanager
def _one_env_writer():
    """Held from the read of ``.env`` to its replacement, by every function that changes the file.

    Setup's server has many threads, and the running app writes the file too (its tray saves the speech
    engine). Without this the later save puts back what the other one has just changed, a new key included.
    """
    with _ENV_WRITE_LOCK, contextlib.ExitStack() as held:
        last_try = time.monotonic() + _ENV_LOCK_SECONDS
        while True:
            try:
                held.enter_context(StateLease(ENV_PATH + ".lock"))
                break
            except (BlockingIOError, PermissionError) as busy:
                if time.monotonic() > last_try:
                    raise TimeoutError("the settings file is in use") from busy
                time.sleep(0.02)
        yield


def _replace_env(text: str, newline: str | None = None) -> None:
    """Put ``text`` in ``.env`` in one step, owner-only. Windows refuses while another process reads the file."""
    tmp = ENV_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline=newline) as f:
            f.write(text)
        if hasattr(os, "chmod") and sys.platform != "win32":
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        for pause in (0.02, 0.05, 0.1, 0.2, 0.4):
            try:
                os.replace(tmp, ENV_PATH)
                return
            except PermissionError:
                time.sleep(pause)
        os.replace(tmp, ENV_PATH)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(tmp)  # it holds the keys
        raise


def read_env() -> dict:
    """Read current .env values; masks secret values for display."""
    if dotenv_values is None:
        return {}
    values = dotenv_values(ENV_PATH) or {}
    out = {}
    for k, v in values.items():
        if _mask_key(k) and v:
            out[k] = _MASKED
        else:
            out[k] = v
    return out


def read_env_raw() -> dict:
    """Read current .env values unmasked (used only for provider testing)."""
    if dotenv_values is None:
        return {}
    return dotenv_values(ENV_PATH) or {}


def _format_env_assignment(key: str, value: str) -> str:
    """Write a .env assignment. Multiline SYSTEM_PROMPT is double-quoted with \\n."""
    if key in ("SYSTEM_PROMPT", "GEMINI_TRANSCRIBE_VOCABULARY"):
        escaped = (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\r\n", "\n")
            .replace("\n", "\\n")
        )
        return f'{key}="{escaped}"'
    return f"{key}={value}"


def _parse_env_text(text: str) -> dict:
    """Parse raw .env text into a key→value dict (preserves unedited keys)."""
    result = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        result[key.strip()] = value.strip()
    return result


def _valid_scheme(value):
    """A Setup page scheme (system, light or dark), or None."""
    scheme = str(value or "").strip().lower()
    return scheme if scheme in SETUP_SCHEMES else None


def _template_lines() -> list:
    """Canonical .env ordering, from .env.example; fallback when missing."""
    if os.path.exists(ENV_EXAMPLE_PATH):
        with open(ENV_EXAMPLE_PATH, "r", encoding="utf-8") as f:
            return f.read().splitlines()
    # Fallback: at least the editable keys, in deterministic order.
    return [f"{k}=" for k in sorted(EDITABLE_KEYS)]


@_one_env_writer()
def merge_env(updates: dict) -> None:
    """Rewrite .env anchored on .env.example so slots stay categorized.

    Every EDITABLE_KEYS entry has a positioned line in .env.example (now mostly
    empty ``KEY=`` slots). A save fills those slots in place instead of
    appending at the end — an old .env migrates into the canonical layout on
    the next save, with unknown keys appended under a marker section. A setting
    that ``updates`` does not name stays as the app uses it.
    """
    # Stored values before this save (raw, unmasked — but never written).
    stored: dict[str, str] = {}
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            stored = _parse_env_text(f.read())

    cleaned: dict[str, str] = {}
    for key, value in updates.items():
        if key not in EDITABLE_KEYS:
            continue
        if value == _MASKED:
            continue
        if key in HUD_CHOICES:
            choice = _valid_hud_choice(key, value)
            if choice is not None:  # an invalid choice leaves the stored value alone
                cleaned[key] = choice
            continue
        if key == "THEME_COLOR":
            theme = parse_theme(value)
            if theme is not None:  # an unknown colour leaves the stored value alone
                cleaned[key] = theme
            continue
        if key == "SETUP_SCHEME":
            scheme = _valid_scheme(value)
            if scheme is not None:  # an unknown scheme leaves the stored value alone
                cleaned[key] = scheme
            continue
        cleaned[key] = _clean_submitted_value(key, value)

    # The page has no button for these, so a value that cannot work gives way to the key in its place.
    in_use = _shortcuts_in_use({**read_env(), **cleaned})[1]
    stored.update((name, in_use[name]) for name in shortcuts.FIXED if name in stored and in_use[name])

    template = _template_lines()
    # Keys the template already positions.
    template_keys: set = set()
    for line in template:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            template_keys.add(stripped.split("=", 1)[0].strip())

    out: list[str] = []
    seen: set = set()
    for line in template:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in cleaned:
                val = cleaned[key]
                if val or key in _EMPTY_SETTINGS:
                    out.append(_format_env_assignment(key, val))
                else:
                    # Intentional clear (user blanked the field): restore the pristine slot.
                    out.append(line)
                seen.add(key)
            elif key in stored and ((stored[key] or "").strip() or key in _EMPTY_SETTINGS):
                # Unsubmitted this round (sentinel or hidden field): preserve.
                out.append(f"{key}={stored[key].strip()}")
                seen.add(key)
            elif (stored.get(_FOR_EVERY_SERVICE.get(key, "")) or "").strip():
                # The template's value would win over the saved one.
                out.append(f"{key}=")
                seen.add(key)
            else:
                out.append(line)
                seen.add(key)
        else:
            out.append(line)

    # Unknown/legacy keys from the old file, after the template.
    unknown = [(k, v) for k, v in stored.items() if k not in template_keys]
    if unknown:
        # Avoid duplicating the marker if it already exists in the template.
        if not any("kept from your previous" in l for l in out):
            out.append("")
            out.append("# --- kept from your previous .env ---")
        for k, v in sorted(unknown):
            out.append(_format_env_assignment(k, v))

    # Keys submitted this round whose line never existed in the template (defensive).
    for key in sorted(cleaned):
        if key not in seen and (cleaned[key] or key in _EMPTY_SETTINGS):
            out.append(_format_env_assignment(key, cleaned[key]))

    _replace_env("\n".join(out).rstrip() + "\n")


@_one_env_writer()
def set_env_key(key: str, value: str) -> None:
    """Change one assignment in ``.env`` and nothing else.

    Every other line (values, comments, order, unknown keys) is kept byte for byte, and a missing file becomes a
    file of this one line. Unlike ``merge_env`` it does not re-lay the file out, so remembering a page choice can
    never rewrite a saved key or a prompt setting. Written atomically, owner-only.
    """
    pattern = re.compile(r"^\s*(?:export\s+)?%s\s*=" % re.escape(key))
    lines = []
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, "r", encoding="utf-8", newline="") as f:
            lines = f.read().splitlines(keepends=True)
    replaced = False
    for i, line in enumerate(lines):
        if pattern.match(line):
            ending = line[len(line.rstrip("\r\n")):] or "\n"
            lines[i] = f"{key}={value}{ending}"
            replaced = True
    if not replaced:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += "\n"
        lines.append(f"{key}={value}\n")
    _replace_env("".join(lines), newline="")


@contextlib.contextmanager
def _old_prompt_comes_back_on_failure():
    """Around a change of ``prompt.txt`` and the write of ``.env`` after it: both happen, or neither."""
    target = prompt_live_path()
    with _ENV_WRITE_LOCK:
        try:
            with open(target, "rb") as f:
                before = f.read()
        except FileNotFoundError:
            before = None
        try:
            yield
        except Exception:
            if before is None:
                delete_live_prompt()
            else:
                with open(target + ".tmp", "wb") as f:
                    f.write(before)
                os.replace(target + ".tmp", target)
            raise


def _save_settings(updates: dict) -> None:
    """Write what the page sent. The AI prompt goes to ``prompt.txt``, the only live prompt, and never to ``.env``."""
    if "SYSTEM_PROMPT" not in updates:
        merge_env(updates)
        return
    prompt = updates["SYSTEM_PROMPT"].strip()
    own = prompt and not is_standard_prompt(prompt)
    with _old_prompt_comes_back_on_failure():
        problem = apply_prompt_save(prompt)
        if problem:
            raise OSError(problem)
        merge_env({**updates, "SYSTEM_PROMPT": "", "SYSTEM_PROMPT_FILE": PROMPT_LIVE_NAME if own else ""})


@_one_env_writer()
def reset_env() -> None:
    """Reset ``.env`` to the shipped ``.env.example`` (blank placeholders) and the AI prompt to the standard one."""
    if not os.path.exists(ENV_EXAMPLE_PATH):
        raise FileNotFoundError("the file .env.example is missing")
    with open(ENV_EXAMPLE_PATH, "r", encoding="utf-8") as f:
        example = f.read()
    with _old_prompt_comes_back_on_failure():
        problem = delete_live_prompt()
        if problem:
            raise OSError(problem)
        _replace_env(example)


def write_prompt_file(file_ref: str, text: str) -> str:
    """Write the AI prompt to a UTF-8 text file next to the app (atomic).

    ``file_ref`` may be a bare filename or a relative subpath inside the
    install directory; absolute paths and ``..`` escapes are rejected.

    Browser form posts arrive with CRLF; normalize to LF and write with
    newline="" so Windows text-mode translation cannot stack CR on CR on
    every save (the prompt.txt blank-line growth bug).

    Returns "" on success or an error message.
    """
    ref = (file_ref or "").strip()
    if not ref:
        return "Prompt filename is empty."
    if os.path.isabs(ref) or ".." in ref.replace("\\", "/").split("/"):
        return "Prompt file must be a relative path inside the Odicto folder."
    target = os.path.join(os.path.dirname(prompt_live_path()), ref)
    try:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        tmp = target + ".tmp"
        body = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(body + "\n")
        os.replace(tmp, target)
    except OSError as e:
        return f"could not write {ref}: {e.strerror or e}"
    return ""


def delete_live_prompt() -> str:
    """Remove private ``prompt.txt`` so the shipped example is used again."""
    target = prompt_live_path()
    try:
        if os.path.exists(target):
            os.remove(target)
    except OSError as e:
        return f"could not remove {PROMPT_LIVE_NAME}: {e.strerror or e}"
    return ""


class RestartMessage(str):
    def __new__(cls, message: str, *, started: bool):
        result = super().__new__(cls, message)
        result.started = started
        return result


def _mac_app() -> str:
    """Who started this Setup on a Mac: "inside" the open Odicto app, one that has "closed", or "" for a terminal."""
    if not os.environ.get("ODICTO_MAC_APP"):
        return ""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools.distribution import mac_app

    return "inside" if mac_app.inside() else "closed"


def _start_blockers() -> list[str]:
    """What this computer must allow before Odicto can start."""
    from platforms.preflight import environment_problems

    if _mac_app() == "closed":
        return []  # macOS answers for another program here. The start opens the app, which asks for itself.
    return [problem.message for problem in environment_problems(fresh_accessibility=True)
            if problem.severity == "error"]


def _run_launcher(managed_home: str, *arguments: str) -> tuple[int, str]:
    """Run a start or restart of the managed launcher: its exit code, and why a start was refused ("" if unsaid)."""
    # A file, not pipes: the Odicto it starts inherits them, and run() would wait for it to end.
    with tempfile.TemporaryFile() as output:
        code = subprocess.run([sys.executable, os.path.join(managed_home, "launcher.py"), "run", *arguments],
                              stdout=output, stderr=output, timeout=90).returncode
        output.seek(0)
        printed = output.read().decode("utf-8", "replace")
    if printed and sys.stderr is not None:
        print(printed, end="", file=sys.stderr, flush=True)  # Setup's own log keeps what it showed before
    why = re.search(r"Cannot start Odicto \[[\w-]+\]: (.+)", printed)
    return code, why.group(1).strip() if why else ""


def restart_odicto() -> RestartMessage:
    """Stop any running Odicto for this install, then start a fresh instance.

    Setup itself is ``odicto.py setup`` and is never a stop target. A Setup started by an
    older owner's tray runs inside that owner's process tree; the stop spares the branch
    that leads back to Setup (``platforms.base.caller_branch``), so this page stays up.
    Returns a short status line for the save banner. Raises RuntimeError with only the
    reason, without a full stop: each caller puts its own sentence around it.
    """
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        blockers = _start_blockers()
        if blockers:
            raise RuntimeError(" ".join(blockers).rstrip("."))
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    if managed_home:
        launcher = os.path.join(managed_home, "launcher.py")
        if not os.path.isfile(launcher):
            raise RuntimeError("the installation is incomplete, so install Odicto again")
        try:
            code, why = _run_launcher(managed_home, "--no-auto-updates", "restart")
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError("it did not answer in time, so restart your computer") from error
        if code == 75:
            raise RuntimeError("another copy of Odicto is running, so quit that copy and try again")
        if code == 76:
            raise RuntimeError("another Odicto command is still running, for example an update, "
                               "so try again in a few minutes")
        if code:
            raise RuntimeError(why.rstrip(".") or "the new start failed, so restart your computer")
        # The restart succeeds while Odicto still waits for a microphone or its speech model.
        # One more look says which; "ready" is said only when that look confirms it.
        answer = None
        try:
            answer = subprocess.run(
                [sys.executable, launcher, "run", "--no-auto-updates", "wait-ready", "--timeout", "5",
                 "--report-waiting"], capture_output=True, timeout=20).returncode
        except Exception:
            pass
        if answer == 0:
            return RestartMessage("Settings saved. Odicto is ready with the new settings.", started=True)
        if answer == 20:
            return RestartMessage("Settings saved. Odicto is running, but it waits for a microphone "
                                  "or its speech model.", started=True)
        if answer == 21:
            return RestartMessage("Settings saved. Odicto is running and still downloads its speech model.",
                                  started=True)
        if answer == 22:
            return RestartMessage("Settings saved. Odicto is running, but one of its shortcuts does not work "
                                  "yet. Home says why.", started=True)
        return RestartMessage("Settings saved. Odicto restarted, but it is not ready yet. "
                              "Home shows when it is.", started=True)
    from windows_admin import run_if_needed

    # An opted-in install restarts through the elevated helper; a Medium process
    # must not try to kill the elevated owner itself.
    try:
        elevated = run_if_needed(str(ROOT), "Start")
    except RuntimeError as error:
        print(f"Warning: {error}")
        raise RuntimeError("the administrator setup is damaged, so install Odicto again") from error
    if elevated == 0:
        return RestartMessage("Settings saved. Odicto is restarting with the new settings.", started=True)
    if elevated is not None:
        raise RuntimeError("Windows did not finish the administrator step, so try again and "
                           "choose Yes when Windows asks")
    if _SPAWN_BLOCKED.is_set():
        return RestartMessage("Settings saved. Start Odicto with start_dictation.bat to apply them.", started=False)

    import platforms

    root = str(ROOT)
    pid_file = os.path.join(str(DATA_ROOT), "dictation.pid")
    try:
        platforms.kill_other_odicto_processes(pid_file)
    except Exception as e:
        print(f"Warning: could not stop Odicto: {e}")
        raise RuntimeError("the running copy could not be stopped, so quit it from its icon "
                           "and open Odicto again") from e

    if sys.platform == "win32":
        pyw = os.path.join(root, ".venv", "Scripts", "pythonw.exe")
        py = os.path.join(root, ".venv", "Scripts", "python.exe")
        exe = pyw if os.path.isfile(pyw) else py
    else:
        exe = os.path.join(root, ".venv", "bin", "python")
    main_py = os.path.join(root, "main.py")
    if not os.path.isfile(exe) or not os.path.isfile(main_py):
        return RestartMessage("Settings saved. Start Odicto yourself to apply them.", started=False)
    try:
        platforms.spawn_detached([exe, main_py])
    except Exception as e:
        reason = getattr(e, "strerror", None) or str(e)
        return RestartMessage(f"Settings saved, but Odicto did not start: {reason.rstrip('.')}.", started=False)
    return RestartMessage("Settings saved. Odicto is restarting with the new settings.", started=True)


def apply_prompt_save(text: str) -> str:
    """Persist the setup textarea to prompt.txt, or restore the shipped default.

    A standard prompt of any version deletes ``prompt.txt``. Anything else writes
    the private file. Returns "" on success or an error message.
    """
    body = (text or "").strip()
    if not body or is_standard_prompt(body):
        return delete_live_prompt()
    return write_prompt_file(PROMPT_LIVE_NAME, body)


def start_ollama_pull(model: str) -> str:
    """Kick off `ollama pull <model>` in the background (idempotent).

    Returns an error string if the pull cannot start; otherwise "".
    """
    global _PULL_PROC, _PULL_LOG, _PULL_DONE
    with _PULL_LOCK:
        if _PULL_PROC is not None and _PULL_PROC.poll() is None:
            return ""  # already pulling
        _PULL_LOG = ""
        _PULL_DONE = False
        try:
            _PULL_PROC = subprocess.Popen(
                ["ollama", "pull", model],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except FileNotFoundError:
            return "Ollama is not installed. Install it from https://ollama.com/download, then retry."
        except Exception as e:  # pragma: no cover
            return f"Could not start ollama pull: {e}"

    threading.Thread(target=_drain_pull_output, daemon=True).start()
    return ""


def _drain_pull_output() -> None:
    global _PULL_LOG, _PULL_DONE
    proc = _PULL_PROC
    if proc is None or proc.stdout is None:
        return
    for line in proc.stdout:
        _PULL_LOG += line
        # keep the log bounded; progress bars spam carriage returns
        if len(_PULL_LOG) > 6000:
            _PULL_LOG = _PULL_LOG[-4000:]
    proc.wait()
    with _PULL_LOCK:
        _PULL_DONE = True


def pull_status() -> dict:
    """Snapshot of the background pull for the /pull-status endpoint."""
    with _PULL_LOCK:
        running = _PULL_PROC is not None and _PULL_PROC.poll() is None
        return {
            "running": running,
            "done": _PULL_DONE,
            "exit_code": _PULL_PROC.poll() if _PULL_PROC is not None else None,
            "log": _PULL_LOG[-1500:],
        }


def _hud_appearance_tokens(hud_choice) -> dict:
    """Template tokens that seed the Appearance view: value, slider index, per-segment state."""
    tokens = {}
    for key, allowed in HUD_CHOICES.items():
        chosen = hud_choice(key)
        tokens[f"__{key}__"] = html.escape(chosen)
        tokens[f"__{key}_I__"] = str(allowed.index(chosen))
        for n, value in enumerate(allowed):
            tokens[f"__{key}_{n}_SEL__"] = " selected" if value == chosen else ""
            tokens[f"__{key}_{n}_ARIA__"] = "true" if value == chosen else "false"
    return tokens


def _theme_tokens(theme: str) -> dict:
    """Template tokens of the page colour: --h and --k (so the first paint has no green flash),
    the hidden field, each swatch's state, the name, and the colour the picker opens on."""
    css = page_theme(theme)
    custom = theme not in THEME_PRESETS
    custom_h, custom_k = theme_hue_k(theme)
    pick = "#%02x%02x%02x" % hud_palette(theme).jade if not custom else theme
    tokens = {
        "__THEME_H__": css["--h"],
        "__THEME_K__": css["--k"],
        "__THEME_COLOR__": html.escape(theme),
        "__THEME_NAME__": html.escape(theme.upper() if custom else theme.capitalize()),
        "__THEME_PICK__": html.escape(pick),
        "__THEME_CUSTOM_CLASS__": " filled selected" if custom else "",
        "__THEME_CUSTOM_STYLE__": f"--sh:{round(custom_h, 2):g}; --sk:{round(custom_k, 3):g}",
        # A radio group has one tab stop, the chosen swatch (arrow keys move it).
        "__THEME_CUSTOM_ARIA__": "true" if custom else "false",
        "__THEME_CUSTOM_TAB__": "0" if custom else "-1",
    }
    for name, (hue, k) in THEME_PRESETS.items():
        key = name.upper()
        tokens[f"__THEME_{key}_SEL__"] = " selected" if name == theme else ""
        tokens[f"__THEME_{key}_ARIA__"] = "true" if name == theme else "false"
        tokens[f"__THEME_{key}_TAB__"] = "0" if name == theme else "-1"
        tokens[f"__THEME_{key}_STYLE__"] = f"--sh:{hue:g}; --sk:{k:g}"
    return tokens


def _scheme_tokens(scheme: str) -> dict:
    """Template tokens of the page scheme, seeded into <html> so the first paint is already right.
    System lets the browser's own preference decide (the CSS media query)."""
    return {
        "__SETUP_SCHEME__": html.escape(scheme),
        "__SETUP_COLOR_SCHEME__": "light dark" if scheme == "system" else html.escape(scheme),
        "__SCHEME_I__": str(SETUP_SCHEMES.index(scheme)),
        **{f"__SCHEME_{n.upper()}_ARIA__": "true" if n == scheme else "false" for n in SETUP_SCHEMES},
    }


def _shortcuts_in_use(current: dict) -> tuple[dict, dict]:
    """(what these saved settings say, what Odicto binds) for every shortcut, read as Config reads them."""
    saved = {
        name: str(current[name] or "").strip() if name in current
        else os.environ.get(name, ENV_DEFAULTS[name]).strip()
        for name in (*shortcuts.FIELDS, "AI_MODIFIER")
    }
    return saved, shortcuts.usable(saved)[0]


def _refused_shortcuts(asked: dict, changed: str = "") -> dict:
    """{setting name: reason} for the shortcuts a page asks for, over what is saved."""
    saved, bound = _shortcuts_in_use(read_env())
    asked = {name: str(asked[name]).strip() for name in shortcuts.FIELDS if name in asked}
    if not changed:
        changed = [name for name, value in asked.items() if value not in (saved[name], bound[name])]
    return {refusal.field: refusal.reason for refusal in shortcuts.refusals(
        {**bound, **asked}, changed=changed, keep=shortcuts.FIXED)}


_GRAPHICS_CARD = {"found": False, "asked": False}


def graphics_card_found() -> bool:
    """False until a check in the background finds an NVIDIA card: no page waits for it."""
    if not _GRAPHICS_CARD["asked"]:
        _GRAPHICS_CARD["asked"] = True

        def check() -> None:
            from transcriber import nvidia_card_found

            _GRAPHICS_CARD["found"] = nvidia_card_found()

        threading.Thread(target=check, daemon=True, name="odicto-graphics-card").start()
    return _GRAPHICS_CARD["found"]


def _page(message: str = "", message_kind: str = "neutral") -> str:
    current = read_env()

    # Form initial values come from .env when set, otherwise from the single
    # built-in defaults table — never a second copy of a default literal.
    def env_or(key: str) -> str:
        value = (current.get(key) or "").strip()
        return value if value else ENV_DEFAULTS[key]

    def env_true(key: str) -> bool:
        """A boolean key read the way the app reads it (true, 1 or yes)."""
        return parse_bool(env_or(key))

    def env_raw(key: str) -> str:
        """Explicitly configured value only — no default substitution.

        Used for the Model field: an unset generic model must render EMPTY
        (with the provider's default as the placeholder), never as if the
        user had chosen it.
        """
        return (current.get(key) or "").strip()

    def hud_choice(key: str) -> str:
        """Saved HUD appearance value when it is an allowed one, else the built-in default."""
        value = (current.get(key) or "").strip().lower()
        return value if value in HUD_CHOICES[key] else ENV_DEFAULTS[key]

    def scheme_choice() -> str:
        """Saved page scheme when it is a valid one, else System."""
        return _valid_scheme(current.get("SETUP_SCHEME")) or ENV_DEFAULTS["SETUP_SCHEME"]

    def theme_choice() -> str:
        """Saved theme colour when it is a valid one, else the built-in default."""
        return parse_theme(current.get("THEME_COLOR")) or DEFAULT_THEME

    saved_shortcuts, bound_shortcuts = _shortcuts_in_use(current)

    def shortcut_shown(key: str) -> str:
        """A shortcut the user chose as they saved it, else what Odicto binds."""
        value = saved_shortcuts[key]
        return value if value and shortcuts.chosen(key, value) else bound_shortcuts[key]

    audio_input_device = env_raw("AUDIO_INPUT_DEVICE")
    audio_device_extra = (
        f'<option value="{html.escape(audio_input_device)}" selected>'
        f'{html.escape(audio_input_device)}</option>'
        if audio_input_device
        else ""
    )

    provider = normalize_llm_provider(env_or("LLM_PROVIDER"))
    meta_key = current.get("META_API_KEY", "")
    or_key = current.get("OPENROUTER_API_KEY", "")
    gemini_key = current.get("GEMINI_API_KEY", "")
    ollama_base = env_or("LLM_API_BASE")
    # Per-backend slots (raw: blank = unset → app's built-in default).
    ollama_model = env_raw("OLLAMA_MODEL")
    meta_model = env_raw("META_MODEL")
    or_model_raw = env_raw("OPENROUTER_MODEL")
    gemini_model_raw = env_raw("GEMINI_MODEL")
    # One line for every AI service, from an older file or by hand. It counts where a service has no line of its own.
    legacy_model = env_raw("LLM_MODEL")
    legacy_reasoning = env_raw("LLM_REASONING_EFFORT")
    # Shorthands for the env-derived model slots + history helpers.
    def _history_tokens(raw: str) -> list:
        seen: set = set()
        out: list = []
        for tok in (raw or "").split(","):
            tok = tok.strip()
            if tok and tok not in seen:
                seen.add(tok)
                out.append(tok)
        return out

    # One default per provider — everything else is Custom + user-grown history.
    GEMINI_KNOWN_ALL: list = []
    META_CATALOG_BUILTIN: list = []
    OPENROUTER_CATALOG_BUILTIN: list = []
    OLLAMA_CATALOG_BUILTIN: list = []
    # Stored histories: only API keys are blank on a fresh install; model rows
    # ship filled, so histories start empty and grow as the user verifies new models.
    meta_hist = _history_tokens(env_raw("META_MODEL_HISTORY"))
    or_hist = _history_tokens(env_raw("OPENROUTER_MODEL_HISTORY"))
    gemini_hist = _history_tokens(env_raw("GEMINI_MODEL_HISTORY"))
    ollama_hist = _history_tokens(env_raw("OLLAMA_MODEL_HISTORY"))
    def _catalog(provider: str, builtin: list, hist: list) -> list:
        # Deduplicated, stable-ordered: builtins first, then verified extras.
        seen: set = set()
        out: list = []
        for x in builtin + hist:
            if x and x not in seen:
                seen.add(x)
                out.append(x)
        return out
    META_CATALOG = _catalog("meta", META_CATALOG_BUILTIN, meta_hist)
    GEMINI_CATALOG = _catalog("gemini", GEMINI_KNOWN_ALL, gemini_hist)
    OPENROUTER_CATALOG = _catalog("openrouter", OPENROUTER_CATALOG_BUILTIN, or_hist)
    OLLAMA_CATALOG = _catalog("ollama", OLLAMA_CATALOG_BUILTIN, ollama_hist)
    # What the app uses: the service's own line, else the one for every service, else blank (the card names the default).
    meta_model_seed = meta_model or legacy_model
    or_model_seed = or_model_raw or legacy_model
    gemini_model_seed = gemini_model_raw or legacy_model
    ollama_model_seed = ollama_model or legacy_model
    groq_model_seed = env_raw("GROQ_MODEL") or legacy_model or ENV_DEFAULTS["GROQ_MODEL"]

    def word_shown(key: str, for_every_service: str = "") -> str:
        """The saved word when Odicto knows it, else blank: the first row of each list is the default."""
        word = (env_raw(key) or for_every_service).lower()
        return word if word in AI_CHOICES[key] else ""

    meta_reasoning_seed = word_shown("META_REASONING_EFFORT", legacy_reasoning)
    gemini_thinking_seed = word_shown("GEMINI_THINKING_LEVEL", legacy_reasoning)
    or_reasoning_seed = word_shown("OPENROUTER_REASONING_EFFORT", legacy_reasoning)
    or_sort_seed = word_shown("OPENROUTER_PROVIDER_SORT")
    model_defaults_json = json.dumps(
        {
            "meta": ENV_DEFAULTS["META_MODEL"],
            "openrouter": OPENROUTER_FALLBACK_MODEL,
            "gemini": ENV_DEFAULTS["GEMINI_MODEL"],
            "ollama": ENV_DEFAULTS["LLM_MODEL"],
            "groq": ENV_DEFAULTS["GROQ_MODEL"],
            "none": "",
        }
    )
    model_catalogs_json = json.dumps(
        {
            "meta": META_CATALOG,
            "openrouter": OPENROUTER_CATALOG,
            "gemini": GEMINI_CATALOG,
            "ollama": OLLAMA_CATALOG,
        }
    )
    llm_max_tokens = env_or("LLM_MAX_TOKENS")
    llm_num_ctx = env_or("LLM_NUM_CTX")
    whisper = env_or("WHISPER_MODEL_SIZE")
    whisper_device = env_or("WHISPER_DEVICE")
    stt_provider = normalize_stt_provider(env_or("STT_PROVIDER"))
    live_stt_provider = normalize_stt_provider(env_or("LIVE_STT_PROVIDER"), "auto")
    transcribe_mode = normalize_transcribe_mode(env_or("GEMINI_TRANSCRIBE_MODE"))
    transcribe_lang = env_or("GEMINI_TRANSCRIBE_LANGUAGE")
    transcribe_vocab = env_or("GEMINI_TRANSCRIBE_VOCABULARY")
    live_hotkey = shortcut_shown("LIVE_HOTKEY")
    hotkey = shortcut_shown("HOTKEY")
    ai_hotkey = shortcut_shown("AI_HOTKEY")
    hotkey_toggle_on = env_true("HOTKEY_TOGGLE")
    system_prompt = Config.effective_system_prompt()
    prompt_source = Config.prompt_source_label()

    # Server-rendered status (after Save / Reset). The Test button uses inline
    # JS instead, so its status is not rendered here.
    server_status = ""
    if message:
        server_status = (
            f'<div class="status show {html.escape(message_kind)}" role="{"alert" if message_kind == "err" else "status"}">'
            f"{html.escape(message)}</div>"
        )

    admin_available, admin_enabled = _admin_mode_state()
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    replacements = {
        "__APP_VERSION__": html.escape(app_version()),
        "__UPDATES_HIDDEN__": "" if managed_home else " hidden",
        "__SIGN_IN_HIDDEN__": "" if managed_home else " hidden",
        "__SIGN_IN_CHECKED__": " checked" if managed_home and managed_autostart.is_on(Path(managed_home)) else "",
        "__ADMIN_HIDDEN__": '' if admin_available else ' hidden',
        "__ADMIN_CHECKED__": ' checked' if admin_enabled else '',
        "__HOTKEY_GEAR_CLASS__": 'long' if hotkey_toggle_on else 'short',
        "__HOTKEY_TOGGLE_TRUE__": 'true' if hotkey_toggle_on else 'false',
        "__HOTKEY_LONG_SELECTED__": ' selected' if hotkey_toggle_on else '',
        "__HOTKEY_LONG_ARIA__": 'true' if hotkey_toggle_on else 'false',
        "__HOTKEY_SHORT_SELECTED__": '' if hotkey_toggle_on else ' selected',
        "__HOTKEY_SHORT_ARIA__": 'false' if hotkey_toggle_on else 'true',
        **_hud_appearance_tokens(hud_choice),
        **_theme_tokens(theme_choice()),
        **_scheme_tokens(scheme_choice()),
        "__PROVIDER__": html.escape(provider),
        "__META_KEY_SAVED__": 'true' if meta_key else 'false',
        "__META_KEY__": html.escape(meta_key),
        "__META_MODEL_DEFAULT__": html.escape(ENV_DEFAULTS['META_MODEL']),
        "__META_MODEL_SEED__": html.escape(meta_model_seed),
        "__META_HISTORY_CSV__": html.escape(','.join(meta_hist)),
        "__META_REASONING_SEED__": html.escape(meta_reasoning_seed),
        "__OR_KEY_SAVED__": 'true' if or_key else 'false',
        "__OR_KEY__": html.escape(or_key),
        "__OR_MODEL_SEED__": html.escape(or_model_seed),
        "__OPENROUTER_HISTORY_CSV__": html.escape(','.join(or_hist)),
        "__OR_REASONING_SEED__": html.escape(or_reasoning_seed),
        "__OR_SORT_SEED__": html.escape(or_sort_seed),
        "__GEMINI_KEY_SAVED__": 'true' if gemini_key else 'false',
        "__GEMINI_KEY__": html.escape(gemini_key),
        "__GEMINI_MODEL_SEED__": html.escape(gemini_model_seed),
        "__GEMINI_HISTORY_CSV__": html.escape(','.join(gemini_hist)),
        "__GEMINI_THINKING_SEED__": html.escape(gemini_thinking_seed),
        "__OLLAMA_MODEL_SEED__": html.escape(ollama_model_seed),
        "__OLLAMA_HISTORY_CSV__": html.escape(','.join(ollama_hist)),
        "__OLLAMA_BASE__": html.escape(ollama_base),
        "__LLM_NUM_CTX__": html.escape(llm_num_ctx),
        "__LLM_MAX_TOKENS__": html.escape(llm_max_tokens),
        "__PROMPT_SOURCE__": html.escape(prompt_source),
        # Your own prompt: the private prompt.txt, or one the settings file points at. Anything else is the built-in one.
        "__PROMPT_OWN__": "true" if prompt_source == "prompt.txt" or prompt_source.startswith(".env") else "false",
        "__PROMPT_STATUS__": (
            "Using your prompt"
            if prompt_source == "prompt.txt" or prompt_source.startswith(".env")
            else "Using the built-in prompt"
        ),
        "__STT_WHISPER_SELECTED__": ' selected' if stt_provider == 'whisper' else '',
        "__STT_COHERE_SELECTED__": ' selected' if stt_provider == 'cohere' else '',
        "__STT_GEMINI_SELECTED__": ' selected' if stt_provider == 'gemini' else '',
        "__STT_GROQ_SELECTED__": ' selected' if stt_provider == 'groq' else '',
        "__STT_OPENROUTER_SELECTED__": ' selected' if stt_provider == 'openrouter' else '',
        "__STT_AUTO_SELECTED__": ' selected' if stt_provider == 'auto' else '',
        "__STT_GEMINI_FIELDS_HIDDEN__": '' if stt_provider in ('gemini', 'auto') else ' hidden',
        "__STT_GROQ_FIELDS_HIDDEN__": '' if stt_provider == 'groq' else ' hidden',
        "__STT_OPENROUTER_FIELDS_HIDDEN__": '' if stt_provider == 'openrouter' else ' hidden',
        "__STT_COHERE_FIELDS_HIDDEN__": '' if 'cohere' in (stt_provider, live_stt_provider) else ' hidden',
        "__TRANSCRIBE_SMART_CHECKED__": 'checked' if transcribe_mode == 'smart' else '',
        "__TRANSCRIBE_MODE__": html.escape(transcribe_mode),
        "__TRANSCRIBE_LANG__": html.escape(transcribe_lang),
        "__LANGUAGE_WORDS_JSON__": json.dumps(sorted(spoken_languages.CODES)),
        "__TRANSCRIBE_VOCAB__": html.escape(transcribe_vocab),
        "__WHISPER_MODEL_OPTIONS__": _whisper_model_options(whisper),
        "__WHISPER_DEVICE__": html.escape(whisper_device),
        "__WHISPER_DEVICE_AUTO_SELECTED__": ' selected' if whisper_device == 'auto' else '',
        "__WHISPER_DEVICE_CUDA_SELECTED__": ' selected' if whisper_device == 'cuda' else '',
        "__WHISPER_DEVICE_CUDA_HIDDEN__": '' if whisper_device == 'cuda' or _GRAPHICS_CARD["found"] else ' hidden',
        "__WHISPER_DEVICE_CPU_SELECTED__": ' selected' if whisper_device == 'cpu' else '',
        "__WHISPER_DEVICE_EXTRA__": (
            ''
            if whisper_device in ('auto', 'cuda', 'cpu')
            else f'<option value="{html.escape(whisper_device)}" selected>{html.escape(whisper_device)}</option>'
        ),
        "__STT_WHISPER_HIDDEN_SECOND__": ' hidden' if stt_provider == 'whisper' else '',
        "__GROQ_KEY__": html.escape(current.get("GROQ_API_KEY", "")),
        "__GROQ_KEY_SAVED__": 'true' if current.get("GROQ_API_KEY") else 'false',
        "__GROQ_MODEL__": html.escape(groq_model_seed),
        "__POLISH_HOTKEY__": html.escape(shortcut_shown("POLISH_HOTKEY")),
        "__POLISH_MODEL__": html.escape(env_raw("POLISH_MODEL")),
        "__POLISH_PROMPT__": html.escape(unquote(env_raw("POLISH_PROMPT_ENCODED"))),
        "__POLISH_ON__": " selected" if env_true("POLISH_DICTATION") else "",
        "__POLISH_CHECKED__": " checked" if env_true("POLISH_DICTATION") else "",
        "__POLISH_OFF__": "" if env_true("POLISH_DICTATION") else " selected",
        "__IMAGE_ON__": " selected" if env_true("AI_CLIPBOARD_IMAGE") else "",
        "__IMAGE_CHECKED__": " checked" if env_true("AI_CLIPBOARD_IMAGE") else "",
        "__IMAGE_OFF__": "" if env_true("AI_CLIPBOARD_IMAGE") else " selected",
        "__BACKUP_ON__": " selected" if env_true("LOCAL_SPEECH_BACKUP") else "",
        "__BACKUP_CHECKED__": " checked" if env_true("LOCAL_SPEECH_BACKUP") else "",
        "__BACKUP_OFF__": "" if env_true("LOCAL_SPEECH_BACKUP") else " selected",
        "__GROQ_STT_MODEL__": html.escape(env_or("GROQ_STT_MODEL")),
        "__OPENROUTER_STT_MODEL__": html.escape(env_or("OPENROUTER_STT_MODEL")),
        "__AUDIO_INPUT_DEVICE_EXTRA__": audio_device_extra,
        "__RECOVER_HOTKEY__": html.escape(shortcut_shown("RECOVER_HOTKEY")),
        "__CANCEL_HOTKEY__": html.escape(bound_shortcuts["CANCEL_HOTKEY"]),
        "__RESET_CONTEXT_HOTKEY__": html.escape(bound_shortcuts["RESET_CONTEXT_HOTKEY"]),
        "__KEEP_CONTEXT_KEYS__": html.escape(bound_shortcuts["CTRL_KEEP_CONTEXT_KEYS"]),
        "__HOTKEY__": html.escape(hotkey),
        "__AI_HOTKEY__": html.escape(ai_hotkey),
        "__LIVE_HOTKEY__": html.escape(live_hotkey),
        "__LIVE_STT_AUTO_SELECTED__": ' selected' if live_stt_provider == 'auto' else '',
        "__LIVE_STT_GEMINI_SELECTED__": ' selected' if live_stt_provider == 'gemini' else '',
        "__LIVE_STT_GROQ_SELECTED__": ' selected' if live_stt_provider == 'groq' else '',
        "__LIVE_STT_OPENROUTER_SELECTED__": ' selected' if live_stt_provider == 'openrouter' else '',
        "__LIVE_STT_WHISPER_SELECTED__": ' selected' if live_stt_provider == 'whisper' else '',
        "__LIVE_STT_COHERE_SELECTED__": ' selected' if live_stt_provider == 'cohere' else '',
        "__SERVER_STATUS__": server_status,
        "__SYSTEM_PROMPT__": html.escape(system_prompt),
        "__DEFAULT_SYSTEM_PROMPT_JSON__": json.dumps(DEFAULT_SYSTEM_PROMPT),
        "__MODEL_DEFAULTS_JSON__": model_defaults_json,
        "__MODEL_CATALOGS_JSON__": model_catalogs_json,
    }
    # One pass over the template only. The previous chained .replace() calls re-scanned
    # values they had already inserted, so a prompt or status message containing a
    # literal __TOKEN__ could corrupt the page.
    return _TOKEN_RE.sub(
        lambda match: replacements.get(match.group(0), match.group(0)), _load_template()
    )


_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
_TOKEN_HEADER = "X-Odicto-Token"
_TOKEN_FIELD = "_odicto_token"
_MAX_BODY_BYTES = 1024 * 1024
# File transcription is the one route whose body is a file. It streams to disk in chunks, so the
# cap bounds disk use, not memory; the worker separately refuses more than two hours of audio.
_MAX_UPLOAD_BYTES = 2 * 1024 ** 3
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_UPLOAD_DEADLINE_S = 15 * 60
_TRANSCRIBE_LANGUAGE_RE = re.compile(r"^(auto|[a-z]{2,3})$")
_TRANSCRIPTIONS = None
_TRANSCRIPTIONS_LOCK = threading.Lock()


def transcriptions():
    """The setup server's one file transcription slot; its uploads spool under DATA_ROOT."""
    global _TRANSCRIPTIONS
    with _TRANSCRIPTIONS_LOCK:
        if _TRANSCRIPTIONS is None:
            import local_models
            from transcription_jobs import TranscriptionJobs

            _TRANSCRIPTIONS = TranscriptionJobs(DATA_ROOT / "transcribe-spool", leases=local_models.LEASES)
        return _TRANSCRIPTIONS


_MODEL_JOBS = None
_MODEL_JOBS_LOCK = threading.Lock()


def model_jobs():
    """The setup server's one local-model download slot."""
    global _MODEL_JOBS
    with _MODEL_JOBS_LOCK:
        if _MODEL_JOBS is None:
            import local_models
            from model_jobs import ModelJobs

            _MODEL_JOBS = ModelJobs(leases=local_models.LEASES)
        return _MODEL_JOBS


def speech_env() -> dict:
    """Built-in defaults overlaid by the saved .env, read now (Setup is long-lived and .env is edited)."""
    from speech_engines import merge_env

    return merge_env(read_env_raw())


def audio_devices_payload() -> dict:
    """Clean microphone list + live status from the running owner's heartbeat. Never opens a stream."""
    selected = (read_env_raw().get("AUDIO_INPUT_DEVICE") or "").strip()
    devices: list = []
    dead_peak = 1e-3
    try:
        import recorder
        devices = [
            {"name": d["name"], "host_api": d.get("host_api", ""), "default": bool(d.get("default"))}
            for d in recorder.list_input_devices()
        ]
        dead_peak = float(getattr(recorder.AudioRecorder, "DEAD_PEAK", 1e-3))
    except Exception:
        devices = []
    active_device = ""
    device_fallback = False
    signal_low = False
    health_path = os.path.join(os.path.dirname(ENV_PATH), "dictation-health.json")
    try:
        with open(health_path, "r", encoding="utf-8") as handle:
            health = json.load(handle)
        updated_at = float(health.get("updated_at") or 0.0)
        mic = health.get("microphone") if isinstance(health, dict) else None
        if (time.time() - updated_at) < 15.0 and isinstance(mic, dict) and not mic.get("closed"):
            dev = mic.get("device") if isinstance(mic.get("device"), dict) else {}
            active_device = str(dev.get("name") or "").strip()
            device_fallback = bool(mic.get("device_fallback"))
            callbacks = int(mic.get("callback_count") or 0)
            peak = float(mic.get("input_peak") if mic.get("input_peak") is not None else 1.0)
            signal_low = bool(active_device and callbacks >= 16 and peak < dead_peak)
    except Exception:
        pass
    return {
        "ok": True,
        "selected": selected,
        "devices": devices,
        "active_device": active_device,
        "device_fallback": device_fallback,
        "signal_low": signal_low,
    }


def _disk_full(error: OSError) -> bool:
    return error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1))


def _maintain_jobs() -> None:
    """One tick of ownership upkeep for the transcription slot and the download slot (see ``_watch_lifetime``).
    Each is independent: a failure in one never skips the other, and nothing here raises."""
    for slot in (_TRANSCRIPTIONS, _MODEL_JOBS):
        if slot is None:
            continue  # never started: nothing to look after (and no reason to create it here)
        try:
            slot.maintain()
        except Exception:
            pass


def _shutdown_transcriptions() -> None:
    """Stop a running transcription and delete every spooled upload, including a crash's leftovers."""
    transcriptions().shutdown()
    model_jobs().shutdown()

_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")
# Injected into the served page (not into _page(), which stays deterministic).
# Adds the per-launch token to every request the page makes to its own server, and to the form's own submit.
_TOKEN_SNIPPET = """<meta name="odicto-token" content="__TOKEN__">
<script>(function(){var t=document.querySelector('meta[name="odicto-token"]').content;
var f=window.fetch;window.fetch=function(u,o){o=o||{};
if(new URL(u,location.href).origin===location.origin){var h=new Headers(o.headers||{});h.set('X-Odicto-Token',t);o.headers=h;}
return f.call(this,u,o);};
document.addEventListener('DOMContentLoaded',function(){var fm=document.getElementById('setupForm');
if(fm&&!fm.querySelector('input[name="_odicto_token"]')){var i=document.createElement('input');
i.type='hidden';i.name='_odicto_token';i.value=t;fm.appendChild(i);}});})();</script>
"""


# The page's own font ships in assets/fonts, so the page makes no network request.
_FONT_FILES = {"/assets/fonts/InstrumentSans-VF.ttf": "InstrumentSans-VF.ttf"}
_HEALTH_FRESH_S = 30.0  # the owner rewrites dictation-health.json every few seconds
_SERVICE_NAME = "odicto-setup"


def _install_id():
    from platforms.base import install_digest
    return install_digest()

SETUP_IDLE_EXIT_S = 30 * 60  # no request at all for this long: the page is gone
SETUP_BYE_GRACE_S = 8.0  # a reload or Save says goodbye, then asks again within this
SETUP_REOPEN_WAIT_S = 5 * 60  # a Setup opened again after an install waits this long for its page
# Each open page polls /status with its own id: every few seconds when visible, once
# a minute when hidden (browsers can stretch that). Goodbye from one tab must not stop
# the server while another tab still polls.
SETUP_CLIENT_LIVE_S = 150.0
_CLIENT_FIELD = "_odicto_client"
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
_MAX_CLIENTS = 32
_CLIENTS_LOCK = threading.Lock()
# Set when this server runs as administrator and turned admin mode off (the tray opens
# the page from the elevated owner). An Odicto it started now would run elevated with
# no logon task and no quit event, and a normal stop could not end it.
_SPAWN_BLOCKED = threading.Event()
# An administrator process that deletes or downloads folders can be steered by a planted link
# into system folders, so an elevated Setup leaves model files and recordings alone.
ELEVATED_SETUP_MESSAGE = ("Setup had administrator rights, so it changed nothing and closes now for safety. "
                          "Open Odicto Setup from the Start menu, then try again.")
# After an elevated refusal the server closes this long after it, whatever the pages do: a fresh
# Setup from the Start menu must not reuse it.
ELEVATED_CLOSE_S = 3.0
# How long a new Setup waits for a closing (retiring) one to let go of the lease.
SETUP_RETIRING_WAIT_S = 15.0
_SPAWN_BLOCKED_MESSAGE = "This setup page runs as administrator. Start Odicto with start_dictation.bat."


def _admin_mode_state() -> tuple:
    """(available, enabled) for the Windows admin-windows switch; never raises."""
    if sys.platform != "win32":
        return (False, False)
    try:
        import windows_admin

        return (True, bool(windows_admin.admin_mode_enabled(str(ROOT))))
    except Exception:
        return (True, False)


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        import psutil

        return bool(psutil.pid_exists(pid))
    except Exception:
        return False


_MAC_PERMISSION_LABELS = {
    "macos_accessibility": "Accessibility",
    "macos_input_monitoring": "Input Monitoring",
    "macos_microphone": "Microphone",
}
_WINDOWS_MIC_HELP = (
    "Check that a microphone is connected. In Windows microphone settings, allow desktop apps to use it."
)


def _setup_permission(waiting_for: str) -> dict | None:
    """The next check the user can act on. Reading status never opens Settings."""
    if sys.platform == "darwin":
        from platforms.preflight import environment_problems, macos_program

        app = _mac_app()
        if app == "closed":
            return None
        for problem in environment_problems(fresh_accessibility=True):
            if problem.code == "macos_accessibility_unavailable":
                return {"code": problem.code, "label": "Accessibility", "message": problem.message}
            label = _MAC_PERMISSION_LABELS.get(problem.code)
            if label is not None:
                permission = {"code": problem.code, "label": label, "message": problem.message,
                              "program": macos_program(), "quit_and_reopen": app == "inside"}
                if problem.code != "macos_microphone":
                    permission["message"] = (
                        "Odicto needs this permission to insert text."
                        if problem.code == "macos_accessibility"
                        else "Odicto needs this permission to detect your shortcuts."
                    )
                    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
                    if managed_home and not app:
                        permission["reopen"] = shlex.join([posixpath.join(managed_home, "bin", "odicto"), "setup"])
                return permission
    elif sys.platform == "win32" and waiting_for == "mic":
        return {"code": "windows_microphone", "label": "Microphone settings", "message": _WINDOWS_MIC_HELP}
    return None


def open_setup_permission(code: str) -> dict:
    """Act only on the current permission, never a path or command from the request."""
    permission = runtime_status()["permission"]
    if not permission or permission["code"] != code:
        return {"ok": False, "message": "Odicto's status has changed. Check the current step."}

    if code in ("macos_accessibility", "macos_input_monitoring"):
        from platforms.preflight import Problem, guide_to_consent

        lines = []
        guide_to_consent([Problem("error", code, permission["message"])], out=lines.append,
                         after_grant="then return to this Setup tab. Setup checks the permission automatically.")
        message = " ".join(lines) or permission["message"]
        return {"ok": bool(lines), "message": message}
    if code == "macos_microphone":
        from platforms import macos

        return {"ok": macos.open_privacy_pane("microphone"), "message": permission["message"]}
    if code == "windows_microphone":
        try:
            os.startfile("ms-settings:privacy-microphone")
        except OSError:
            return {"ok": False, "message": "Open Settings and look for Microphone under Privacy."}
        return {"ok": True, "message": permission["message"]}
    return {"ok": False, "message": "This permission is not available."}


def _crashed_at(health: dict) -> float | None:
    """When the last Odicto was last seen alive, if it neither quit, nor was stopped, nor went down with the computer.

    A quit and a stop both remove ``dictation.pid``. A crash leaves it behind.
    """
    try:
        import psutil

        with open(os.path.join(str(DATA_ROOT), "dictation.pid"), encoding="ascii") as handle:
            pid = int(handle.read())
        seen = float(health["updated_at"])
        died = health["pid"] == pid and not _pid_alive(pid)
        return seen if died and seen > psutil.boot_time() else None
    except (ImportError, OSError, KeyError, TypeError, ValueError):
        return None


def _came_back_from(pid: int) -> float | None:
    """When the last Odicto crashed, if this one was started because of it (tools/distribution/watch.py)."""
    try:
        with open(os.path.join(str(DATA_ROOT), "restarted.json"), encoding="utf-8") as handle:
            note = json.load(handle)
        crashed = float(note["crashed_at"])
        return crashed if note["pid"] == pid and time.time() - crashed < 24 * 3600 else None
    except (OSError, KeyError, TypeError, ValueError):
        return None


def runtime_status() -> dict:
    """What the page shows about the running Odicto, read from its health file.

    Only lifecycle facts, no text or credential data. A stale file or a dead
    PID reads as stopped and does not contribute readiness or a wait reason.
    """
    _, admin_enabled = _admin_mode_state()
    out = {
        "service": _SERVICE_NAME,
        "install_id": _install_id(),
        "version": app_version(),
        "running": False,
        "ready": False,
        "state": "",
        "microphone": "",
        "admin": admin_enabled,
        "waiting_for": "",
        "waiting_detail": "",
        "permission": None,
        "mac_permissions_ready": False,
        "notices": [],
        "crashed_at": None,
        "update": None,
    }
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    waiting = managed_updates.waiting_release(managed_home, app_version()) if managed_home else None
    if waiting:
        out["update"] = {"version": waiting[0], "state": "blocked" if waiting[1] else "ready"}
    try:
        with open(os.path.join(str(DATA_ROOT), "dictation-health.json"), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    updated = data.get("updated_at")
    fresh = (
        isinstance(updated, (int, float))
        and not isinstance(updated, bool)
        and -5.0 <= time.time() - updated <= _HEALTH_FRESH_S
    )
    if not fresh or not _pid_alive(data.get("pid")):
        out["permission"] = _setup_permission("")
        out["mac_permissions_ready"] = (sys.platform == "darwin" and out["permission"] is None
                                        and _mac_app() != "closed")
        out["crashed_at"] = _crashed_at(data)
        return out
    out["running"] = True
    out["crashed_at"] = _came_back_from(data["pid"])
    out["ready"] = data.get("ready") is True
    state = data.get("state")
    out["state"] = state[:24] if isinstance(state, str) else ""
    microphone = data.get("microphone")
    device = microphone.get("device") if isinstance(microphone, dict) else None
    name = device.get("name") if isinstance(device, dict) else ""
    out["microphone"] = name[:80] if isinstance(name, str) else ""
    out["notices"] = data.get("notices") or []
    if not out["ready"]:
        init = data.get("init")
        init = init if isinstance(init, dict) else {}
        reason = init.get("reason")
        if init.get("stage") == "speech-download":
            out["waiting_for"] = "speech-download"
        elif reason == "mic" or data.get("initialized") is True:
            out["waiting_for"] = "mic"
        elif reason == "speech":
            out["waiting_for"] = "speech"
        elif reason == "hotkeys":
            out["waiting_for"] = "hotkeys"
            detail = init.get("detail")
            out["waiting_detail"] = detail[:200] if isinstance(detail, str) else ""
        out["permission"] = _setup_permission(out["waiting_for"])
    return out


def set_admin_mode(enabled: bool) -> dict:
    """Turn the Windows admin-windows mode on or off; the helper asks UAC once."""
    available, current = _admin_mode_state()
    if not available:
        return {"ok": False, "enabled": False, "message": "Admin windows mode is only available on Windows."}
    if bool(enabled) == current:
        word = "on" if current else "off"
        return {"ok": True, "enabled": current, "message": f"Admin windows mode is already {word}."}
    try:
        import windows_admin

        ok, message = windows_admin.set_admin_mode(str(ROOT), bool(enabled))
        elevated = windows_admin.caller_is_elevated()
    except Exception as error:  # the helper never raises; this is a last guard
        ok, message, elevated = False, f"Admin windows mode did not change ({error}).", True
    _, now = _admin_mode_state()
    if now:
        _SPAWN_BLOCKED.clear()
    elif ok and elevated:
        _SPAWN_BLOCKED.set()
    return {"ok": bool(ok), "enabled": now, "message": str(message)}


def set_sign_in_start(managed_home: str, enabled: bool) -> dict:
    worked, message = managed_autostart.switch(Path(managed_home), enabled)
    return {"ok": worked, "enabled": managed_autostart.is_on(Path(managed_home)), "message": message}


def start_odicto(reopen_port: int | None = None) -> dict:
    """Start Odicto from the page. The button shows only while Odicto is stopped.

    Managed Start uses the supervisor's start path. A release that waits is installed on
    the way, as at every other start; that needs Setup closed, so it goes through
    install_update, unless reopen_port is None (the page has changes that are not saved).
    Setup Save still explicitly restarts to apply edits.
    """
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    try:
        from windows_admin import run_if_needed

        elevated = None if managed_home else run_if_needed(str(ROOT), "Ensure")
    except Exception as error:
        return {"ok": False, "message": f"Odicto did not start ({error})."}
    if elevated is not None:
        if elevated == 0:
            return {"ok": True, "message": "Odicto is starting."}
        return {"ok": False, "message": "Odicto did not start. Try again."}
    if _SPAWN_BLOCKED.is_set():
        message = ("This setup page runs as administrator. Open Odicto again from a normal session."
                   if managed_home else _SPAWN_BLOCKED_MESSAGE)
        return {"ok": False, "message": message}
    if managed_home:
        blockers = _start_blockers()
        if blockers:
            return {"ok": False, "message": blockers[0]}
        if not os.path.isfile(os.path.join(managed_home, "launcher.py")):
            return {"ok": False, "message": "The Odicto launcher is missing. Repair the installation."}
        waiting = managed_updates.waiting_release(managed_home, app_version())
        if reopen_port and waiting and not waiting[1] and waiting[2]:
            answer = install_update(reopen_port)
            if answer["ok"]:
                return answer
        try:
            code, why = _run_launcher(managed_home, "start")
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "message": "Odicto did not confirm its start. Check its status and try again."}
        if code == 75:
            return {"ok": False, "message": "Another copy of Odicto is running. Quit that copy and try again."}
        if code == 76:
            return {"ok": False, "message": "Another Odicto command is still running, for example an update. "
                                            "Try again in a few minutes."}
        if code:
            return {"ok": False, "message": why or "Odicto did not start. Try again."}
        return {"ok": True, "message": "Odicto is starting."}
    ok, message = _restart_answer("start")
    return {"ok": ok, "message": "Odicto is starting." if ok else message}


def _restart_answer(verb: str) -> tuple[bool, str]:
    """restart_odicto() for a button on Home: whether it started, and its words without Save's."""
    try:
        message = restart_odicto()
    except Exception as error:
        return False, f"Odicto did not {verb}: {error}."
    ok = (message.started if isinstance(message, RestartMessage)
          else message.endswith("restarting with the new settings."))
    for prefix in ("Settings saved, but ", "Settings saved. "):
        if message.startswith(prefix):
            message = message[len(prefix):]
            message = message[:1].upper() + message[1:]
    return ok, message


def restart_now() -> dict:
    """Home's Restart button, answered as /start answers."""
    if _SPAWN_BLOCKED.is_set() and os.environ.get("ODICTO_MANAGED_HOME"):
        return {"ok": False, "message": "This setup page runs as administrator. Open Odicto again from a "
                                        "normal session."}
    ok, message = _restart_answer("restart")
    if message.endswith("new settings."):
        message = "Odicto restarted."
    elif message.endswith("to apply them."):  # an elevated source page starts no Odicto
        message = _SPAWN_BLOCKED_MESSAGE
    return {"ok": ok, "message": message}


_UPDATE_STEP = ""  # what the download that prepare_update runs is on: check, download, install or verify
_PREPARE_TIMEOUT_S = 2400


def update_step() -> str:
    return _UPDATE_STEP


def _update_failed(reason: str) -> str:
    """Why a release could not be prepared, from the reason the manager names."""
    if reason == "busy":
        return "Odicto is already preparing an update. Try again in a few minutes."
    said = {"offline": "Odicto could not reach GitHub. Check your internet connection, then try again.",
            "space": "There is not enough free space on this computer. Free some space, then try again."}
    fallback = f"The new version could not be prepared. Odicto {app_version()} still works."
    return f"{said.get(reason, fallback)} Details are in this file: {_update_log()}"


def _update_log() -> str:
    return os.path.join(str(DATA_ROOT), "update.log")


def prepare_update() -> dict:
    """Download and check the newest release without touching the running one (`update --stage-only`)."""
    global _UPDATE_STEP
    reset_update_check_cache()
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    if not managed_home:
        return {"ok": False, "message": "Updates in Setup require a managed install."}
    launcher = os.path.join(managed_home, "launcher.py")
    reason = ""
    try:
        with subprocess.Popen(
                [sys.executable, launcher, "update", "--stage-only"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            limit = threading.Timer(_PREPARE_TIMEOUT_S, process.kill)
            limit.start()
            try:
                # stderr is read as it comes; stdout holds one short line, so it cannot fill its pipe.
                for line in process.stderr:
                    words = line.split()
                    if words[:1] == ["ODICTO-STEP"]:
                        _UPDATE_STEP = words[-1]
                    elif words[:1] == ["ODICTO-FAIL"]:
                        reason = words[-1]
                output = process.stdout.read()
            finally:
                limit.cancel()
        if process.returncode:
            raise ValueError("the launcher failed")
        status = json.loads(output)
        version = status["version"]
        if not status["ready"]:
            return {"ok": True, "state": "current", "latest": version, "message": f"Odicto {version} is up to date."}
        return {"ok": True, "state": "ready", "latest": version, "message": f"Odicto {version} is ready."}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return {"ok": False, "state": "error", "message": _update_failed(reason)}
    finally:
        _UPDATE_STEP = ""


def _jobs_running() -> bool:
    return bool((_TRANSCRIPTIONS is not None and _TRANSCRIPTIONS.active_target())
                or (_MODEL_JOBS is not None and _MODEL_JOBS.active_model()))


def install_update(port: int) -> dict:
    """Start `update --apply`. "restarting" tells the route to close Setup, which the install waits for;
    the operation then opens Setup on the same port."""
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    if not managed_home:
        return {"ok": False, "message": "Updates in Setup require a managed install."}
    if managed_updates.waiting_release(managed_home, app_version()) is None:
        return {"ok": False, "message": f"Odicto {app_version()} is up to date."}
    if _jobs_running():
        return {"ok": False, "message": "Wait for the subtitles or the model download to finish, then try again."}
    try:
        managed_updates.install(managed_home, port)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return {"ok": False, "message": "Odicto could not start the update. Try again."}
    where = ("Open Odicto Setup from the Start menu." if sys.platform == "win32"
             else "Choose Setup from the Odicto icon.")
    return {"ok": True, "restarting": True, "message": "Installing the update.",
            "hint": f"This page did not come back. {where}"}


_UPDATE_CHECK_LOCK = threading.Lock()
_UPDATE_CHECK_TTL_S = 300.0
_UPDATE_CHECK_CACHE: dict = {}


def reset_update_check_cache() -> None:
    """Drop the in-process update check cache (tests and after POST /updates)."""
    with _UPDATE_CHECK_LOCK:
        _UPDATE_CHECK_CACHE.clear()


def _latest_release(managed_home: str) -> tuple[int, int, int] | None:
    """The newest published version by `launcher.py check`, asked at most once in _UPDATE_CHECK_TTL_S."""
    with _UPDATE_CHECK_LOCK:
        cached = _UPDATE_CHECK_CACHE.get(managed_home)
        if cached is not None and time.monotonic() - cached[0] < _UPDATE_CHECK_TTL_S:
            return cached[1]
        launcher = os.path.join(managed_home, "launcher.py")
        try:
            result = subprocess.run(
                [sys.executable, launcher, "check"],
                capture_output=True, encoding="utf-8", errors="replace", check=True, timeout=12,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            return None
        latest = managed_updates.semver(result.stdout)
        if latest is not None:
            _UPDATE_CHECK_CACHE[managed_home] = (time.monotonic(), latest)
        return latest


def check_update_status() -> dict:
    """Whether a newer release is downloaded or published. Changes nothing on disk; GET /updates calls it."""
    current_v = app_version()
    managed_home = os.environ.get("ODICTO_MANAGED_HOME")
    if not managed_home:
        return {"ok": False, "state": "unmanaged", "available": False, "current": current_v, "latest": "",
                "message": "Updates in Setup require a managed install."}
    current = managed_updates.semver(current_v) or (0, 0, 0)
    waiting = managed_updates.waiting_release(managed_home, current_v)
    downloaded = managed_updates.semver(waiting[0]) if waiting else None
    latest = _latest_release(managed_home)  # also with a download waiting: a newer one wins
    if latest is None and downloaded is None:
        return {"ok": False, "state": "error", "available": False, "current": current_v, "latest": "",
                "message": "Could not check for updates right now."}
    newest = max(version for version in (latest, downloaded) if version is not None)
    newest_v = "%d.%d.%d" % newest
    if newest <= current:
        state, message = "current", f"Odicto {current_v} is up to date."
    elif managed_updates.read_marker(managed_home).get("blocked_version") == f"v{newest_v}":
        state = "blocked"
        message = f"Odicto {newest_v} was tried and then taken back. Odicto {current_v} still works."
    elif newest == downloaded:
        state, message = "ready", f"Odicto {newest_v} is ready."
    else:
        state, message = "available", f"Odicto {newest_v} is available."
    return {"ok": True, "state": state, "available": state in ("ready", "available"), "current": current_v,
            "latest": newest_v, "message": message}


class _Handler(BaseHTTPRequestHandler):
    server_version = "OdictoSetup/1.0"
    timeout = 15

    def _touch(self, client: str = "") -> None:
        """Any request but goodbye proves a page is still open; a client id says which."""
        now = time.monotonic()
        if hasattr(self.server, "odicto_last_request"):
            self.server.odicto_last_request = now
        clients = getattr(self.server, "odicto_clients", None)
        if clients is None or not _CLIENT_ID_RE.match(client):
            return
        with _CLIENTS_LOCK:
            if client not in clients and len(clients) >= _MAX_CLIENTS:
                clients.pop(min(clients, key=clients.get), None)
            clients[client] = now

    def do_GET(self) -> None:
        # Host and Origin are checked on reads too: a DNS-rebinding page must not
        # read status or the masked form through a foreign host name.
        if not self._validate_origin():
            self.send_error(403, "Forbidden: unexpected Host")
            return
        path, _, query = self.path.partition("?")
        if path in ("/updates", "/updates/progress"):
            if not self._token_ok({}):
                self.send_error(403, "Forbidden: missing or invalid token")
                return
            self._touch()
            if path == "/updates/progress":
                self._send_json({"step": update_step()}, no_store=True)
                return
            if (parse_qs(query).get("again") or [""])[0]:
                reset_update_check_cache()
            answer = check_update_status()
            managed_home = os.environ.get("ODICTO_MANAGED_HOME")
            result = managed_updates.take_result(managed_home) if managed_home else None
            if result:
                answer["result"] = result | {"log": _update_log()}
            self._send_json(answer, no_store=True)
            return
        self._touch((parse_qs(query).get("c") or [""])[0] if path == "/status" else "")
        if path == "/pull-status":
            self._send_json(pull_status())
            return
        if path == "/status":
            status = runtime_status()
            # A refusing elevated Setup is closing: a new Setup must wait for it, not reuse it.
            status["retiring"] = getattr(self.server, "odicto_elevated_refused_at", None) is not None
            # The tray can save another speech engine while a page is open.
            status["speech_engine"] = normalize_stt_provider(read_env_raw().get("STT_PROVIDER") or ENV_DEFAULTS["STT_PROVIDER"])
            status["run"] = getattr(self.server, "odicto_run", "")  # changes when Setup is restarted
            status["graphics_card"] = graphics_card_found()
            self._send_json(status, no_store=True)
            return
        if path == "/openrouter-models":
            from openrouter_catalog import ensure_openrouter_catalog

            self._send_json(ensure_openrouter_catalog())
            return
        if path in _FONT_FILES:
            self._send_font(_FONT_FILES[path])
            return
        if path != "/":
            self.send_error(404)
            return
        graphics_card_found()  # starts the check, so the answer is there when the menu is opened
        body = self._inject_token(_page())
        self._send(body)

    def _send_font(self, name: str) -> None:
        try:
            with open(os.path.join(str(ROOT), "assets", "fonts", name), "rb") as handle:
                body = handle.read()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "font/ttf")
        self.send_header("Cache-Control", "max-age=86400")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code, message=None, explain=None) -> None:
        if code >= 400:
            self.close_connection = True
        super().send_error(code, message, explain)
        if code >= 400:
            self._linger_close()

    def _linger_close(self, max_bytes: int = 64 * 1024, max_s: float = 0.5) -> None:
        """Let the client read a rejection before the socket closes.

        Closing with unread request bytes makes Windows reset the connection, and
        the reset can overtake the response. Half-close, then drop a bounded amount
        of input (never the whole oversized body) so the reply arrives intact.
        """
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + max_s
            drained = 0
            while drained < max_bytes:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.connection.settimeout(remaining)
                chunk = self.connection.recv(min(8192, max_bytes - drained))
                if not chunk:
                    break
                drained += len(chunk)
        except OSError:
            pass

    def end_headers(self) -> None:
        if self.close_connection:
            self.send_header("Connection", "close")
        super().end_headers()

    def _server_port(self) -> int:
        return int(self.server.server_address[1])

    def _validate_origin(self) -> bool:
        from urllib.parse import urlparse

        port = self._server_port()
        host = (self.headers.get("Host") or "").strip().lower()
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:  # browsers omit the scheme-default port
            allowed |= {"127.0.0.1", "localhost"}
        if host not in allowed:
            return False
        for name in ("Origin", "Referer"):
            value = self.headers.get(name) or ""
            if not value:
                continue
            try:
                p = urlparse(value)
                p_port = p.port
            except ValueError:
                return False
            if (p.hostname or "").lower() not in _ALLOWED_HOSTS:
                return False
            if p_port is not None and p_port != port:
                return False
        return True

    def _token_ok(self, form: dict) -> bool:
        expected = getattr(self.server, "odicto_token", None)
        if not expected:
            return False
        supplied = self.headers.get(_TOKEN_HEADER) or ""
        if not supplied:
            supplied = (form.get(_TOKEN_FIELD) or [""])[0]
        return hmac.compare_digest(
            supplied.encode("utf-8", "replace"), expected.encode("utf-8")
        )

    def _inject_token(self, page: str) -> bytes:
        body = page.encode("utf-8")
        token = getattr(self.server, "odicto_token", "") or ""
        snippet = _TOKEN_SNIPPET.replace("__TOKEN__", token).encode("utf-8")
        marker = b"</head>"
        idx = body.find(marker)
        if idx < 0:
            return snippet + body
        return body[:idx] + snippet + body[idx:]

    def _send_restarting(self, answer: dict) -> None:
        """Send answer; when it says restarting, close this Setup, which the install waits for."""
        restarting = answer.get("restarting")
        if restarting:
            answer["run"] = getattr(self.server, "odicto_run", "")
        self._send_json(answer, no_store=True)
        if restarting:
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def do_POST(self) -> None:
        if not self._validate_origin():
            self.send_error(403, "Forbidden: Cross-origin requests not permitted")
            return
        length_text = self.headers.get("Content-Length")
        if length_text is None:
            self.send_error(411, "Length Required")
            return
        try:
            length = int(length_text.strip())
        except ValueError:
            self.send_error(400, "Bad Content-Length")
            return
        if length < 0:
            self.send_error(400, "Bad Content-Length")
            return
        if self.path.partition("?")[0] == "/transcribe/upload":
            self._handle_transcribe_upload(length)
            return
        if length > _MAX_BODY_BYTES:
            self.close_connection = True
            self.send_error(413, "Request body too large")
            return
        try:
            raw = self.rfile.read(length).decode("utf-8")
        except (UnicodeDecodeError, OSError):
            self.send_error(400, "Bad request body")
            return
        form = parse_qs(raw, keep_blank_values=self.path in ("/save", "/shortcuts/check"))
        if not self._token_ok(form):
            self.send_error(403, "Forbidden: missing or invalid token")
            return

        if self.path == "/bye":
            # A page is closing or reloading. Stop soon unless a page asks again.
            clients = getattr(self.server, "odicto_clients", None)
            if clients is not None:
                with _CLIENTS_LOCK:
                    clients.pop((form.get(_CLIENT_FIELD) or [""])[0], None)
            if hasattr(self.server, "odicto_bye_at"):
                self.server.odicto_bye_at = time.monotonic()
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._touch()

        if self.path == "/start":
            self._send_restarting(start_odicto(None if form.get("unsaved") else self._server_port()))
            return
        if self.path == "/restart":
            self._send_json(restart_now())
            return

        if self.path == "/updates":
            self._send_json(prepare_update(), no_store=True)
            return

        if self.path == "/updates/install":
            self._send_restarting(install_update(self._server_port()))
            return

        if self.path == "/permission":
            self._send_json(open_setup_permission((form.get("code") or [""])[0]), no_store=True)
            return

        if self.path == "/admin-mode":
            wanted = (form.get("enabled") or [""])[0].strip().lower() == "true"
            self._send_json(set_admin_mode(wanted))
            return

        managed_home = os.environ.get("ODICTO_MANAGED_HOME")
        if managed_home and self.path == "/autostart":
            self._send_json(set_sign_in_start(managed_home, (form.get("enabled") or [""])[0] == "true"))
            return

        if self.path == "/pull-ollama":
            model = (form.get("OLLAMA_MODEL") or form.get("LLM_MODEL") or [ENV_DEFAULTS["LLM_MODEL"]])[0].strip()
            if not model:
                self._send_json({"ok": False, "message": "Enter an Ollama model first."})
                return
            if not _MODEL_NAME_RE.match(model):
                self._send_json({"ok": False, "message": "Invalid Ollama model name."})
                return
            err = start_ollama_pull(model)
            if err:
                self._send_json({"ok": False, "message": err})
            else:
                self._send_json({"ok": True, "message": f"Downloading {model} in the background..."})
            return

        if self.path == "/test":
            self._handle_test(form)
            return

        if self.path == "/transcribe/status":
            if (form.get("ack") or [""])[0] == "1":
                transcriptions().acknowledge((form.get("job") or [""])[0])
            job_id = (form.get("job") or [""])[0]
            if not job_id:
                # A page that lost the answer to its upload asks by the upload id it made.
                job_id = transcriptions().job_for_upload((form.get("upload") or [""])[0])
            status = transcriptions().status(job_id)
            self._send_json({"ok": True, **status} if status else {"ok": False, "state": "missing"}, no_store=True)
            return

        if self.path == "/transcribe/cancel":
            jobs = transcriptions()
            job_id, upload_id = (form.get("job") or [""])[0], (form.get("upload") or [""])[0]
            found = jobs.cancel(job_id, upload_id)
            self._send_json({"ok": found is not None, "job": found or "", "cleanup_pending": jobs.cleanup_pending()},
                            no_store=True)
            return

        if self.path == "/audio/devices":
            self._handle_audio_devices()
            return

        if self.path in ("/subtitles/engines", "/local-models", "/local-models/download",
                         "/local-models/cancel", "/local-models/delete"):
            self._handle_speech_models(form)
            return

        if self.path == "/page-scheme":
            self._handle_page_scheme(form)
            return

        if self.path == "/shortcuts/check":
            asked = {name: values[0] for name, values in form.items()}
            self._send_json({"refusals": _refused_shortcuts(asked, asked.get("changed", ""))}, no_store=True)
            return

        if self.path == "/save":
            self._handle_save(form)
            return

        if self.path == "/reset":
            self._handle_reset()
            return

        self.send_error(404)

    def _handle_audio_devices(self) -> None:
        """Available input microphones plus live status from the running owner's heartbeat."""
        self._send_json(audio_devices_payload(), no_store=True)

    def _handle_speech_models(self, form: dict) -> None:
        """Subtitles engines and the local model library. Answers carry labels and booleans, never a key."""
        import local_models
        import speech_engines
        from windows_admin import caller_is_elevated

        def refuse(code: str, message: str) -> None:
            self._send_json({"ok": False, "error": code, "message": message}, no_store=True)

        env = speech_env()
        jobs = model_jobs()
        if self.path == "/subtitles/engines":
            self._send_json({"ok": True, "default": speech_engines.default_engine(env),
                             "engines": speech_engines.engine_states(env),
                             "vocabulary_count": len(speech_engines.vocabulary_terms(env))}, no_store=True)
            return
        if self.path == "/local-models":
            rows = local_models.inventory(env)
            self._send_json({
                "ok": True, "job": jobs.status(), "downloaded": sum(1 for r in rows if r.downloaded),
                "bytes_on_disk": sum(r.bytes_on_disk for r in rows),
                "models": [{
                    "id": r.model.id, "label": r.model.label, "family": r.family_label, "note": r.model.note,
                    "approx_bytes": r.model.approx_bytes, "bytes_on_disk": r.bytes_on_disk,
                    "downloaded": r.downloaded, "available": r.family_available, "reason": r.family_reason,
                    "used_by_dictation": r.used_by_dictation, "memory_note": r.memory_note,
                    "delete_warning": r.delete_warning, "engine": r.engine} for r in rows]}, no_store=True)
            return
        if self.path == "/local-models/cancel":
            self._send_json({"ok": jobs.cancel(), "job": jobs.status()}, no_store=True)
            return
        # Download and delete change files, and the family reads and writes them as this account.
        if caller_is_elevated():
            self.server.odicto_elevated_refused_at = time.monotonic()
            refuse("elevated", ELEVATED_SETUP_MESSAGE)
            return
        model = local_models.get_model((form.get("model") or [""])[0])
        family = local_models.family_of(model) if model else None
        if model is None or family is None:
            refuse("unknown", "That model is not available.")
            return
        ok, reason = family.available()
        if not ok:
            refuse("unavailable", reason or "That model is not available.")
            return
        if self.path == "/local-models/download":
            if family.inspect(model).downloaded:
                self._send_json({"ok": True, "job": jobs.status()}, no_store=True)
                return
            outcome = jobs.start(model)
            if outcome == "busy":
                refuse("busy", "Another model is downloading. Wait for it, or cancel it.")
            elif outcome == "in_use":
                refuse("in_use", "A recording or another change is using this model right now. Wait for it to "
                                 "finish, then try again.")
            elif outcome == "failed":
                refuse("failed", "The download could not start. Try again.")
            else:
                self._send_json({"ok": True, "job": jobs.status()}, no_store=True)
            return
        # /local-models/delete. The lease is the one answer to "is anything using this model": a Subtitles job
        # (until its worker has exited), a download (until its process has exited) and another delete all hold it.
        lease = (speech_engines.LOCAL.id, model.id)
        leases = transcriptions().leases
        owner = "delete:" + secrets.token_hex(8)  # one holder per request: a second delete of this model is refused
        if not leases.acquire(lease, owner):
            refuse("in_use", "This model is being used or downloaded right now. Cancel that first.")
            return
        try:
            if not family.inspect(model).downloaded:
                refuse("not_downloaded", "This model is not downloaded.")
                return
            warning = family.delete_warning(model, env)
            if warning and (form.get("confirm") or [""])[0] != "1":
                refuse("confirm", warning)
                return
            try:
                family.delete(model)
            except local_models.ModelBusy:
                refuse("busy", "Some of this model's files are still in use, so it was not fully deleted. "
                               "Dictation may have it open. Quit Odicto, or wait until it frees the model, "
                               "then try again.")
                return
            except Exception:
                refuse("failed", "The model could not be deleted. Try again.")
                return
            self._send_json({"ok": True}, no_store=True)
        finally:
            leases.release(lease, owner)

    def _handle_transcribe_upload(self, length: int) -> None:
        """Stream one audio or video file to the spool, then start its transcription (202 + job id).

        The body is the raw file. The token must arrive as a header, checked before any byte is
        read, so a page on another site cannot make this server store a file. Every way out of
        this method either starts the job or frees the slot and deletes the partial upload.
        """
        if not self._token_ok({}):
            self.send_error(403, "Forbidden: missing or invalid token")
            return
        if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding"):
            self.send_error(400, "Send the file as a plain body")
            return
        if length == 0:
            self._send_json_status(400, {"ok": False, "error": "empty"})
            return
        if length > _MAX_UPLOAD_BYTES:
            self._send_json_status(413, {"ok": False, "error": "too_large"})
            return
        import local_models
        import speech_engines

        approved = ""  # the origin the user approved; only a cloud engine has one
        query = parse_qs(self.path.partition("?")[2])
        engine = speech_engines.get_engine((query.get("engine") or [""])[0])
        model = (query.get("model") or [""])[0]
        language = (query.get("language") or ["auto"])[0].strip().lower()
        upload_id = (query.get("upload") or [""])[0]
        bad = engine is None or not _TRANSCRIBE_LANGUAGE_RE.match(language) \
            or engine.normalize_language(language) is None
        if not bad and engine.kind == "local":
            picked = local_models.get_model(model)
            bad = picked is None or (language != "auto" and not local_models.supports_language(picked, language))
        if bad:
            self._send_json_status(400, {"ok": False, "error": "bad_option"})
            return
        if engine.kind == "local":
            family = local_models.family_of(picked)
            if family is None or not family.available()[0]:  # a model this computer cannot run is never queued
                self._send_json_status(400, {"ok": False, "error": "engine_unavailable"})
                return
        if engine.kind == "cloud":
            model = ""  # the worker uses the model saved for that engine
            env = speech_env()
            if not speech_engines.has_key(engine, env):
                self._send_json_status(400, {"ok": False, "error": "key_missing"})
                return
            # The page asked the user about this origin. If the saved address moved since, the answer no longer
            # counts. The same origin goes to the worker, which checks it again against its own fresh settings.
            if speech_engines.base_problem(engine, env):  # a moved address that is not https is never used
                self._send_json_status(400, {"ok": False, "error": "engine_unavailable"})
                return
            approved = (query.get("destination") or [""])[0]
            if approved != speech_engines.destination(engine, env)[0]:
                self._send_json_status(409, {"ok": False, "error": "destination_changed"})
                return
        from windows_admin import caller_is_elevated

        if caller_is_elevated():
            # The worker would inherit the administrator token while it parses an untrusted file.
            self.server.odicto_elevated_refused_at = time.monotonic()
            self._send_json_status(403, {"ok": False, "error": "elevated"})
            return
        self._touch()
        from transcription_jobs import JobsClosed, ModelInUse, UploadCancelled

        jobs = transcriptions()
        try:
            job = jobs.reserve(engine.id, model, language, upload_id, destination=approved)
        except UploadCancelled:
            self._send_json_status(409, {"ok": False, "error": "cancelled"})
            return
        except ModelInUse:
            self._send_json_status(409, {"ok": False, "error": "model_in_use"})
            return
        except JobsClosed:
            self._send_json_status(503, {"ok": False, "error": "closing"})
            return
        except OSError as error:
            self._send_json_status(507 if _disk_full(error) else 500,
                                   {"ok": False, "error": "disk_full" if _disk_full(error) else "failed"})
            return
        if job is None:
            self._send_json_status(409, {"ok": False, "error": "busy"})
            return
        problem = "failed"
        try:
            problem = self._spool_upload(jobs, job, length)
        finally:
            jobs.writer_done(job, problem)
        started_failed = False
        if not problem and not jobs.start(job):  # start also ends the hold writer_done kept
            problem = "cancelled" if jobs.is_cancelled(job) else "failed"
            started_failed = True
        if problem:
            reply = {"ok": False, "error": problem, "cleanup_pending": jobs.cleanup_pending()}
            if started_failed:
                # The worker may exist and still run (it is being ended). The page must be able to follow and
                # cancel it, so a failed start names its job like an accepted one does.
                reply["job"] = job.id
            self._send_json_status(507 if problem == "disk_full" else 400, reply)
            return
        if not self._send_json_status(202, {"ok": True, "job": job.id}):
            jobs.cancel(job.id)  # nobody received the job id, so nobody could ever cancel it

    def _spool_upload(self, jobs, job, length: int) -> str:
        """Copy exactly ``length`` body bytes into the job's private folder. "" or what went wrong.

        Each read waits at most until the overall deadline, so a client that trickles bytes cannot
        hold the slot past it.
        """
        deadline = time.monotonic() + _UPLOAD_DEADLINE_S
        remaining = length
        problem = ""
        try:
            fd = os.open(str(job.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        except OSError as error:
            return "disk_full" if _disk_full(error) else "failed"
        out = os.fdopen(fd, "wb", buffering=0)
        try:
            while remaining > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    problem = "interrupted"
                    break
                try:
                    self.connection.settimeout(min(left, self.timeout or left))
                    chunk = self.rfile.read1(min(_UPLOAD_CHUNK_BYTES, remaining))
                except OSError:
                    chunk = b""
                if not chunk:
                    problem = "interrupted"
                    break
                try:
                    view = memoryview(chunk)
                    while view:
                        view = view[out.write(view):]
                except OSError as error:
                    problem = "disk_full" if _disk_full(error) else "failed"
                    break
                remaining -= len(chunk)
                if jobs.is_cancelled(job):
                    problem = "cancelled"
                    break
        finally:
            try:
                out.close()
            except OSError as error:
                problem = problem or ("disk_full" if _disk_full(error) else "failed")
            try:
                self.connection.settimeout(self.timeout)
            except OSError:
                pass
        if problem:
            self.close_connection = True
        return problem

    def _send_json_status(self, code: int, payload: dict) -> bool:
        """A JSON answer with an HTTP status. A refusal closes the connection, as send_error does."""
        if code >= 400:
            self.close_connection = True
        body = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            return False  # the page went away mid-upload; nobody is left to read the answer
        if code >= 400:
            self._linger_close()
        return True

    def _handle_test(self, form: dict) -> None:
        from refiner import test_provider

        provider = (form.get("LLM_PROVIDER") or ["none"])[0].strip().lower()
        if provider in ("meta", "meta_api", "meta-api"):
            provider = "meta"
        if provider in ("gemini", "gemini_api", "google", "google_api", "google-api"):
            provider = "gemini"

        reasoning_effort = ""

        def pick(key: str, default: str = "") -> str:
            raw = (form.get(key) or [""])[0]
            value = _clean_submitted_value(key, raw)
            if value == _MASKED:
                stored = read_env_raw().get(key, default)
                return _strip_secret_quotes((stored or default))
            if not value and key not in form:
                stored = read_env_raw().get(key, default)
                return _strip_secret_quotes((stored or default))
            if not value:
                return default
            return _strip_secret_quotes(value) or default

        if provider == "meta":
            api_key = pick("META_API_KEY")
            model = pick("META_MODEL", ENV_DEFAULTS["META_MODEL"])
            api_base = pick("META_API_BASE", ENV_DEFAULTS["META_API_BASE"])
        elif provider == "openrouter":
            api_key = pick("OPENROUTER_API_KEY")
            model = pick("OPENROUTER_MODEL", OPENROUTER_FALLBACK_MODEL)
            api_base = pick("OPENROUTER_API_BASE", ENV_DEFAULTS["OPENROUTER_API_BASE"])
            reasoning_effort = pick("OPENROUTER_REASONING_EFFORT")
        elif provider == "groq":
            api_key = pick("GROQ_API_KEY")
            model = pick("GROQ_MODEL", ENV_DEFAULTS["GROQ_MODEL"])
            api_base = pick("GROQ_API_BASE", ENV_DEFAULTS["GROQ_API_BASE"])
        elif provider == "gemini":
            api_key = pick("GEMINI_API_KEY")
            model = pick("GEMINI_MODEL", ENV_DEFAULTS["GEMINI_MODEL"])
            api_base = ""
        elif provider == "ollama":
            api_key = ""
            model = pick("OLLAMA_MODEL", ENV_DEFAULTS["LLM_MODEL"]) or pick("LLM_MODEL", ENV_DEFAULTS["LLM_MODEL"])
            api_base = pick("LLM_API_BASE", ENV_DEFAULTS["LLM_API_BASE"])
        else:
            api_key = ""
            model = ""
            api_base = ""
            reasoning_effort = ""

        if provider == "openrouter":
            result = test_provider(
                provider, api_key, model, api_base, reasoning_effort=reasoning_effort
            )
        else:
            result = test_provider(provider, api_key, model, api_base)
        ok = result == "ok"
        if not ok and any(s in result.lower() for s in ("401", "unauthorized", "403", "forbidden")):
            result = result + " — check the key is valid and was pasted without extra quotes around it."
        message = "Connected successfully." if ok else f"Test failed: {result}"
        self._send_json({"ok": ok, "message": message})

    def _handle_save(self, form: dict) -> None:
        updates = {}
        for key in EDITABLE_KEYS:
            # The page scheme has its own route (/page-scheme): Save neither carries nor changes it.
            if key in form and key not in ("POLISH_PROMPT_ENCODED", "SETUP_SCHEME"):
                if key in _SECRET_KEYS and not form[key][0].strip():
                    continue
                updates[key] = form[key][0]

        if "POLISH_PROMPT" in form:
            # The text is literal, including newlines and dotenv interpolation syntax.
            guidance = form["POLISH_PROMPT"][0].replace("\r\n", "\n").strip()
            updates["POLISH_PROMPT_ENCODED"] = quote(guidance, safe="")

        for name, lowest, needs in (("LLM_MAX_TOKENS", 0, "zero or a positive whole number for the longest answer"),
                                    ("LLM_NUM_CTX", 256, "a whole number of 256 or more for the context window")):
            number = updates.get(name, "").strip()
            if number and not (re.fullmatch(r"[0-9]{1,9}", number) and int(number) >= lowest):
                self._send_save(False, f"Nothing was saved. Enter {needs}.")
                return

        refused = _refused_shortcuts(updates)
        if refused:
            self._send_save(False, "Nothing was saved. See the reason under the shortcut.", shortcuts_=refused)
            return

        try:
            _save_settings(updates)
        except OSError as e:
            self._send_save(False, f"Not saved ({e.strerror or e}). Try again.")
            return
        # The settings are in the file now. Whatever fails below, the answer has to say so.
        ai_off, kind = "", "err"
        try:
            merged = read_env_raw()
            provider = normalize_llm_provider(updates.get("LLM_PROVIDER") or merged.get("LLM_PROVIDER"))
            ai_off = validate_provider_requirements(provider, updates, merged)
            message = restart_odicto()
            if getattr(message, "started", True):
                kind = "neutral" if ai_off else "ok"
        except Exception as error:
            why = str(error)
            if not isinstance(error, RuntimeError):
                traceback.print_exc()
                why = f"an unexpected error ({type(error).__name__}). Quit Odicto and start it again"
            message = f"Settings saved, but Odicto did not restart: {why}."
        self._send_save(True, f"{message} {ai_off}".strip(), kind)

    def _send_save(self, saved: bool, message: str, kind: str = "err", shortcuts_: dict | None = None) -> None:
        """What a Save did. ``saved`` says whether the settings were written."""
        self._send_json({"saved": saved, "message": message, "kind": kind,
                         "shortcuts": shortcuts_ or {}}, no_store=True)

    def _handle_page_scheme(self, form: dict) -> None:
        """Remember the page's colour scheme. Only that key is written; Odicto is not restarted."""
        scheme = _valid_scheme((form.get("scheme") or [""])[0])
        if scheme is None:
            self._send_json({"ok": False, "message": "Choose System, Light or Dark."})
            return
        try:
            set_env_key("SETUP_SCHEME", scheme)
        except OSError as e:
            self._send_json({"ok": False, "message": f"Could not remember this choice ({e.strerror or e})."})
            return
        self._send_json({"ok": True, "scheme": scheme}, no_store=True)

    def _handle_reset(self) -> None:
        try:
            reset_env()
        except OSError as e:
            self._send_json({"ok": False, "message": f"Nothing was reset ({e.strerror or e}). Try again."})
            return
        self._send_json({"ok": True, "message": "Settings reset to defaults."})

    def _send_json(self, payload: dict, no_store: bool = False) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if no_store:
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        # No other site may frame this page: a framed page carries its own token, so a
        # disguised click on Save, Reset, Start or the admin switch would be accepted.
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # Do not log query bodies or any key material.
        return


class _SetupServer(ThreadingHTTPServer):
    """Loopback server that owns its port outright.

    Python's HTTPServer sets SO_REUSEADDR, which on Windows lets a second server bind
    a port that is already in use. Exclusive use there makes a second setup launch
    see the first one instead of silently sharing its port.
    """

    daemon_threads = False
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if sys.platform == "win32" and exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()


def _existing_setup_url(port: int) -> str:
    """The URL of a setup page already serving on ``port`` that a new Setup may reuse, or ""."""
    url, retiring = _existing_setup(port)
    return "" if retiring else url


def _existing_setup(port: int) -> tuple:
    """(URL, retiring) of this install's setup page on ``port``; ("", False) when there is none."""
    import http.client

    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        try:
            conn.request("GET", "/status", headers={"Host": f"127.0.0.1:{port}"})
            response = conn.getresponse()
            payload = json.loads(response.read(65536).decode("utf-8")) if response.status == 200 else {}
        finally:
            conn.close()
    except (OSError, ValueError):
        return "", False
    if (isinstance(payload, dict) and payload.get("service") == _SERVICE_NAME
            and payload.get("install_id") == _install_id()):
        return f"http://127.0.0.1:{port}", bool(payload.get("retiring"))
    return "", False


def take_setup_lease(lease, first_port: int, wait_s: float = None, poll_s: float = 0.25):
    """Enter ``lease`` (None), or name the Setup page to reuse: ``(url, port)``, ``("", 0)`` when busy.

    A page that is retiring (an elevated Setup that refused and is closing) is never reused: this
    waits up to ``wait_s`` for it to let go of the lease and then owns it."""
    deadline = time.monotonic() + (SETUP_RETIRING_WAIT_S if wait_s is None else wait_s)
    retiring = False  # once seen, kept: a closing server stops answering /status before it frees the lease
    while True:
        try:
            lease.__enter__()
            return None
        except OSError:
            for candidate in range(first_port, first_port + 10):
                url, closing = _existing_setup(candidate)
                if url and not closing:
                    return url, candidate
                retiring = retiring or closing
            if not retiring or time.monotonic() >= deadline:
                return "", 0
            time.sleep(poll_s)


def _live_clients(server, now: float, live_s: float) -> int:
    """How many pages polled within ``live_s`` and have not said goodbye."""
    clients = getattr(server, "odicto_clients", None) or {}
    with _CLIENTS_LOCK:
        seen_times = list(clients.values())
    return sum(1 for seen in seen_times if now - seen < live_s)


def _watch_lifetime(
    server,
    stop: threading.Event,
    idle_s: float,
    grace_s: float,
    live_s: float = SETUP_CLIENT_LIVE_S,
    poll_s: float = 1.0,
    tick: Callable[[], None] | None = None,
) -> None:
    """Shut the server down after the last page says goodbye, or after a long silence.

    ``tick`` runs once per ``poll_s``, holding no lock, whatever the pages do: it is how a job's worker and its
    upload folder stay owned when no page polls. A tick that raises never ends the watch."""
    while not stop.wait(poll_s):
        if tick is not None:
            try:
                tick()
            except Exception:
                pass
        now = time.monotonic()
        last = server.odicto_last_request
        bye = server.odicto_bye_at
        refused = getattr(server, "odicto_elevated_refused_at", None)
        if refused is not None and now - refused >= ELEVATED_CLOSE_S:
            break
        if bye is not None and last <= bye and now - bye >= grace_s and not _live_clients(server, now, live_s):
            break
        if now - last >= idle_s:
            break
    else:
        return
    server.shutdown()


def _lifetime_thread(server, stop: threading.Event, poll_s: float = 1.0) -> threading.Thread:
    """The thread that watches the page's lifetime and keeps the job slots owned (``_maintain_jobs``)."""
    return threading.Thread(
        target=_watch_lifetime, args=(server, stop, SETUP_IDLE_EXIT_S, SETUP_BYE_GRACE_S),
        kwargs={"poll_s": poll_s, "tick": _maintain_jobs}, daemon=True, name="odicto-setup-lifetime",
    )


def run_server(port: int | None = None, open_browser: bool = True) -> None:
    lease = StateLease(DATA_ROOT / "setup.lock")
    reuse = take_setup_lease(lease, setup_port(port))
    if reuse is not None:
        if not reuse[0]:
            raise RuntimeError("This installation's Setup is busy; close its existing page before trying again")
        if open_browser:
            webbrowser.open(reuse[0])
        return
    try:
        if not os.environ.get("ODICTO_MANAGED_HOME"):
            from migration_guard import check_source
            check_source(ROOT)
        return _run_server(port, open_browser)
    finally:
        lease.__exit__(None, None, None)


def _run_server(port: int | None = None, open_browser: bool = True, *,
                on_listening: Callable[[int, bool], None] | None = None, reopened: bool = False) -> None:
    port = setup_port(port)
    server = None
    for candidate in range(port, port + 10):
        try:
            server = _SetupServer(("127.0.0.1", candidate), _Handler)
            break
        except OSError:
            existing = _existing_setup_url(candidate)
            if existing:
                # One setup page per computer: show the open one again.
                if on_listening is None:
                    print(f"Odicto Setup: {existing}", flush=True)
                else:
                    on_listening(candidate, True)
                if open_browser:
                    webbrowser.open(existing)
                return
    if server is None:
        raise SystemExit(f"No free port for the setup page ({port}-{port + 9}).")
    server.odicto_token = secrets.token_urlsafe(32)
    server.odicto_run = secrets.token_hex(8)
    server.odicto_last_request = time.monotonic()
    if reopened:  # nobody may be waiting any more, and an open Setup holds back the next install
        server.odicto_last_request -= SETUP_IDLE_EXIT_S - SETUP_REOPEN_WAIT_S
    server.odicto_bye_at = None
    server.odicto_clients = {}
    bound_port = server.server_address[1]
    url = f"http://127.0.0.1:{bound_port}"
    stop = threading.Event()
    try:
        if on_listening is None:
            print(f"Odicto setup page: {url} (open this address if your browser does not open)", flush=True)
            print("It stops by itself when you close the page.")
        else:
            on_listening(bound_port, False)
        transcriptions().sweep()
        _lifetime_thread(server, stop).start()
        if open_browser:
            threading.Thread(target=lambda: webbrowser.open(url), daemon=True).start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        # Before server_close, which waits for request threads: an upload in progress sees its job
        # gone after its next chunk and ends at once.
        _shutdown_transcriptions()
        server.server_close()
        # The request threads have ended: no upload file is open, and a job admitted after the first
        # call is cancelled and deleted now.
        transcriptions().shutdown(final=True)


if __name__ == "__main__":
    run_server()
