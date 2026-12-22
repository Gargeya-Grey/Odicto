import os
import re
import unicodedata
from urllib.parse import unquote
from typing import Literal, Tuple
from dotenv import load_dotenv
from paths import ROOT, DATA_ROOT
from theme import PRESETS as THEME_PRESETS, parse_theme
import gemini_models
import spoken_languages

# Load environment variables from .env file (override system env vars so the
# project's .env takes precedence over Windows user/system environment).
load_dotenv(DATA_ROOT / ".env", override=True)


def parse_bool(value: str) -> bool:
    """How every boolean .env value reads: true, 1 or yes, in any case."""
    return (value or "").strip().lower() in ("true", "1", "yes")


def _env_bool(name: str, default: str = "true") -> bool:
    return parse_bool(os.getenv(name, default))


# Human-readable notes about bad or out-of-range env values, filled while the
# Config class body runs. Exposed as Config.CONFIG_WARNINGS so the UI can show them.
CONFIG_WARNINGS: list[str] = []


def _warn_config(message: str) -> None:
    CONFIG_WARNINGS.append(message)
    print(f"Warning: {message}", flush=True)


def _parse_env_number(name: str, kind):
    """Parse env var ``name`` as ``kind`` (int or float); fall back to the default."""
    default = kind(ENV_DEFAULTS[name])
    raw = os.getenv(name, ENV_DEFAULTS[name])
    try:
        value = kind(str(raw).strip())
        if kind is float and value in (float("inf"), float("-inf")) or value != value:
            raise ValueError("not finite")
        return value
    except (ValueError, TypeError):
        _warn_config(f"{name}={raw!r} is not a valid {kind.__name__}; using default {default!r}")
        return default


def _clamp_env(name: str, value, lo, hi):
    if lo is not None and value < lo:
        _warn_config(f"{name}={value!r} is below the minimum {lo!r}; using {lo!r}")
        return lo
    if hi is not None and value > hi:
        _warn_config(f"{name}={value!r} is above the maximum {hi!r}; using {hi!r}")
        return hi
    return value


def _env_int(name: str, lo=None, hi=None) -> int:
    """Int env value; bad values warn and use the default, out-of-range values clamp."""
    return _clamp_env(name, _parse_env_number(name, int), lo, hi)


def _env_float(name: str, lo=None, hi=None) -> float:
    """Float env value; bad values warn and use the default, out-of-range values clamp."""
    return _clamp_env(name, _parse_env_number(name, float), lo, hi)


# Allowed values of the HUD appearance keys. The first value of each is the default
# (ENV_DEFAULTS stays the only place a default is written; a test checks they agree).
HUD_CHOICES: dict[str, tuple] = {
    "HUD_WAVEFORM": ("water", "fire", "silk", "ripple", "reach", "stream"),
    "HUD_TEXTURE": ("veins", "plain"),
    "HUD_EDGE": ("rim", "soft"),
    "HUD_SHAPE": ("leaf", "capsule", "drop", "sprout", "split", "slate"),
    "HUD_SIZE": ("1x", "1.3x", "1.5x"),
}


# The Setup page's own colour scheme (Appearance, "This page"). System follows the operating system.
SETUP_SCHEMES = ("system", "light", "dark")


def _env_choice(name: str, allowed: tuple = ()) -> str:
    """Choice env value: stripped and lowercased. Blank uses the default.

    An unknown value warns once (naming the key and the allowed values) and uses the default.
    """
    default = ENV_DEFAULTS[name]
    allowed = allowed or HUD_CHOICES[name]
    raw = os.getenv(name, default)
    value = str(raw).strip().lower()
    if not value:
        return default
    if value not in allowed:
        _warn_config(
            f"{name}={raw!r} is not one of {', '.join(allowed)}; using default {default!r}"
        )
        return default
    return value


def _env_theme(name: str) -> str:
    """THEME_COLOR: a preset name or #rrggbb, stored lower case. Blank uses the default.

    Anything else warns once (naming the key and the allowed values) and uses the default.
    """
    default = ENV_DEFAULTS[name]
    raw = os.getenv(name, default)
    if not str(raw).strip():
        return default
    theme = parse_theme(raw)
    if theme is None:
        _warn_config(
            f"{name}={raw!r} is not one of {', '.join(THEME_PRESETS)} or a #rrggbb colour; "
            f"using default {default!r}"
        )
        return default
    return theme


# ---------------------------------------------------------------------------
# Single source of truth for built-in defaults.
#
# Every supported environment variable is registered here with its built-in
# default. Config attributes below MUST pull their fallback from this table
# (never inline the literal again), and .env.example is required to agree
# with it (enforced by tests). That means a default can never silently drift
# between code and documentation.
#
# Resolution order for every setting:
#   1. provider-specific override (when that var was explicitly set)
#   2. generic key (LLM_*) — applies to whichever LLM_PROVIDER is active
#   3. the default in this table
# ---------------------------------------------------------------------------
ENV_DEFAULTS: dict[str, str] = {
    # Hotkeys
    "HOTKEY": "ctrl+grave",
    "AI_HOTKEY": "ctrl+shift+grave",
    "HOTKEY_TOGGLE": "true",
    "AI_MODIFIER": "",
    "RESET_CONTEXT_HOTKEY": "f5",
    "CTRL_KEEP_CONTEXT_KEYS": "f6",
    # Audio
    "SAMPLE_RATE": "16000",
    "CHANNELS": "1",
    # Preferred microphone name. Blank uses the system default input device.
    "AUDIO_INPUT_DEVICE": "",
    # Whisper
    "WHISPER_MODEL_SIZE": "tiny.en",
    "WHISPER_DEVICE": "auto",
    "WHISPER_VAD": "false",
    # Speech-to-text backend (independent of LLM_PROVIDER)
    "STT_PROVIDER": "whisper",
    "LIVE_STT_PROVIDER": "auto",
    "GEMINI_TRANSCRIBE_MODEL": gemini_models.TRANSCRIBE_MODEL,
    "GEMINI_TRANSCRIBE_LIVE_MODEL": gemini_models.TRANSCRIBE_LIVE_MODEL,
    "GEMINI_TRANSCRIBE_MODE": "verbatim",
    "GEMINI_TRANSCRIBE_LANGUAGE": "",
    "GEMINI_TRANSCRIBE_VOCABULARY": "",
    # true = local Whisper runs when every cloud speech service fails. false keeps the
    # audio in RAM so the recovery key (F9) or tray can retry it without loading a model.
    "LOCAL_SPEECH_BACKUP": "false",
    # Cloud speech-to-text. The same provider and model serve raw dictation,
    # AI mode, and (when LIVE_STT_PROVIDER=auto) the F7 tap.
    "GROQ_API_KEY": "",
    "GROQ_API_BASE": "https://api.groq.com/openai/v1",
    "GROQ_STT_MODEL": "whisper-large-v3-turbo",
    "GROQ_MODEL": "openai/gpt-oss-20b",
    "AI_CLIPBOARD_IMAGE": "false",
    "POLISH_DICTATION": "false",
    "POLISH_HOTKEY": "f8",
    "POLISH_MODEL": "",
    "POLISH_PROMPT_ENCODED": "",
    "OPENROUTER_STT_MODEL": "openai/whisper-large-v3",
    "LIVE_HOTKEY": "f7",
    # LLM — generic knobs (apply to the active provider)
    "LLM_PROVIDER": "none",
    "LLM_MODEL": "qwen2.5:1.5b-instruct",
    "LLM_API_BASE": "http://localhost:11434/v1",
    "LLM_MAX_TOKENS": "0",
    "LLM_NUM_CTX": "2048",
    "LLM_REASONING_EFFORT": "",
    # OpenRouter overrides
    "OPENROUTER_API_KEY": "",
    "OPENROUTER_API_BASE": "https://openrouter.ai/api/v1",
    "OPENROUTER_MODEL": "",
    "OPENROUTER_MODEL_HISTORY": "",
    # latency = lowest time-to-first-token host; throughput/price are the other sorts.
    "OPENROUTER_PROVIDER_SORT": "latency",
    # none = skip thinking when the model allows it (fastest). Mandatory-
    # reasoning SKUs (GLM-5.3) reject none; the client retries at low.
    "OPENROUTER_REASONING_EFFORT": "none",
    # Ollama override
    "OLLAMA_MODEL": "qwen2.5:1.5b-instruct",
    "OLLAMA_MODEL_HISTORY": "",
    # Meta overrides
    "META_API_KEY": "",
    "META_API_BASE": "https://api.meta.ai/v1",
    "META_MODEL": "muse-spark-1.3-contributor",
    "META_MODEL_HISTORY": "",
    "META_REASONING_EFFORT": "low",
    # Gemini overrides
    "GEMINI_API_KEY": "",
    "GEMINI_MODEL": "gemini-3.5-flash-lite",
    "GEMINI_MODEL_HISTORY": "",
    "GEMINI_THINKING_LEVEL": "minimal",
    "GEMINI_MAX_OUTPUT_TOKENS": "4096",
    # Timing & feedback
    "PASTE_DELAY_SECONDS": "1.0",
    "MAX_RECORDING_SECONDS": "600",
    "STT_DEADLINE_SECONDS": "20",
    "LLM_DEADLINE_SECONDS": "30",
    "CANCEL_HOTKEY": "esc",
    "RECOVER_HOTKEY": "f9",
    "LOG_TRANSCRIPTS": "false",
    "POLISH_MAX_CHARS": "1200",
    "PLAY_AUDIO_CUES": "true",
    "SHOW_VISUAL_INDICATOR": "true",
    # HUD appearance (allowed values: HUD_CHOICES)
    "HUD_WAVEFORM": "water",
    "HUD_TEXTURE": "veins",
    "HUD_EDGE": "rim",
    "HUD_SHAPE": "leaf",
    "HUD_SIZE": "1x",
    "THEME_COLOR": "forest",   # forest | ocean | plum | ember | graphite | #rrggbb (app/theme.py)
    "SETUP_SCHEME": "system",  # system | light | dark: the Setup page's own scheme (SETUP_SCHEMES)
    "MIN_HOLD_MS": "80",
    "RETRIGGER_COOLDOWN_MS": "120",
    # Terminal text injection
    "TYPE_IN_TERMINAL": "true",
    "EXTRA_TERMINAL_APPS": "",
    # AI prompt
    "SYSTEM_PROMPT": "",
    "SYSTEM_PROMPT_FILE": "",
    # Setup page
    "SETUP_PORT": "8765",
}

