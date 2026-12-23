"""Shared platform-agnostic helpers.

The heavy lifting lives in the per-OS modules (``windows.py``, ``macos.py``,
``linux.py``); this module only holds functions that do not import OS-specific
libraries such as ``keyboard``, ``pynput``, ``ctypes.windll`` or ``fcntl``.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from paths import ROOT, DATA_ROOT
from typing import Optional

import pyperclip


class TextDeliveryUnavailable(RuntimeError):
    """No input was sent; the caller may offer explicit copying instead."""


class ShortcutTakenError(RuntimeError):
    """Another application holds this shortcut."""


def install_root() -> str:
    """Absolute path to the Odicto install directory (repo root)."""
    return str(DATA_ROOT)


def code_root() -> str:
    return str(ROOT)


def install_digest() -> str:
    """Stable per-install digest used to scope OS single-instance names."""
    return hashlib.sha256(
        os.path.normcase(os.path.normpath(install_root())).encode("utf-8")
    ).hexdigest()[:16]


def hook_lock_scope() -> str:
    """The keyboard-hook lock is per user session, not per install.

    Two installs (a source checkout and the managed install, say) have different install
    locks, so only this lock stops both from hooking the keyboard. Tests set
    ODICTO_HOOK_LOCK_SCOPE so they never meet the owner's real lock; a real owner drops it
    before it takes a lock (main.use_the_session_hook_lock).
    """
    scope = "".join(c for c in os.environ.get("ODICTO_HOOK_LOCK_SCOPE", "") if c.isalnum() or c in "-_")
    return scope[:64] or "session"


def hook_lock_path() -> str:
    """macOS: the file whose flock is the keyboard-hook lock. The folder comes from the account
    database, not from HOME, so every launch for this user finds the same file. It sits beside
    the managed home (Application Support/Odicto), never in it, so an installer still finds
    that folder empty; no cache cleaner removes it. Root never gets here (the lock refuses it)."""
    import pwd

    home = pwd.getpwuid(os.getuid()).pw_dir
    return os.path.join(home, "Library", "Application Support", f".odicto-keyboard-hooks-{hook_lock_scope()}.lock")


def pid_file_path() -> str:
    return os.path.join(install_root(), "dictation.pid")


def lock_file_path() -> str:
    return os.path.join(install_root(), "dictation.lock")


def is_odicto_command(argv, cwd=None) -> bool:
    """Identify the executed script, never a mention inside an agent command."""
    if len(argv) < 2:
        return False
    executable = os.path.basename(argv[0]).lower()
    if not (executable.startswith("python") or executable.startswith("pypy")):
        return False
    index = 1
    while index < len(argv) and argv[index] in ("-B", "-u", "-I", "-E", "-s", "-S", "-O", "-OO"):
        index += 1
    if index == len(argv) or argv[index].startswith("-"):
        return False
    script = argv[index]
    if not os.path.isabs(script):
        if not cwd:
            return False
        script = os.path.join(cwd, script)
    script = os.path.normcase(os.path.normpath(script))
    managed_owner = (os.path.basename(script) == "odicto.py"
                     and argv[index + 1:] == ["_managed-owner"])
    if script in {os.path.normcase(os.path.join(code_root(), "main.py")),
                  os.path.normcase(os.path.join(code_root(), "app", "main.py"))}:
        return True
    managed = os.environ.get("ODICTO_MANAGED_HOME")
    if not managed:
        return False
    try:
        from pathlib import Path
        releases = Path(managed).resolve() / "releases"
        relative = Path(script).resolve().relative_to(releases)
        executed_main = (len(relative.parts) == 2 and relative.parts[-1] == "main.py"
                         or len(relative.parts) == 3 and relative.parts[-2:] == ("app", "main.py"))
        if not (executed_main or managed_owner and len(relative.parts) == 2):
            return False
        ready = releases / relative.parts[0] / ".odicto-ready.json"
        if ready.is_symlink() or ready.stat().st_size > 65536:
            return False
        import json
        record = json.loads(ready.read_text(encoding="utf-8"))
        return isinstance(record, dict) and record.get("directory") == relative.parts[0]
    except (ValueError, OSError):
        return False


# --- Stopping an owner from inside its own process tree ---------------------
# Setup's Save restarts Odicto. A Setup that the owner's tray started is inside that
# owner's process tree, and a tree stop of the owner would end the Setup that asked for
# it. A stop therefore spares the branch of the tree that leads back to the caller.


# Read once: tests patch os.getpid to stand in for other processes, and a lookup of the real
# process table must never use that stand-in.
_own_pid_reader = os.getpid


def _own_pid() -> int:
    return _own_pid_reader()


def caller_lineage() -> list:
    """This process's ancestors as PIDs, nearest first. Raises when they cannot be read.

    A stop that cannot tell whether an owner is an ancestor must not stop it as if it were
    unrelated: a tree stop of an ancestor would end this process."""
    import psutil

    return [parent.pid for parent in psutil.Process(_own_pid()).parents()]


def caller_branch(pid: int, lineage: list) -> Optional[set]:
    """The PIDs a stop of ``pid`` must leave running, or None when ``pid`` is no ancestor.

    They are this process, every process between it and ``pid`` (taken from ``lineage``, so a
    member that exits meanwhile is still named), and the descendants of each, read now. Call it
    after reading the owner's descendants: a child born in between is then still seen here.
    Any error but an exited member propagates, and the caller cancels the stop."""
    try:
        index = lineage.index(pid)
    except ValueError:
        return None
    import psutil

    chain = [_own_pid(), *lineage[:index]]
    keep = set(chain)
    for member in chain:
        try:
            keep |= {child.pid for child in psutil.Process(member).children(recursive=True)}
        except psutil.NoSuchProcess:
            pass
    return keep


def caller_may_stop_parent() -> bool:
    """Whether an owner that is this process's direct parent may be stopped.

    A stop always spared its own parent: on Windows a venv's python is a launcher stub that
    runs the real interpreter as its child, so an owner's parent runs the same owner command.
    A caller that is no owner (Setup started from a macOS or Linux tray is the owner's direct
    child) must still stop the owner it runs under. Read from this process's own arguments,
    so no other process is asked anything."""
    return not is_odicto_command([sys.executable or "python", *sys.argv], os.getcwd())


# The short-lived launcher of spawn_independent: it starts the command and exits at once.
_INDEPENDENT_LAUNCH = (
    "import subprocess, sys; windows = sys.platform == 'win32'; "
    "subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
    "stderr=subprocess.DEVNULL, close_fds=True, creationflags=0x08000000 if windows else 0, "
    "start_new_session=not windows)"
)


def spawn_independent(args, timeout: float = 30.0) -> None:
    """Start ``args`` as a process outside this process's tree, or raise.

    A short-lived Python starts the command and exits, so the command's parent is gone: a
    tree stop of this process (``taskkill /T``, ``children(recursive=True)``) never reaches
    it, and on macOS and Linux it has its own session, so no terminal signal to this
    process group reaches it either. The command inherits this environment."""
    if not sys.executable:
        raise RuntimeError("no Python interpreter to start the process with")
    windows = sys.platform == "win32"
    done = subprocess.run(
        [sys.executable, "-I", "-c", _INDEPENDENT_LAUNCH, *args],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if windows else 0, timeout=timeout,
    )
    if done.returncode:
        raise RuntimeError(f"the launcher exited with code {done.returncode}")


def clipboard_read() -> str:
    try:
        value = pyperclip.paste()
        return value if isinstance(value, str) else ("" if value is None else str(value))
    except Exception:
        return ""


def clipboard_write(text: Optional[str]) -> bool:
    try:
        pyperclip.copy(text if text is not None else "")
        return True
    except Exception:
        return False


# --- Terminal detection -------------------------------------------------
# There is no universal paste chord: Windows Terminal and conhost take Ctrl+V,
# mintty/Git Bash default to Shift+Insert, most Linux terminals use
# Ctrl+Shift+V, macOS uses Cmd+V — and inside a TUI (vim, an agent CLI, an SSH
# session) the foreground app claims Ctrl+V outright. Typing the characters is
# the only injection that works everywhere, so Odicto types instead of pasting
# when the focused window is one of these. Plain Ctrl+C is SIGINT in a
# terminal, so the copy chord is swapped too.
#
# Matching is by window class, process image name, or macOS bundle id, all
# compared lowercased. EXTRA_TERMINAL_APPS extends the set per install.

TERMINAL_WINDOW_CLASSES: frozenset = frozenset(
    {
        "consolewindowclass",  # conhost: cmd, PowerShell, wsl.exe
        "cascadia_hosting_window_class",  # Windows Terminal
        "mintty",  # Git Bash / Cygwin / MSYS2
        "putty",
        "alacritty",
        "wezterm",
        "org.wezfurlong.wezterm",
        "kitty",
        "tabby",
        "hyper",
        "virtualconsole",  # ConEmu
        "xterm",
        "x-terminal-emulator",
        "konsole",
        "tilix",
    }
)

TERMINAL_PROCESS_NAMES: frozenset = frozenset(
    {
        # Windows
        "windowsterminal.exe",
        "wt.exe",
        "conhost.exe",
        "openconsole.exe",
        "mintty.exe",
        "putty.exe",
        "alacritty.exe",
        "wezterm-gui.exe",
        "wezterm.exe",
        "kitty.exe",
        "conemu.exe",
        "conemu64.exe",
        "cmder.exe",
        "tabby.exe",
        "hyper.exe",
        # Linux
        "gnome-terminal",
        "gnome-terminal-server",
        "kgx",
        "konsole",
        "xfce4-terminal",
        "tilix",
        "terminator",
        "alacritty",
        "kitty",
        "wezterm",
        "xterm",
        "x-terminal-emulator",
        "urxvt",
        "foot",
        # macOS
        "terminal",
        "iterm2",
        "iterm",
        "warp",
        "ghostty",
    }
)

TERMINAL_MAC_BUNDLE_IDS: frozenset = frozenset(
    {
        "com.apple.terminal",
        "com.googlecode.iterm2",
        "dev.warp.warp-stable",
        "dev.warp.warp",
        "com.github.wez.wezterm",
        "net.kovidgoyal.kitty",
        "io.alacritty",
        "co.zeit.hyper",
        "org.tabby",
        "com.mitchellh.ghostty",
    }
)


def is_terminal_identifier(identifiers, extra=()) -> bool:
    """True when any window class / process name / bundle id is a terminal.

    Args:
        identifiers: Candidate names for the focused window, any case.
        extra: Additional names (``EXTRA_TERMINAL_APPS``) that also count.
    """
    extra_set = {str(e).strip().lower() for e in extra or () if str(e).strip()}
    for raw in identifiers:
        if not raw:
            continue
        name = str(raw).strip().lower()
        if not name:
            continue
        if (
            name in extra_set
            or name in TERMINAL_WINDOW_CLASSES
            or name in TERMINAL_PROCESS_NAMES
            or name in TERMINAL_MAC_BUNDLE_IDS
        ):
            return True
        # Windows process names carry ".exe"; POSIX ones usually do not.
        stem = name.rsplit(".", 1)[0]
        if stem in extra_set or stem in TERMINAL_PROCESS_NAMES:
            return True
    return False


# --- IDE host detection -------------------------------------------------
# Editors with an integrated terminal (VS Code and its forks, JetBrains IDEs,
# Zed) are not in the terminal tables: the focused window belongs to the IDE
# process, so a selection probe there would send plain Ctrl+C — SIGINT when the
# integrated terminal has focus. The probe sends Ctrl+Insert to these hosts
# instead; it copies in both the editor and the integrated terminal and is
# never an interrupt. Matching mirrors the terminal tables: window class,
# process image name (with or without ".exe") or macOS bundle id, lowercased.

IDE_HOST_NAMES: frozenset = frozenset(
    {
        # Windows: VS Code family and Zed
        "code.exe",
        "code - insiders.exe",
        "cursor.exe",
        "windsurf.exe",
        "vscodium.exe",
        "zed.exe",
        # Windows: JetBrains
        "idea64.exe",
        "pycharm64.exe",
        "webstorm64.exe",
        "phpstorm64.exe",
        "rider64.exe",
        "clion64.exe",
        "goland64.exe",
        "rubymine64.exe",
        "datagrip64.exe",
        "studio64.exe",
        # macOS
        "com.microsoft.vscode",
        "com.microsoft.vscodeinsiders",
        "com.todesktop.230313mzl4w4u92",
        "com.exafunction.windsurf",
        "com.jetbrains.intellij",
        "com.jetbrains.pycharm",
        "dev.zed.zed",
        # Linux
        "code",
        "code-insiders",
        "cursor",
        "windsurf",
        "codium",
        "zed",
        "idea",
        "pycharm",
        "webstorm",
        "clion",
        "goland",
        "rider",
        "studio",
    }
)


def is_ide_host_identifier(identifiers, extra=()) -> bool:
    """True when any window class / process name is an IDE that hosts a terminal.

    Args:
        identifiers: Candidate names for the focused window, any case.
        extra: Additional names that also count.
    """
    extra_set = {str(e).strip().lower() for e in extra or () if str(e).strip()}
    for raw in identifiers:
        if not raw:
            continue
        name = str(raw).strip().lower()
        if not name:
            continue
        if name in extra_set or name in IDE_HOST_NAMES:
            return True
        stem = name.rsplit(".", 1)[0] if name.endswith(".exe") else name
        if stem in extra_set or stem in IDE_HOST_NAMES:
            return True
    return False


# --- Foreground app identity (privacy-safe) -----------------------------
# AI mode and polish adapt their style to the focused app. Only a process image
# name, a window class or a macOS bundle id is ever classified, never a window
# title: a title can hold a document name, an email subject or a chat partner.
# Web apps (Google Docs, Gmail) are not visible this way; they report the browser.

APP_CATEGORIES: tuple = ("terminal", "ide", "chat", "email", "browser", "docs", "general")

# identifier (lowercase) -> (friendly name, category)
_APP_TABLE: dict = {}


def _register(category: str, friendly: str, *identifiers: str) -> None:
    for identifier in identifiers:
        _APP_TABLE[identifier] = (friendly, category)


_register("chat", "Slack", "slack.exe", "slack", "com.tinyspeck.slackmacgap")
_register("chat", "Discord", "discord.exe", "discord", "com.hnc.discord")
_register("chat", "Microsoft Teams", "teams.exe", "ms-teams.exe", "ms-teams", "teams",
          "teams-for-linux", "microsoft teams", "com.microsoft.teams", "com.microsoft.teams2")
_register("chat", "WhatsApp", "whatsapp.exe", "whatsapp", "whatsapp-for-linux",
          "net.whatsapp.whatsapp", "desktop.whatsapp")
_register("chat", "Telegram", "telegram.exe", "telegram", "telegram-desktop",
          "ru.keepcoder.telegram", "org.telegram.desktop")
_register("chat", "Messages", "messages", "com.apple.mobilesms", "com.apple.ichat")
_register("chat", "Signal", "signal.exe", "signal", "signal-desktop",
          "org.whispersystems.signal-desktop")

_register("email", "Outlook", "outlook.exe", "olk.exe", "outlook", "microsoft outlook",
          "com.microsoft.outlook")
_register("email", "Mail", "mail", "com.apple.mail")
_register("email", "Thunderbird", "thunderbird.exe", "thunderbird", "org.mozilla.thunderbird",
          "net.thunderbird.thunderbird")
_register("email", "Spark", "spark.exe", "spark", "spark desktop", "com.readdle.smartemail-mac",
          "com.readdle.sparkdesktop")
_register("email", "Superhuman", "superhuman.exe", "superhuman", "com.superhuman.electron")

_register("docs", "Word", "winword.exe", "microsoft word", "com.microsoft.word")
_register("docs", "Notion", "notion.exe", "notion", "notion-app", "notion.id")
_register("docs", "Obsidian", "obsidian.exe", "obsidian", "md.obsidian")
_register("docs", "Pages", "pages", "com.apple.iwork.pages")
_register("docs", "Notes", "notes", "com.apple.notes")
_register("docs", "LibreOffice Writer", "swriter.exe", "swriter", "soffice.bin", "soffice.exe",
          "libreoffice-writer", "libreoffice", "org.libreoffice.script")
_register("docs", "Google Docs", "google docs")

_register("browser", "Chrome", "chrome.exe", "chrome", "google-chrome", "google chrome",
          "chromium", "chromium-browser", "com.google.chrome")
_register("browser", "Edge", "msedge.exe", "msedge", "microsoft-edge", "microsoft edge",
          "com.microsoft.edgemac")
_register("browser", "Firefox", "firefox.exe", "firefox", "firefox-esr", "org.mozilla.firefox")
_register("browser", "Safari", "safari", "com.apple.safari")
_register("browser", "Arc", "arc.exe", "arc", "company.thebrowser.browser")
_register("browser", "Brave", "brave.exe", "brave", "brave-browser", "brave browser",
          "com.brave.browser")
_register("browser", "Opera", "opera.exe", "opera", "com.operasoftware.opera")

# Friendly names for the terminal and IDE tables above; other members use their stem.
_FRIENDLY_TOOL_NAMES: dict = {
    "windowsterminal": "Windows Terminal", "wt": "Windows Terminal",
    "cascadia_hosting_window_class": "Windows Terminal", "conhost": "Console",
    "consolewindowclass": "Console", "openconsole": "Console", "mintty": "Git Bash",
    "com.apple.terminal": "Terminal", "terminal": "Terminal", "iterm2": "iTerm2",
    "iterm": "iTerm2", "com.googlecode.iterm2": "iTerm2", "warp": "Warp",
    "dev.warp.warp-stable": "Warp", "dev.warp.warp": "Warp", "ghostty": "Ghostty",
    "com.mitchellh.ghostty": "Ghostty", "gnome-terminal": "GNOME Terminal",
    "gnome-terminal-server": "GNOME Terminal", "kgx": "Console", "konsole": "Konsole",
    "code": "VS Code", "com.microsoft.vscode": "VS Code", "code - insiders": "VS Code Insiders",
    "code-insiders": "VS Code Insiders", "com.microsoft.vscodeinsiders": "VS Code Insiders",
    "cursor": "Cursor", "com.todesktop.230313mzl4w4u92": "Cursor", "windsurf": "Windsurf",
    "com.exafunction.windsurf": "Windsurf", "vscodium": "VSCodium", "codium": "VSCodium",
    "zed": "Zed", "dev.zed.zed": "Zed", "idea64": "IntelliJ IDEA", "idea": "IntelliJ IDEA",
    "com.jetbrains.intellij": "IntelliJ IDEA", "pycharm64": "PyCharm", "pycharm": "PyCharm",
    "com.jetbrains.pycharm": "PyCharm", "webstorm64": "WebStorm", "webstorm": "WebStorm",
    "studio64": "Android Studio", "studio": "Android Studio", "rider64": "Rider",
    "rider": "Rider", "clion64": "CLion", "clion": "CLion", "goland64": "GoLand",
    "goland": "GoLand",
}


def _exe_stem(name: str) -> str:
    return name[:-4] if name.endswith(".exe") else name


def _friendly_tool_name(name: str) -> str:
    stem = _exe_stem(name)
    friendly = _FRIENDLY_TOOL_NAMES.get(name) or _FRIENDLY_TOOL_NAMES.get(stem)
    if friendly:
        return friendly
    # Bundle ids: keep the last dotted part ("io.alacritty" -> "Alacritty").
    tail = stem.rsplit(".", 1)[-1] if "." in stem and " " not in stem else stem
    return tail[:1].upper() + tail[1:] if tail else ""


def classify_app_identity(identifier: str) -> dict:
    """Map one process name, window class or macOS bundle id to an app identity.

    Returns ``{"app": <friendly name>, "category": <category>}`` with a category from
    ``APP_CATEGORIES``, or ``{}`` for an empty or unknown identifier. Never pass a
    window title: titles hold private document, email and chat names.
    """
    try:
        name = str(identifier or "").strip().lower()
    except Exception:
        return {}
    if not name or len(name) > 200:
        return {}
    if is_terminal_identifier((name,)):
        return {"app": _friendly_tool_name(name), "category": "terminal"}
    if is_ide_host_identifier((name,)):
        return {"app": _friendly_tool_name(name), "category": "ide"}
    entry = _APP_TABLE.get(name) or _APP_TABLE.get(_exe_stem(name))
    if entry is None:
        return {}
    friendly, category = entry
    return {"app": friendly, "category": category}


def classify_app_identifiers(identifiers) -> dict:
    """The identity of the first identifier that classifies; ``{}`` when none does.

    Callers order the identifiers most specific first (process name before a generic
    window class such as Electron's ``Chrome_WidgetWin_1``). Never raises.
    """
    try:
        for raw in identifiers or ():
            identity = classify_app_identity(raw)
            if identity:
                return identity
    except Exception:
        return {}
    return {}
