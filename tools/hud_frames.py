"""How smoothly the pill moves on this computer: frames a second, and what one frame costs.

It shows the real widget with a made-up voice for some seconds. No keyboard hook, no microphone, no Odicto
process, no .env. ``--app`` measures another copy of the app folder, for example the installed release:

    python tools/hud_frames.py [--app <folder>] [--voice water] [--size 1x] [--seconds 6] [--offscreen]
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace


def bands(n: int) -> list[float]:
    """Someone who speaks: four and a half syllables a second, each a little different. The lowest band first."""
    t = time.monotonic()
    swell = max(0.0, math.sin(math.pi * ((t * 4.5) % 1.0))) ** 0.8
    return [swell * (0.35 + 0.6 * abs(math.sin(t * 2.3 + 1.7 * i))) for i in range(n)]


def spread(seconds: list[float]) -> dict[str, float]:
    in_order = sorted(1000.0 * s for s in seconds)
    return {name: round(in_order[int(share * (len(in_order) - 1))], 2)
            for name, share in (("quarter", 0.25), ("median", 0.5), ("p90", 0.9))}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", type=Path, default=Path(__file__).resolve().parent.parent / "app")
    ap.add_argument("--voice", default="water")
    ap.add_argument("--shape", default="leaf")
    ap.add_argument("--size", default="1x")
    ap.add_argument("--seconds", type=float, default=6.0)
    ap.add_argument("--offscreen", action="store_true")
    args = ap.parse_args()
    if args.offscreen:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(args.app))
    with tempfile.TemporaryDirectory() as data, contextlib.redirect_stdout(io.StringIO()):
        os.environ["ODICTO_DATA_ROOT"] = data        # never the real .env
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        import indicator
        from app_state import AppState
        from config import Config

        Config.HUD_WAVEFORM, Config.HUD_SHAPE, Config.HUD_SIZE = args.voice, args.shape, args.size
        qt = QApplication.instance() or QApplication([])
        app = SimpleNamespace(state=AppState.RECORDING, last_status=None, use_llm=False, ready=True, live_active=False,
                              live_preview="", recorder=SimpleNamespace(get_bands=bands))
        painted: list[float] = []
        waits: list[int] = []
        ticks: list[float] = []         # seconds in the tick (the voice moves), and in the paint
        paints: list[float] = []

        class Hud(indicator.DictationIndicator):
            def _setup_tray(self) -> None:
                self._tray = self._tray_menu = None

            def _on_tick(self) -> None:
                began = time.perf_counter()
                super()._on_tick()
                ticks.append(time.perf_counter() - began)

            def paintEvent(self, event) -> None:  # noqa: N802
                began = time.perf_counter()
                super().paintEvent(event)
                painted.append(time.perf_counter())
                paints.append(painted[-1] - began)
                waits.append(self._tick.interval())

        hud = Hud(app)
        began, cpu = time.perf_counter(), time.process_time()
        QTimer.singleShot(int(args.seconds * 1000), qt.quit)
        qt.exec()
        took, cpu = time.perf_counter() - began, time.process_time() - cpu
        screen = hud.screen()
        gaps = sorted(1000.0 * (b - a) for a, b in zip(painted, painted[1:]))
        result = {
            "voice": args.voice, "size": args.size, "device_ratio": hud.devicePixelRatioF(),
            "screen_hz": round(screen.refreshRate(), 1) if screen else None,
            "frames_a_second": round(len(painted) / took, 1),
            "gap_ms": {"median": round(statistics.median(gaps), 1), "p95": round(gaps[int(len(gaps) * 0.95)], 1),
                       "max": round(gaps[-1], 1)},
            "wait_ms_share": {w: round(waits.count(w) / len(waits), 2) for w in sorted(set(waits))},
            "tick_ms": spread(ticks), "paint_ms": spread(paints),
            "frame_cost_ms": round(hud._pace.cost, 2), "one_core_percent": round(100.0 * cpu / took, 1),
        }
        hud._tick.stop()
        hud.close()
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