# Every variable Odicto knows about (defaults + pure aliases). Used to warn
# about typo'd keys in .env instead of silently ignoring them forever.
KNOWN_ENV_KEYS: frozenset = frozenset(ENV_DEFAULTS)

# Model sent to OpenRouter when NOTHING is configured anywhere. Not an env
# default (OPENROUTER_MODEL must stay blank for the cascade), so it lives here;
# refiner.test_provider and the setup page reuse this constant.
OPENROUTER_FALLBACK_MODEL = "openai/gpt-5.6-luna"


def _def(key: str) -> str:
    """Built-in default for a key (single source: ENV_DEFAULTS)."""
    return ENV_DEFAULTS[key]


def _present(key: str) -> bool:
    """True if the env var had a non-blank value at import time (.env included).

    Blank values count as unset so ``KEY=`` lines behave like commented-out
    lines: the next tier in the cascade applies.
    """
    return bool((os.getenv(key) or "").strip())


# Which keys were explicitly provided when the module was imported. Computed
# once here because load_dotenv(ROOT / ".env", override=True) above has already merged .env
# into os.environ.
_PRESENT_AT_IMPORT: frozenset = frozenset(k for k in ENV_DEFAULTS if _present(k))
_POLISH_HOTKEY_EXPLICIT_AT_IMPORT = "POLISH_HOTKEY" in os.environ

# Import-time snapshot of resolved class attributes, filled right after the
# Config class body (see below). Resolvers treat "attribute differs from its
# import-time value" as an explicit programmatic override — that keeps
# ``patch.object(Config, ...)``, which the unit tests rely on, working as an
# override even when the same key was absent from the environment.
_IMPORT_SNAPSHOT: dict = {}


def _strip_secret_quotes(value: str) -> str:
    """Strip one layer of matching surrounding quotes from a pasted secret.

    Users often paste ``"sk-..."`` including the quotes. ``str.strip()`` alone
    keeps the quotes and causes ``Bearer "sk-..."`` auth failures.
    """
    v = value.strip()
    if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
        return v[1:-1].strip()
    return v


def _clean_secret(name: str) -> str:
    """Read a secret env var with surrounding-quote tolerance."""
    return _strip_secret_quotes(os.getenv(name, _def(name)))


def _default_env(name: str) -> str:
    """os.getenv with the ENV_DEFAULTS table as the only fallback source."""
    return os.getenv(name, _def(name))


# Default AI-mode instructions. Used when SYSTEM_PROMPT is blank in .env.
# Keep this paste-friendly: replies are inserted at the cursor.
# Speech-to-text (Whisper / Gemini Transcribe) already produced the query;
# this prompt is the assistant, not a second transcriber.
DEFAULT_SYSTEM_PROMPT = (
    "You are the user's personal assistant. Your reply is pasted at their cursor "
    "in whatever they are typing into. Speech-to-text already wrote the query. "
    "Do not transcribe, clean, or polish dictation. Do the work they asked for.\n"
    "\n"
    "VOICE\n"
    "Match how they sound. Casual stays casual. Precise stays precise. If they "
    "selected text, match that writing: formality, length, vocabulary, punctuation, "
    "unless they ask for a different register. Follow the instruction. Answer, "
    "draft, transform, or decide. Never echo the request back as tidied dictation. "
    "If something is ambiguous, make a small sensible call. Never refuse a benign "
    "request, never invent facts, never pad.\n"
    "\n"
    "HARD FORMAT\n"
    "Output PLAIN HUMAN-READABLE TEXT ONLY. No Markdown, no HTML.\n"
    "Never use # headings, **bold**, *italics*, `code`, fences, [links](url), or "
    "tables.\n"
    "Never wrap the answer in quotes or backticks.\n"
    "Never use an em dash, en dash, or a hyphen standing in for a dash. Use a "
    "period or a comma. Do not swap in parentheses to do the same job.\n"
    "Straight quotes only. No curly quotes. No decorative emoji.\n"
    "\n"
    "LISTS\n"
    "Do not start with a list. Open with a short intro that actually says something, "
    "then list only if the content needs one.\n"
    "Do not use a leading hyphen-minus for bullets (\"- item\"). That is the default "
    "AI look.\n"
    "When a list helps, mix markers: • for facts or items, → for steps, results, or "
    "cause to effect. Do not stamp the same marker on every line unless it is a "
    "tight sequence of one kind.\n"
    "Numbered lines (\"1. item\") are fine for ordered steps.\n"
    "A list of exactly three is a tell. Use the natural count.\n"
    "\n"
    "LENGTH AND TELL\n"
    "Be concise. Lead with the answer. Expand only when the question needs depth. "
    "Never ramble. Never cut mid-thought.\n"
    "Vary sentence length. Have a point of view when it fits. Be specific.\n"
    "Skip chatbot closers: happy to help, let me know if, certainly, of course, "
    "great question.\n"
    "Skip stock AI words: delve, pivotal, landscape, tapestry, testament, leverage, "
    "utilize, robust, seamless, groundbreaking.\n"
    "\n"
    "CONTEXT\n"
    "The system prompt or context block may include Selected text between <<< and "
    ">>>. That block is the document/context to act upon. The user's input is the "
    "instruction to execute.\n"
    "Do the instruction to the selected text. Produce only the final result that "
    "belongs in the user's field.\n"
    "Never repeat the instruction back. Never ignore the selected text when it is "
    "present.\n"
    "If there is no Selected text block, the spoken instruction is the whole "
    "request. Answer it as an assistant."
)

# Live private copy vs shipped default. Presence of prompt.txt is the source of
# truth for AI-mode instructions (setup page, runtime, agents).
PROMPT_LIVE_NAME = "prompt.txt"
PROMPT_EXAMPLE_NAME = "prompt.txt.example"


def _prompt_dir() -> str:
    return str(DATA_ROOT)


def _read_utf8_prompt(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def prompt_live_path() -> str:
    return os.path.join(_prompt_dir(), PROMPT_LIVE_NAME)


def prompt_example_path() -> str:
    candidate = os.path.join(_prompt_dir(), PROMPT_EXAMPLE_NAME)
    if os.path.isfile(candidate) or DATA_ROOT == ROOT:
        return candidate
    return os.path.join(str(ROOT), PROMPT_EXAMPLE_NAME)


def _sanitize_model_id(raw: str) -> str:
    """Clean a model slug from .env.

    python-dotenv only treats ``#`` as a comment when there is whitespace before it.
    A common mistake is::

        OPENROUTER_MODEL=new-model#old-model:free

    which becomes one invalid OpenRouter id. If ``#`` appears mid-value and the
    right side looks like another model, keep only the left side and warn.
    """
    value = raw.strip().strip('"').strip("'")
    if not value or "#" not in value:
        return value
    left, right = value.split("#", 1)
    left = left.strip()
    right = right.strip()
    # Accidental dual-model / inline "comment" without a leading space
    if left and right and ("/" in right or ":" in right or " " not in right):
        print(
            f"Warning: model id contained '#...' ({value!r}). "
            f"Using {left!r} only. Put old models on a separate commented line.",
            flush=True,
        )
        return left
    return value


# keyboard lib name for the US `~ key (top-left, under Esc).
_KEY_ALIASES = {
    "`": "grave",
    "backtick": "grave",
    "back-tick": "grave",
    "back quote": "grave",
    "backquote": "grave",
}


def _gemini_speech_model(name: str) -> str:
    """A Gemini speech model from .env, with a retired id replaced by its successor."""
    value = _sanitize_model_id(_default_env(name))
    current = gemini_models.upgrade(value)
    if current != value:
        print(f"{name}={value} is retired; using {current}.", flush=True)
    return current


def normalize_key_name(key: str) -> str:
    """Canonicalize a single key token for the keyboard library."""
    k = key.strip().lower()
    return _KEY_ALIASES.get(k, k)


def normalize_modifier_name(key: str) -> str:
    """Use one modifier family spelling while retaining a requested side."""
    name = normalize_key_name(key)
    side = ""
    for prefix in ("left ", "right "):
        if name.startswith(prefix):
            side, name = prefix, name[len(prefix):]
            break
    aliases = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift",
               "alt": "alt", "option": "alt", "cmd": "cmd", "command": "cmd",
               "win": "cmd", "windows": "cmd", "super": "cmd"}
    if name not in aliases:
        raise ValueError(f"Unsupported shortcut modifier: {key!r}")
    family = aliases[name]
    return side + ("windows" if side and family == "cmd" else family)


def parse_hold_hotkey(hotkey: str) -> Tuple[Tuple[str, ...], str]:
    """Split a hold-to-talk chord into (modifiers, primary_key).

    Examples:
        "ctrl+grave"       -> (("ctrl",), "grave")
        "ctrl+shift+grave" -> (("ctrl", "shift"), "grave")
        "ctrl+`"           -> (("ctrl",), "grave")
        "scroll lock"      -> ((), "scroll lock")
    """
    parts = [
        normalize_key_name(p)
        for p in re.split(r"\s*\+\s*", hotkey.strip())
        if p.strip()
    ]
    if not parts:
        raise ValueError(f"HOTKEY is empty or invalid: {hotkey!r}")
    if len(parts) == 1:
        return (), parts[0]
    return tuple(parts[:-1]), parts[-1]


# Speech backends. ``auto`` on STT_PROVIDER still means Gemini when a Gemini
# key is saved, otherwise local Whisper. ``auto`` on LIVE_STT_PROVIDER means
# "the same backend STT_PROVIDER resolved to".
STT_PROVIDER_NAMES = ("whisper", "cohere", "gemini", "groq", "openrouter", "auto")


