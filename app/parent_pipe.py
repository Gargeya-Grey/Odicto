"""A child process that ends with the process that started it.

The parent holds the other end of the child's stdin and closes it, by hand or by ending, so the child reads its stdin
until it is closed. Windows makes that reading harder than it looks, so every child does it here. Stdlib only.
"""
from __future__ import annotations

import os
import stat
import sys
import threading
import time


def wait_for_data(descriptor: int) -> None:
    """Wait for data in a pipe without a pending ReadFile on it (Windows). Raises OSError when it was closed.

    Windows queues every operation on a synchronous pipe handle behind a pending read, so a thread blocked in
    os.read makes any other use of stdin wait too, and a library that is loaded looks at it (numpy's OpenBLAS seeks
    it). The managed owner once hung in `import recorder` that way, and a model download at 0 bytes. Polling with
    PeekNamedPipe never holds the handle.
    """
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    peek = kernel32.PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    peek.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(descriptor)
    available = wintypes.DWORD()
    while True:
        if not peek(handle, None, 0, None, ctypes.byref(available), None):
            raise OSError("the parent closed the pipe or ended")
        if available.value:
            return
        time.sleep(0.05)


def end_with_parent(code: int = 3) -> None:
    """End this process with ``code`` as soon as its stdin is closed."""
    descriptor = sys.stdin.fileno()

    def watch() -> None:
        try:
            pipe = os.name == "nt" and stat.S_ISFIFO(os.fstat(descriptor).st_mode)
            while True:
                if pipe:
                    wait_for_data(descriptor)
                if not os.read(descriptor, 1024):
                    break
        except Exception:
            pass
        os._exit(code)

    threading.Thread(target=watch, daemon=True, name="odicto-parent").start()
