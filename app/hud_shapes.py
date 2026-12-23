"""
The silhouettes of the HUD: six outlines as numbers. No painter, no clock, no Qt.

An outline has a voice side, left of the stem, and a text side, right of it. hud_leaf fills it.
A living voice (hud_voices) asks the same numbers where the walls are (``vessel``), so what is
drawn and what holds the water cannot differ. The Setup page has the same outlines in
JavaScript (assets/setup_template.html); tests/test_leaf_preview_parity.py runs both and compares them.

Everything is in design pixels. ``d`` is the distance left of the stem, and y goes down.
A shape says how it looks when it is open; its box (LeafGeometry) says how far it has opened.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, NamedTuple

import numpy as np

LEAF_H = 36                 # the height of every shape where the text is
VOICE_W = 84                # from the stem to the far end of the voice side
TEXT_GAP = 12
RIGHT_INSET = 18
TIP_LEN = 58
TIP_ROUND = 4.0             # radius of the leaf's soft tip
D = np.arange(VOICE_W + 1.0)    # where a vessel knows its walls


@dataclass(frozen=True)
class LeafGeometry:
    """One outline at one instant: its box, its stem, and how far it has opened."""

    left: float
    top: float
    w: float
    h: float
    stem_x: float
    cy: float
    tip: float
    droop: float
    open_h: float = LEAF_H       # its height at the text once it is open (h grows with it)
    shape: str = "leaf"

    @property
    def scale(self) -> float:
        """How much taller than the usual leaf this one is: rows and veins spread with it."""
        return self.open_h / LEAF_H


# --------------------------------------------------------------------------- parts of an outline
def _smooth(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _arc(x: float, y: float, rx: float, ry: float, start: float, end: float) -> np.ndarray:
    """Part of an ellipse. Angles are quarter turns: 0 is to the right, 1 is down."""
    turn = np.linspace(start, end, int(abs(end - start) * 20) + 1) * (math.pi / 2.0)
    return np.stack([x + rx * np.cos(turn), y + ry * np.sin(turn)], 1)


def _curve(*points: tuple[float, float]) -> np.ndarray:
    """A Bezier curve with these control points."""
    t = np.linspace(0.0, 1.0, 25)[:, None]
    p = [np.array(q, float) for q in points]
    while len(p) > 1:
        p = [a + (b - a) * t for a, b in zip(p, p[1:])]
    return p[0]


def _round_box(x0: float, y0: float, x1: float, y1: float, r: float) -> np.ndarray:
    r = min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0)
    return np.concatenate([_arc(x1 - r, y0 + r, r, r, -1, 0), _arc(x1 - r, y1 - r, r, r, 0, 1),
                           _arc(x0 + r, y1 - r, r, r, 1, 2), _arc(x0 + r, y0 + r, r, r, 2, 3)])


def _round_corners(corners: list[tuple[float, float]], r: float) -> np.ndarray:
    """A polygon whose corners start to turn ``r`` px before they are reached."""
    p, out = [np.array(c, float) for c in corners], []
    for before, corner, after in zip(p[-1:] + p, p, p[1:] + p[:1]):
        ways = [before - corner, after - corner]
        lengths = [math.hypot(*w) for w in ways]
        turn = min(r, 0.49 * min(lengths))
        start, end = (corner + w * (turn / max(n, 1e-9)) for w, n in zip(ways, lengths))
        out.append(_curve(tuple(start), tuple(corner), tuple(end)))
    return np.concatenate(out)


class _Open(NamedTuple):
    """How far a box has opened: multiply the numbers of an open shape by these."""

    along: float        # left of the stem
    down: float         # from the centre line
    middle: float       # y of the centre line
    right: float        # px of the text side now

    @classmethod
    def of(cls, geo: LeafGeometry) -> "_Open":
        return cls((geo.stem_x - geo.left) / VOICE_W, geo.h / SHAPES[geo.shape].whole(geo.open_h),
                   geo.top + geo.h / 2.0, geo.left + geo.w - geo.stem_x)


def _closed(geo: LeafGeometry, d: np.ndarray, top: np.ndarray, bottom: np.ndarray,
            text_side: np.ndarray) -> np.ndarray:
    """One outline from its two walls left of the stem and its text side, top to bottom."""
    o = _Open.of(geo)
    x = geo.stem_x - d * o.along
    high, low = np.stack([x, o.middle + top * o.down], 1), np.stack([x, o.middle + bottom * o.down], 1)
    return np.concatenate([high[::-1], text_side, low])


# --------------------------------------------------------------------------- the six shapes
def _leaf(geo: LeafGeometry) -> list[np.ndarray]:
    """A round end for the text, and on the left a bud that opens into a drooping, soft-pointed
    tip (geo.tip 0 = bud, 1 = full tip)."""
    x, y, w, h, tf = geo.left, geo.top, geo.w, geo.h, geo.tip
    r = min(h, w) / 2.0
    ee = r + max(0.0, min(TIP_LEN, w * 0.4) - r) * tf
    ty = y + h * (0.5 + geo.droop * tf)
    k, rr = 0.5523, TIP_ROUND * tf

    def between(bud: tuple[float, float], tip: tuple[float, float]) -> tuple[float, float]:
        return bud[0] + (tip[0] - bud[0]) * tf, bud[1] + (tip[1] - bud[1]) * tf

    low, high = (x + rr, ty + rr * 0.45), (x + rr, ty - rr * 0.45)
    return [np.concatenate([
        _arc(x + w - r, y + r, r, r, -1, 0), _arc(x + w - r, y + h - r, r, r, 0, 1),
        _curve((x + ee, y + h), between((x + ee - ee * k, y + h), (x + ee * 0.62, y + h)),
               between((x, ty + (y + h - ty) * k), (x + ee * 0.3, ty + (y + h - ty) * 0.5)), low),
        # The control point sits rr left of the box, so the curve's extreme is exactly
        # geo.left: the path's bounds equal the geometry.
        _curve(low, (x - rr, ty), high),
        _curve(high, between((x, ty - (ty - y) * k), (x + ee * 0.3, ty - (ty - y) * 0.5)),
               between((x + ee - ee * k, y), (x + ee * 0.62, y)), (x + ee, y))])]


def _capsule(geo: LeafGeometry) -> list[np.ndarray]:
    """Round ends."""
    return [_round_box(geo.left, geo.top, geo.left + geo.w, geo.top + geo.h, geo.h / 2.0)]


def _drop(geo: LeafGeometry) -> list[np.ndarray]:
    """A globe of glass for the voice that flows into a slim bar for the text."""
    grow, bar, middle = max(0.0, geo.open_h - LEAF_H), geo.open_h / 2.0, 46.0
    long, high = 30.0 + 0.15 * grow, _drop_height(geo.open_h) / 2.0
    d = np.append(np.arange(0.0, middle, 0.75), middle + long * np.sin(np.linspace(0.0, math.pi / 2.0, 31)))
    globe = high * np.sqrt(np.maximum(0.0, 1.0 - ((d - middle) / long) ** 2))
    near = np.maximum(0.0, 1.0 - np.abs(globe - bar) / (high - bar))      # where the globe meets the bar ..
    neck = np.maximum(globe, bar) + (high - bar) / 4.0 * near * near      # .. there is no corner
    half, o = np.where(d < middle, neck, globe), _Open.of(geo)
    ry = bar * o.down
    rx = min(ry, o.right)
    return [_closed(geo, d, -half, half, _arc(geo.stem_x + o.right - rx, o.middle, rx, ry, -1, 1))]


def _drop_height(height: float) -> float:
    return 54.0 + 0.8 * max(0.0, height - LEAF_H)


_WAIST = 0.72


def _sprout(geo: LeafGeometry) -> list[np.ndarray]:
    """Two leaves on one stem: one for the voice, one for the text."""
    def blade(length: float, belly: float, tip: float, droop: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        d = np.sort(np.append(belly * np.linspace(0.0, 1.0, 20), length - tip * np.linspace(1.0, 0.0, 41) ** 2))
        half = (geo.open_h / 2.0 * (_WAIST + (1.0 - _WAIST) * np.sin(math.pi / 2.0 * np.minimum(1.0, d / belly)))
                * np.sin(math.pi / 2.0 * np.clip((length - d) / tip, 0.0, 1.0) ** 0.92) ** 0.8)
        middle = droop * geo.open_h * geo.tip * _smooth((d - length + tip) / tip)
        return d, middle - half, middle + half

    o = _Open.of(geo)
    d, top, bottom = blade(o.right, min(26.0, 0.4 * o.right), min(46.0, 0.6 * o.right), -0.05)
    x = geo.stem_x + np.append(d, d[-2::-1])
    text_side = np.stack([x, o.middle + np.append(top, bottom[-2::-1]) * o.down], 1)
    return [_closed(geo, *blade(VOICE_W, 26.0, 62.0, geo.droop), text_side)]


def _split(geo: LeafGeometry) -> list[np.ndarray]:
    """One body for the voice and one for the text. The stem stands at the head of the text, so
    the check or the cross it turns into has the same dark ground on every screen."""
    o = _Open.of(geo)
    tall, bar = geo.h / 2.0, geo.open_h / 2.0 * o.down
    return [_round_box(geo.left, o.middle - tall, geo.stem_x - 17.0 * o.along, o.middle + tall, 22.0),
            _round_box(geo.stem_x - 12.0 * o.along, o.middle - bar, geo.stem_x + o.right, o.middle + bar, 18.0)]


def _slate(geo: LeafGeometry) -> list[np.ndarray]:
    """Slanted ends, like something on its way."""
    o, slant = _Open.of(geo), 13.0 * geo.scale
    x0, x1 = geo.left, geo.left + geo.w
    return [_round_corners([(x0 + slant * o.along, geo.top), (x1, geo.top),
                            (x1 - min(slant, o.right / 2.0), geo.top + geo.h), (x0, geo.top + geo.h)], 6.0)]


class Shape(NamedTuple):
    outline: Callable[[LeafGeometry], list[np.ndarray]]     # closed polygons, (n, 2) each; the first has the voice
    whole: Callable[[float], float] = float     # height of the whole outline, from its height at the text
    inset: float = 0.0          # the text needs this much more room at its end than in the leaf
    waist: float = 1.0          # its height at the stem, as a share of its height at the text
    droops: bool = False        # it has a tip that hangs, and hangs lower after an error
    level: bool = False         # its veins run level up to the wall, they do not follow it


SHAPES: dict[str, Shape] = {
    "leaf": Shape(_leaf, droops=True),
    "capsule": Shape(_capsule),
    "drop": Shape(_drop, whole=_drop_height),
    "sprout": Shape(_sprout, inset=26.0, waist=_WAIST, droops=True),
    "split": Shape(_split, whole=lambda height: max(44.0, height)),
    "slate": Shape(_slate, inset=11.0, level=True),
}


def outline(geo: LeafGeometry) -> list[np.ndarray]:
    """The closed polygons of a geometry: one, or two for the split shape."""
    return SHAPES[geo.shape].outline(geo) if geo.w > 0.0 and geo.h > 0.0 else []


def text_side(label_w: float, shape: str) -> float:
    """From the stem to the right end of an open shape with a text this wide."""
    return TEXT_GAP + label_w + RIGHT_INSET + SHAPES[shape].inset


def overhang(shape: str) -> float:
    """How far a shape reaches above and below its height at the text: most in the usual leaf."""
    return (SHAPES[shape].whole(LEAF_H) - LEAF_H) / 2.0


# --------------------------------------------------------------------------- the room for a voice
class Vessel(NamedTuple):
    """The inside of an open shape left of the stem, from the stem and from the centre line."""

    top: np.ndarray             # the walls at d = 0, 1 .. VOICE_W ..
    bottom: np.ndarray
    top_slope: np.ndarray
    bottom_slope: np.ndarray
    middle: np.ndarray          # .. and level between them, or on its way down to a tip that hangs
    near: np.ndarray            # where it begins and ends at every height in ACROSS
    far: np.ndarray
    height: float               # of the whole outline
    line: tuple[float, float]   # from where to where the middle has 2 px of room on both sides

    def at(self, d: float) -> tuple[float, float]:
        k = min(max(int(d), 0), VOICE_W - 1)
        share = min(max(d - k, 0.0), 1.0)
        (t0, t1), (b0, b1) = self.top[k:k + 2].tolist(), self.bottom[k:k + 2].tolist()
        return t0 + (t1 - t0) * share, b0 + (b1 - b0) * share


ACROSS = np.linspace(-0.5, 0.5, 41)     # heights in a vessel, as shares of its whole height


def _span(u: np.ndarray, v: np.ndarray, lines: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The smallest and the largest v of a closed polygon on every line u = .. (inf, -inf: it is not there)."""
    u1, v1, at = np.roll(u, -1), np.roll(v, -1), lines[:, None]
    cross = (u <= at) != (u1 <= at)
    hit = v + (at - u) / np.where(u1 == u, 1.0, u1 - u) * (v1 - v)
    return np.where(cross, hit, np.inf).min(1), np.where(cross, hit, -np.inf).max(1)