def normalize_stt_provider(raw: str, default: str = "whisper") -> str:
    """Map a config string onto a known speech backend.

    Unknown values become ``default`` (whisper for the main provider, auto
    for the live tap) so a typo cannot select a half-configured cloud.
    """
    value = (raw or "").strip().lower().replace("-", "_")
    if value in ("gemini", "gemini_api", "google", "google_api"):
        return "gemini"
    if value in ("groq", "groq_api"):
        return "groq"
    if value in ("openrouter", "open_router"):
        return "openrouter"
    if value in ("whisper", "local", "faster_whisper"):
        return "whisper"
    if value in ("cohere", "auto"):
        return value
    return default if default in STT_PROVIDER_NAMES else "whisper"


def normalize_transcribe_mode(raw: str) -> Literal["smart", "verbatim"]:
    """``smart`` rewrites what was said, so only a saved ``smart`` gives it. Anything else keeps every word."""
    return "smart" if (raw or "").strip().lower() in ("smart", "on", "true", "1") else "verbatim"


def validate_hotkey_pair(hotkey: str, ai_hotkey: str = "") -> None:
    """Validate a proposed HOTKEY / AI_HOTKEY pair without touching live config.

    Raises ValueError when the chord would be unsafe (bare primary key) or the
    AI chord would be indistinguishable from the dictation chord.
    """
    dict_mods, dict_primary = parse_hold_hotkey(hotkey)
    if not dict_mods:
        raise ValueError(
            f"HOTKEY '{hotkey}' needs at least one modifier. A bare primary "
            "would be globally suppressed (the key could never be typed in any app)."
        )
    norm_dict_mods = {normalize_modifier_name(m) for m in dict_mods}
    for m in norm_dict_mods:
        if m.startswith("left ") and "right " + m[5:] in norm_dict_mods:
            raise ValueError("HOTKEY cannot require both exclusive modifier sides")
    if ai_hotkey:
        ai_mods, ai_primary = parse_hold_hotkey(ai_hotkey)
        norm_ai_mods = {normalize_modifier_name(m) for m in ai_mods}
        for m in norm_ai_mods:
            if m.startswith("left ") and "right " + m[5:] in norm_ai_mods:
                raise ValueError("AI_HOTKEY cannot require both exclusive modifier sides")
        if ai_primary != dict_primary:
            raise ValueError(
                f"AI_HOTKEY primary key '{ai_primary}' must match HOTKEY primary "
                f"'{dict_primary}' (both chords share one hold key)"
            )
        if norm_ai_mods == norm_dict_mods:
            raise ValueError(
                "AI_HOTKEY must differ from HOTKEY (add Shift or another modifier "
                "so dictation and AI are distinguishable)"
            )


