"""What people click on a Linux desktop: three entries in its applications menu.

A start makes them only once. After that they are the person's: a changed or deleted one stays so. The installer
brings back what is missing.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil

FILES = {"open": "odicto.desktop", "setup": "odicto-setup.desktop", "stop": "odicto-stop.desktop"}


def _folder() -> Path:
    share = os.environ.get("XDG_DATA_HOME", "")
    return (Path(share) if os.path.isabs(share) else Path.home() / ".local/share") / "applications"


def _text(value) -> str:
    if "\n" in str(value) or "\r" in str(value):
        raise RuntimeError("A menu entry cannot name a folder that has a line break in its name.")
    return str(value).replace("\\", "\\\\")


def command(program) -> str:
    """The program of an Exec line. The Desktop Entry standard wants its rule for quotes first, then the one for strings."""
    return '"' + _text(re.sub(r'(["`$\\])', r"\\\1", str(program)).replace("%", "%%")) + '"'


def ensure(home, icon, shortcuts, again=False) -> bool:
    """Make the entries that are missing, the first time or when asked again. True when one was made."""
    picture = home / "odicto.png"  # written after the entries, so it is there only when all of them were made
    if picture.exists() and not again:
        return False
    folder, made = _folder(), False
    folder.mkdir(parents=True, exist_ok=True)
    for name, what, text in shortcuts:
        entry = folder / FILES[what]
        if os.path.lexists(entry):
            continue
        new = entry.with_suffix(".new")
        new.write_text("\n".join([
            "[Desktop Entry]", "Type=Application", f"Name={name}", f"Comment={text}",
            f"Exec={command(home / 'bin' / 'odicto')} {what}", f"Icon={_text(picture)}", "Terminal=false",
            "StartupNotify=false", "Categories=Utility;", "Keywords=dictation;voice;speech;typing;", ""]), encoding="utf-8")
        os.replace(new, entry)
        made = True
    new = picture.with_suffix(".new")
    shutil.copyfile(icon, new)
    os.replace(new, picture)
    return made
