"""Gemini speech model ids: the current defaults and the retired ids they replace.

No imports, so ``config`` (main app) and ``speech_engines`` (Subtitles worker) share one table.
Google released Gemini Transcribe 1 and Gemini Transcribe Live 1 on 10 December 2026 as drop-in
upgrades on the same Interactions and Live APIs. A saved ``.env`` that still names a retired id
(installs copy ``.env.example``) is upgraded when it is read; the file is not rewritten.
"""

TRANSCRIBE_MODEL = "gemini-transcribe-1"
TRANSCRIBE_LIVE_MODEL = "gemini-transcribe-live-1"

RETIRED = {
    "gemini-3.5-transcribe": TRANSCRIBE_MODEL,
    "gemini-3.5-transcribe-live": TRANSCRIBE_LIVE_MODEL,
}


def upgrade(model_id: str) -> str:
    """Return the current id for a retired Gemini speech id; any other value unchanged."""
    return RETIRED.get((model_id or "").strip().lower(), model_id)