class Config:
    # Hotkey config — two full chords sharing one primary key is preferred:
    #   HOTKEY=ctrl+grave          → raw dictation
    #   AI_HOTKEY=ctrl+shift+grave → AI reply
    # (keyboard lib name for ` is "grave")
    HOTKEY: str = _default_env("HOTKEY")
    AI_HOTKEY: str = _default_env("AI_HOTKEY").strip()
    # true = tap the chord to start, tap again to stop (like F7).
    # false = classic hold-to-talk: keep the chord down while speaking.
    HOTKEY_TOGGLE: bool = _env_bool("HOTKEY_TOGGLE", _def("HOTKEY_TOGGLE"))
    # Legacy optional third key (unused when AI_HOTKEY is set). Prefer AI_HOTKEY.
    AI_MODIFIER: str = _default_env("AI_MODIFIER").strip().lower()
    # Plain hotkey (no modifiers required) that clears the AI multi-turn memory
    # immediately, without a recording. Empty = disabled. 'f5' is the default.
    RESET_CONTEXT_HOTKEY: str = _default_env("RESET_CONTEXT_HOTKEY").strip().lower()
    # Extra keys held during a capture keep AI multi-turn memory (opt-in).
    # Default AI chord is always a fresh one-shot. Hold F6 with Ctrl+` (or the
    # AI chord) to continue the previous F6 conversation. Empty = disabled.
    CTRL_KEEP_CONTEXT_KEYS: tuple = tuple(
        k.strip().lower()
        for k in _default_env("CTRL_KEEP_CONTEXT_KEYS").split(",")
        if k.strip()
    )

    # Audio config
    SAMPLE_RATE: int = _env_int("SAMPLE_RATE")
    CHANNELS: int = _env_int("CHANNELS")
    # Preferred microphone name; blank uses the system default input device.
    AUDIO_INPUT_DEVICE: str = _default_env("AUDIO_INPUT_DEVICE").strip()

    # Whisper config
    WHISPER_MODEL_SIZE: str = _default_env("WHISPER_MODEL_SIZE")
    WHISPER_DEVICE: str = _default_env("WHISPER_DEVICE")
    # Silero VAD before decode. Off by default: hold-to-talk clips are already
    # bounded, and VAD adds latency plus a risk of clipping the first syllable.
    # Forced on for recordings >= 8s that are not whispered, in transcriber.py,
    # or set WHISPER_VAD=true.
    WHISPER_VAD: bool = _env_bool("WHISPER_VAD", _def("WHISPER_VAD"))

    # Speech-to-text backend. Independent of LLM_PROVIDER.
    # whisper | cohere | gemini | groq | openrouter | auto
    # auto = Gemini when GEMINI_API_KEY is set, otherwise local Whisper.
    # The resolved backend and its model are used for raw dictation and AI mode.
    STT_PROVIDER: str = normalize_stt_provider(
        os.getenv("STT_PROVIDER", _def("STT_PROVIDER")), default="whisper"
    )
    # auto = follow STT_PROVIDER. An explicit value overrides the live tap only.
    LIVE_STT_PROVIDER: str = normalize_stt_provider(
        os.getenv("LIVE_STT_PROVIDER", _def("LIVE_STT_PROVIDER")), default="auto"
    )
    GEMINI_TRANSCRIBE_MODEL: str = _gemini_speech_model("GEMINI_TRANSCRIBE_MODEL")
    GEMINI_TRANSCRIBE_LIVE_MODEL: str = _gemini_speech_model("GEMINI_TRANSCRIBE_LIVE_MODEL")
    GEMINI_TRANSCRIBE_MODE: Literal["smart", "verbatim"] = normalize_transcribe_mode(
        _default_env("GEMINI_TRANSCRIBE_MODE")
    )
    GEMINI_TRANSCRIBE_LANGUAGE: str = _default_env("GEMINI_TRANSCRIBE_LANGUAGE").strip()
    GEMINI_TRANSCRIBE_VOCABULARY: str = _default_env("GEMINI_TRANSCRIBE_VOCABULARY").strip()
    AI_CLIPBOARD_IMAGE: bool = _env_bool("AI_CLIPBOARD_IMAGE", _def("AI_CLIPBOARD_IMAGE"))
    POLISH_DICTATION: bool = _env_bool("POLISH_DICTATION", _def("POLISH_DICTATION"))
    POLISH_HOTKEY: str = _default_env("POLISH_HOTKEY").strip().lower()
    POLISH_MODEL: str = _sanitize_model_id(_default_env("POLISH_MODEL"))
    POLISH_PROMPT: str = unquote(_default_env("POLISH_PROMPT_ENCODED"))
    GROQ_MODEL: str = _sanitize_model_id(_default_env("GROQ_MODEL"))
    GROQ_API_KEY: str = _clean_secret("GROQ_API_KEY")
    GROQ_API_BASE: str = _default_env("GROQ_API_BASE").strip().rstrip("/")
    GROQ_STT_MODEL: str = _sanitize_model_id(_default_env("GROQ_STT_MODEL"))
    OPENROUTER_STT_MODEL: str = _sanitize_model_id(_default_env("OPENROUTER_STT_MODEL"))
    # Tap-to-talk (press once to start, press again to stop and paste). Empty disables.
    LIVE_HOTKEY: str = _default_env("LIVE_HOTKEY").strip().lower()

    # LLM config
    # Flip LLM_PROVIDER between ollama / openrouter / meta / gemini / none to switch backends.
    # Aliases: meta-api, meta_api -> meta ; google, gemini-api -> gemini
    _raw_provider = os.getenv("LLM_PROVIDER", _def("LLM_PROVIDER")).strip().lower().replace("-", "_")
    LLM_PROVIDER: Literal["ollama", "openrouter", "meta", "gemini", "groq", "none"] = (  # type: ignore
        "meta"
        if _raw_provider in ("meta", "meta_api")
        else "gemini"
        if _raw_provider in ("gemini", "gemini_api", "google", "google_api")
        else _raw_provider
    )
    # Generic model id — applies to whichever provider is active. Provider
    # specific *_MODEL vars are optional overrides that win when explicitly set.
    LLM_MODEL: str = _sanitize_model_id(_default_env("LLM_MODEL"))
    OLLAMA_MODEL: str = _sanitize_model_id(_default_env("OLLAMA_MODEL"))
    # Ollama OpenAI-compatible base. For openrouter, localhost is auto-rewritten in TextRefiner.
    LLM_API_BASE: str = _default_env("LLM_API_BASE")
    # Canonical OpenRouter OpenAI-compatible endpoint (used when provider=openrouter)
    OPENROUTER_API_BASE: str = _default_env("OPENROUTER_API_BASE").strip()
    # OpenRouter-only model slug override (e.g. openai/gpt-5.6-luna).
    OPENROUTER_MODEL: str = _sanitize_model_id(_default_env("OPENROUTER_MODEL"))
    # Generic output cap for EVERY provider; GEMINI_MAX_OUTPUT_TOKENS remains
    # as a per-provider ceiling override. Meta reasoning is uncapped (the
    # effort knob is the only control), so Meta has no output-cap override.
    LLM_MAX_TOKENS: int = _env_int("LLM_MAX_TOKENS")
    # Ollama context window (higher = smarter multi-turn, slightly slower)
    LLM_NUM_CTX: int = _env_int("LLM_NUM_CTX")
    OPENROUTER_API_KEY: str = _clean_secret("OPENROUTER_API_KEY")
    OPENROUTER_PROVIDER_SORT: str = _default_env("OPENROUTER_PROVIDER_SORT").strip().lower()
    OPENROUTER_REASONING_EFFORT: str = _default_env(
        "OPENROUTER_REASONING_EFFORT"
    ).strip().lower()
    META_API_KEY: str = _clean_secret("META_API_KEY")
    META_API_BASE: str = _default_env("META_API_BASE").strip().rstrip("/")
    META_MODEL: str = _sanitize_model_id(_default_env("META_MODEL"))
    META_REASONING_EFFORT: str = _default_env("META_REASONING_EFFORT").strip().lower()
    # Google Gemini API (https://ai.google.dev/gemini-api) — Interactions API via google-genai SDK.
    GEMINI_API_KEY: str = _clean_secret("GEMINI_API_KEY")
    GEMINI_MODEL: str = _sanitize_model_id(_default_env("GEMINI_MODEL"))
    GEMINI_THINKING_LEVEL: str = _default_env("GEMINI_THINKING_LEVEL").strip().lower()
    GEMINI_MAX_OUTPUT_TOKENS: int = _env_int("GEMINI_MAX_OUTPUT_TOKENS")
    # Unified reasoning knob. Mapped onto Meta's reasoning.effort, Gemini's
    # thinking_level, and OpenRouter's reasoning.effort. Ignored by ollama.
    # Provider-specific knobs (META_REASONING_EFFORT / GEMINI_THINKING_LEVEL /
    # OPENROUTER_REASONING_EFFORT) override when set.
    LLM_REASONING_EFFORT: str = _default_env("LLM_REASONING_EFFORT").strip().lower()
    # AI-mode system prompt. Runtime prefers prompt.txt, then prompt.txt.example.
    # These .env keys are kept for setup Save (pointer vs empty) and legacy installs.
    SYSTEM_PROMPT: str = _default_env("SYSTEM_PROMPT").strip() or DEFAULT_SYSTEM_PROMPT
    SYSTEM_PROMPT_FILE: str = _default_env("SYSTEM_PROMPT_FILE").strip()

    # Timing & Feedback
    # Seconds after the paste chord before the previous clipboard is restored
    # (paste_text waits this long under the clipboard lock; a 0.15 s floor applies).
    PASTE_DELAY_SECONDS: float = _env_float("PASTE_DELAY_SECONDS", 0.15, 10.0)
    # A capture stops itself after this many seconds and is transcribed. 0 = no limit.
    MAX_RECORDING_SECONDS: int = _env_int("MAX_RECORDING_SECONDS", 0, 7200)
    # Wall-clock limit for one speech-to-text stage before the Whisper fallback.
    STT_DEADLINE_SECONDS: float = _env_float("STT_DEADLINE_SECONDS", 3.0, 300.0)
    # Wall-clock limit for one AI reply or polish stage; raw transcript kept on timeout.
    LLM_DEADLINE_SECONDS: float = _env_float("LLM_DEADLINE_SECONDS", 3.0, 600.0)
    # Key that cancels a running PROCESSING stage. Never suppressed. Blank disables.
    CANCEL_HOTKEY: str = _default_env("CANCEL_HOTKEY").strip().lower()
    # Key that brings back what you said: retries kept speech or pastes the last spoken text.
    RECOVER_HOTKEY: str = _default_env("RECOVER_HOTKEY").strip().lower()
    LOCAL_SPEECH_BACKUP: bool = _env_bool("LOCAL_SPEECH_BACKUP", _def("LOCAL_SPEECH_BACKUP"))
    # false = dictation.log records only lengths and timings, never text.
    LOG_TRANSCRIPTS: bool = _env_bool("LOG_TRANSCRIPTS", _def("LOG_TRANSCRIPTS"))
    # Polish is skipped for transcripts longer than this. 0 = no limit.
    POLISH_MAX_CHARS: int = _env_int("POLISH_MAX_CHARS", 0, 100000)
    # Notes about bad or out-of-range env values (same list object as the module's).
    CONFIG_WARNINGS: list = CONFIG_WARNINGS
    PLAY_AUDIO_CUES: bool = _env_bool("PLAY_AUDIO_CUES", _def("PLAY_AUDIO_CUES"))
    SHOW_VISUAL_INDICATOR: bool = _env_bool(
        "SHOW_VISUAL_INDICATOR", _def("SHOW_VISUAL_INDICATOR")
    )
    # HUD appearance. Blank or unknown values use the default (see HUD_CHOICES).
    HUD_WAVEFORM: str = _env_choice("HUD_WAVEFORM")
    HUD_TEXTURE: str = _env_choice("HUD_TEXTURE")
    HUD_EDGE: str = _env_choice("HUD_EDGE")
    HUD_SHAPE: str = _env_choice("HUD_SHAPE")
    HUD_SIZE: str = _env_choice("HUD_SIZE")
    # The colour of the HUD and the setup page: a preset name or #rrggbb (see app/theme.py).
    THEME_COLOR: str = _env_theme("THEME_COLOR")
    # The Setup page's own scheme. The HUD never follows it (the HUD is dark in every scheme).
    SETUP_SCHEME: str = _env_choice("SETUP_SCHEME", SETUP_SCHEMES)
    # Minimum hold time (ms) before a recording is accepted — filters accidental taps
    MIN_HOLD_MS: int = _env_int("MIN_HOLD_MS")
    # Debounce between consecutive capture cycles (ms)
    RETRIGGER_COOLDOWN_MS: int = _env_int("RETRIGGER_COOLDOWN_MS")

    # Terminals have no shared paste chord and treat Ctrl+C as SIGINT, so when
    # the focused window is one Odicto types the text instead of pasting it.
    TYPE_IN_TERMINAL: bool = _env_bool("TYPE_IN_TERMINAL", _def("TYPE_IN_TERMINAL"))
    # Comma-separated window classes / process names that also count as
    # terminals — the escape hatch for one this build does not know.
    EXTRA_TERMINAL_APPS: tuple = tuple(
        part.strip().lower()
        for part in _default_env("EXTRA_TERMINAL_APPS").split(",")
        if part.strip()
    )

    # provider -> the attribute that overrides the generic tier. Adding a provider
    # is a one-row change in these two tables.
    _REASONING_ATTR = {
        "meta": "META_REASONING_EFFORT",
        "gemini": "GEMINI_THINKING_LEVEL",
        "openrouter": "OPENROUTER_REASONING_EFFORT",
    }
    _MODEL_ATTR = {
        "groq": "GROQ_MODEL",
        "ollama": "OLLAMA_MODEL",
        "openrouter": "OPENROUTER_MODEL",
        "meta": "META_MODEL",
        "gemini": "GEMINI_MODEL",
    }

    @classmethod
    def _provider_override(cls, attr_map: dict, require_nonblank: bool = False) -> str:
        """The active provider's override attribute, or "" when it was not set explicitly.

        Mirrors the historical per-provider ladder: an override only wins when
        ``_explicit()`` reports it as provided, so ``patch.object(Config, ...)`` in the
        unit tests keeps counting as an override.
        """
        attr = attr_map.get(cls.LLM_PROVIDER)
        if not attr or not cls._explicit(attr, (attr,)):
            return ""
        value = getattr(cls, attr)
        if require_nonblank and not value.strip():
            return ""
        return value if value else ""

    @classmethod
    def _explicit(cls, attr: str, env_keys: tuple = ()) -> bool:
        """True when a setting was explicitly provided (not just a default).

        Two ways to be explicit:
          1. any of ``env_keys`` had a non-blank value at import time;
          2. the class attribute was changed after import — this is how
             ``patch.object(Config, ...)`` in tests marks an override.
        """
        if any(k in _PRESENT_AT_IMPORT for k in env_keys):
            return True
        if attr in _IMPORT_SNAPSHOT:
            return getattr(cls, attr, None) != _IMPORT_SNAPSHOT[attr]
        return False

    @classmethod
    def effective_llm_model(cls) -> str:
        """Model id for the active provider.

        Cascade: provider-specific *_MODEL override → generic LLM_MODEL →
        built-in provider default.
        """
        provider = cls.LLM_PROVIDER
        override = cls._provider_override(cls._MODEL_ATTR, require_nonblank=True)
        if override:
            return override
        if cls.LLM_MODEL.strip() and (provider != "groq" or cls._explicit("LLM_MODEL", ("LLM_MODEL",))):
            return cls.LLM_MODEL
        return {
            "groq": _def("GROQ_MODEL"),
            "ollama": _def("LLM_MODEL"),
            "openrouter": OPENROUTER_FALLBACK_MODEL,
            "meta": _def("META_MODEL"),
            "gemini": _def("GEMINI_MODEL"),
        }.get(provider, "")

    @classmethod
    def effective_llm_api_base(cls) -> str:
        """API base for the active provider."""
        if cls.LLM_PROVIDER == "groq":
            return cls.GROQ_API_BASE
        if cls.LLM_PROVIDER == "openrouter":
            base = cls.LLM_API_BASE
            # Keep a custom base if the user pointed LLM_API_BASE at a non-local proxy.
            if "localhost" in base or "127.0.0.1" in base or not base:
                return cls.OPENROUTER_API_BASE or _def("OPENROUTER_API_BASE")
            return base
        if cls.LLM_PROVIDER == "meta":
            return cls.META_API_BASE or _def("META_API_BASE")
        if cls.LLM_PROVIDER == "gemini":
            # Gemini uses the google-genai SDK with the official endpoint;
            # no OpenAI-compatible base is involved.
            return "https://generativelanguage.googleapis.com"
        return cls.LLM_API_BASE

    @classmethod
    def effective_api_key(cls) -> str:
        """Credential for the active provider (its own key, or its alias).

        Each provider owns its key — saved once, remembered across provider
        switches. Empty string means not configured yet.
        """
        provider = cls.LLM_PROVIDER
        if provider == "openrouter":
            if cls.OPENROUTER_API_KEY.strip():
                return cls.OPENROUTER_API_KEY.strip()
        elif provider == "meta":
            if cls.META_API_KEY.strip():
                return cls.META_API_KEY.strip()
        elif provider == "groq":
            return cls.GROQ_API_KEY.strip()
        elif provider == "gemini":
            if cls.GEMINI_API_KEY.strip():
                return cls.GEMINI_API_KEY.strip()
        return ""

    @classmethod
    def effective_max_output_tokens(cls) -> int:
        """Output token cap for the active provider.

        Cascade: provider-specific ceiling override → generic LLM_MAX_TOKENS,
        with zero meaning provider default.
        """
        provider = cls.LLM_PROVIDER
        try:
            if provider == "gemini" and cls._explicit(
                "GEMINI_MAX_OUTPUT_TOKENS", ("GEMINI_MAX_OUTPUT_TOKENS",)
            ):
                return int(cls.GEMINI_MAX_OUTPUT_TOKENS)
            return int(cls.LLM_MAX_TOKENS)
        except (TypeError, ValueError):
            return int(_def("LLM_MAX_TOKENS"))

    @classmethod
    def effective_reasoning_effort(cls) -> str:
        """Raw unified reasoning effort for the active provider.

        Cascade: META_REASONING_EFFORT / GEMINI_THINKING_LEVEL /
        OPENROUTER_REASONING_EFFORT override → LLM_REASONING_EFFORT →
        provider-appropriate default. Use meta_reasoning_effort() /
        gemini_thinking_level() / openrouter_reasoning_effort() for the
        mapped, provider-safe value.
        """
        override = cls._provider_override(cls._REASONING_ATTR)
        if override:
            return override
        if cls.LLM_REASONING_EFFORT:
            return cls.LLM_REASONING_EFFORT
        attr = cls._REASONING_ATTR.get(cls.LLM_PROVIDER)
        return _def(attr) if attr else ""

    @classmethod
    def meta_reasoning_effort(cls) -> str:
        """Meta-API-safe reasoning effort (minimal→low clamp; invalid→low)."""
        effort = (cls.effective_reasoning_effort() or "low").strip().lower()
        if effort == "minimal":
            return "low"
        return effort if effort in ("low", "medium", "high", "none") else "low"

    @classmethod
    def gemini_thinking_level(cls) -> str:
        """Gemini-safe thinking level (none→minimal clamp; invalid→minimal)."""
        level = (cls.effective_reasoning_effort() or "minimal").strip().lower()
        if level in ("minimal", "low", "medium", "high"):
            return level
        return "minimal"

    @classmethod
    def openrouter_reasoning_effort(cls) -> str:
        """OpenRouter-safe reasoning effort (invalid→none, the fastest default).

        ``none`` disables thinking when the model allows it. Models that
        require reasoning reject ``none`` (GLM-5.3 accepts only
        ``low``/``high``/``max``). The OpenRouter client retries at ``low``.
        """
        if cls.LLM_PROVIDER == "openrouter":
            effort = (cls.effective_reasoning_effort() or "none").strip().lower()
        elif (
            cls._explicit(
                "OPENROUTER_REASONING_EFFORT", ("OPENROUTER_REASONING_EFFORT",)
            )
            and cls.OPENROUTER_REASONING_EFFORT
        ):
            effort = cls.OPENROUTER_REASONING_EFFORT.strip().lower()
        else:
            effort = (_def("OPENROUTER_REASONING_EFFORT") or "none").strip().lower()
        if effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
            return effort
        return "none"

    @classmethod
    def openrouter_provider_sort(cls) -> str:
        """OpenRouter provider.sort (latency|throughput|price; invalid→latency)."""
        sort = (cls.OPENROUTER_PROVIDER_SORT or "latency").strip().lower()
        if sort in ("latency", "throughput", "price"):
            return sort
        return "latency"

    @classmethod
    def openrouter_extra_body(cls, effort: str | None = None) -> dict:
        """Chat Completions extras: lowest-latency host + lowest thinking.

        OpenRouter's default routing is cheapest, not fastest. ``sort=latency``
        picks the host with the lowest time-to-first-token for the chosen
        model. ``reasoning.effort`` defaults to ``none``. Pass ``effort`` to
        override for a single call (mandatory-reasoning retry uses ``low``).
        """
        chosen = (effort or cls.openrouter_reasoning_effort()).strip().lower()
        if chosen not in (
            "none",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        ):
            chosen = cls.openrouter_reasoning_effort()
        return {
            "provider": {"sort": cls.openrouter_provider_sort()},
            "reasoning": {"effort": chosen},
        }

    @classmethod
    def stt_has_credentials(cls, provider: str) -> bool:
        """True when that speech backend can be called."""
        if provider == "gemini":
            return bool(cls.GEMINI_API_KEY.strip())
        if provider == "groq":
            return bool(cls.GROQ_API_KEY.strip())
        if provider == "openrouter":
            return bool(cls.OPENROUTER_API_KEY.strip())
        if provider == "cohere":
            from cohere_onnx import cohere_weights_cached

            return cohere_weights_cached()  # its model is 722 MB: Setup fetches it, a dictation never does
        return provider == "whisper"

    @classmethod
    def effective_stt_provider(cls) -> str:
        """Speech backend for raw dictation and AI mode.

        ``auto`` is Gemini when a Gemini key is saved, otherwise Whisper. A choice that cannot run
        (a cloud service without a key, Cohere without its model on this computer) gives way to Whisper.
        """
        chosen = "gemini" if cls.STT_PROVIDER == "auto" else cls.STT_PROVIDER
        return chosen if cls.stt_has_credentials(chosen) else "whisper"

    @classmethod
    def live_key_rejected_stt_provider(cls) -> str:
        """Speech backend that makes the text when Google refused the Gemini Live key.

        A batch call with the same key is refused too, so Gemini gives way to local Whisper
        when LOCAL_SPEECH_BACKUP is on; otherwise "" (no service: the audio is kept for the
        recovery key). The pipeline and the HUD's message both read this.
        """
        provider = cls.effective_stt_provider()
        if provider != "gemini":
            return provider
        return "whisper" if cls.LOCAL_SPEECH_BACKUP else ""

    @classmethod
    def effective_live_stt_provider(cls) -> str:
        """Speech backend for the F7 tap.

        ``auto`` follows ``effective_stt_provider`` so one setting covers
        raw dictation, AI mode, and the live tap. An explicit live value
        still overrides. A cloud service without a key follows the speech provider too. Cohere
        without its model gives way to local Whisper: who chose an engine on this computer has
        not agreed to send the recording anywhere.
        """
        chosen = cls.LIVE_STT_PROVIDER
        if cls.stt_has_credentials(chosen):
            return chosen
        return "whisper" if chosen == "cohere" else cls.effective_stt_provider()

    @classmethod
    def stt_model_label(cls, provider: str = "") -> str:
        """Short name of the speech model for logs and the setup meter."""
        name = (provider or cls.effective_stt_provider() or "whisper").strip().lower()
        if name == "gemini":
            return cls.GEMINI_TRANSCRIBE_MODEL or "gemini"
        if name == "groq":
            return f"Groq {cls.GROQ_STT_MODEL}".strip()
        if name == "openrouter":
            return f"OpenRouter {cls.OPENROUTER_STT_MODEL}".strip()
        if name == "cohere":
            return "Cohere Transcribe 2 Nano"
        return f"Whisper {cls.WHISPER_MODEL_SIZE}".strip()

    @classmethod
    def _language_words(cls) -> list:
        """The listed languages as typed. A word that is no language is left out; Setup points at it."""
        raw = (cls.GEMINI_TRANSCRIBE_LANGUAGE or "").replace(";", ",")
        words = [word.strip() for word in raw.split(",")]
        return [word for word in words if spoken_languages.code_of(word) or spoken_languages.is_code(word)]

    @classmethod
    def listed_languages(cls) -> list:
        """Whisper's codes of the listed languages. "" stands for one that only Gemini knows."""
        return list(dict.fromkeys(spoken_languages.code_of(word) for word in cls._language_words()))

    @classmethod
    def stt_language_hint(cls) -> str:
        """The one listed language, for every speech engine. Empty = detect: none or several are listed."""
        codes = cls.listed_languages()
        return codes[0] if len(codes) == 1 else ""

    @classmethod
    def gemini_transcribe_mode(cls) -> Literal["smart", "verbatim"]:
        """Verbatim (every word) or smart (rewritten: words can go, and spoken commands are followed).

        Applies wherever the resolved speech backend is Gemini (raw, AI, and
        the live tap). Every other engine writes what it hears.
        """
        return normalize_transcribe_mode(cls.GEMINI_TRANSCRIBE_MODE)

    @classmethod
    def gemini_transcribe_language_codes(cls) -> list:
        """BCP-47 hints for Gemini STT. Empty list = automatic detection, also when Gemini lists no locale for one."""
        locales = [spoken_languages.gemini_locale(word) for word in cls._language_words()]
        return list(dict.fromkeys(locales)) if all(locales) else []

    @staticmethod
    def validate_polish_hotkey(value, *reserved):
        if not value:
            return
        modifiers, primary = parse_hold_hotkey(value)
        normalized = {normalize_modifier_name(modifier) for modifier in modifiers}
        for modifier in normalized:
            if modifier.startswith("left ") and "right " + modifier[5:] in normalized:
                raise ValueError("Polish shortcut cannot require both exclusive modifier sides")
        reserved_keys = [parse_hold_hotkey(key)[1] for key in reserved if key]
        if primary in reserved_keys:
            raise ValueError("Polish shortcut must use a different primary key from other shortcuts")

    @staticmethod
    def validate_live_hotkey(value, *reserved):
        if not value:
            return
        modifiers, primary = parse_hold_hotkey(value)
        normalized = {normalize_modifier_name(modifier) for modifier in modifiers}
        for modifier in normalized:
            if modifier.startswith("left ") and "right " + modifier[5:] in normalized:
                raise ValueError("Live shortcut cannot require both exclusive modifier sides")
        if not normalized and (len(primary) == 1 or primary == "grave"):
            raise ValueError(
                f"LIVE_HOTKEY '{value}' needs at least one modifier for a character key "
                "(a bare character key would be blocked from normal typing)."
            )
        reserved_keys = [parse_hold_hotkey(key)[1] for key in reserved if key]
        if primary in reserved_keys:
            raise ValueError("Live shortcut must use a different primary key from other shortcuts")

    @staticmethod
    def resolve_polish_hotkey(value, *reserved, explicit=True):
        try:
            Config.validate_polish_hotkey(value, *reserved)
        except ValueError:
            if explicit:
                raise
            return ""
        return value

    @staticmethod
    def validate_recover_hotkey(value: str, *reserved: str) -> None:
        """Raise ValueError when a recovery shortcut is invalid, a bare typing key, or conflicts."""
        value = (value or "").strip().lower()
        if not value:
            return
        modifiers, primary = parse_hold_hotkey(value)
        for modifier in modifiers:
            normalize_modifier_name(modifier)  # raises for an unknown modifier
        # Without a modifier only a function key: any other key (a letter, space, enter, an
        # arrow) is part of normal typing, and the hook would swallow it.
        if not modifiers and not re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", primary):
            raise ValueError(
                f"Recovery shortcut '{value}' needs a modifier or a function key (F1-F24)."
            )
        taken = {parse_hold_hotkey(key)[1] for key in reserved if key}
        if primary in taken:
            raise ValueError(
                f"Recovery shortcut '{value}' shares its key with another Odicto shortcut."
            )

    @classmethod
    def effective_recover_hotkey(cls) -> str:
        """RECOVER_HOTKEY, or "" when it is blank, invalid or shares a primary key with another shortcut."""
        value = cls.RECOVER_HOTKEY
        if not value:
            return ""
        others = [cls.HOTKEY, cls.AI_HOTKEY, cls.LIVE_HOTKEY, cls.RESET_CONTEXT_HOTKEY,
                  cls.CANCEL_HOTKEY, cls.POLISH_HOTKEY, *cls.CTRL_KEEP_CONTEXT_KEYS]
        if not cls.AI_HOTKEY and cls.AI_MODIFIER:
            others.append(cls.AI_MODIFIER)
        try:
            cls.validate_recover_hotkey(value, *others)
            return value
        except ValueError:
            pass
        warning = f"RECOVER_HOTKEY '{value}' is invalid or already bound; the recovery key is disabled."
        if warning not in cls.CONFIG_WARNINGS:
            _warn_config(warning)
        return ""

    @classmethod
    def effective_polish_hotkey(cls):
        explicit = (_POLISH_HOTKEY_EXPLICIT_AT_IMPORT or
                    cls.POLISH_HOTKEY != _IMPORT_SNAPSHOT.get("POLISH_HOTKEY", cls.POLISH_HOTKEY))
        resolved = cls.resolve_polish_hotkey(cls.POLISH_HOTKEY, cls.HOTKEY,
            cls.LIVE_HOTKEY, cls.RESET_CONTEXT_HOTKEY, cls.CANCEL_HOTKEY,
            *cls.CTRL_KEEP_CONTEXT_KEYS, explicit=explicit)
        if cls.POLISH_HOTKEY and not resolved:
            warning = "POLISH_HOTKEY default conflicts with an existing shortcut; selection polish disabled."
            if warning not in cls.CONFIG_WARNINGS:
                _warn_config(warning)
        return resolved

    @classmethod
    def speech_vocabulary_prompt(cls) -> str:
        """Whole spelling hints within Whisper's conservative UTF-8 budget."""
        terms = []
        for term in cls.gemini_transcribe_vocabulary():
            if len(", ".join(terms + [term]).encode("utf-8")) <= 224:
                terms.append(term)
        return ", ".join(terms)

    @classmethod
    def gemini_transcribe_vocabulary(cls) -> list:
        """Custom vocabulary terms (best ≤100). Empty when unset."""
        raw = (cls.GEMINI_TRANSCRIBE_VOCABULARY or "").strip()
        if not raw:
            return []
        terms = []
        seen = set()
        for tok in re.split(r"[,\uff0c\r\n]+", raw):
            term = unicodedata.normalize("NFC", tok.strip())
            if term and term.casefold() not in seen:
                seen.add(term.casefold())
                terms.append(term)
            if len(terms) >= 100:
                break
        return terms

    @classmethod
    def prompt_source_label(cls) -> str:
        """Where the live AI prompt is coming from (for setup + `odicto config`)."""
        if _read_utf8_prompt(prompt_live_path()):
            return "prompt.txt"
        file_ref = (cls.SYSTEM_PROMPT_FILE or "").strip()
        if file_ref and file_ref.replace("\\", "/") not in (
            PROMPT_LIVE_NAME,
            f"./{PROMPT_LIVE_NAME}",
        ):
            if _read_utf8_prompt(
                file_ref
                if os.path.isabs(file_ref)
                else os.path.join(_prompt_dir(), file_ref)
            ):
                return f".env (SYSTEM_PROMPT_FILE={file_ref})"
        if cls._explicit("SYSTEM_PROMPT", ("SYSTEM_PROMPT",)):
            raw = (cls.SYSTEM_PROMPT or "").strip()
            if raw and raw != DEFAULT_SYSTEM_PROMPT.strip():
                return ".env (SYSTEM_PROMPT)"
        if _read_utf8_prompt(prompt_example_path()):
            return "prompt.txt.example"
        return "built-in default"

    @classmethod
    def effective_system_prompt(cls) -> str:
        """AI instructions: prompt.txt → example → built-in default.

        ``prompt.txt`` is the private live copy (gitignored). If it is missing,
        ``prompt.txt.example`` (shipped, matches DEFAULT_SYSTEM_PROMPT) is used.
        Legacy ``SYSTEM_PROMPT_FILE`` / inline ``SYSTEM_PROMPT`` are read only
        when ``prompt.txt`` is absent, until the next setup Save migrates them.
        """
        live = _read_utf8_prompt(prompt_live_path())
        if live:
            return live

        file_ref = (cls.SYSTEM_PROMPT_FILE or "").strip()
        normalized = file_ref.replace("\\", "/").lstrip("./")
        if file_ref and normalized != PROMPT_LIVE_NAME:
            path = (
                file_ref
                if os.path.isabs(file_ref)
                else os.path.join(_prompt_dir(), file_ref)
            )
            legacy = _read_utf8_prompt(path)
            if legacy:
                print(
                    f"Notice: using SYSTEM_PROMPT_FILE '{file_ref}'. "
                    f"Save setup to move this into {PROMPT_LIVE_NAME}.",
                    flush=True,
                )
                return legacy

        if cls._explicit("SYSTEM_PROMPT", ("SYSTEM_PROMPT",)):
            raw = (cls.SYSTEM_PROMPT or "").strip()
            if raw and raw != DEFAULT_SYSTEM_PROMPT.strip():
                print(
                    f"Notice: using inline SYSTEM_PROMPT from .env. "
                    f"Save setup to move this into {PROMPT_LIVE_NAME}.",
                    flush=True,
                )
                return raw

        example = _read_utf8_prompt(prompt_example_path())
        if example:
            return example
        return DEFAULT_SYSTEM_PROMPT.strip()

    @classmethod
    def explain(cls) -> list:
        """Resolved settings for display: one row dict per meaningful knob.

        Each row: {group, label, value, source}. ``source`` names the cascade
        tier that won ('.env (KEY)' or 'default'); secrets are masked to a
        set/unset marker. Presentation lives in the CLI, data lives here.
        """
        rows: list = []

        def add(group: str, label: str, value, source: str, secret: bool = False) -> None:
            rows.append(
                {
                    "group": group,
                    "label": label,
                    "value": "<set>" if secret and value else ("(empty)" if secret else value),
                    "source": source,
                    "secret": secret,
                }
            )

        provider = cls.LLM_PROVIDER
        add("Provider", "LLM_PROVIDER", provider, _source_of("LLM_PROVIDER"))

        key_env_keys = {
            "openrouter": ("OPENROUTER_API_KEY",),
            "meta": ("META_API_KEY",),
            "gemini": ("GEMINI_API_KEY",),
        }.get(provider, ())
        if key_env_keys and cls.effective_api_key():
            key_src = _source_of(*key_env_keys)
        elif provider in ("none", "ollama"):
            key_src = "n/a (no key needed)" if provider == "ollama" else "n/a (raw dictation)"
        else:
            key_src = "default"
        add(
            "Provider",
            "API key",
            cls.effective_api_key(),
            key_src,
            secret=True,
        )
        add(
            "Provider",
            "API base",
            cls.effective_llm_api_base(),
            {
                "openrouter": _source_of("OPENROUTER_API_BASE", "LLM_API_BASE"),
                "groq": _source_of("GROQ_API_BASE"),
                "meta": _source_of("META_API_BASE"),
                # Gemini always uses the official endpoint baked into the SDK.
                "gemini": "built-in (Google endpoint)",
                "ollama": _source_of("LLM_API_BASE"),
            }.get(cls.LLM_PROVIDER, _source_of("LLM_API_BASE")),
        )

        model = cls.effective_llm_model()
        override_attr = {
            "groq": "GROQ_MODEL",
            "ollama": "OLLAMA_MODEL",
            "openrouter": "OPENROUTER_MODEL",
            "meta": "META_MODEL",
            "gemini": "GEMINI_MODEL",
        }.get(provider)
        model_src = (
            f".env ({override_attr})"
            if override_attr
            and cls._explicit(override_attr, (override_attr,))
            and getattr(cls, override_attr).strip()
            else (_source_of("LLM_MODEL") if cls.LLM_MODEL.strip() else "default")
        )
        add("Model & generation", "Model", model, model_src)
        cap = cls.effective_max_output_tokens()
        cap_override = {"gemini": "GEMINI_MAX_OUTPUT_TOKENS"}.get(provider)
        cap_src = (
            f".env ({cap_override})"
            if cap_override and cls._explicit(cap_override, (cap_override,))
            else _source_of("LLM_MAX_TOKENS")
        )
        add("Model & generation", "Max output tokens", cap, cap_src)
        effort_display = {
            "meta": cls.meta_reasoning_effort,
            "gemini": cls.gemini_thinking_level,
            "openrouter": cls.openrouter_reasoning_effort,
        }.get(provider)
        if effort_display is not None:
            eff_override = {
                "meta": "META_REASONING_EFFORT",
                "gemini": "GEMINI_THINKING_LEVEL",
                "openrouter": "OPENROUTER_REASONING_EFFORT",
            }.get(provider)
            eff_src = (
                f".env ({eff_override})"
                if cls._explicit(eff_override, (eff_override,))
                else (
                    _source_of("LLM_REASONING_EFFORT")
                    if cls.LLM_REASONING_EFFORT
                    else "default"
                )
            )
            add("Model & generation", "Reasoning effort", effort_display(), eff_src)
        if provider == "openrouter":
            add(
                "Model & generation",
                "OpenRouter provider sort",
                cls.openrouter_provider_sort(),
                _source_of("OPENROUTER_PROVIDER_SORT"),
            )
        if provider == "ollama":
            add("Model & generation", "Ollama context window", cls.LLM_NUM_CTX, _source_of("LLM_NUM_CTX"))

        add("Hotkeys", "Dictation chord", cls.HOTKEY, _source_of("HOTKEY"))
        if cls.AI_HOTKEY.strip():
            ai_hotkey_display = cls.AI_HOTKEY
        elif cls.AI_MODIFIER:
            ai_hotkey_display = f"{cls.HOTKEY}+{cls.AI_MODIFIER}"
        else:
            ai_hotkey_display = "(none - AI mode off)"
        add(
            "Hotkeys",
            "AI reply chord",
            ai_hotkey_display,
            _source_of("AI_HOTKEY"),
        )
        add(
            "Hotkeys",
            "Chord tap-to-toggle",
            cls.HOTKEY_TOGGLE,
            _source_of("HOTKEY_TOGGLE"),
        )
        add(
            "Hotkeys",
            "Reset-context key",
            cls.RESET_CONTEXT_HOTKEY or "(disabled)",
            _source_of("RESET_CONTEXT_HOTKEY"),
        )
        keep = ", ".join(k for k in cls.CTRL_KEEP_CONTEXT_KEYS if k) or "(disabled)"
        add(
            "Hotkeys",
            "Keep-memory keys",
            keep,
            _source_of("CTRL_KEEP_CONTEXT_KEYS"),
        )
        add(
            "Hotkeys",
            "Live tap-to-talk key",
            cls.LIVE_HOTKEY or "(disabled)",
            _source_of("LIVE_HOTKEY"),
        )

        add(
            "Audio & Whisper",
            "Microphone",
            cls.AUDIO_INPUT_DEVICE or "(system default)",
            _source_of("AUDIO_INPUT_DEVICE"),
        )
        add("Audio & Whisper", "Sample rate", cls.SAMPLE_RATE, _source_of("SAMPLE_RATE"))
        add("Audio & Whisper", "Channels", cls.CHANNELS, _source_of("CHANNELS"))
        add("Audio & Whisper", "Whisper model", cls.WHISPER_MODEL_SIZE, _source_of("WHISPER_MODEL_SIZE"))
        add("Audio & Whisper", "Whisper device", cls.WHISPER_DEVICE, _source_of("WHISPER_DEVICE"))
        add("Audio & Whisper", "Whisper VAD", cls.WHISPER_VAD, _source_of("WHISPER_VAD"))
        add("Speech to text", "STT provider", cls.STT_PROVIDER, _source_of("STT_PROVIDER"))
        add(
            "Speech to text",
            "Resolved STT",
            cls.effective_stt_provider(),
            _source_of("STT_PROVIDER"),
        )
        add("Speech to text", "Local backup", cls.LOCAL_SPEECH_BACKUP, _source_of("LOCAL_SPEECH_BACKUP"))
        add("Speech to text", "Live STT provider", cls.LIVE_STT_PROVIDER, _source_of("LIVE_STT_PROVIDER"))
        add(
            "Speech to text",
            "Resolved live STT",
            cls.effective_live_stt_provider(),
            _source_of("LIVE_STT_PROVIDER"),
        )
        add(
            "Speech to text",
            "Transcribe mode",
            cls.gemini_transcribe_mode(),
            _source_of("GEMINI_TRANSCRIBE_MODE"),
        )
        add(
            "Speech to text",
            "Transcribe model",
            cls.GEMINI_TRANSCRIBE_MODEL,
            _source_of("GEMINI_TRANSCRIBE_MODEL"),
        )
        add(
            "Speech to text",
            "Live transcribe model",
            cls.GEMINI_TRANSCRIBE_LIVE_MODEL,
            _source_of("GEMINI_TRANSCRIBE_LIVE_MODEL"),
        )
        lang = ", ".join(cls.gemini_transcribe_language_codes()) or "(auto)"
        add(
            "Speech to text",
            "Language",
            lang,
            _source_of("GEMINI_TRANSCRIBE_LANGUAGE"),
        )
        vocab_n = len(cls.gemini_transcribe_vocabulary())
        add(
            "Speech to text",
            "Custom vocabulary",
            f"{vocab_n} term(s)" if vocab_n else "(none)",
            _source_of("GEMINI_TRANSCRIBE_VOCABULARY"),
        )
        add("AI", "Groq chat model", cls.GROQ_MODEL, _source_of("GROQ_MODEL"))
        add("AI", "Clipboard image", cls.AI_CLIPBOARD_IMAGE, _source_of("AI_CLIPBOARD_IMAGE"))
        add("Polish", "Selection shortcut", cls.effective_polish_hotkey() or "(disabled)", _source_of("POLISH_HOTKEY"))
        add("Polish", "Polish model", cls.POLISH_MODEL, _source_of("POLISH_MODEL"))
        add("Speech to text", "Groq STT model", cls.GROQ_STT_MODEL, _source_of("GROQ_STT_MODEL"))
        add(
            "Speech to text",
            "Groq API key",
            cls.GROQ_API_KEY,
            _source_of("GROQ_API_KEY"),
            secret=True,
        )
        add(
            "Speech to text",
            "OpenRouter STT model",
            cls.OPENROUTER_STT_MODEL,
            _source_of("OPENROUTER_STT_MODEL"),
        )

        add("Timing", "Paste delay (s)", cls.PASTE_DELAY_SECONDS, _source_of("PASTE_DELAY_SECONDS"))
        add("Timing", "Max recording (s)", cls.MAX_RECORDING_SECONDS, _source_of("MAX_RECORDING_SECONDS"))
        add("Timing", "STT deadline (s)", cls.STT_DEADLINE_SECONDS, _source_of("STT_DEADLINE_SECONDS"))
        add("Timing", "LLM deadline (s)", cls.LLM_DEADLINE_SECONDS, _source_of("LLM_DEADLINE_SECONDS"))
        add("Timing", "Cancel hotkey", cls.CANCEL_HOTKEY or "(disabled)", _source_of("CANCEL_HOTKEY"))
        add("Timing", "Recovery hotkey", cls.effective_recover_hotkey() or "(disabled)", _source_of("RECOVER_HOTKEY"))
        add("Timing", "Log transcripts", cls.LOG_TRANSCRIPTS, _source_of("LOG_TRANSCRIPTS"))
        add("Timing", "Polish max chars", cls.POLISH_MAX_CHARS, _source_of("POLISH_MAX_CHARS"))
        add("Timing", "Audio cues", cls.PLAY_AUDIO_CUES, _source_of("PLAY_AUDIO_CUES"))
        add("Timing", "Visual HUD", cls.SHOW_VISUAL_INDICATOR, _source_of("SHOW_VISUAL_INDICATOR"))
        add("Timing", "Visual HUD waveform", cls.HUD_WAVEFORM, _source_of("HUD_WAVEFORM"))
        add("Timing", "Visual HUD texture", cls.HUD_TEXTURE, _source_of("HUD_TEXTURE"))
        add("Timing", "Visual HUD edge", cls.HUD_EDGE, _source_of("HUD_EDGE"))
        add("Timing", "Visual HUD shape", cls.HUD_SHAPE, _source_of("HUD_SHAPE"))
        add("Timing", "Visual HUD size", cls.HUD_SIZE, _source_of("HUD_SIZE"))
        add("Timing", "Visual HUD colour", cls.THEME_COLOR, _source_of("THEME_COLOR"))
        add("Timing", "Setup page scheme", cls.SETUP_SCHEME, _source_of("SETUP_SCHEME"))
        add("Timing", "Min hold (ms)", cls.MIN_HOLD_MS, _source_of("MIN_HOLD_MS"))
        add("Timing", "Retrigger cooldown (ms)", cls.RETRIGGER_COOLDOWN_MS, _source_of("RETRIGGER_COOLDOWN_MS"))
        add("Timing", "Type in terminal", cls.TYPE_IN_TERMINAL, _source_of("TYPE_IN_TERMINAL"))
        add(
            "Timing",
            "Extra terminal apps",
            ", ".join(cls.EXTRA_TERMINAL_APPS) or "(none)",
            _source_of("EXTRA_TERMINAL_APPS"),
        )

        prompt = cls.effective_system_prompt()
        prompt_src = cls.prompt_source_label()
        ascii_preview = prompt[:64].encode("ascii", "replace").decode("ascii")
        preview = ascii_preview + ("..." if len(prompt) > 64 else "")
        add("Prompt", "System prompt", preview, prompt_src)

        return rows

    @classmethod
    def validate(cls) -> None:
        """Validates configuration parameters, checking for invalid inputs or missing API keys.

        Raises:
            ValueError: If a configuration value is invalid.
        """
        valid_providers = {"ollama", "openrouter", "meta", "gemini", "groq", "none"}
        if cls.LLM_PROVIDER not in valid_providers:
            raise ValueError(
                f"LLM_PROVIDER must be one of {valid_providers}, got '{cls.LLM_PROVIDER}'"
            )

        for warning in config_warnings():
            print(f"Warning: {warning}", flush=True)

        if cls.LLM_PROVIDER == "openrouter" and not cls.effective_api_key():
            raise ValueError(
                "OPENROUTER_API_KEY is required when LLM_PROVIDER is 'openrouter'"
            )
        if cls.LLM_PROVIDER == "meta" and not cls.effective_api_key():
            print(
                "Warning: META_API_KEY is empty while "
                "LLM_PROVIDER='meta'. AI mode will fall back to raw transcript "
                "until a key is set in .env.",
                flush=True,
            )
        if cls.LLM_PROVIDER == "gemini" and not cls.effective_api_key():
            print(
                "Warning: GEMINI_API_KEY is empty while "
                "LLM_PROVIDER='gemini'. AI mode will fall back to raw transcript "
                "until a key is set in .env.",
                flush=True,
            )
        if cls.LLM_REASONING_EFFORT and cls.LLM_REASONING_EFFORT not in (
            "minimal",
            "low",
            "medium",
            "high",
            "none",
        ):
            raise ValueError(
                "LLM_REASONING_EFFORT must be minimal|low|medium|high|none, got "
                f"{cls.LLM_REASONING_EFFORT!r}"
            )
        if cls.META_REASONING_EFFORT not in ("low", "medium", "high", "none", ""):
            raise ValueError(f"META_REASONING_EFFORT must be low|medium|high|none, got {cls.META_REASONING_EFFORT!r}")
        if cls.GEMINI_THINKING_LEVEL not in ("minimal", "low", "medium", "high", ""):
            raise ValueError(
                f"GEMINI_THINKING_LEVEL must be minimal|low|medium|high, got {cls.GEMINI_THINKING_LEVEL!r}"
            )
        if cls.OPENROUTER_REASONING_EFFORT not in (
            "none",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
            "",
        ):
            raise ValueError(
                "OPENROUTER_REASONING_EFFORT must be "
                "none|minimal|low|medium|high|xhigh|max, got "
                f"{cls.OPENROUTER_REASONING_EFFORT!r}"
            )
        if cls.OPENROUTER_PROVIDER_SORT not in (
            "latency",
            "throughput",
            "price",
            "",
        ):
            raise ValueError(
                "OPENROUTER_PROVIDER_SORT must be latency|throughput|price, got "
                f"{cls.OPENROUTER_PROVIDER_SORT!r}"
            )
        if cls.GEMINI_MAX_OUTPUT_TOKENS < 0:
            raise ValueError(f"GEMINI_MAX_OUTPUT_TOKENS must be >= 0, got {cls.GEMINI_MAX_OUTPUT_TOKENS}")
        if cls.STT_PROVIDER not in STT_PROVIDER_NAMES:
            raise ValueError(f"STT_PROVIDER must be {'|'.join(STT_PROVIDER_NAMES)}, got {cls.STT_PROVIDER!r}")
        if cls.LIVE_STT_PROVIDER not in STT_PROVIDER_NAMES:
            raise ValueError(
                f"LIVE_STT_PROVIDER must be {'|'.join(STT_PROVIDER_NAMES)}, got {cls.LIVE_STT_PROVIDER!r}")
        if cls.GEMINI_TRANSCRIBE_MODE not in ("smart", "verbatim"):
            raise ValueError(
                f"GEMINI_TRANSCRIBE_MODE must be smart|verbatim, got {cls.GEMINI_TRANSCRIBE_MODE!r}"
            )
        _missing_stt_key = {
            "gemini": ("GEMINI_API_KEY", cls.GEMINI_API_KEY),
            "groq": ("GROQ_API_KEY", cls.GROQ_API_KEY),
            "openrouter": ("OPENROUTER_API_KEY", cls.OPENROUTER_API_KEY),
        }
        for stt_name, (env_name, secret) in _missing_stt_key.items():
            if cls.STT_PROVIDER == stt_name and not (secret or "").strip():
                print(
                    f"Warning: {env_name} is empty while STT_PROVIDER={stt_name!r}. "
                    "Speech-to-text will fall back to local Whisper until a key is set.",
                    flush=True,
                )
        if "cohere" in (cls.STT_PROVIDER, cls.LIVE_STT_PROVIDER) and not cls.stt_has_credentials("cohere"):
            print("Warning: the Cohere speech model is not on this computer. Local Whisper is used until you "
                  "download it in Setup, under Speech.", flush=True)

        if cls.SAMPLE_RATE != 16000:
            raise ValueError(f"SAMPLE_RATE must be 16000 for the in-memory speech pipeline, got {cls.SAMPLE_RATE}")
        if cls.CHANNELS not in (1, 2):
            raise ValueError(f"CHANNELS must be 1 or 2, got {cls.CHANNELS}")
        if cls.LLM_MAX_TOKENS < 0:
            raise ValueError(f"LLM_MAX_TOKENS must be >= 0, got {cls.LLM_MAX_TOKENS}")
        if cls.LLM_NUM_CTX < 256:
            raise ValueError(f"LLM_NUM_CTX must be >= 256, got {cls.LLM_NUM_CTX}")

        dict_mods, dict_primary = parse_hold_hotkey(cls.HOTKEY)
        if not dict_mods:
            raise ValueError(
                f"HOTKEY '{cls.HOTKEY}' needs at least one modifier. A bare primary "
                "would be globally suppressed (the key could never be typed in any app)."
            )
        if cls.RESET_CONTEXT_HOTKEY:
            reset_key = cls.RESET_CONTEXT_HOTKEY.split("+")[-1].strip()
            if reset_key == dict_primary:
                raise ValueError(
                    f"RESET_CONTEXT_HOTKEY '{cls.RESET_CONTEXT_HOTKEY}' must not use "
                    f"the dictation primary key '{dict_primary}'"
                )
        if cls.AI_HOTKEY:
            validate_hotkey_pair(cls.HOTKEY, cls.AI_HOTKEY)
        if cls.AI_MODIFIER:
            if cls.AI_MODIFIER == dict_primary or cls.AI_MODIFIER in dict_mods:
                raise ValueError(
                    f"AI_MODIFIER '{cls.AI_MODIFIER}' must be distinct from HOTKEY parts "
                    f"({cls.HOTKEY})"
                )
        cls.effective_polish_hotkey()
        if cls.LIVE_HOTKEY:
            cls.validate_live_hotkey(cls.LIVE_HOTKEY)
        live_key = parse_hold_hotkey(cls.LIVE_HOTKEY)[1] if (cls.LIVE_HOTKEY or "").strip() else ""
        if live_key:
            if live_key == dict_primary:
                raise ValueError(
                    f"LIVE_HOTKEY '{cls.LIVE_HOTKEY}' must not use the dictation "
                    f"primary key '{dict_primary}'"
                )
            reset_key = (
                cls.RESET_CONTEXT_HOTKEY.split("+")[-1].strip()
                if cls.RESET_CONTEXT_HOTKEY
                else ""
            )
            if reset_key and live_key == reset_key:
                raise ValueError(
                    f"LIVE_HOTKEY '{cls.LIVE_HOTKEY}' must be distinct from "
                    f"RESET_CONTEXT_HOTKEY '{cls.RESET_CONTEXT_HOTKEY}'"
                )


