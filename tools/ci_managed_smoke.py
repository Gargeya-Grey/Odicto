"""Real staged-venv/update checks using a committed archive on disposable OS runners."""
import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.request
from unittest.mock import patch
import zipfile

from ci_install_restart_check import check as install_restart_check


def setup_handoff(manager, update, BusyError, launcher=None):
    children = []
    real_popen = subprocess.Popen
    adapter = ("import runpy,sys,webbrowser;webbrowser.open=lambda *a,**k:False;"
               "sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')")

    def spawn(command, *args, **kwargs):
        if isinstance(command, list) and command[-1] == "_managed-setup":
            command = [command[0], "-u", "-c", adapter, *command[1:]]
            kwargs["stdout"] = subprocess.DEVNULL
            child = real_popen(command, *args, **kwargs)
            children.append(child)
            return child
        return real_popen(command, *args, **kwargs)

    def open_setup():
        with redirect_stdout(io.StringIO()) as output:
            assert manager.run(["setup"], automatic_updates=False) == 0
        match = re.search(r"http://127\.0\.0\.1:(\d+)", output.getvalue())
        if not match:
            raise AssertionError("The managed launcher did not print the Setup address")
        return match[0], int(match[1])

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        try:
            with patch.dict(os.environ, SETUP_PORT=str(port)), patch.object(subprocess, "Popen", side_effect=spawn):
                url, bound = open_setup()
                assert port < bound < port + 10
                deadline = time.monotonic() + 30
                while True:
                    try:
                        with urllib.request.urlopen(f"{url}/status", timeout=2) as response:
                            status = json.load(response)
                        assert status["service"] == "odicto-setup"
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Managed Setup did not serve HTTP after its lease handoff")
                        time.sleep(0.1)
                if launcher is None:
                    assert open_setup() == (url, bound)
                else:
                    # Exercise the generated shell launcher through a symlink outside its install.
                    # The already-running Setup performs the HTTP work; no browser is needed on CI.
                    completed = subprocess.run([str(launcher), "setup"], capture_output=True,
                                               text=True, timeout=60, cwd=launcher.parent,
                                               env=dict(os.environ, BROWSER="/usr/bin/true"))
                    if completed.returncode or url not in completed.stdout:
                        raise RuntimeError("The linked Mac launcher did not reopen Setup: "
                                           + (completed.stderr or completed.stdout).strip())
                try:
                    manager.activate(update)
                except BusyError:
                    pass
                else:
                    raise AssertionError("An actual open managed Setup did not block activation")
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Managed installation smoke runs only on disposable CI machines")
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    if args.root.exists() or runner_temp not in args.root.resolve().parents:
        raise RuntimeError("Managed smoke needs a new directory inside RUNNER_TEMP")
    sys.path.insert(0, str(Path(__file__).resolve().parent / "distribution"))
    from manager import Manager, Release, BusyError
    source = args.archive.read_bytes()
    with zipfile.ZipFile(io.BytesIO(source)) as archive:
        version = archive.read("Odicto/VERSION").decode().strip()
        major, minor, patch = map(int, version.split("."))
        future = f"{major}.{minor}.{patch + 1}"
        destination = io.BytesIO()
        with zipfile.ZipFile(destination, "w") as package:
            for item in archive.infolist():
                contents = (future + "\n").encode() if item.filename == "Odicto/VERSION" else archive.read(item)
                package.writestr(item, contents)
    fixtures = {}
    releases = []
    for current, contents in ((version, source), (future, destination.getvalue())):
        tag = "v" + current
        name = f"Odicto-{tag}.zip"
        base = f"https://github.com/Gargeya-Grey/Odicto/releases/download/{tag}/{name}"
        fixtures[base] = contents
        fixtures[base + ".sha256"] = (hashlib.sha256(contents).hexdigest() + "  " + name + "\n").encode()
        releases.append(Release(tag, base, base + ".sha256"))

    def fetch(url, maximum):
        contents = fixtures[url]
        if len(contents) > maximum:
            raise RuntimeError("Fixture exceeded download limits")
        return contents

    manager = Manager(args.root, fetch=fetch)
    manager.initialize()
    original = manager.stage(releases[0])
    manager.activate(original)
    manager.initialize_settings(original)
    settings = {".env": b"POLISH_HOTKEY=\n", "prompt.txt": b"synthetic retained prompt\n",
                "user-note.txt": b"unknown user file stays untouched\n"}
    for name, contents in settings.items():
        (manager.data / name).write_bytes(contents)
    assert manager.run(["version"], automatic_updates=False) == 0
    update = manager.stage(releases[1])
    manager.install_launchers()
    mac_launcher = None
    if sys.platform == "darwin":
        bin_dir = manager.home.parent / "Odicto linked bin"
        bin_dir.mkdir()
        mac_launcher = bin_dir / "odicto"
        mac_launcher.symlink_to(manager.home / "bin" / "odicto")
        result = subprocess.run([str(mac_launcher), "version"], capture_output=True,
                                text=True, timeout=60, cwd=bin_dir)
        if result.returncode or version not in result.stdout:
            raise RuntimeError("The linked Mac launcher did not report the installed version: "
                               + (result.stderr or result.stdout).strip())
    setup_handoff(manager, update, BusyError, mac_launcher)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    from state_lock import StateLease
    for name in ("dictation.lock", "setup.lock"):
        with StateLease(manager.data / name):
            try:
                manager.activate(update)
            except BusyError:
                pass
            else:
                raise AssertionError(f"Activation ignored the actual {name} writer lease")
        assert manager.active()["directory"] == original["directory"]
    manager.activate(update)
    assert manager.active()["directory"] == update["directory"]
    assert manager.run(["version"], automatic_updates=False) == 0
    manager.rollback()
    assert manager.active()["directory"] == original["directory"]
    args.evidence.mkdir(parents=True, exist_ok=True)
    install_restart_check(manager, original, update, args.evidence / "install-restart.txt")
    for name, contents in settings.items():
        assert (manager.data / name).read_bytes() == contents, f"Update changed {name}"
    (args.evidence / "managed-update.json").write_text(json.dumps({"pass": True,
        "source_sha": os.environ.get("GITHUB_SHA"), "actual_dependency_install": True,
        "versioned_venv_locations": [original["directory"], update["directory"]],
        "checks": ["initial activation", "installed version CLI", "managed Setup HTTP after launch handoff",
                   "launcher prints the actual Setup address even with child output hidden",
                   "second managed Setup reuses existing server", "actual Setup blocks update", "runtime lease blocks update",
                   "Setup lease blocks update", "activation", "rollback",
                   "Setup installs the waiting release, restarts Odicto and comes back on its address",
                   "Odicto comes back after a crash and stays stopped after a stop",
                   "settings and unknown-file preservation"],
        "mac_linked_launcher": "version and Setup handoff passed" if mac_launcher else "not applicable",
        "limits": ["Future-version fixture changes VERSION only in the committed archive",
                   "No physical microphone, permissions or global-hook start",
                   "A stand-in for the dictation, without shortcuts and microphone, in the install and restart check",
                   "On Windows that check assumes a person's normal rights, because the runner is an administrator"]},
                  indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
