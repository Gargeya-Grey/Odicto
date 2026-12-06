"""Linux platform backend.

Uses rootless X11 grabs for hotkeys and POSIX process/lock helpers.
Wayland is rejected rather than starting with unreliable global input.
"""

from __future__ import annotations

import subprocess

from platforms._x11 import *  # noqa: F401,F403
from platforms._posix import (  # noqa: F401,F403
    acquire_lock,
    enumerate_odicto_pids,
    kill_other_odicto_processes,
    keep_responsive,
    kill_process_tree,
    lock_is_held,
    lock_refusal,
    release_lock,
    spawn_detached,
    terminate_process_tree,
)


def _x11_active_window_pid() -> int:
    """PID owning the active X11 window, or 0 when it cannot be determined.

    Prefers ``xdotool`` and falls back to ``xprop``. Wayland compositors do not
    expose the active window's PID to clients, so both return nothing there.
    """
    try:
        result = subprocess.run(
            ["xdotool", "getactivewindow", "getwindowpid"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if result.returncode == 0 and result.stdout.strip().isdigit():
            return int(result.stdout.strip())
    except Exception:
        pass

    try:
        result = subprocess.run(
            ["xprop", "-root", "_NET_ACTIVE_WINDOW"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if result.returncode != 0 or "#" not in result.stdout:
            return 0
        window_id = result.stdout.split("#")[-1].strip().rstrip(",").split()[0]
        result = subprocess.run(
            ["xprop", "-id", window_id, "_NET_WM_PID"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if result.returncode != 0 or "=" not in result.stdout:
            return 0
        pid_text = result.stdout.split("=")[-1].strip().rstrip(",")
        return int(pid_text) if pid_text.isdigit() else 0
    except Exception:
        return 0


def foreground_is_terminal(extra=()) -> bool:
    """True when the focused window is a terminal emulator (X11 only).

    Returns False when the active window cannot be resolved (Wayland without
    ``xdotool``/``xprop``), which degrades to the normal paste chord rather than
    typing into a window that may not be a terminal.
    """
    from platforms.base import is_terminal_identifier

    try:
        pid = _x11_active_window_pid()
        if not pid:
            return False
        import psutil

        name = psutil.Process(pid).name()
    except Exception:
        return False
    return is_terminal_identifier((name,), extra)


def foreground_is_ide_host(extra=()) -> bool:
    """True when the focused window is an IDE with an integrated terminal (X11 only).

    Uses the same X11 active-window lookup as ``foreground_is_terminal``.
    Wayland or an unresolved window returns False; this never raises.
    """
    from platforms.base import is_ide_host_identifier

    try:
        pid = _x11_active_window_pid()
        if not pid:
            return False
        import psutil

        name = psutil.Process(pid).name()
        return is_ide_host_identifier((name,), extra)
    except Exception:
        return False


def foreground_app_identity() -> dict:
    """Privacy-safe identity of the focused window's process (X11 only).

    Uses the same active-window PID lookup as ``foreground_is_terminal`` and
    never reads a window title. Wayland or an unresolved window returns ``{}``;
    this never raises.
    """
    from platforms.base import classify_app_identifiers

    try:
        pid = _x11_active_window_pid()
        if not pid:
            return {}
        import psutil

        return classify_app_identifiers((psutil.Process(pid).name(),))
    except Exception:
        return {}


def apply_window_exstyles(widget) -> None:
    # Qt window flags handle topmost/click-through on X11/Wayland.
    return None


def hotkey_backend_name() -> str:
    return "x11"

def foreground_window_id():
    try:
        return subprocess.check_output(["xdotool", "getactivewindow"], timeout=0.5).strip() or None
    except Exception:
        return None
