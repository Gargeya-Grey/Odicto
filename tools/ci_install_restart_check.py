"""The buttons Restart and Install and restart of Setup, a crash and a stop, with real processes.

ci_managed_smoke.py calls it with two staged releases. The commands, the manager, Setup and the crash watcher are the
real ones. Only the dictation itself is a stand-in: it takes Odicto's lock and reports as Odicto does, without a
shortcut and without a microphone.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request

STAND_IN = '''"""Takes Odicto's place in tools/ci_install_restart_check.py: its lock and its reports, no keys, no microphone."""
import json, os, sys, time
from pathlib import Path

release, data = Path(__file__).resolve().parents[1], Path(os.environ["ODICTO_DATA_ROOT"])
sys.path.insert(0, str(release / "app"))
from state_lock import StateLease

health = data / "dictation-health.json"
with StateLease(data / "dictation.lock"):
    (data / "dictation.pid").write_text(str(os.getpid()), encoding="ascii")
    while True:
        report = {"pid": os.getpid(), "updated_at": time.time(), "code_root": str(release), "state": "IDLE",
                  "launch_token": os.environ.get("ODICTO_LAUNCH_TOKEN"), "initialized": True, "ready": True,
                  "microphone": {"closed": False, "callback_count": 1, "callback_age_s": 0.0}}
        health.with_suffix(".tmp").write_text(json.dumps(report), encoding="utf-8")
        try:
            os.replace(health.with_suffix(".tmp"), health)
        except PermissionError:
            pass  # on Windows, while somebody reads it
        time.sleep(0.5)
'''
# The CI account of Windows is an administrator, for whom Odicto refuses to start. A person has normal rights.
NORMAL_RIGHTS = "\n\ndef _is_user_an_admin():\n    return False\n"
WINDOWS = os.name == "nt"


def _until(what: str, look, seconds: float):
    """Ask until there is an answer. Setup does not answer while it restarts."""
    end = time.monotonic() + seconds
    while True:
        try:
            if answer := look():
                return answer
        except (OSError, ValueError, http.client.HTTPException):
            pass
        if time.monotonic() > end:
            raise AssertionError(f"{what}: not in {seconds:.0f} s")
        time.sleep(0.5)


class _Page:
    """What the page of Setup asks, without a browser."""

    def __init__(self, address: str) -> None:
        self.address = address

    def get(self, path: str, data: bytes | None = None, **headers) -> bytes:
        request = urllib.request.Request(self.address + path, data, headers)
        with urllib.request.urlopen(request, timeout=150) as response:
            return response.read()

    def status(self) -> dict:
        return json.loads(self.get("/status"))

    def ask(self, path: str, data: bytes | None = None) -> dict:
        token = re.search(rb'name="odicto-token" content="([^"]+)"', self.get("/"))[1].decode("ascii")
        return json.loads(self.get(path, data, **{"X-Odicto-Token": token}) or b"{}")


def check(manager, old: dict, new: dict, log: Path) -> None:
    """old is active and new waits. Everything the commands print goes into log."""
    began = time.monotonic()
    launcher = manager.home / "bin" / ("odicto.cmd" if WINDOWS else "odicto")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    environment = dict(os.environ, SETUP_PORT=str(port), BROWSER="cmd.exe /c rem %s" if WINDOWS else "/usr/bin/true")
    old_version, new_version = old["version"][1:], new["version"][1:]

    def odicto(*arguments: str) -> str:
        with log.open("ab") as output:  # a file, because the Odicto that it starts keeps it open
            before = output.tell()
            code = subprocess.run([str(launcher), *arguments], stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                  env=environment, cwd=launcher.parent, timeout=180).returncode
        said = log.read_bytes()[before:].decode("utf-8", "replace")
        assert code == 0, f"odicto {' '.join(arguments)} ended with {code}: {said}"
        return said

    def running() -> int:
        return int((manager.data / "dictation.pid").read_text(encoding="ascii"))

    def done(what: str) -> None:
        print(f"{time.monotonic() - began:6.1f} s  {what}", flush=True)

    for release in (old, new):
        app = manager.release_path(release) / "app"
        (app / "main.py").write_text(STAND_IN, encoding="utf-8")
        with (app / "windows_admin.py").open("a", encoding="utf-8") as module:
            module.write(NORMAL_RIGHTS)

    odicto("auto-updates", "off")
    odicto("start")
    page = _Page(re.search(r"http://127\.0\.0\.1:\d+", odicto("setup"))[0])
    status = page.status()
    assert status["running"] and status["ready"] and status["version"] == old_version, status
    assert status["update"]["version"] == new_version, status
    done(f"Odicto {old_version} and Setup run. {new_version} waits.")

    if sys.platform != "darwin":  # on a Mac, Setup first asks for permissions that a CI machine cannot give
        first = running()
        answer = page.ask("/restart", b"")
        assert answer == {"ok": True, "message": "Odicto restarted."}, answer
        assert running() != first and not manager._pid_alive(first)
        done("Restart started it again.")

    last = running()
    answer = page.ask("/updates/install", b"")
    assert answer["ok"] and answer["restarting"], answer
    status = _until("Setup is back", lambda: (now := page.status())["run"] != answer["run"] and now, 240)
    assert status["running"] and status["version"] == new_version and status["update"] is None, status
    assert manager.active()["directory"] == new["directory"] and not manager._pid_alive(last)
    health = json.loads((manager.data / "dictation-health.json").read_text(encoding="utf-8"))
    assert Path(health["code_root"]).name == new["directory"], health
    result = page.ask("/updates")["result"]
    assert result["ok"] and result["message"] == f"Odicto {new_version} is installed.", result
    done("Install and restart: " + result["message"])

    last = running()
    os.kill(last, signal.SIGTERM if WINDOWS else signal.SIGKILL)
    _until("Odicto is back after a crash", lambda: (now := page.status())["running"] and now["crashed_at"], 90)
    assert running() != last
    done("It crashed and came back.")

    odicto("stop")
    time.sleep(12)  # the watcher looks every 3 seconds and waits 3 more
    assert not page.status()["running"] and not (manager.data / "dictation.pid").exists()
    done("It was stopped and stayed stopped.")

    page.ask("/bye", b"")

    def closed() -> bool:
        with socket.socket() as knock:
            return knock.connect_ex(("127.0.0.1", port)) != 0

    _until("Setup closes after its page", closed, 40)
    done("Setup closed after its page.")
