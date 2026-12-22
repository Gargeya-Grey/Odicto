"""What people click on a Linux desktop: three entries in its applications menu.

They are made together and only once. After that they are the person's: a changed or deleted one stays so.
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


def ensure(home, icon, shortcuts) -> bool:
    """Make the entries when the menu has no Odicto. True when they were made."""
    folder = _folder()
    if os.path.lexists(folder / FILES["open"]):
        return False
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(icon, home / "odicto.png")
    for name, what, text in reversed(shortcuts):  # Odicto itself comes last, so it is there only when all are
        entry = folder / FILES[what]
        if os.path.lexists(entry):
            continue
        new = entry.with_suffix(".new")
        new.write_text("\n".join([
            "[Desktop Entry]", "Type=Application", f"Name={name}", f"Comment={text}",
            f"Exec={command(home / 'bin' / 'odicto')} {what}", f"Icon={_text(home / 'odicto.png')}", "Terminal=false",
            "StartupNotify=false", "Categories=Utility;", "Keywords=dictation;voice;speech;typing;", ""]), encoding="utf-8")
        os.replace(new, entry)
    return True
