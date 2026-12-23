"""The pill in the Setup page's preview is the pill that the HUD paints, pixel by pixel.

Node runs the page's drawing on the stand-in canvas of tests/test_leaf_preview.py, which keeps every call. Qt plays these
calls, and the HUD's own code paints the same moment. Both pictures come from the same Qt in the same run, so none is
stored that another system would draw a little differently. What lies under the drawing (the outlines, the voices, the
clocks) is compared in tests/test_leaf_preview_parity.py.

The grain begins at another place on the page than on the pill. So here both lay one flat tile over the leaf, which shows
how strong the grain is, and the noise itself is compared alone.
"""

from __future__ import annotations

import ast
import base64
import json
import math
import os
import re
import shutil
import subprocess
import unittest
from dataclasses import replace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient, QTransform)

import hud_leaf as hl
import indicator
from app_state import AppState
from indicator import GuiState
from tests.test_hud_motion import _close, _hud
from tests.test_leaf_preview import CANVAS, PAGE, SCRIPT
from tests.test_leaf_preview_parity import DT, Player, scene

INSIDE, EDGE = 5.0, 15.0        # levels of 255 that nobody sees. At the edge the HUD makes its shadow in a cheaper way
FLAT = QColor(215, 245, 225, 60)
RATIOS = (1.0, 1.5, 2.0)
LOOKS = (                       # every voice, shape, texture and edge, and the kinds of screen
    ("reach", "leaf", "ember", "veins", "rim", 1.0), ("fire", "drop", "forest", "plain", "soft", 1.5), ("silk", "split", "ocean", "veins", "soft", 2.0),
    ("ripple", "slate", "graphite", "plain", "rim", 1.0), ("stream", "capsule", "plum", "veins", "rim", 2.0), ("water", "sprout", "#3366cc", "veins", "rim", 1.5))
LABELS = {stem: indicator.status_label(state) for stem, state in (("listen", GuiState.RECORDING), ("work", GuiState.PROCESSING), ("done", GuiState.SUCCESS))}
SPOKEN = ast.literal_eval(re.search(r"const LEAF_SPOKEN = (\(.*?\))\.split", PAGE, re.S).group(1).replace("+\n", "\n")).split(" ")

DRIVER = r"""
measure = (px, text) => ({ width:job.widths[px + ' ' + text], actualBoundingBoxAscent:job.capital });
const pictures = job.scenes.map((s) => {
  const voice = new HUD.Voice(), field = HUD.field(s.voice, s.shape), words = new HUD.Words(), wide = LEAF_SPOKEN.map((word) => job.widths['15 ' + word]), seen = [];
  const look = { wave:s.voice, shape:s.shape, tex:s.texture, edge:s.edge, size:'1x' };
  let state = 'listen', stateAt = 0;
  LEAF.pal = themePalette(s.theme);
  s.bands.forEach((bands, i) => {
    const now = (i + 1) * job.dt, height = { x:s.heights[i], goal:s.goals[i] }, open = HUD.entering(now);
    if (s.stems[i] !== state) { state = s.stems[i]; stateAt = now; }
    const f = { cx:300, bottom:105, labelW:s.label, height:height.x, stem:state, now, sinceEnter:now, voice, opening:'leave' in s ? HUD.leaving(s.leave, open) : open };
    voice.advance(job.dt, bands); field.advance(job.dt, f); words.advance(job.dt, wide.slice(0, s.heard[i]), job.widths['15  ']);
    if (!s.look.includes(i)) return;
    const c = canvas({}, 600 * s.dpr, 150 * s.dpr), ctx = c.getContext('2d');
    ctx.setTransform(s.dpr, 0, 0, s.dpr, 0, 0);
    leafDraw(ctx, { look, state, stem:state, now, stateAt, voice, field, words, height, share:s.shares[i], frame:() => f }, 300, 105, s.dpr);
    seen.push(c.log);
  });
  return seen;
});
process.stdout.write(JSON.stringify({ pictures, grains:job.ratios.map((ratio) => leafGrain(canvas({}, 1, 1).getContext('2d'), ratio).log) }));
"""


# --------------------------------------------------------------------------- Qt plays a canvas
def _path(parts: list) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for (x, y), *more in parts:
        path.moveTo(x, y)
        for x, y in more:
            path.lineTo(x, y)
        path.closeSubpath()
    return path