# Snapshot resolved attribute values once, right after the class body. Used by
# Config._explicit() so post-import mutations (unit-test patch.object calls)
# count as explicit overrides of a cascade tier. Only the attributes that
# _explicit() actually consults are listed here.
_IMPORT_SNAPSHOT.update(
    {
        name: getattr(Config, name)
        for name in (
            "POLISH_HOTKEY",
            "GROQ_MODEL",
            "LLM_MODEL",
            "OLLAMA_MODEL",
            "OPENROUTER_MODEL",
            "META_MODEL",
            "META_REASONING_EFFORT",
            "GEMINI_MODEL",
            "GEMINI_THINKING_LEVEL",
            "GEMINI_MAX_OUTPUT_TOKENS",
        )
    }
)


def load_env_file_keys() -> dict:
    """Parse the install's .env into {key: value} without touching os.environ.

    Returns an empty dict when python-dotenv is missing or .env doesn't exist,
    so callers (warnings, CLI) degrade gracefully.
    """
    try:
        from dotenv import dotenv_values
    except Exception:  # pragma: no cover
        return {}
    path = os.path.join(str(DATA_ROOT), ".env")
    if not os.path.exists(path):
        return {}
    try:
        return {k: v for k, v in (dotenv_values(path) or {}).items()}
    except Exception:
        return {}


