"""The Odicto app of a Mac (`~/Applications/Odicto.app`), and the commands that run inside it.

macOS gives Accessibility, Input Monitoring and the microphone to the app that started a program, and shows that app
in System Settings. Started from a terminal Odicto is "Terminal", started at sign-in it is a helper named "uv". This
small app gives Odicto one name, one icon and one set of permissions, however it is started.

`forward` runs in a terminal or at sign-in: it opens the app, gives it the command and shows what the command prints.
`serve` runs in the app. The reasons are in docs/engineering-notes.md, "The Mac app".
"""
from __future__ import annotations

import codecs
import contextlib
import json
import os
from pathlib import Path
import plistlib
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from tools.distribution.watch import alive as _alive

NAME = "Odicto.app"
IDENTIFIER = "com.odicto.app"
# macOS ties the permissions to the exact files of the app. A new number builds it again on every Mac, and every
# person must then turn on all three permissions again.
VERSION = "1"
SUPPORT = "Library/Application Support/Odicto"
REQUESTS = "mac-requests"
COMMANDS = ("start", "setup", "restart")
FLAGS = ("--no-auto-updates", "--install-waiting", "--after-crash")
CLAIM_SECONDS = 60.0
REOPEN_SECONDS = 5.0
FRESH_SECONDS = 2 * CLAIM_SECONDS
_INSIDE = b"/" + NAME.encode() + b"/Contents/MacOS/"

# One text for every Mac: it finds the install through $HOME, so no path is quoted into it. $PPID is the app itself.
# pgrep ends with 1 when nothing of Odicto runs any more. Then the app has no reason to stay open.
SCRIPT = rf"""on openOdicto()
	try
		do shell script "test -x \"$HOME/{SUPPORT}/bin/odicto\""
	on error
		activate
		display alert "Odicto could not open." message "Run the Odicto installer again."
		quit
		return
	end try
	do shell script "ODICTO_MAC_APP=$PPID \"$HOME/{SUPPORT}/bin/odicto\" open >/dev/null 2>&1 &"
end openOdicto

on run
	openOdicto()
end run

on reopen
	openOdicto()
end reopen

on idle
	try
		do shell script "/usr/bin/pgrep -U \"$(/usr/bin/id -u)\" -f '/{SUPPORT}/' >/dev/null; [ $? -ne 1 ]"
	on error
		quit
	end try
	return 30
end idle
"""


def location(home) -> Path | None:
    """Where the app of this install belongs. Only the standard home of a Mac account has one.

    The account decides, not $HOME: the app gets its own $HOME from macOS, so with another one it would find nothing."""
    if sys.platform != "darwin":
        return None
    import pwd

    person = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return person / "Applications" / NAME if Path(home) == (person / SUPPORT).resolve() else None


def _info(app) -> dict:
    try:
        return plistlib.loads((Path(app) / "Contents/Info.plist").read_bytes())
    except Exception:  # no app, or one that nobody can read: not ours
        return {}


def ensure(home, icon) -> bool:
    """Make the app when it is missing or older. True when it was made."""
    app = location(home)
    if app is None:
        return False
    if os.path.lexists(app):
        info = _info(app)
        if info.get("CFBundleIdentifier") != IDENTIFIER:
            raise RuntimeError(f"{app} is another app and was kept.")
        if info.get("CFBundleVersion") == VERSION:
            return False
    build(app, icon)
    return True


def build(app, icon) -> None:
    """osacompile and codesign are part of macOS itself, so no developer tools are needed."""
    app.parent.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".odicto-", dir=app.parent))
    try:
        made, source = work / NAME, work / "odicto.applescript"
        source.write_text(SCRIPT, encoding="utf-8")
        _tool("/usr/bin/osacompile", "-s", "-o", made, source)
        contents, resources = made / "Contents", made / "Contents/Resources"
        info = {key: value for key, value in _info(made).items()
                if not key.endswith("UsageDescription") and key != "CFBundleIconName"}
        info.update(CFBundleIdentifier=IDENTIFIER, CFBundleName="Odicto", CFBundleDisplayName="Odicto",
                    CFBundleVersion=VERSION, CFBundleIconFile="Odicto", LSUIElement=True,
                    NSMicrophoneUsageDescription="Odicto turns what you say into text.")
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        for other in ("applet.icns", "Assets.car"):
            (resources / other).unlink(missing_ok=True)
        shutil.copyfile(icon, resources / "Odicto.icns")
        _tool("/usr/bin/codesign", "--force", "--sign", "-", "--identifier", IDENTIFIER, made)
        if os.path.lexists(app):
            os.rename(app, work / "older.app")
        os.rename(made, app)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _tool(*command) -> None:
    result = subprocess.run([str(part) for part in command], stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, errors="replace", timeout=120)
    if result.returncode:
        raise RuntimeError(f"{command[0]} ended with {result.returncode}: {result.stderr.strip()[-300:]}")


