"""The silhouettes of the HUD (hud_shapes): each one has room for its text, its stem and its voice.

Geometry only. The looks are checked by eye with tools/hud_snapshots.py (docs/engineering-notes.md,
section 3.5).
"""

from __future__ import annotations

import functools
import itertools
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

import hud_leaf as hl
import hud_shapes as hs
from indicator import load_brand_font

HEIGHTS = (float(hl.LEAF_H), 44.5, float(hl.CAPTION_H))     # one line, on its way, two lines
WORD = 60.0


def setUpModule() -> None:
    global _APP
    _APP = QApplication.instance() or QApplication([])


def frame(height: float = hl.LEAF_H, label_w: float = WORD, stem: hl.Stem = hl.Stem.LISTEN,
          opening: hl.Opening = hl.OPEN) -> hl.LeafFrame:
    return hl.LeafFrame(cx=260.0, bottom=90.0, label_w=label_w, opening=opening, stem=stem, ai=False, label="",
                        since_state=5.0, since_enter=5.0, now=3.3, voice=hl.VoiceEnvelope(), height=height,
                        droop=hl.DROOP_ERROR if stem is hl.Stem.ERROR else hl.DROOP)


def every_shape(test):
    """Run a test once for each shape."""
    @functools.wraps(test)
    def run(self):
        for shape in hs.SHAPES:
            with self.subTest(shape=shape):
                test(self, shape)
    return run


def walls_near(geo: hl.LeafGeometry, dx: float) -> tuple[float, float]:
    """(highest, lowest) y of the outline at this distance right of the stem, from the centre line."""
    column = QRectF(geo.stem_x + dx - 0.05, geo.cy - 200.0, 0.1, 400.0)
    path = hl.leaf_path(geo)
    strip = hl.QPainterPath()
    strip.addRect(column)
    box = path.intersected(strip).boundingRect()
    return box.top() - geo.cy, box.bottom() - geo.cy


class TestEveryShape(unittest.TestCase):
    @every_shape
    def test_its_box_holds_the_outline_while_it_opens_and_leaves(self, shape):
        """The painter makes its pictures as large as the box: what is outside of it would be cut."""
        ways = [hl.enter_opening(k / 60.0) for k in range(10, 40)] + [hl.leave_opening(k / 60.0) for k in range(28)]
        for opening, height in itertools.product(ways, HEIGHTS):
            geo = hl.leaf_geometry(frame(height, opening=opening), shape)
            for points in hs.outline(geo):
                low, high = points.min(0), points.max(0)
                self.assertGreaterEqual(low[0], geo.left - 0.01)
                self.assertGreaterEqual(low[1], geo.top - 0.01)
                self.assertLessEqual(high[0], geo.left + geo.w + 0.01)
                self.assertLessEqual(high[1], geo.top + geo.h + 0.01)

    @every_shape
    def test_it_opens_without_a_jump(self, shape):
        def area(opening):
            total = 0.0
            for x, y in (p.T for p in hs.outline(hl.leaf_geometry(frame(opening=opening), shape))):
                total += abs(float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum())) / 2.0
            return total

        opens = np.array([area(hl.enter_opening(k / 120.0)) for k in range(20, 80)])
        steps = np.diff(opens) / opens[-1]
        self.assertLess(steps.max(), 0.15)
        self.assertGreater(steps.min(), -0.005)         # the leaf's bud gives a little away to its tip
        self.assertGreater(opens[-1], 4000.0)

    @every_shape
    def test_the_words_have_room(self, shape):
        for height, width, half in ((36.0, WORD, 8.0), (36.0, 24.0, 8.0), (36.0, hl.CAPTION_W, 9.0),
                                    (56.0, hl.CAPTION_W, 19.0)):
            geo = hl.leaf_geometry(frame(height, width), shape)
            path, x = hl.leaf_path(geo), geo.stem_x + hl.TEXT_GAP
            for px, py in itertools.product((x, x + width / 2.0, x + width), (geo.cy - half, geo.cy + half)):
                self.assertTrue(path.contains(QPointF(px, py)), (height, width, px - x, py - geo.cy))

    @every_shape
    def test_the_stem_and_what_it_turns_into_stand_on_the_body(self, shape):
        """On a light page a pale mark is lost where the body does not lie under it."""
        painter, dpr = hl.LeafPainter(hl.label_font(load_brand_font() or "Segoe UI")), 2.0
        for stem, height in itertools.product(hl.Stem, HEIGHTS):
            f = frame(height, stem=stem)
            geo = hl.leaf_geometry(f, shape)
            pictures = []
            for draw in (lambda p: painter._paint_stem(p, f, geo, (255, 255, 255)),
                         lambda p: p.fillPath(hl.leaf_path(geo), QColor(0, 0, 0))):
                img = QImage(1040, 260, QImage.Format.Format_RGBA8888)
                img.setDevicePixelRatio(dpr)
                img.fill(QColor(0, 0, 0, 0))
                p = QPainter(img)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                draw(p)
                p.end()
                pictures.append(np.frombuffer(img.constBits(), np.uint8).reshape(260, -1, 4)[..., 3].copy())
            mark, body = pictures
            self.assertGreater((mark > 128).sum(), 20)
            self.assertEqual(((mark > 128) & (body < 200)).sum(), 0, (stem, height))

    @every_shape
    def test_a_longer_text_only_makes_it_longer(self, shape):
        """Around the stem a word and the F7 words have the same outline."""
        for height in HEIGHTS:
            word, words = (hl.leaf_geometry(frame(height, w), shape) for w in (WORD, float(hl.CAPTION_W)))
            for dx in range(-80, 44, 4):
                for a, b in zip(walls_near(word, dx), walls_near(words, dx)):
                    self.assertAlmostEqual(a, b, delta=0.15, msg=(height, dx))

    def test_the_canvas_knows_how_far_a_shape_reaches_over_its_text(self):
        for shape in hs.SHAPES:
            geo = hl.leaf_geometry(frame(), shape)
            path = hl.leaf_path(geo).boundingRect()
            self.assertAlmostEqual(geo.cy - path.top(), hl.LEAF_H / 2.0 + hs.overhang(shape), delta=0.1)
            taller = hl.leaf_geometry(frame(hl.CAPTION_H), shape)
            self.assertLessEqual(taller.cy - hl.leaf_path(taller).boundingRect().top(),
                                 hl.CAPTION_H / 2.0 + hs.overhang(shape) + 0.1)