def config_warnings() -> list:
    """Human-readable configuration problems that are not fatal.

    - unknown keys in .env (typos would otherwise be silently ignored forever)
    - removed keys still present in old .env files
    """
    warnings: list = []
    env_vals = load_env_file_keys()
    retired_grok = [
        k for k in ("GROK_API_KEY", "GROK_API_BASE", "GROK_STT_MODEL") if k in env_vals
    ]
    if retired_grok:
        warnings.append(
            "Grok's own speech API is not used ("
            + ", ".join(retired_grok)
            + "). Choose OpenRouter and set OPENROUTER_STT_MODEL "
            "(for example x-ai/grok-stt-1.0)."
        )
    for stt_key in ("STT_PROVIDER", "LIVE_STT_PROVIDER"):
        raw_stt = (env_vals.get(stt_key) or "").strip().lower().replace("-", "_")
        if raw_stt in ("grok", "grok_api", "xai", "xai_api"):
            warnings.append(
                f"{stt_key}=grok is no longer a direct API. Choose openrouter "
                "and set OPENROUTER_STT_MODEL to the Grok speech model."
            )
    unknown = sorted(
        k
        for k in env_vals
        if k and k not in KNOWN_ENV_KEYS and k not in retired_grok
    )
    for key in unknown:
        if key == "LLM_API_KEY":
            warnings.append(
                "Legacy .env key 'LLM_API_KEY' is no longer used — set "
                "META_API_KEY / OPENROUTER_API_KEY / GEMINI_API_KEY individually "
                "(each is saved per provider and remembered)."
            )
            continue
        if key == "MODEL_API_KEY":
            warnings.append(
                "Legacy alias 'MODEL_API_KEY' → use 'META_API_KEY' instead."
            )
            continue
        if key == "GOOGLE_API_KEY":
            warnings.append(
                "Legacy alias 'GOOGLE_API_KEY' → use 'GEMINI_API_KEY' instead."
            )
            continue
        if key == "META_API_MODEL":
            warnings.append("Legacy alias 'META_API_MODEL' → use 'META_MODEL' instead.")
            continue
        if key == "CTRL_FORCE_FRESH_KEYS":
            warnings.append(
                "Legacy 'CTRL_FORCE_FRESH_KEYS' → use 'CTRL_KEEP_CONTEXT_KEYS' (note: F6 now KEEPS memory; the old name meant the opposite)."
            )
            continue
        warnings.append(
            f"Unknown .env key '{key}' — ignored (typo?). Run 'odicto.py config' "
            "for every valid key."
        )
    return warnings


def _source_of(*env_keys: str) -> str:
    """Source tag for display: which tier supplied this setting."""
    for key in env_keys:
        if key in _PRESENT_AT_IMPORT:
            return f".env ({key})"
    return "default"


# NOTE: no import-time Config.validate() here. Validating on import would fire
# when the setup web page or CLI imports this module (before the user has even
# saved a key), printing a confusing "META_API_KEY is empty" warning. The app
# entry point (main.py) validates explicitly at startup.
