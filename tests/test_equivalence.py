"""Equivalence oracle for the efficient-modular refactor (see docs/architecture.md).

Pins the rendered setup page and a set of pure config functions so that
"behaviour is unchanged" is *proved* rather than asserted while the code is
de-duplicated. Goldens were captured from the pre-refactor tree.
It was deliberately re-baselined once for the Quiet Console setup-page redesign
(September 2026): same 14 states, same render harness, same hash mechanism - only the
recorded page digests moved. Config/platform/token goldens were not touched.

Design notes
------------
* Imports only ``setup_web`` and ``config`` - never ``main``, which calls
  ``attach_pythonw_log()`` at import time and would touch the on-disk log.
  The oracle is deliberately hermetic.
* Page goldens are SHA-256 hashes, not fixtures: committing a ~1,750-line HTML
  fixture per state would dwarf the line savings the refactor is chasing. On a
  mismatch the rendered page is dumped to disk so the diff is still diagnosable.
* Every input that could differ between machines is pinned, including
  ``config._PRESENT_AT_IMPORT`` - it is computed at import from the real ``.env``,
  and leaving it unpinned produces a golden that passes locally and fails on CI.
  (This is not hypothetical: an early capture of ``OPENROUTER_REASONING_EFFORT``
  silently encoded the developer's own ``.env`` value.)
* ``test_units.py`` is not touched by this refactor; this is an independent,
  additional oracle. Run both.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import config
import setup_web

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_ROOT = os.path.join(REPO_ROOT, "app")

_BACKEND_FOR_PLATFORM = {"win32": "windows", "darwin": "macos"}
_SUBMODULE_NAMES = {"base", "_keyboard", "_posix", "windows", "macos", "linux"}
# Set on the ``platforms`` package directly from platforms.base (see
# platforms/__init__.py), so they are legitimately absent from a backend's __all__.
_BASE_REEXPORTS = {"clipboard_read", "clipboard_write"}

# Updated for Groq chat, optional polish and explicit screenshot settings; two new states.
# sha256 of setup_web._page() per state. Captured pre-refactor; re-baselined when
# the speech page gained Groq, Grok, OpenRouter, and the GPU device control
# (same states, same mechanism, new rendering).
# Folder cleanup: recovery now uses the public odicto.py setup entry point.
# Before rebasing, every old golden was verified with only that sentence reverted.
# Re-baselined for the redesigned setup page (desktop layout in the mobile app's design,
# version chip, running-state card, admin-windows switch). The app version and the admin
# switch state are now pinned; admin_on and admin_unavailable are new states. Every state
# was checked for leftover __TOKENS__ and for the test API keys before capture.
# Review fixes: one status poll loop, and the select search box no longer marks the page dirty.
# Select menus render as a fixed layer on <body> so cards and the save bar cannot clip or cover them.
# Personal vocabulary moved outside Gemini; Polish now has its own page.
# Selection-only polish controls and separate model suggestions.
# Styled searchable Polish picker with provider and custom model state.
# Polish label, model summary and help text now have explicit vertical spacing.
# Polish shortcut now uses the shared key recorder and keycaps.
# Selection polish explicitly reviews/copies instead of injecting into unverified fields.
# 2026-11-04: the setup page gained an Appearance view (nav item, stylesheet, view, preview script)
# for the HUD_WAVEFORM, HUD_TEXTURE, HUD_EDGE and HUD_SHAPE keys. Before rebasing, the previous
# template reproduced every old golden, and each new page differed from its old page by
# inserted lines only (no line removed or changed), the same 465 lines in every state.
# Review fixes, same day: Plain keeps the grain, a still preview follows a new pixel ratio,
# and two comments. Every state changed by the same 4 lines and nothing else.
# 2026-11-04, HUD polish (Plain texture): the Plain subtitle reads "no veins, faint grain" and the preview draws
# the Plain grain at 0.4 (LEAF_GRAIN_PLAIN). Before rebasing, the previous template reproduced every old golden,
# and every state changed by the same lines and nothing else (compare output kept in the hand-back).
# 2026-11-04, HUD polish (HUD_SIZE): the Appearance view gained a three-way Size control and the preview
# follows it (a larger preview canvas holds the 1.5x leaf and its shadow). Before rebasing, the previous template
# reproduced every old golden, and every state changed by the same lines and nothing else (compare output kept in
# the hand-back).
# 2026-11-04, setup page in the leaf language: the whole page was restyled (tokens, ground, rail, panels, controls, status marks)
# and the Home hero draws the leaf with the preview's painter. Before rebasing, the previous template reproduced every old
# golden. Every state changed by the same lines and nothing else (compare output kept in the hand-back). A behaviour proof
# (IDs, form fields and values, data and aria attributes, button labels, visible text) found no difference except the
# hero canvas and the nav item titles; the script text changed only by the hero painter.
# 2026-11-04, THEME_COLOR: the page follows the theme colour. The server seeds --h and --k, the Appearance view gained a
# Colour panel (swatches and a custom colour), and the preview paints with the theme's palette (the THEME maths block).
# Before rebasing, the previous template reproduced every old golden. Every state changed by the same lines and nothing
# else (compare output kept in the hand-back).
# Review fix, same day: a grey custom colour (chroma under 0.02) takes Graphite's hue, so it gets no random tint.
# Every state changed by the same 2 lines of the THEME maths block and nothing else.
# 2026-11-04, 1.4.1: the rail shows the original Odicto mark again, in its own green (#8edcbb), not the leaf.
# Every state changed by the same logo lines (brand SVG, its size, the logo tokens) and nothing else.
# 2026-11-04, 1.4.3: the Polish row says the polished text replaces the selection (Ctrl+Z undoes it), not
# that a review window opens. With only that sentence reverted, every state reproduced its old golden.
# AI effort, answer limits and Polish instructions changed the form. The previous template
# and token default reproduced every old hash before this rebaseline.
# 2026-11-24, macOS hotkey recorder & keycaps (PR #50): updated hotkey capture script
# (immediate commit on primary keydown, physical code fallback for Option/Shift/Ctrl,
# Esc cancel, AI_HOTKEY primary sync) and Mac-aware Option label / Controls footnote.
# 2026-11-29: Home reports missing permissions and startup waits and offers
# a local dictation practice field. The previous template reproduced all prior hashes.
# 2026-12-02: Setup includes the managed Updates view and its button handler.
# 2026-12-03: Mac permission steps, recovery command, and live confirmation.
# The previous template reproduced every hash. All states changed by the same lines.
# 2026-12-06, v1.9.0 free tier: Connections tags Groq, Gemini and OpenRouter as "Free tier" and says that
# several saved free keys fail over on a rate limit; the OpenRouter picker gained a "Free models only" filter
# and a "Free" tag per model (catalog free flag or :free slug). Combined with v1.8.4 Mac permission steps.
# 2026-12-06, v1.9.1: the Updates nav item gained a hidden update dot (#updates_dot, accent colour) and the page
# checks GET /updates once on open, then shows the dot, the status and the button label. Before rebasing, the previous
# template reproduced every old golden. Every state changed by the same 28 lines (1 CSS, 1 nav, 26 script) and nothing else.
# 2026-12-09: the Subtitles view (nav item, speech engine list, local model picker, drop target, language picker,
# consent, progress, failure and result screens, downloads) and the Speech view's Local models section, with their
# script. Every list in them is filled from /subtitles/engines and /local-models. Before rebasing, the previous
# template reproduced every old golden. Every state changed by the same 1055 lines and nothing else.
# 2026-12-09: Speech > Whisper gained the "Use Whisper when the cloud fails" switch (LOCAL_SPEECH_BACKUP,
# hidden while Whisper is the engine), the section note says "Optional backup", and its help text says audio
# stays in memory to retry later (no background auto-retry). Every state changed only on those lines.
# 2026-12-09: v1.11.0 adds the Microphone picker section on Speech (loaded from /audio/devices), updates the
# Speech subtitle for F9 recovery + opt-in local backup, and adds the Bring back speech (RECOVER_HOTKEY) row
# on Shortcuts. Every state changed only on those lines and the VERSION badge.
# 2026-12-09: Added Cohere Transcribe 2 Nano (local ONNX) to Speech engine radio/select and Live engine select.
# 2026-12-09, setup clarity: Shortcuts lists all eight keys in three groups (Polish and Bring back move to it, Cancel,
# Keep and Clear AI memory are shown from the config), Polish keeps a pointer row, Home gains Polish and Bring back cards
# and a strip for the other keys, Try dictation is numbered steps, Personal vocabulary is chips over the same hidden field,
# and long notes became a bold lead plus short bullets. Every state changed by the same lines and nothing else.
# 2026-12-09, setup clarity: the elevated-Setup refusal text names the Start menu Setup. Only that line changed.
# 2026-12-09, setup clarity review: mic refresh keeps an unsaved choice and redraws the picker, vocabulary keys
# fold case like Python, paste lands at the caret, Safari IME Enter is ignored, refusal says to wait 10 s.
# Every state changed by those script lines only.
# 2026-12-09, setup clarity review 2: the mic picker shows each device's label and saves its name (no
# selected_match), vocabulary keys use Python's casefold table, the elevated refusal says Setup closes now.
# Every state changed by those script lines only.
# 2026-12-09, setup clarity review 3: the mic picker shows PortAudio names again (no labels), vocabulary keys use
# a full generated casefold table, the over-budget tag says "not for Groq or Whisper", step arrows have empty alt
# text. Every state changed by those lines only.
# 2026-12-09, setup clarity review 4: vocabulary strips Python's white space and does not normalise in the browser.
# Every state changed by those script lines only.
# 2026-12-10: merged with v1.12.0 (Cohere engine rows); every state is the union of both changes.
# 2026-12-10, setup page truth and accessibility (unit 1): honest unsaved bar, labelled controls, skip link, one keycap builder, neutral accent uses, a 3:1 control border, the Home leaf stays beside the Mac permission guide. Every state changed by those lines only.
# 2026-12-10, setup page narrow widths (unit 2): short save bar, shrinking grid cells, scaled canvases, wrapping swatches, local-model state beside the action, stacked cards. Every state changed by those lines only.
# 2026-12-10, setup page light mode (unit 3, foundation): every dark-only shadow, scrim, highlight, ground light, grain and stage literal is a token. Dark pixels are unchanged. Every state changed by those lines only.
# 2026-12-10, setup page light mode (unit 3): the light scheme token blocks, the Mode control and Motion on Appearance, the seeded data-scheme and color-scheme, a loader that rebases the unsaved baseline, the hero stage. Every state changed by those lines only.
# 2026-12-10, setup structure (unit 4, naming): the AI and AI prompt pages, Ask AI wording, No key, key uses in one order, a one-paragraph Connections lede, 60ch footnotes. Every state changed by those lines only.
# 2026-12-10, setup structure (unit 4, Speech): one-sentence lede, Refresh beside the microphone list, Live captions under the engine, human names for Whisper sizes, device and live engines, a closed Local models disclosure, the Cohere line without ONNX. Every state changed by those lines only.
# 2026-12-10, setup structure (unit 4, Subtitles): the engine before the recording, a plain consent question with the address in mono, "Not finished", one Needs a key chip and one Add key link per card, no where-bar, a pricing link, a drop-zone hint that points up. Every state changed by those lines only.
# 2026-12-10, setup structure (unit 4, Appearance and Shortcuts): This page / Colour / Dictation pill with a sticky preview, swatches as a radiogroup with roving tabindex, a speech-bubble Subtitles icon, Shortcuts with one-sentence lede, plain hints, a Fixed group, a keycap macOS note. Every state changed by those lines only.
# 2026-12-10, setup structure (unit 4, Prompt, System, Updates): plain prompt status and notes, no persona chip, Start over with an in-page Reset dialog, Updates in a Version section with a Checking state. Every state changed by those lines only.
# 2026-12-10, setup structure (unit 4, Polish and AI): Polish with one title and a how-it-works section, a standard-polish placeholder, no Backend default notes, sentence-case effort words, Free models only as a switch. Every state changed by those lines only.
# 2026-12-10: the Gemini speech option says "Gemini Transcribe 1" (was "Gemini 3.5 Transcribe"). With only that
# label reverted, every state reproduced its old golden.
# 2026-12-10: merged with v1.12.2 (Gemini Transcribe 1 label); every state is the union of both changes.
# 2026-12-10, setup review fixes: the consent question names a custom address, the Reset dialog keeps focus, one model name, the spoken Windows key, the Home key line. Every state changed by those lines only.
# 2026-12-22, speech (v1.14.0): what each engine is good at, a Languages section for every engine that names an unknown
# word, plain words for Smart mode, a Cohere section with its model row, and a page that follows the engine that the tray
# saved. Every state changed by the same 257 lines. Every state but stt_gemini also changed by Smart mode's new default, off.
# 2026-12-22, speech review (v1.14.0): the Languages note and the Bring back speech note say only what is true for every
# engine. Every state changed by those two lines only.
# 2026-12-22, second speech review (v1.14.0): Save sends the speech engine only when it was chosen on the page. Every state
# changed by the same five script lines only.
# 2026-12-22, v1.15.0: a Home that says what is wrong (one state, notices, Restart, the sign-in switch, the update row),
# one shortcut check while a shortcut is recorded and at Save, a Save that keeps the page and sends only what was
# changed, updates that install from Setup, a graphics card that shows only when it is found, the page token at every
# address of Setup, and the VERSION badge. Before rebasing, the released v1.14.0 tree reproduced every old golden. Every
# state changed by the same 643 lines and nothing else, msg_err also by its role, alert, and history_and_custom also by
# an effort that no service knows, which the page no longer shows.
# 2026-12-22, second review (v1.15.0): the recorder stores the key left of 1 of this keyboard, and what a late list puts in
# a field is no edit. Every state changed by the same 46 script lines only.
# 2026-12-22, living voices and shapes of the pill: Voice and Shape are radios with a picture each, the preview is a port of the
# new painter with a switch between a dictation and F7, and the form leaves an unchecked radio out. The focus never goes under
# the stage or the save bar, and forced colours show choices, switches and the focus. The page before it gave every recorded
# hash; every state changed by the same 1498 lines (440 out, 1058 in) only.
# 2026-12-23, v1.17.0, the page as a keyboard in soft light (DESIGN.md): a new stylesheet, three places in the header, Home
# with the drawn keyboard, the letter and the first two questions, the questions of the sheet, Settings as a list, technical
# choices behind "More choices", Subtitles one thing at a time. The released v1.16.0 tree gave every recorded hash. Every state
# changed by the same 4836 lines (2199 out, 2637 in), apart from the values that the state itself sets; the three messages lost
# the class "show", because the page hides a part only with `hidden` (or as empty).
# 2026-12-23, v1.17.1, softer light and a key that shows its press: the light tokens, warn and danger a little darker for their
# contrast on them, and the press colour of the drawn keys. The released v1.17.0 tree gave every recorded hash. Every state
# changed by the same 50 lines (22 out, 28 in) of the stylesheet only.
_GOLDEN_PAGE_HASHES = {'admin_on': '5ae56bef3c8f8739349f6fc0ca726a789ffc104dc6af88b15124ee98872cb39b',
 'admin_unavailable': '2d0ff05f03e564d56bd1d0f16f6fbdff9b7fe7634bc70fe4180160beeae730df',
 'fresh_empty_env': 'e47fbdc904ea185b024f26285b634b0d0ee7d867486b9f9794e446cb5ee37310',
 'history_and_custom': '6fe1e8034910e5029e27fcc878fd7a156ca062c7f69424a56ac1f9d93e5de8ad',
 'hotkey_short': 'f0ee06dd76fa1d083c53375683d96f12e1346ba8cc84849c33fba244e8f3b654',
 'msg_err': 'cce78eb39d9947c55b2e02cf2e3fa4a1c7b568842ec4a034c54fa04631658837',
 'msg_neutral': '4f5aaa1624a2f2a00912721638b26e035f72e1012f74d1894e5c7951fd56af17',
 'msg_ok': 'd605cc633a287f31a1b482bfecca9a72a2b502c9aadee5ea8324f09bedcfbb2a',
 'polish_enabled': '725b22a39b6f77eb45946199ccd788ab232b093868c1bb54a388d51032a22267',
 'prompt_from_file': 'af5a28b29a8f6aab09a6454814b596dc74bccfc6ff8f43c6ba842a198d8250dd',
 'prompt_from_inline_env': '1951ccb5cda27dc618e11afb3217812d0a876c8ac4158b799c9cd6b30f7df063',
 'provider_gemini': 'e52d06a93826e110cc76ec24699bc50bcf071ac3d24509b3b41244d563ffb076',
 'provider_groq': 'ea07cf677142d843d38c54bd1b1cb01bb411b2c8e32649773046d2ff393b6549',
 'provider_meta': '7c52a6a60c4a0fc540004bf079893894c0667cde777277bb32428966be16c3af',
 'provider_none': 'e47fbdc904ea185b024f26285b634b0d0ee7d867486b9f9794e446cb5ee37310',
 'provider_ollama': '6ced6484bbf97a4597cf8ddf38cb43e5fe6ba983b33d36519606f12f35f56b14',
 'provider_openrouter': 'b402db68f6c2033cda1d3c5bcccc64fc6ecff8e6bf6018da6eb389f22a8e87bf',
 'stt_gemini': '64669637b804215cf46cdda455b28810794f8fea0ccc11926d1a740a0cb6a69e'}

# Captured from the pre-refactor tree with every machine-dependent input pinned.
_GOLDEN_PURE_VALUES = {
    "parse_hold_hotkey_default": (("ctrl",), "grave"),
    "parse_hold_hotkey_ai": (("ctrl", "shift"), "grave"),
    "sanitize_hash_tail": "openai/gpt-5.6-luna",
    "sanitize_plain": "plain/model",
    "normalize_key_aliases": ["right ctrl", "left shift", "grave", "ctrl", "f7"],
    "eff_meta": ["m1", "https://api.meta.ai/v1", "k", 1024, "low"],
    "eff_openrouter": ["o1", "https://openrouter.ai/api/v1", "k", 1024, "none"],
    "eff_gemini": ["g1", "https://generativelanguage.googleapis.com", "k", 1024, "medium"],
    "eff_ollama": ["q1", "", "", 1024, ""],
    "eff_none": ["", "", "", 1024, ""],
}

# env -> value written to a temporary .env; optional prompt_txt / system_prompt / present.
_PAGE_STATES = {
    "fresh_empty_env": {"env": {}},
    "provider_meta": {
        "env": {"LLM_PROVIDER": "meta", "META_API_KEY": "sk-meta-secret", "META_MODEL": "muse-test"}
    },
    "provider_openrouter": {
        "env": {
            "LLM_PROVIDER": "openrouter",
            "OPENROUTER_API_KEY": "sk-or-secret",
            "OPENROUTER_MODEL": "openai/test-model",
        }
    },
    "provider_gemini": {
        "env": {"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "sk-gem-secret", "GEMINI_MODEL": "gemini-test"}
    },
    "provider_ollama": {"env": {"LLM_PROVIDER": "ollama", "OLLAMA_MODEL": "qwen-test"}},
    "provider_none": {"env": {"LLM_PROVIDER": "none"}},
    "provider_groq": {"env": {"LLM_PROVIDER": "groq", "GROQ_API_KEY": "fake-test-key", "GROQ_MODEL": "openai/gpt-oss-120b"}},
    "polish_enabled": {"env": {"LLM_PROVIDER": "groq", "POLISH_DICTATION": "true", "POLISH_MODEL": "polish/model", "AI_CLIPBOARD_IMAGE": "true"}},
    "history_and_custom": {
        "env": {
            "LLM_PROVIDER": "openrouter",
            "OPENROUTER_MODEL_HISTORY": "alpha,beta,alpha",
            "META_MODEL_HISTORY": "one,two",
            "GEMINI_MODEL_HISTORY": "g1,g2",
            "OLLAMA_MODEL_HISTORY": "o1",
            "OPENROUTER_REASONING_EFFORT": "law",
            "OPENROUTER_PROVIDER_SORT": "price",
            "LLM_MAX_TOKENS": "2048",
            "LLM_NUM_CTX": "4096",
            "LLM_API_BASE": "http://localhost:11434",
        }
    },
    "hotkey_short": {"env": {"HOTKEY_TOGGLE": "false", "LLM_PROVIDER": "none"}},
    "stt_gemini": {
        "env": {"STT_PROVIDER": "gemini", "GEMINI_TRANSCRIBE_MODE": "verbatim", "LLM_PROVIDER": "none"}
    },
    "prompt_from_file": {"env": {"LLM_PROVIDER": "none"}, "prompt_txt": "PROMPT-FROM-FILE-MARKER"},
    "prompt_from_inline_env": {"env": {"LLM_PROVIDER": "none", "SYSTEM_PROMPT": "INLINE-PROMPT-MARKER"}},
    "msg_ok": {"env": {"LLM_PROVIDER": "none"}, "message": "Saved.", "message_kind": "ok"},
    "msg_err": {"env": {"LLM_PROVIDER": "none"}, "message": "Could not write.", "message_kind": "err"},
    "msg_neutral": {"env": {"LLM_PROVIDER": "none"}, "message": "Hello there", "message_kind": "neutral"},
    # (available, enabled) of the Windows admin-windows switch; the default pin is (True, False).
    "admin_on": {"env": {"LLM_PROVIDER": "none"}, "admin": (True, True)},
    "admin_unavailable": {"env": {"LLM_PROVIDER": "none"}, "admin": (False, False)},
}

_PROVIDER_ATTRS = {
    "meta": {
        "LLM_PROVIDER": "meta",
        "META_MODEL": "m1",
        "META_API_KEY": "k",
        "META_REASONING_EFFORT": "low",
    },
    "openrouter": {
        "LLM_PROVIDER": "openrouter",
        "OPENROUTER_MODEL": "o1",
        "OPENROUTER_API_KEY": "k",
        "OPENROUTER_REASONING_EFFORT": "high",
    },
    "gemini": {
        "LLM_PROVIDER": "gemini",
        "GEMINI_MODEL": "g1",
        "GEMINI_API_KEY": "k",
        "GEMINI_THINKING_LEVEL": "medium",
    },
    "ollama": {"LLM_PROVIDER": "ollama", "OLLAMA_MODEL": "q1"},
    "none": {"LLM_PROVIDER": "none"},
}


def _render_page(state: dict) -> str:
    """Render ``setup_web._page()`` with every machine-dependent input pinned."""
    with tempfile.TemporaryDirectory(prefix="odicto-equiv-") as tmp:
        return _render_page_in(state, tmp)


def _render_page_in(state: dict, tmp: str) -> str:
    prompt_dir = os.path.join(tmp, "prompts")
    os.makedirs(prompt_dir)
    if state.get("prompt_txt"):
        with open(os.path.join(prompt_dir, "prompt.txt"), "w", encoding="utf-8") as handle:
            handle.write(state["prompt_txt"])
    env_path = os.path.join(tmp, ".env")
    with open(env_path, "w", encoding="utf-8") as handle:
        for key, value in state.get("env", {}).items():
            handle.write("%s=%s\n" % (key, value))

    with contextlib.ExitStack() as stack:
        # Reproduce the source-install default even if tests route runtime data
        # elsewhere. The prompt directory below still contains only this fixture.
        stack.enter_context(mock.patch.object(config, "DATA_ROOT", config.ROOT))
        stack.enter_context(mock.patch.dict(os.environ, {"ODICTO_MANAGED_HOME": tmp if state.get("managed") else ""}))
        stack.enter_context(mock.patch.object(setup_web.managed_autostart, "is_on", lambda home: state.get("sign_in", False)))
        stack.enter_context(mock.patch.object(config, "_prompt_dir", lambda: prompt_dir))
        stack.enter_context(mock.patch.object(setup_web, "ENV_PATH", env_path))
        # The VERSION file and the Windows admin marker differ per checkout and machine.
        stack.enter_context(mock.patch.object(setup_web, "app_version", lambda: "9.9.9"))
        admin = state.get("admin", (True, False))
        stack.enter_context(mock.patch.object(setup_web, "_admin_mode_state", lambda: admin))
        sink = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(sink))
        stack.enter_context(contextlib.redirect_stderr(sink))
        return setup_web._page(state.get("message", ""), state.get("message_kind", "neutral"))


def _pure_values() -> dict:
    """Deterministic config values. See the module docstring on why each pin is required."""
    config_cls = config.Config
    out: dict = {}
    global_pins = (
        (config, "_PRESENT_AT_IMPORT", frozenset()),
        (config_cls, "LLM_MODEL", ""),
        (config_cls, "LLM_API_BASE", ""),
        (config_cls, "LLM_REASONING_EFFORT", ""),
        (config_cls, "LLM_MAX_TOKENS", "1024"),
        (config_cls, "META_API_BASE", ""),
        (config_cls, "OPENROUTER_API_BASE", ""),
    )
    with contextlib.ExitStack() as stack:
        for target, attr, value in global_pins:
            stack.enter_context(mock.patch.object(target, attr, value))
        sink = io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(sink))
        stack.enter_context(contextlib.redirect_stderr(sink))

        out["parse_hold_hotkey_default"] = config.parse_hold_hotkey("ctrl+grave")
        out["parse_hold_hotkey_ai"] = config.parse_hold_hotkey("ctrl+shift+grave")
        out["sanitize_hash_tail"] = config._sanitize_model_id("openai/gpt-5.6-luna#oops")
        out["sanitize_plain"] = config._sanitize_model_id("  plain/model  ")
        out["normalize_key_aliases"] = [
            config.normalize_key_name(key)
            for key in ("right ctrl", "left shift", "grave", "ctrl", "f7")
        ]
        for label, attrs in _PROVIDER_ATTRS.items():
            with contextlib.ExitStack() as inner:
                for key, value in attrs.items():
                    inner.enter_context(mock.patch.object(config_cls, key, value))
                out["eff_%s" % label] = [
                    config_cls.effective_llm_model(),
                    config_cls.effective_llm_api_base(),
                    config_cls.effective_api_key(),
                    config_cls.effective_max_output_tokens(),
                    config_cls.effective_reasoning_effort(),
                ]
    return out


def _normalized(values: dict) -> str:
    """Tuples compare unequal to lists, either of which json round-trips; compare as JSON."""
    return json.dumps(values, sort_keys=True, default=str)


def _top_level_exports(tree: ast.Module):
    """Names a star-import would pick up, plus the modules it would star-import from."""
    names, stars = set(), []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    if node.module:
                        stars.append(node.module)
                else:
                    names.add(alias.asname or alias.name)
    return {name for name in names if not name.startswith("_")}, stars


def _backend_exports(module_name: str, seen=None) -> set:
    """The set of names ``from platforms.<backend> import *`` would bind.

    Uses ``__all__`` when the module declares one, otherwise walks the module's own
    top-level names and recurses through its star-imports (windows.py/linux.py pull
    most of their surface from _keyboard.py).
    """
    seen = seen if seen is not None else set()
    if module_name in seen:
        return set()
    seen.add(module_name)
    relative = module_name.replace("platforms.", "", 1)
    path = os.path.join(APP_ROOT, "platforms", *relative.split(".")) + ".py"
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read(), path)

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    return {el.value for el in node.value.elts if isinstance(el, ast.Constant)}

    names, stars = _top_level_exports(tree)
    for star in stars:
        if star.startswith("platforms."):
            names |= _backend_exports(star, seen)
    return names


def _referenced_platform_names() -> set:
    """Every ``platforms.<name>`` / ``from platforms import <name>`` in the repo."""
    names = set()
    for dirpath, dirnames, filenames in os.walk(APP_ROOT):
        dirnames[:] = [d for d in dirnames if d not in {".venv", "__pycache__", ".git", "node_modules"}]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = os.path.join(dirpath, filename)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), path)
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "platforms"
                ):
                    names.add(node.attr)
                elif isinstance(node, ast.ImportFrom) and node.module == "platforms":
                    names.update(alias.name for alias in node.names)
    return names


class TestSetupPageEquivalence(unittest.TestCase):
    """The setup page must render byte-for-byte identically to its recorded golden."""

    def test_page_matches_pre_refactor_golden(self) -> None:
        for name, state in _PAGE_STATES.items():
            with self.subTest(state=name):
                page = _render_page(state)
                digest = hashlib.sha256(page.encode("utf-8")).hexdigest()
                if digest != _GOLDEN_PAGE_HASHES[name]:
                    dump = os.path.join(tempfile.gettempdir(), "odicto-page-%s.html" % name)
                    with open(dump, "w", encoding="utf-8") as handle:
                        handle.write(page)
                    self.fail(
                        "state %r no longer renders identically\n  expected sha256 %s\n"
                        "  actual   sha256 %s\n  rendered page written to %s"
                        % (name, _GOLDEN_PAGE_HASHES[name], digest, dump)
                    )

    def test_goldens_cover_every_state(self) -> None:
        """Guards against a state being added without capturing its golden."""
        self.assertEqual(sorted(_PAGE_STATES), sorted(_GOLDEN_PAGE_HASHES))

    def test_every_provider_is_rendered(self) -> None:
        hashes = [_GOLDEN_PAGE_HASHES["provider_%s" % p] for p in ("meta", "openrouter", "gemini", "ollama", "groq")]
        self.assertEqual(len(set(hashes)), 5, "each provider must render a distinct page")


class TestConfigEquivalence(unittest.TestCase):
    """Cascade resolvers and helpers must return exactly the pre-refactor values."""

    def test_pure_values_match_pre_refactor_golden(self) -> None:
        actual = _pure_values()
        self.assertEqual(_normalized(_GOLDEN_PURE_VALUES), _normalized(actual))

    def test_provider_specific_override_beats_generic(self) -> None:
        with mock.patch.object(config, "_PRESENT_AT_IMPORT", frozenset()), mock.patch.object(
            config.Config, "LLM_PROVIDER", "meta"
        ), mock.patch.object(config.Config, "META_MODEL", "specific"), mock.patch.object(
            config.Config, "LLM_MODEL", "generic"
        ):
            self.assertEqual("specific", config.Config.effective_llm_model())

    def test_generic_tier_applies_when_provider_key_is_blank(self) -> None:
        with mock.patch.object(config, "_PRESENT_AT_IMPORT", frozenset()), mock.patch.object(
            config.Config, "LLM_PROVIDER", "meta"
        ), mock.patch.object(config.Config, "META_MODEL", ""), mock.patch.object(
            config.Config, "LLM_MODEL", "generic"
        ):
            self.assertEqual("generic", config.Config.effective_llm_model())

    def test_builtin_default_is_the_last_tier(self) -> None:
        with mock.patch.object(config, "_PRESENT_AT_IMPORT", frozenset()), mock.patch.object(
            config.Config, "LLM_PROVIDER", "meta"
        ), mock.patch.object(config.Config, "META_MODEL", ""), mock.patch.object(
            config.Config, "LLM_MODEL", ""
        ):
            self.assertEqual(config.ENV_DEFAULTS["META_MODEL"], config.Config.effective_llm_model())


class TestPlatformExportSurface(unittest.TestCase):
    """Guard for the declared platform interface (see docs/architecture.md).

    This is an ``ast`` scan rather than an import on purpose: ``platforms.KEY_DOWN``
    and ``platforms.KEY_UP`` are read *inside* the hotkey handlers in main.py, which
    only run when the real global hook fires. A backend ``__all__`` that drops them
    passes ``import main`` and all of test_units on every OS, and fails only in
    production - so this scan is the only gate that catches it.
    """

    def test_every_referenced_name_is_exported_by_the_active_backend(self) -> None:
        backend = _BACKEND_FOR_PLATFORM.get(sys.platform, "linux")
        required = _referenced_platform_names() - _SUBMODULE_NAMES - _BASE_REEXPORTS
        exported = _backend_exports("platforms.%s" % backend)
        missing = sorted(required - exported)
        self.assertEqual(
            [],
            missing,
            "platforms.%s must export these names (referenced elsewhere in the repo): %s"
            % (backend, missing),
        )

    def test_key_constants_are_exported(self) -> None:
        """The specific production-only failure mode: these are read inside handlers."""
        backend = _BACKEND_FOR_PLATFORM.get(sys.platform, "linux")
        exported = _backend_exports("platforms.%s" % backend)
        for name in ("KEY_DOWN", "KEY_UP"):
            self.assertIn(name, exported, "%s must be exported by platforms.%s" % (name, backend))


class TestTokenSubstitutionIsSinglePass(unittest.TestCase):
    """Substitution is one pass over the template only.

    The pre-refactor code chained ``page.replace(...)`` calls, which re-scanned values they
    had already inserted. A prompt or status message containing a literal token name was
    therefore silently corrupted. These are property assertions rather than golden hashes,
    because the *old* output for these inputs was the corrupt one - there is no worthwhile
    byte-identity to preserve.
    """

    def test_prompt_containing_a_token_name_survives(self) -> None:
        literal = "__MODEL_DEFAULTS_JSON__"
        page = _render_page({"env": {"LLM_PROVIDER": "none", "SYSTEM_PROMPT": "keep %s literal" % literal}})
        self.assertIn("keep %s literal" % literal, page)

    def test_status_message_containing_a_token_name_survives(self) -> None:
        literal = "__SYSTEM_PROMPT__"
        page = _render_page(
            {
                "env": {"LLM_PROVIDER": "none"},
                "message": "failed on %s" % literal,
                "message_kind": "err",
            }
        )
        self.assertIn("failed on %s" % literal, page)

    def test_template_file_is_shipped_in_assets(self) -> None:
        """setup_web loads the asset from the install root, never the CWD."""
        path = os.path.join(REPO_ROOT, "assets", "setup_template.html")
        self.assertTrue(os.path.isfile(path), "setup_template.html must be shipped in assets/")


class TestDocumentationConsistency(unittest.TestCase):
    """The generated parts of docs/architecture.md must match the source."""

    def test_module_graph_is_not_stale(self) -> None:
        import subprocess

        tool = os.path.join(REPO_ROOT, "tools", "module_graph.py")
        result = subprocess.run(
            [sys.executable, tool, "--check"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(
            0,
            result.returncode,
            "module graph is stale - run: python tools/module_graph.py --write\n%s%s"
            % (result.stdout, result.stderr),
        )


class TestSendTextCap(unittest.TestCase):
    """Regression guard for the 256-character cap that a de-dup could silently drop."""

    def test_over_cap_text_is_rejected_without_typing(self) -> None:
        import platforms

        # Returns False *before* any key injection, so this cannot type into the desktop.
        self.assertFalse(platforms.send_text("x" * 257))

    def test_empty_text_is_a_no_op(self) -> None:
        import platforms

        self.assertTrue(platforms.send_text(""))


if __name__ == "__main__":
    unittest.main()