def _colour(text: str) -> QColor:
    red, green, blue, *alpha = map(float, re.search(r"\((.*)\)", text).group(1).split(","))
    colour = QColor(int(red), int(green), int(blue))
    colour.setAlphaF(alpha[0] if alpha else 1.0)
    return colour


def _brush(style) -> QBrush:
    if isinstance(style, str):
        return QBrush(_colour(style))
    if "tile" in style:
        return QBrush(FLAT)
    box = style["box"]                      # x0 y0 x1 y1, or x y r of two circles
    gradient = QLinearGradient(*box) if len(box) == 4 else QRadialGradient(QPointF(*box[3:5]), box[5])
    for at, colour in style["stops"]:
        gradient.setColorAt(at, _colour(colour))
    return QBrush(gradient)


def _blank(wide: int, high: int, dpr: float = 1.0) -> QImage:
    picture = QImage(int(wide), int(high), QImage.Format.Format_ARGB32_Premultiplied)
    picture.setDevicePixelRatio(dpr)
    picture.fill(Qt.GlobalColor.transparent)
    return picture


def _pixels(picture: QImage) -> np.ndarray:
    return np.frombuffer(picture.constBits(), np.uint8).reshape(picture.height(), picture.width(), 4).astype(float)


def _shadow(path: QPainterPath, now: dict, wide: int, high: int) -> QImage:
    """What a canvas lays under a filled path: a Gaussian blur, whose deviation is half of shadowBlur."""
    mask = _blank(wide, high)
    p = QPainter(mask)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setTransform(QTransform(*now["m"]) * QTransform.fromTranslate(now["shadowOffsetX"], now["shadowOffsetY"]))
    p.fillPath(path, QColor(0, 0, 0))
    p.end()
    sigma, alpha = now["shadowBlur"] / 2.0, _pixels(mask)[..., 3]
    bell = np.exp(-0.5 * (np.arange(-math.ceil(3 * sigma), math.ceil(3 * sigma) + 1) / sigma) ** 2)
    for axis in (0, 1):
        alpha = np.apply_along_axis(np.convolve, axis, alpha, bell / bell.sum(), "same")
    dark = np.zeros((high, wide, 4), np.uint8)
    dark[..., 3] = alpha * _colour(now["shadowColor"]).alphaF() + 0.5
    return QImage(dark.tobytes(), wide, high, 4 * wide, QImage.Format.Format_ARGB32_Premultiplied).copy()


def drawn(log: list, wide: int, high: int, dpr: float = 1.0) -> QImage:
    """The picture that these calls make on a canvas of this many pixels."""
    picture, path, hint = _blank(wide, high, dpr), QPainterPath(), QPainter.RenderHint
    here = lambda now: QTransform(*now["m"]) * QTransform.fromScale(1.0 / dpr, 1.0 / dpr)       # Qt lays text out for the ratio, as in the HUD
    p = QPainter(picture)
    p.setRenderHints(hint.Antialiasing | hint.TextAntialiasing | hint.SmoothPixmapTransform)
    for call, args, now in log:
        p.setClipping(False)
        for n in now["clip"]:
            _, (shape,), then = log[n]
            p.setTransform(here(then))
            p.setClipPath(_path(shape["parts"]), Qt.ClipOperation.IntersectClip)
        p.setTransform(here(now))
        p.setOpacity(now["globalAlpha"])
        if call == "beginPath":
            path = QPainterPath()
        elif call == "moveTo" or call == "lineTo" and not path.elementCount():
            path.moveTo(*args)
        elif call == "lineTo":
            path.lineTo(*args)
        elif call == "roundRect":
            path.addRoundedRect(QRectF(*args[:4]), args[4], args[4])
        elif call == "arc":
            path.addEllipse(QPointF(*args[:2]), args[2], args[2])
        elif call == "fillRect":
            p.fillRect(QRectF(*args), _brush(now["fillStyle"]))
        elif call == "stroke":
            pen = QPen(_brush(now["strokeStyle"]), now["lineWidth"])
            pen.setCapStyle(Qt.PenCapStyle.RoundCap if now.get("lineCap") == "round" else Qt.PenCapStyle.FlatCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin if now.get("lineJoin") == "round" else Qt.PenJoinStyle.MiterJoin)
            p.strokePath(_path(args[0]["parts"]) if args else path, pen)
        elif call == "fill" and args:       # the body: only its shadow falls on the canvas
            p.setTransform(QTransform.fromScale(1.0 / dpr, 1.0 / dpr))
            p.drawImage(QRectF(0, 0, wide, high), _shadow(_path(args[0]["parts"]), now, int(wide), int(high)))
        elif call == "fill":
            p.fillPath(path, _brush(now["fillStyle"]))
        elif call == "fillText":
            font = hl.label_font(indicator.load_brand_font())       # a new one each time: Qt keeps the layout of the first ratio it is used at
            font.setPixelSize(int(re.search(r" (\d+)px ", now["font"]).group(1)))
            p.setFont(font)
            p.setPen(QPen(_brush(now["fillStyle"]), 1.0))
            p.drawText(QPointF(*args[1:]), args[0])
        elif call == "putImageData":
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.drawImage(0, 0, _image(args[0]))
        elif call == "drawImage":
            source, x, y, *size = args
            w, h = source[0][1][0]["w"], source[0][1][0]["h"]
            p.setRenderHint(hint.SmoothPixmapTransform, now.get("imageSmoothingEnabled", True))
            p.drawImage(QRectF(x, y, *(size or (w, h))), drawn(source, w, h))
        elif call != "clip":
            raise AssertionError("no picture is made of " + call)
    p.end()
    return picture


