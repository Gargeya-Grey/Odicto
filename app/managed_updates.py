"""A managed install's updates, for Setup and the running app.

No Qt, and nothing from the manager is imported: the files that tools/distribution/manager.py writes
are only read here, and its commands are started through the install's launcher.py."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

LOOK_EVERY_S = 60 * 60
_NEWS_FOR_S = 15 * 60
_SEMVER_RE = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)
_STAGED_DIR_RE = re.compile(r"v\d+\.\d+\.\d+-[a-f0-9]{12}-[a-f0-9]{8}", re.ASCII)


def semver(value) -> tuple[int, int, int] | None:
    """MAJOR.MINOR.PATCH as a tuple, with surrounding space and one leading "v" removed; None when malformed."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    match = _SEMVER_RE.fullmatch(text)
    return tuple(int(part) for part in match.groups()) if match else None


def _read_json(path: str) -> dict:
    """A managed-install metadata file, read the way the manager reads it: no symlink, 64 KiB at most."""
    if os.path.islink(path) or os.path.getsize(path) > 64 * 1024:
        raise ValueError("unsafe managed metadata")
    with open(path, encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError("managed metadata is not an object")
    return value


def read_marker(home: str) -> dict:
    try:
        return _read_json(os.path.join(home, ".odicto-managed.json"))
    except (OSError, ValueError):
        return {}


def waiting_release(home: str, current: str) -> tuple[str, bool, bool] | None:
    """(version, rolled back before, automatic updates on) of a downloaded release newer than current.

    Reads only, takes no lock: pending.json names the release, its folder holds .odicto-ready.json with
    the same record, and .odicto-managed.json holds automatic_updates and blocked_version."""
    try:
        pending = _read_json(os.path.join(home, "pending.json"))
        version, directory = pending.get("version"), pending.get("directory")
        if (not isinstance(version, str) or not version.startswith("v") or semver(version) is None
                or not isinstance(directory, str) or not _STAGED_DIR_RE.fullmatch(directory)):
            return None
        releases = os.path.join(home, "releases")
        release = os.path.join(releases, directory)
        if os.path.islink(releases) or os.path.islink(release):
            return None
        if os.path.dirname(os.path.realpath(release)) != os.path.realpath(releases):
            return None
        ready = _read_json(os.path.join(release, ".odicto-ready.json"))
        if ready.get("version") != version or ready.get("directory") != directory:
            return None
    except (OSError, ValueError):
        return None
    if semver(version) <= (semver(current) or (0, 0, 0)):
        return None
    marker = read_marker(home)
    return version[1:], marker.get("blocked_version") == version, marker.get("automatic_updates") is not False


def read_result(home: str) -> dict | None:
    """What the last `update --apply` did: version, ok, message (one sentence) and time."""
    try:
        result = _read_json(os.path.join(home, "update-result.json"))
    except (OSError, ValueError):
        return None
    message, when = result.get("message"), result.get("time")
    if not isinstance(message, str) or not message or not isinstance(when, (int, float)):
        return None
    return {"version": str(result.get("version", "")), "ok": result.get("ok") is True,
            "message": message[:300], "time": when}


def take_result(home: str) -> dict | None:
    """read_result, once: Setup shows it and the file goes."""
    result = read_result(home)
    if result:
        try:
            os.remove(os.path.join(home, "update-result.json"))
        except OSError:
            pass
    return result


def _command(home: str, *arguments: str) -> list[str]:
    return [sys.executable, os.path.join(home, "launcher.py"), "update", *arguments]


def _spawn(command: list[str]) -> None:
    """Start the command outside this process's tree, so that stopping Odicto or Setup never reaches it.
    An administrator Setup or owner hands it to the desktop's normal user, as the tray does for Setup."""
    import windows_admin
    from platforms import base

    if windows_admin.caller_is_elevated():
        try:
            windows_admin.spawn_independent_as_shell_user(command)
            return
        except windows_admin.ShellLaunchUncertain:
            return  # it may be running: never start a second one
        except RuntimeError:
            pass
    base.spawn_independent(command)


def install(home: str, reopen_port: int | None = None) -> None:
    """Close Odicto, install the waiting release and start it (`update --apply`). Raises OSError or
    RuntimeError when that cannot be started. With reopen_port, Setup is opened again on that port."""
    reopen = ["--reopen-setup", str(reopen_port)] if reopen_port else []
    _spawn(_command(home, "--apply", *reopen))


class Watch:
    """The running app's hourly look for a newer version, and the news of an install that failed."""

    def __init__(self, home: str, clock=time.time) -> None:
        self.home, self.clock = home, clock
        self._next = clock() + LOOK_EVERY_S  # the start that brought us here has just looked
        self._told = None

    def tick(self) -> str | None:
        """Call often. Returns the sentence about a failed install, once."""
        now = self.clock()
        # Wall-clock time, so a night asleep counts; a clock set back must not push the look away.
        if now >= self._next or self._next - now > LOOK_EVERY_S:
            self._next = now + LOOK_EVERY_S
            try:
                _spawn(_command(self.home, "--automatic-stage"))  # it returns at once when no check is due
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
        result = read_result(self.home)
        if result and not result["ok"] and result["time"] != self._told and 0 <= now - result["time"] < _NEWS_FOR_S:
            self._told = result["time"]
            return result["message"]
        return None