class TestVessel(unittest.TestCase):
    """What a voice knows about the room it is in."""

    def assert_edge(self, path, x: float, y: float, inward: tuple[float, float]) -> None:
        """The outline passes this point, and its inside lies this way."""
        for way, inside in ((0.8, True), (-0.8, False)):
            at = QPointF(x + way * inward[0], y + way * inward[1])
            self.assertEqual(path.contains(at), inside, (x, y, inward))

    @every_shape
    def test_its_walls_are_the_outline_the_painter_draws(self, shape):
        for height, droop in itertools.product(HEIGHTS, (hl.DROOP, hl.DROOP_ERROR)):
            f = frame(height)
            f.droop = droop
            geo, walls = hl.leaf_geometry(f, shape), hs.vessel(shape, height, droop)
            path, (first, last) = hl.leaf_path(geo), walls.line
            self.assertGreater(last - first, 60.0)
            for d in np.linspace(first + 1.0, last - 4.0, 12):
                for y, down in zip(walls.at(d), (1.0, -1.0)):
                    with self.subTest(height=height, droop=droop, d=d):
                        self.assert_edge(path, geo.stem_x - d, geo.cy + y, (0.0, down))
            for share in np.linspace(-0.4, 0.4, 9):
                y = geo.cy + share * walls.height
                near, far = (float(np.interp(share, hs.ACROSS, end)) for end in (walls.near, walls.far))
                with self.subTest(height=height, droop=droop, share=share):
                    self.assert_edge(path, geo.stem_x - far, y, (1.0, 0.0))
                    if near > 0.0:                          # else it goes on behind the stem
                        self.assert_edge(path, geo.stem_x - near, y, (-1.0, 0.0))

    def test_only_the_split_shape_keeps_the_voice_away_from_the_stem(self):
        for shape in hs.SHAPES:
            near = float(np.interp(0.0, hs.ACROSS, hs.vessel(shape, 36.0, hl.DROOP).near))
            self.assertEqual(near > 0.0, shape == "split", shape)

    @every_shape
    def test_it_has_no_room_outside_of_its_ends(self, shape):
        walls = hs.vessel(shape, 36.0, hl.DROOP)
        outside = (hs.D < walls.near.min()) | (hs.D > walls.far.max())
        self.assertEqual((walls.bottom - walls.top)[outside].max(initial=0.0), 0.0)
        self.assertTrue((walls.bottom >= walls.top).all())
        self.assertTrue(np.isfinite(np.concatenate(walls[:7])).all())

    @every_shape
    def test_its_middle_line_runs_inside(self, shape):
        for height in HEIGHTS:
            walls = hs.vessel(shape, height, hl.DROOP)
            on = (hs.D >= walls.line[0]) & (hs.D <= walls.line[1])
            self.assertGreaterEqual((walls.middle - walls.top)[on].min(), 2.0)
            self.assertGreaterEqual((walls.bottom - walls.middle)[on].min(), 2.0)


if __name__ == "__main__":
    unittest.main()