def _image(data: dict) -> QImage:
    return QImage(base64.b64decode(data["data"]), data["w"], data["h"], 4 * data["w"], QImage.Format.Format_RGBA8888).copy()


def _flat_tile(dpr: float) -> QPixmap:
    tile = QPixmap(8, 8)
    tile.fill(FLAT)
    tile.setDevicePixelRatio(dpr)
    return tile


def apart(page: QImage, hud: QImage) -> tuple[float, float]:
    """How far two pictures on a grey ground are from each other, in levels of 255: inside the leaf (without the worst pixel of
    a thousand), and at its edge and around it (the worst pixel)."""
    a, b = _pixels(page), _pixels(hud)
    levels = np.abs((a - b)[..., :3] - (a - b)[..., 3:] / 2.0).max(axis=2)
    inside = b[..., 3] > 215.0
    for _ in range(2):                      # two pixels away from the edge
        inside[1:-1, 1:-1] = inside[1:-1, 1:-1] & inside[:-2, 1:-1] & inside[2:, 1:-1] & inside[1:-1, :-2] & inside[1:-1, 2:]
    return float(np.percentile(levels[inside], 99.9)) if inside.any() else 0.0, float(levels[~inside].max())


# --------------------------------------------------------------------------- the comparison
def scenes() -> dict[str, dict]:
    """Moments of a dictation in every look, and of F7. The words come fast here, so that three lines are soon there."""
    out = {}
    for voice, shape, theme, texture, edge, dpr in LOOKS:
        # Water is chaotic: a rounding difference grows until two pools only look alike. So it is seen while it falls.
        s = scene(voice, shape, range(34), [14, 20, 27, 33]) if voice == "water" else scene(voice, shape, range(111), [14, 20, 56, 70, 84, 92, 110], work=66, done=80)
        out[voice] = {**s, "theme": theme, "texture": texture, "edge": edge, "dpr": dpr}
    for gone in (0.04, 0.1, 0.24, 0.35):
        out["leaves for %s s" % gone] = {**out["reach"], **scene("reach", "leaf", range(61), [60]), "dpr": 1.5, "leave": gone}
    out["f7"] = {**out["reach"], **scene("reach", "slate", range(121), [40, 50, 63, 71, 79, 107, 120], work=104), "label": float(hl.CAPTION_W), "dpr": 1.5,
                 "heard": [0 if n < 42 else min(len(SPOKEN), n - n % 3 - 39) for n in range(121)], "shares": [0.8 if n < 42 else 1.0 for n in range(121)]}
    out["label fades"] = {**out["reach"], **scene("reach", "leaf", range(57), [56]), "shares": [0.3] * 57}
    for s in out.values():
        s.setdefault("heard", [0] * len(s["stems"]))
        s.setdefault("shares", [0.0] * len(s["stems"]))
    return out


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's script")
class TestLeafPreviewPicture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app, cls.hud = _hud(state=AppState.RECORDING, live_active=True)
        cls.addClassCleanup(_close, cls.hud)
        cls.scenes = scenes()
        with mock.patch.object(hl, "_grain_tile", _flat_tile):
            cls.painted = {name: cls.paint(s) for name, s in cls.scenes.items()}
        label, words = QFontMetricsF(cls.hud._font), QFontMetricsF(cls.hud._font_caption)
        lines = [" ".join(SPOKEN[a:b]) for a in range(len(SPOKEN)) for b in range(a + 1, len(SPOKEN) + 1)]
        widths = {**{"13 " + text: label.horizontalAdvance(text) for text in LABELS.values()},
                  **{"15 " + text: words.horizontalAdvance(text) for line in [*lines, ""] for text in (line, line + " ")}}
        job = {"dt": DT, "scenes": list(cls.scenes.values()), "widths": widths, "capital": -words.tightBoundingRect("H").top(), "ratios": RATIOS}
        stage = "const job = %s, el = () => null, window = { devicePixelRatio:1 }, document = { createElement:() => canvas({}, 300, 150) };\n"
        done = subprocess.run(["node", "-"], input=CANVAS + stage % json.dumps(job) + SCRIPT + DRIVER, capture_output=True, text=True, encoding="utf-8", timeout=120)
        if done.returncode:
            raise AssertionError(done.stderr[-4000:])
        page = json.loads(done.stdout)
        cls.played, cls.grains = dict(zip(cls.scenes, page["pictures"])), page["grains"]

    @classmethod
    def paint(cls, s: dict) -> list[QImage]:
        """The scene as the HUD paints it. It adds how tall the leaf is, and how tall the words want it."""
        app, hud, player, seen = cls.app, cls.hud, Player(s), []
        hud._style = player.style = hl.HudStyle(waveform=s["voice"], shape=s["shape"], theme=s["theme"], texture=s["texture"], edge=s["edge"])
        hud._reset_caption()
        s["heights"], s["goals"], stem, since = [], [], None, 0.0
        for i, (state, bands, heard, share) in enumerate(zip(s["stems"], s["bands"], s["heard"], s["shares"])):
            app.live_preview = " ".join(SPOKEN[:heard])
            hud._advance_caption(DT)
            s["goals"].append(hud._caption_height())
            s["heights"].append(min(s["goals"][-1], ([hl.LEAF_H] + s["heights"])[-1] + 2.5))
            f = player.tick(state, bands, s["heights"][-1])
            if f.stem is not stem:
                stem, since = f.stem, f.now
            if i in s["look"]:
                f = replace(f, label=LABELS[state], since_state=f.now - since, caption=share, field=player.field)
                hud._stem, hud._pill_h, hud._dpr = f.stem, s["goals"][-1], s["dpr"]
                picture = _blank(600 * s["dpr"], 150 * s["dpr"], s["dpr"])
                p = QPainter(picture)
                p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
                player.painter.paint(p, f, player.style)
                if share > 0.5:
                    hud._paint_words(p, f)
                p.end()
                seen.append(picture)
        return seen

    def test_the_preview_draws_what_the_hud_paints(self) -> None:
        for name, s in self.scenes.items():
            for tick, log, hud in zip(s["look"], self.played[name], self.painted[name], strict=True):
                with self.subTest(name, tick=tick):
                    inside, edge = apart(drawn(log, hud.width(), hud.height(), s["dpr"]), hud)
                    self.assertLessEqual(inside, INSIDE)
                    self.assertLessEqual(edge, EDGE)

    def test_the_grain_is_the_same_noise(self) -> None:
        for ratio, log in zip(RATIOS, self.grains):
            hud = hl._grain_tile(ratio).toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            page = drawn(log, hud.width(), hud.height())
            self.assertGreater(len(np.unique(_pixels(hud)[..., 3])), 10)
            self.assertLessEqual(np.abs(_pixels(page) - _pixels(hud)).max(), 1.0, ratio)


if __name__ == "__main__":
    unittest.main()