def is_app(pid) -> bool:
    """This process is an open Odicto app. The number alone proves nothing: macOS gives it away again."""
    try:
        shown = subprocess.run(["/bin/ps", "-o", "comm=", "-p", str(int(pid))], capture_output=True, timeout=5).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return _INSIDE in shown


def inside() -> bool:
    """The app started this process, and it is still open."""
    return is_app(os.environ.get("ODICTO_MAC_APP", ""))


def orphaned(data) -> bool:
    """Odicto runs, but the app that started it has closed."""
    health = _get(Path(data) / "dictation-health.json") or {}
    app, pid = health.get("mac_app"), health.get("pid")
    return bool(app) and isinstance(pid, int) and _alive(pid) and not is_app(app)


def permitted() -> bool:
    """This process may already use the keyboard: a terminal that got both permissions before there was an app."""
    try:
        checks = runpy.run_path(str(Path(__file__).resolve().parents[2] / "app/platforms/preflight.py"))
        return not checks["_macos_accessibility"]() and not checks["_macos_input_monitoring"]()
    except Exception:
        return False


def _is_open() -> bool:
    try:
        return subprocess.run(["/usr/bin/pgrep", "-U", str(os.getuid()), "-f", _INSIDE.decode()],
                              capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _open(app) -> bool:
    try:
        return subprocess.run(["/usr/bin/open", "-g", str(app)], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _put(path, value) -> None:
    """Write a small file in one step, so nobody reads half of it."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    os.replace(temporary, path)


def _get(path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _needed(home) -> Path | None:
    """The app of this install, when only the app has the permissions that a command needs."""
    app = location(home)
    ours = app is not None and _info(app).get("CFBundleIdentifier") == IDENTIFIER
    return app if ours and not inside() and not permitted() else None


def click(home) -> bool:
    """Do in a terminal what a click on the icon does. False when the command should run here."""
    app = _needed(home)
    return app is not None and _open(app)


def forward(home, command, flags) -> int | None:
    """Run one manager command in the app. Its exit code, or None when the command should run here."""
    app = _needed(home)
    if app is None:
        return None
    folder = Path(home) / REQUESTS
    folder.mkdir(mode=0o700, exist_ok=True)
    request = folder / f"{uuid.uuid4().hex}.ask"
    taken = request.with_suffix(".run")
    try:
        _put(request, {"command": list(command), "flags": list(flags)})
        end, again, opened = time.monotonic() + CLAIM_SECONDS, 0.0, False
        while not taken.exists():
            now = time.monotonic()
            if now >= again and not (opened and _is_open()):
                opened, again = _open(app), now + REOPEN_SECONDS
            if not opened or now >= end:
                try:
                    request.unlink()
                    return None
                except FileNotFoundError:
                    pass  # taken in this moment
            time.sleep(0.1)
        return _relay(request)
    finally:
        for path in folder.glob(f"{request.stem}.*"):
            path.unlink(missing_ok=True)


def _relay(request) -> int:
    """Show what the command prints in the app until it ends."""
    streams = [(request.with_suffix(suffix), stream, codecs.getincrementaldecoder("utf-8")("replace"))
               for suffix, stream in ((".out", sys.stdout), (".err", sys.stderr))]
    shown = [0, 0]
    while True:
        done, app = _get(request.with_suffix(".done")), _get(request.with_suffix(".run"))
        for index, (path, stream, decoder) in enumerate(streams):
            try:
                with open(path, "rb") as source:
                    source.seek(shown[index])
                    data = source.read()
            except OSError:
                continue
            if data:
                shown[index] += len(data)
                stream.write(decoder.decode(data))
                stream.flush()
        if done is not None:
            return int(done["code"])
        if app is not None and "pid" in app and not _alive(app["pid"]):
            return 1
        time.sleep(0.2)


def serve(home) -> bool:
    """Run the commands that wait for the app. True when there was one."""
    folder, served = Path(home) / REQUESTS, False
    for request in sorted(folder.glob("*.ask")):
        taken = request.with_suffix(".run")
        try:
            fresh = time.time() - request.stat().st_mtime < FRESH_SECONDS
            os.rename(request, taken)
        except OSError:
            continue  # another opening of the app took it
        wanted = _get(taken) or {}
        command, flags = wanted.get("command"), wanted.get("flags")
        if not fresh or command not in [[name] for name in COMMANDS] or not set(flags or ()) <= set(FLAGS):
            taken.unlink(missing_ok=True)
            continue
        _put(taken, {"pid": os.getpid()})
        served = True
        with open(request.with_suffix(".out"), "wb") as out, open(request.with_suffix(".err"), "wb") as err:
            code = subprocess.run([sys.executable, str(Path(home) / "launcher.py"), "run", *(flags or ()), *command],
                                  stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=str(home)).returncode
        _put(request.with_suffix(".done"), {"code": code})
    for path in folder.glob("*"):  # what a terminal that was closed left behind
        with contextlib.suppress(OSError):
            if time.time() - path.stat().st_mtime > 3600:
                path.unlink()
    return served
