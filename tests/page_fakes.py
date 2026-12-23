"""The whole Setup page in Node: its real markup and its whole script, for tests of what a person does on it.

`use_page` opens the page as Setup would send it and runs a few lines of JavaScript with it. The lines set `out`.
They speak in `press('#start_button')`, `write('#sheet_find', 'hin')`, `await key('Enter')`, `text('#hero')`,
`give('#sub_file', 'talk.m4a', 'audio/mp4')`, `shows(node)`, `focused()` and `await wait(ms)`; `SAVED` is the names of
the files the page saved, `CALLS` what it asked its server for, `ANSWERS` what the server says next: a value, a list
(one after the other, the last one stays), None for no answer, or a function.
`$status` in an answer is its HTTP status and `$after` how many milliseconds it takes. page_fakes.js is the browser:
it has no layout and no styles, so how the page looks is no part of it.
"""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.test_equivalence import _render_page

BROWSER = Path(__file__).with_name("page_fakes.js")
NODE = shutil.which("node")
needs_node = unittest.skipUnless(NODE, "node is needed to run the page's logic")

OFF = {"service": "odicto-setup", "version": "9.9.9", "running": False, "ready": False, "state": "", "microphone": "",
       "admin": False, "waiting_for": "", "waiting_detail": "", "permission": None, "mac_permissions_ready": False,
       "notices": [], "crashed_at": None, "update": {"version": "", "state": ""}, "run": 1, "graphics_card": False}
READY = {**OFF, "running": True, "ready": True, "state": "IDLE", "microphone": "USB Microphone"}
CHOSEN = {"WHISPER_MODEL_SIZE": "small"}   # a person who has answered the first questions: no first minute

AMERICAN = {**{"Key" + letter: letter.lower() for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
            **{"Digit" + digit: digit for digit in "1234567890"},
            "Backquote": "`", "Minus": "-", "Equal": "=", "BracketLeft": "[", "BracketRight": "]", "Backslash": "\\",
            "Semicolon": ";", "Quote": "'", "Comma": ",", "Period": ".", "Slash": "/"}


@functools.lru_cache(maxsize=None)
def _page(state: str) -> str:
    return _render_page(json.loads(state))


def model(name: str, label: str, size: float, downloaded: bool = False, **more) -> dict:
    return {"id": name, "label": label, "family": "Whisper", "engine": "whisper", "downloaded": downloaded,
            "bytes_on_disk": size if downloaded else 0, "approx_bytes": size, "available": True, "note": "",
            "memory_note": "", "used_by_dictation": False, "languages": None, **more}


def models(*downloaded: str, job=None) -> dict:
    rows = [model("tiny.en", "Draft (English)", 75e6, languages=["en"]), model("base", "Standard", 145e6),
            model("small", "Higher", 484e6), model("large-v3-turbo", "Best", 1.6e9),
            model("cohere-nano", "Cohere Transcribe 2 Nano", 722e6, family="Cohere", engine="cohere",
                  languages="ar de el en es fr it ja ko nl pl pt vi zh".split())]
    for row in rows:
        if row["id"] in downloaded:
            row.update(downloaded=True, bytes_on_disk=row["approx_bytes"])
    return {"ok": True, "models": rows, "job": job or {}, "downloaded": len(downloaded),
            "bytes_on_disk": sum(row["bytes_on_disk"] for row in rows)}


def use_page(steps: str, *, env=None, page=None, status=None, answers=None, answers_code="", platform="Win32",
             layout=AMERICAN, **browser):
    """Open the page with these saved settings, run the steps, give back what they put into `out`.

    `page` is what else Setup knows when it sends the page: managed, sign_in, admin, message, message_kind, prompt_txt.
    """
    replies = {"/status": status or OFF, "/audio/devices": {"ok": True, "devices": [], "selected": ""},
               "/local-models": models(), "/shortcuts/check": {"ok": True, "message": ""}, **(answers or {})}
    markup = _page(json.dumps({"env": CHOSEN if env is None else env, **(page or {})}))
    told = {"page": markup, "steps": steps, "answers": replies, "answers_code": answers_code, "platform": platform,
            "layout": layout, **browser}
    done = subprocess.run([NODE, str(BROWSER)], input=json.dumps(told), capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])