@lru_cache(maxsize=64)
def vessel(shape: str, height: float, droop: float) -> Vessel:
    """Read off the outline itself: where does each column and each row of the voice side cross it?"""
    spec = SHAPES[shape]
    whole = spec.whole(height)
    geo = LeafGeometry(-VOICE_W, -whole / 2.0, 3.0 * VOICE_W, whole, 0.0, 0.0, 1.0 if spec.droops else 0.0,
                       droop, height, shape)
    x, y = outline(geo)[0].T
    top, bottom = _span(x, y, -D)
    there = np.nonzero(top <= bottom)[0]
    for line in (top, bottom):                      # beyond its ends a vessel has no room at all
        line[:there[0]], line[there[-1] + 1:] = (top[there[[0, -1]]] + bottom[there[[0, -1]]]) / 2.0
    middle = (top + bottom) / 2.0 if spec.droops else np.zeros(D.size)
    near, far = _span(y, -x, ACROSS * whole)
    there = np.nonzero(near <= far)[0]
    near, far = (np.interp(ACROSS, ACROSS[there], end[there]) for end in (near, far))
    line = np.nonzero((middle - top >= 2.0) & (bottom - middle >= 2.0))[0]
    return Vessel(top, bottom, np.gradient(top), np.gradient(bottom), middle, near, far, whole,
                  (float(line[0]), float(line[-1])))
