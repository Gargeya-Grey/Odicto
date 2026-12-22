"""Render contact sheets of the leaf HUD offscreen, and time LeafPainter.paint.

No widget, no window, no Odicto process: QImage only. Look at the sheets by eye; no test
compares pixels (docs/engineering-notes.md, section 3.5).

    python tools/hud_snapshots.py --out <folder>
"""

from __future__ import annotations

import argparse
import itertools
import math
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Callable, Sequence

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication

import hud_leaf as hl
from hud_voices import VOICES, field_for
from indicator import BRAND_FONT_FAMILY, load_brand_font

CELL_W, CELL_H = 304, 96          # logical px; a multiple of 4 keeps 1.25x and 1.5x whole
DARK, LIGHT = "#16181b", "#f4f2ec"
BANDS = [0.92, 0.74, 0.5, 0.8, 0.28]       # a fixed voice pattern, top row first
SAMPLE = ("so the plan for next week is to ship the new pill",
          "first and then look at the live captions")


# --------------------------------------------------------------------------- scene
class Scene:
    def __init__(self, family: str) -> None:
        self.font = hl.label_font(family)
        self.family = family
        self.metrics = QFontMetricsF(self.font)
        self.painter = hl.LeafPainter(self.font)

    def voice(self, bands: Sequence[float] = BANDS, settle: float = 0.6) -> hl.VoiceEnvelope:
        v = hl.VoiceEnvelope()
        for _ in range(int(settle / 0.016)):
            v.advance(0.016, bands)
        for i in range(hl.ROWS):                          # a readable Stream history
            for j in range(hl.HIST):
                v.hist[i][j] = max(0.0, min(1.0, bands[i] * (0.55 + 0.45 * math.sin(j * 0.55 + i))))
        return v

    def frame(self, stem: hl.Stem, label: str, *, ai: bool = False, w: float = CELL_W,
              h: float = CELL_H, opening: hl.Opening = hl.OPEN, since_state: float = 5.0,
              since_enter: float = 5.0, now: float = 3.3, voice: hl.VoiceEnvelope | None = None,
              droop: float | None = None) -> hl.LeafFrame:
        label_w = hl.label_width(self.metrics, label, ai, stem)
        if droop is None:
            droop = hl.DROOP_ERROR if stem is hl.Stem.ERROR else hl.DROOP
        return hl.LeafFrame(cx=w / 2, bottom=h - 24, label_w=label_w, opening=opening, stem=stem,
                            ai=ai, label=label, since_state=since_state, since_enter=since_enter,
                            now=now, voice=voice or hl.VoiceEnvelope(), droop=droop)


def syllables(t: float) -> list[float]:
    """The bands of someone who speaks: four and a half syllables a second, each a little different."""
    swell = max(0.0, math.sin(math.pi * ((t * 4.5) % 1.0))) ** 0.8
    return [swell * (0.35 + 0.6 * abs(math.sin(t * 2.3 + 1.7 * i))) for i in range(hl.ROWS)]


def with_past(frame: hl.LeafFrame, style: hl.HudStyle, seconds: float = 1.3) -> hl.LeafFrame:
    """A living voice is what happened to it: let it hear ``seconds`` of speech up to this frame."""
    frame.field = field_for(style)
    if frame.field is not None:
        stem, frame.stem, end = frame.stem, hl.Stem.LISTEN, frame.now
        for k in range(round(seconds * 60.0)):
            frame.voice.advance(1.0 / 60.0, syllables(k / 60.0))
            frame.now = end - seconds + k / 60.0
            frame.field.advance(1.0 / 60.0, frame)
        frame.stem = stem
    return frame


def backdrop(p: QPainter, kind: str, w: float, h: float) -> None:
    if kind == "busy":
        p.fillRect(QRectF(0, 0, w, h), QColor("#2b2140"))
        for cx, cy, r, c in ((0.2, 0.3, 0.55, "#c47a3a"), (0.8, 0.6, 0.6, "#3a6fc4")):
            g = QRadialGradient(QPointF(w * cx, h * cy), max(w, h) * r)
            g.setColorAt(0.0, QColor(c))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(QRectF(0, 0, w, h), g)
        return
    p.fillRect(QRectF(0, 0, w, h), QColor(LIGHT if kind == "light" else DARK))


