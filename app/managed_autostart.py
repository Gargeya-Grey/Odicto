"""The one entry that starts Odicto when a person signs in. It points at the stable managed launcher, never a release."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import uuid

# Windows starts it minimised. Values arrive in environment variables, so no path is ever quoted into the script.
_SHORTCUT = """
$ErrorActionPreference = 'Stop'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ODICTO_LINK)
$link.TargetPath = $env:ODICTO_LAUNCHER
$link.Arguments = 'start'
$link.WindowStyle = 7
$link.Save()
"""
_TASK_MANAGER = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"
_OFF_ON_LINUX = {"Hidden=true", "X-GNOME-Autostart-enabled=false"}


def _location():
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents/com.odicto.managed.plist"
    if sys.platform.startswith("linux"):
        return Path.home() / ".config/autostart/odicto-managed.desktop"
    import ctypes

    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 7, None, 0, folder) or not folder.value:  # 7 is the Startup folder
        raise RuntimeError("The Windows Startup folder could not be found")
    return Path(folder.value) / "Odicto managed.lnk"


def _receipt(home: Path) -> dict:
    path = home / "autostart.json"
    if path.is_symlink():
        raise RuntimeError("Startup ownership metadata is a symlink")
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _hash(entry: Path) -> str:
    return hashlib.sha256(entry.read_bytes()).hexdigest()


def _older(owned: dict) -> Path | None:
    """The .cmd file that releases up to 1.14 put into the Startup folder. It opens a black window at every sign-in."""
    entry = Path(owned.get("path", ""))
    ours = entry.suffix == ".cmd" and entry.is_file() and not entry.is_symlink() and _hash(entry) == owned.get("sha256")
    return entry if ours else None


def _linux_command(home: Path) -> str:
    command = str(home / "bin" / "odicto").replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'Exec="{command}" start'


def _is_ours(target: Path, home: Path, owned: dict) -> bool:
    ours = {str(target)}
    if target.suffix == ".lnk":
        ours.add(str(target.with_suffix(".cmd")))  # what 1.14 writes beside the shortcut, after a rollback
    if target.is_symlink() or owned.get("path") not in ours:
        return False
    if target.suffix == ".lnk":  # Windows may write its own details into a shortcut, so its hash proves nothing
        return True
    if _hash(target) in {owned.get("sha256"), owned.get("previous_sha256") if owned.get("pending") is True else None}:
        return True
    # The startup settings of a Linux desktop write into the file to turn it off.
    return sys.platform.startswith("linux") and _linux_command(home).encode() in target.read_bytes().splitlines()


def inspect(home: Path):
    """(the entry, its receipt, whether Odicto's entry is there). An entry that Odicto did not make is an error."""
    home = home.resolve()
    target, owned = _location(), _receipt(home)
    if (target.exists() or target.is_symlink()) and not _is_ours(target, home, owned):
        raise RuntimeError(f"A startup entry that Odicto did not make is in the way and was kept: {target}")
    return target, home / "autostart.json", target.exists() or _older(owned) is not None


def _task_manager(name: str, forget: bool = False) -> bool:
    """Whether Task Manager turned this file of the Startup folder off. An odd first byte in the registry means off."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _TASK_MANAGER, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            off = winreg.QueryValueEx(key, name)[0][0] % 2 == 1
            if forget:
                winreg.DeleteValue(key, name)
            return off
    except (OSError, IndexError, TypeError):
        return False


def is_on(home: Path) -> bool:
    """Whether Odicto starts at the next sign-in. The computer's own startup settings can turn it off too."""
    try:
        home = home.resolve()
        target, _, there = inspect(home)
        if not there:
            return False
        entry = target if target.exists() else _older(_receipt(home))
        if sys.platform == "win32":
            return not _task_manager(entry.name)
        return not _OFF_ON_LINUX & set(entry.read_text(encoding="utf-8", errors="replace").splitlines())
    except (RuntimeError, OSError, ValueError):
        return False


def _shortcut(launcher: Path) -> bytes:
    with tempfile.TemporaryDirectory() as folder:
        link = Path(folder) / "odicto.lnk"
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-Command", _SHORTCUT], capture_output=True, timeout=60, creationflags=0x08000000,
                              env=dict(os.environ, ODICTO_LINK=str(link), ODICTO_LAUNCHER=str(launcher)))
        if done.returncode or not link.is_file():
            raise RuntimeError("Windows could not make the startup shortcut. Try again.")
        return link.read_bytes()


def configure(home: Path, enabled: bool):
    home = home.resolve()
    target, receipt, _ = inspect(home)
    older = _older(_receipt(home))
    if enabled:
        launcher = home / "bin" / ("odicto.cmd" if sys.platform == "win32" else "odicto")
        if not launcher.is_file():
            raise RuntimeError("A part of Odicto is missing. Run the Odicto installer again.")
        if sys.platform == "darwin":
            contents = plistlib.dumps({"Label": "com.odicto.managed", "ProgramArguments": [str(launcher), "start"],
                                       "RunAtLoad": True, "KeepAlive": False})
        elif sys.platform.startswith("linux"):
            contents = ("[Desktop Entry]\nType=Application\nName=Odicto\n" + _linux_command(home)
                        + "\nTerminal=false\nX-GNOME-Autostart-enabled=true\n").encode()
        else:
            contents = _shortcut(launcher)
    if older is not None:
        older.unlink()
    if not enabled:
        if target.exists():
            target.unlink()
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    previous = _hash(target) if target.exists() else None
    ownership = {"path": str(target), "sha256": hashlib.sha256(contents).hexdigest()}
    pending = ownership | {"pending": True, "previous_sha256": previous}
    marker = receipt.with_name(receipt.name + ".new-" + uuid.uuid4().hex)
    marker.write_text(json.dumps(pending), encoding="utf-8")
    os.replace(marker, receipt)
    temporary = target.with_name(target.name + ".new-" + uuid.uuid4().hex)
    temporary.write_bytes(contents)
    os.replace(temporary, target)
    marker = receipt.with_name(receipt.name + ".new-" + uuid.uuid4().hex)
    marker.write_text(json.dumps(ownership), encoding="utf-8")
    os.replace(marker, receipt)
    if sys.platform == "win32":
        _task_manager(target.name, forget=True)


def switch(home: Path, enabled: bool) -> tuple[bool, str]:
    """configure for a person: whether it worked, and the sentence that says so."""
    try:
        configure(home, enabled)
    except RuntimeError as error:
        return False, str(error)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return False, f"The startup entry could not be changed: {error}"
    return True, "Odicto now starts when you sign in." if enabled else "Odicto no longer starts when you sign in."


def refresh(home: Path) -> None:
    """After a start: the .cmd file of an older release becomes the shortcut. Nothing is turned on here."""
    if _older(_receipt(home)) and is_on(home):
        configure(home, True)