def cell(w: float, h: float, dpr: float, bg: str, draw: Callable[[QPainter], None]) -> QImage:
    """One rendered cell, in device pixels (its devicePixelRatio is reset to 1 for the sheet)."""
    img = QImage(round(w * dpr), round(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    backdrop(p, bg, w, h)
    sample_text(p, bg, w, h)
    draw(p)
    p.end()
    img.setDevicePixelRatio(1.0)
    return img


def sample_text(p: QPainter, bg: str, w: float, h: float) -> None:
    f = QFont(BRAND_FONT_FAMILY)
    f.setPixelSize(13)
    p.setFont(f)
    p.setPen(QColor("#2a2a28") if bg == "light" else QColor(255, 255, 255, 96 if bg == "busy" else 90))
    for n, y in enumerate((18, 38, 58)):
        p.drawText(QPointF(8, y), "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Integer" if n != 1
                   else "posuere erat a ante venenatis dapibus posuere velit aliquet. Cras mattis")


# --------------------------------------------------------------------------- sheets
def sheet(path: Path, cells: list[tuple[str, QImage]], cols: int, family: str,
          pad: int = 14, bg: str = "#0b0f0d") -> None:
    cw = max(img.width() for _, img in cells)
    ch = max(img.height() for _, img in cells)
    cap = 26
    rows = math.ceil(len(cells) / cols)
    out = QImage(pad + cols * (cw + pad), pad + rows * (ch + cap + pad), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(QColor(bg))
    p = QPainter(out)
    font = QFont(family)
    font.setPixelSize(13)
    p.setFont(font)
    p.setPen(QColor("#9FB3A8"))
    for n, (caption, img) in enumerate(cells):
        x = pad + (n % cols) * (cw + pad)
        y = pad + (n // cols) * (ch + cap + pad)
        p.drawImage(QPointF(x, y), img)
        p.drawText(QPointF(x + 4, y + ch + 17), caption)
    p.end()
    path.parent.mkdir(parents=True, exist_ok=True)
    out.save(str(path))
    print("wrote", path)


def leaf_cell(scene: Scene, frame: hl.LeafFrame, style: hl.HudStyle, dpr: float,
              bg: str = "dark", w: float = CELL_W, h: float = CELL_H) -> QImage:
    if frame.field is None and frame.stem is hl.Stem.LISTEN:
        frame.voice = scene.voice()                      # its own: hearing speech changes it
        with_past(frame, style)
    return cell(w, h, dpr, bg, lambda p: scene.painter.paint(p, frame, style))


STATES = [
    ("Listening", hl.Stem.LISTEN, "Listening", False, 5.0),
    ("AI listening", hl.Stem.LISTEN, "Listening", True, 5.0),
    ("Transcribing", hl.Stem.WORK, "Transcribing", False, 5.0),
    ("AI thinking", hl.Stem.WORK, "Thinking", True, 5.0),
    ("Done (check + seed, 0.9 s)", hl.Stem.DONE, "Done", False, 0.9),
    ("Notice", hl.Stem.NOTICE, "Context cleared", False, 5.0),
    ("Error", hl.Stem.ERROR, "Mic unavailable", False, 5.0),
]


def sheet_states(out: Path, scene: Scene, dpr: float) -> None:
    v = scene.voice()
    cells = []
    for caption, stem, label, ai, since in STATES:
        f = scene.frame(stem, label, ai=ai, since_state=since, voice=v if stem is hl.Stem.LISTEN else None,
                        now=3.3 if stem is not hl.Stem.WORK else 3.1)
        cells.append((caption, leaf_cell(scene, f, hl.HudStyle(), dpr)))
    sheet(out / f"states_{dpr:g}x.png", cells, 2, scene.family)


def sheet_styles(out: Path, scene: Scene, dpr: float = 2.0) -> None:
    v = scene.voice()
    cells = []
    looks = [hl.HUD_STYLE_CHOICES[name] for name in ("waveform", "texture", "edge")]
    for wave, tex, edge in itertools.product(*looks):
        f = scene.frame(hl.Stem.LISTEN, "Listening", voice=v)
        cells.append((f"{wave} / {tex} / {edge}", leaf_cell(scene, f, hl.HudStyle(wave, tex, edge), dpr)))
    sheet(out / "styles.png", cells, 4, scene.family)


def sheet_shapes(out: Path, scene: Scene, dpr: float) -> None:
    """Every voice in every shape, and how each shape says that it works, is done, or heard nothing."""
    cells = []
    for shape in hl.HUD_STYLE_CHOICES["shape"]:
        for wave in hl.HUD_STYLE_CHOICES["waveform"]:
            f = scene.frame(hl.Stem.LISTEN, "Listening", voice=scene.voice())
            cells.append((f"{shape} / {wave}", leaf_cell(scene, f, hl.HudStyle(wave, shape=shape), dpr)))
        for stem, label, bg in ((hl.Stem.DONE, "Done", "light"), (hl.Stem.NOTICE, "Context cleared", "light"),
                                (hl.Stem.ERROR, "Nothing heard", "light")):
            f = scene.frame(stem, label, since_state=0.9 if stem is hl.Stem.DONE else 5.0)
            cells.append((f"{shape} / {stem.value}", leaf_cell(scene, f, hl.HudStyle(shape=shape), dpr, bg)))
    sheet(out / f"shapes_{dpr:g}x.png", cells, 9, scene.family)


def sheet_voices(out: Path, scene: Scene, dpr: float) -> None:
    """Every living voice from the leaf that opens to the check mark, on one clock."""
    moments = [("opens", 0.34), ("opens", 0.46), ("speech", 0.8), ("speech", 1.1), ("speech", 1.4), ("speech", 1.9),
               ("silence", 2.6), ("silence", 4.0), ("works", 4.6), ("works", 5.0), ("works", 5.4), ("done", 5.62)]
    spoken, worked = 2.2, 5.5
    cells = []
    for wave in VOICES:
        style = hl.HudStyle(wave)
        field, voice, shown = field_for(style), hl.VoiceEnvelope(), 0
        for k in range(1, math.ceil(moments[-1][1] * 60.0) + 1):
            t = k / 60.0
            stem, label, since = ((hl.Stem.LISTEN, "Listening", 0.0) if t < 4.2 else
                                  (hl.Stem.WORK, "Transcribing", 4.2) if t < worked else (hl.Stem.DONE, "Done", worked))
            voice.advance(1.0 / 60.0, syllables(t) if t < spoken else [0.0] * hl.ROWS)
            f = scene.frame(stem, label, voice=voice, opening=hl.enter_opening(t), since_enter=t,
                            since_state=t - since, now=t)
            f.field = field
            field.advance(1.0 / 60.0, f)
            if t >= moments[shown][1] - 1e-6:
                cells.append((f"{wave}: {moments[shown][0]} {t:.2f} s", leaf_cell(scene, f, style, dpr)))
                shown += 1
    sheet(out / f"voices_{dpr:g}x.png", cells, 6, scene.family)


def sheet_sizes(out: Path, scene: Scene) -> None:
    v = scene.voice()
    w, h = 456.0, 144.0
    cells = []
    for size, scale in hl.HUD_SIZE_SCALE.items():
        style = hl.HudStyle(size=size)
        for dpr in (1.0, 2.0):
            f = scene.frame(hl.Stem.LISTEN, "Listening", voice=v)
            f.cx, f.bottom = w / 2 / scale, (h - 24 * scale) / scale   # design px; the bottom gap stays
            cells.append((f"size {size} at {dpr:g}x", leaf_cell(scene, f, style, dpr, w=w, h=h)))
    sheet(out / "sizes.png", cells, 2, scene.family)


def sheet_scales(out: Path, scene: Scene) -> None:
    v = scene.voice()
    cells = []
    for stem, label in ((hl.Stem.LISTEN, "Listening"), (hl.Stem.DONE, "Done"), (hl.Stem.ERROR, "Mic unavailable")):
        for dpr in (1.0, 1.25, 1.5, 2.0):
            f = scene.frame(stem, label, voice=v if stem is hl.Stem.LISTEN else None,
                            since_state=0.9 if stem is hl.Stem.DONE else 5.0)
            cells.append((f"{stem.value} at {dpr:g}x", leaf_cell(scene, f, hl.HudStyle(), dpr)))
    sheet(out / "scales.png", cells, 4, scene.family)


def sheet_motion(out: Path, scene: Scene, dpr: float = 2.0) -> None:
    v = scene.voice()
    cells = []
    enter = [0.0, 0.08, 0.16, 0.22, 0.28, 0.34, 0.40, 0.46, 0.52, 0.62]
    for t in enter:
        f = scene.frame(hl.Stem.LISTEN, "Listening", opening=hl.enter_opening(t), since_enter=t,
                        since_state=t, voice=v)
        cells.append((f"enter {t:.2f} s", leaf_cell(scene, f, hl.HudStyle(), dpr)))
    for e in [0.0, 0.04, 0.08, 0.12, 0.16, 0.2, 0.26, 0.32, 0.38, 0.45]:
        f = scene.frame(hl.Stem.LISTEN, "Listening", opening=hl.leave_opening(e), voice=v)
        cells.append((f"exit {e:.2f} s", leaf_cell(scene, f, hl.HudStyle(), dpr)))
    sheet(out / "motion.png", cells, 4, scene.family)


def sheet_backdrops(out: Path, scene: Scene, dpr: float = 2.0) -> None:
    v = scene.voice()
    cells = []
    for bg in ("dark", "light", "busy"):
        for stem, label, ai in ((hl.Stem.LISTEN, "Listening", False), (hl.Stem.LISTEN, "Listening", True),
                                (hl.Stem.ERROR, "Mic unavailable", False)):
            f = scene.frame(stem, label, ai=ai, voice=v if stem is hl.Stem.LISTEN else None)
            cells.append((f"{bg}{' AI' if ai else ''} {stem.value}", leaf_cell(scene, f, hl.HudStyle(), dpr, bg)))
    sheet(out / "backdrops.png", cells, 3, scene.family)


def sheet_f7(out: Path, scene: Scene, dpr: float = 2.0) -> None:
    """The long F7 leaf, one line and two. The widget writes the words; here they are only placed."""
    w, h = 584.0, 120.0
    cells = []
    looks = [("dark", hl.HudStyle(wave)) for wave in VOICES]
    looks += [("light", hl.HudStyle()), ("dark", hl.HudStyle(texture="plain")),
              ("dark", hl.HudStyle(edge="soft")), ("dark", hl.HudStyle("reach"))]
    looks += [("dark", hl.HudStyle(shape=shape)) for shape in hl.HUD_STYLE_CHOICES["shape"][1:]]
    for bg, style in looks:
        for lines in (SAMPLE[1:], SAMPLE):
            f = scene.frame(hl.Stem.LISTEN, "", voice=scene.voice(), w=w, h=h)
            f.label_w, f.caption = float(hl.CAPTION_W), 1.0
            f.height = float(hl.LEAF_H + (len(lines) - 1) * hl.CAPTION_LINE)
            with_past(f, style)

            def draw(p: QPainter, f: hl.LeafFrame = f, style: hl.HudStyle = style,
                     lines: Sequence[str] = lines) -> None:
                scene.painter.paint(p, f, style)
                draw_words(p, f, style, lines, scene.family)

            cells.append((f"F7 {bg} {style.waveform} {style.texture} {style.edge} {style.shape}, {len(lines)} line(s)",
                          cell(w, h, dpr, bg, draw)))
    sheet(out / "f7.png", cells, 2, scene.family)


def draw_words(p: QPainter, frame: hl.LeafFrame, style: hl.HudStyle, lines: Sequence[str], family: str) -> None:
    f = QFont(family)
    f.setPixelSize(15)
    f.setWeight(QFont.Weight.Medium)
    p.setFont(f)
    x = hl.leaf_geometry(frame, style.shape).stem_x + hl.TEXT_GAP
    for row, line in enumerate(reversed(lines)):
        p.setPen(QColor(*hl.INK, 255 if row == 0 else 178))
        p.drawText(QPointF(x, frame.bottom - hl.LEAF_H / 2.0 + 5.0 - row * hl.CAPTION_LINE), line)


# --------------------------------------------------------------------------- timing
def median_paint_ms(scene: Scene, style: hl.HudStyle, dpr: float = 1.5, n: int = 300) -> float:
    """Median time to move the voice and paint a settled LISTEN frame."""
    img = QImage(round(CELL_W * dpr), round(CELL_H * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor(DARK))
    p = QPainter(img)
    voice = hl.VoiceEnvelope()
    frame = with_past(scene.frame(hl.Stem.LISTEN, "Listening", voice=voice), style)
    scene.painter.paint(p, frame, style)             # warm the caches: the first paint builds them
    times = []
    for k in range(n):
        env = 0.5 + 0.5 * math.sin(k * 0.21)
        voice.advance(0.016, [env * (0.4 + 0.12 * ((k + i) % 5)) for i in range(hl.ROWS)])
        frame.now += 0.016
        t0 = time.perf_counter()
        if frame.field is not None:
            frame.field.advance(0.016, frame)
        scene.painter.paint(p, frame, style)
        times.append(time.perf_counter() - t0)
    p.end()
    return statistics.median(times) * 1000.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path, help="folder for the PNG sheets")
    args = ap.parse_args()
    app = QApplication.instance() or QApplication([])
    family = load_brand_font() or BRAND_FONT_FAMILY
    scene = Scene(family)
    for dpr in (1.0, 2.0):
        sheet_states(args.out, scene, dpr)
        sheet_voices(args.out, scene, dpr)
        sheet_shapes(args.out, scene, dpr)
    sheet_styles(args.out, scene)
    sheet_sizes(args.out, scene)
    sheet_scales(args.out, scene)
    sheet_motion(args.out, scene)
    sheet_backdrops(args.out, scene)
    sheet_f7(args.out, scene)
    print("median time to move the voice and paint, settled LISTEN, dpr 1.5, 300 paints (budget 3 ms):")
    for wave in hl.HUD_STYLE_CHOICES["waveform"]:
        print(f"  {wave:7} {median_paint_ms(scene, hl.HudStyle(wave)):.3f} ms")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
