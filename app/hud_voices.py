"""
The living voices of the HUD leaf: water, fire, silk and ripple.

hud_leaf draws the voice as pixel rows (Reach, Stream) from the frame alone. A living voice has
a past: water that was thrown up has to fall, a ring has to travel. So it is an object. The widget
steps it once per tick (``advance``), LeafFrame.field carries it, and the painter lets it draw
where the rows would be (``paint``).

All of them tell the same story, so they can replace each other:

- LISTEN: the five bands of the voice move it. In silence it is quiet, and still alive.
- WORK: nobody speaks. It moves in time with the bead in the stem.
- DONE, NOTICE, ERROR: it goes into the stem in PRESENCE_S, and is then exactly gone.

Each one asks its vessel (hud_shapes) where the walls are, so it fits every shape of the HUD.

``d`` is the distance left of the stem and ``y`` is down from the centre line, both in design
pixels. Every rate is per second. The Setup page draws the same voices in JavaScript
(assets/setup_template.html); tests/test_leaf_preview_parity.py runs both and compares them.

Imports hud_leaf, hud_shapes, theme, PySide6 and numpy only. hud_leaf takes nothing from here but
a type, for the type checker.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QImage, QLinearGradient, QPainter, QPainterPath, QPen

import hud_leaf as hl
from hud_shapes import ACROSS, D, Vessel, vessel
from theme import oklch_to_srgb

PRESENCE_S = 0.3            # to come out of the stem, and to go back into it
WORK_S = 0.25               # from the voice to the working motion
BEAD = math.pi * 1.4        # the stem's bead (hud_leaf._stem_bead) runs at this rate
_ONSET_FAST_S = 0.02
_ONSET_SLOW_S = 0.12


def _toward(value: float, goal: float, step: float) -> float:
    """Linear and exact: it arrives at the goal, it never only comes near."""
    return min(goal, value + step) if value < goal else max(goal, value - step)


def _smooth(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


# --------------------------------------------------------------------------- pictures
def vessel_of(frame: hl.LeafFrame, shape: str) -> Vessel:
    return vessel(shape, round(frame.height, 2), round(frame.droop, 4))


def _cells(height: float, cell: float) -> tuple[np.ndarray, np.ndarray]:
    """(d, y) of the middles of the columns and rows of a coarse picture of a vessel."""
    rows = math.ceil(height / cell)
    return (np.arange(int(hl.VOICE_W / cell)) + 0.5) * cell, (np.arange(rows) - (rows - 1) / 2.0) * cell


def _inside(walls: Vessel, d: np.ndarray, y: np.ndarray, soft: float) -> np.ndarray:
    """1 inside the vessel, 0 at its walls and outside, for every row y and column d."""
    return (np.clip((y[:, None] - np.interp(d, D, walls.top)) / soft, 0.0, 1.0)
            * np.clip((np.interp(d, D, walls.bottom) - y[:, None]) / soft, 0.0, 1.0))


def _image(rgb: np.ndarray, alpha: np.ndarray) -> QImage:
    """A picture from arrays: rgb (h, w, 3) in 0..255 and alpha (h, w) in 0..1."""
    a = np.clip(alpha, 0.0, 1.0)
    return _mixed([rgb[..., colour] * a for colour in range(3)], a)


def _mixed(rgb: list[np.ndarray], alpha: np.ndarray) -> QImage:
    """A picture from red, green and blue that are already multiplied with their alpha."""
    h, w = alpha.shape
    pixels = np.empty((h, w, 4), np.uint8)
    for channel, light in enumerate((*reversed(rgb), alpha * 255.0)):
        pixels[..., channel] = light + 0.5
    data = pixels.tobytes()
    return QImage(data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def _spread(p: QPainter, geo: hl.LeafGeometry, rgb: np.ndarray, alpha: np.ndarray, cell: float) -> None:
    """Draw a coarse picture (rows from the top, columns from the stem), smoothly enlarged."""
    h, w = alpha.shape
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    p.drawImage(QRectF(geo.stem_x - w * cell, geo.cy - h * cell / 2.0, w * cell, h * cell),
                _image(rgb[:, ::-1], alpha[:, ::-1]))


def _sprinkle(p: QPainter, geo: hl.LeafGeometry, d: np.ndarray, y: np.ndarray, radius: float,
              rgb: np.ndarray, alpha: np.ndarray, dpr: float) -> None:
    """Small round dots, in one picture of device pixels. A dot is where it is and not on the
    next whole pixel, so a slow one glides. Where dots lie on each other their light adds up."""
    if not d.size:
        return
    x, y, r = (geo.stem_x - d) * dpr - 0.5, (geo.cy + y) * dpr - 0.5, radius * dpr
    reach = math.ceil(r + 0.5)
    left, top = math.floor(x.min()) - reach, math.floor(y.min()) - reach
    w, h = math.floor(x.max()) + reach + 1 - left, math.floor(y.max()) + reach + 1 - top
    near = np.arange(1 - reach, reach + 1)              # the pixels around a dot
    column, row = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    dx, dy = near - (x - column)[:, None], near - (y - row)[:, None]
    away = np.sqrt((dx * dx)[:, None, :] + (dy * dy)[:, :, None]).reshape(d.size, -1)
    light = np.minimum(1.0, np.maximum(0.0, r + 0.5 - away)) * alpha[:, None]
    at = ((row - top) * w + column - left)[:, None] + (near[:, None] * w + near).ravel()
    red, green, blue, total = (np.bincount(at.ravel(), part.ravel(), w * h).reshape(h, w)
                               for part in (*(light * rgb[:, c, None] for c in range(3)), light))
    less = 1.0 / np.maximum(1.0, total)         # as bright as a pixel gets, in the colour of the mixture
    picture = _mixed([red * less, green * less, blue * less], total * less)
    picture.setDevicePixelRatio(dpr)
    p.drawImage(QPointF(left / dpr, top / dpr), picture)


def _on_pixels(centre: np.ndarray, size: np.ndarray, dpr: float) -> np.ndarray:
    """The first device pixel of squares of ``size`` device pixels around these places."""
    half = 0.5 + 1e-6      # a rounding error must not send one row up and the next one down
    return np.floor(centre * dpr - size / 2.0 + half).astype(np.int64)


def _squares(p: QPainter, geo: hl.LeafGeometry, d: np.ndarray, y: np.ndarray, size: np.ndarray,
             col: tuple[int, int, int], alpha: np.ndarray, dpr: float) -> None:
    """Crisp squares, as near d, y as whole pixels allow, in one picture."""
    column, row = _on_pixels(geo.stem_x - d, size, dpr), _on_pixels(geo.cy + y, size, dpr)
    left, top = int(column.min()), int(row.min())
    light = np.zeros((int((row + size).max()) - top, int((column + size).max()) - left))
    for n in np.unique(size):
        of = size == n
        for i, j in np.ndindex(n, n):
            light[row[of] - top + i, column[of] - left + j] = alpha[of]
    picture = _image(np.broadcast_to(np.array(col, float), (*light.shape, 3)), light)
    picture.setDevicePixelRatio(dpr)
    p.drawImage(QPointF(left / dpr, top / dpr), picture)


# --------------------------------------------------------------------------- what they share
class LivingVoice:
    """Who drives the voice, and how much of it is here. Subclasses add the matter."""

    def __init__(self, shape: str = "leaf") -> None:
        self.shape = shape
        self.clear()

    def clear(self) -> None:
        """Start again, as for a leaf that comes up from hidden."""
        self.time = 0.0
        self.presence = 0.0          # 0 inside the stem, 1 here
        self.work = 0.0              # 0 the voice drives it, 1 the bead does
        self.fast = self.slow = 0.0  # two followers of the loudness; the gap is the onset

    @property
    def at_rest(self) -> bool:
        """Nothing is left to draw, so a finished leaf may stop repainting."""
        return self.presence == 0.0

    @property
    def onset(self) -> float:
        """How suddenly the voice just rose: a syllable that starts, not a vowel that lasts."""
        return max(0.0, self.fast - self.slow)

    def advance(self, dt: float, frame: hl.LeafFrame) -> None:
        """One tick. The caller caps ``dt``, so a stall is lost time and never a burst."""
        here = frame.stem in (hl.Stem.LISTEN, hl.Stem.WORK)
        if here and self.at_rest:
            self.clear()
        self.time += dt
        self.presence = _toward(self.presence, 1.0 if here else 0.0, dt / PRESENCE_S)
        self.work = _toward(self.work, 1.0 if frame.stem is hl.Stem.WORK else 0.0, dt / WORK_S)
        loud = sum(frame.voice.rows) / hl.ROWS
        self.fast += (loud - self.fast) * (1.0 - math.exp(-dt / _ONSET_FAST_S))
        self.slow += (loud - self.slow) * (1.0 - math.exp(-dt / _ONSET_SLOW_S))
        self._move(dt, frame, vessel_of(frame, self.shape))

    def _move(self, dt: float, frame: hl.LeafFrame, walls: Vessel) -> None:
        raise NotImplementedError

    def paint(self, p: QPainter, frame: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle,
              col: tuple[int, int, int], dpr: float) -> None:
        if not self.at_rest:
            self._draw(p, frame, geo, style, col, dpr, vessel_of(frame, self.shape))

    def _draw(self, p: QPainter, frame: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle,
              col: tuple[int, int, int], dpr: float, walls: Vessel) -> None:
        raise NotImplementedError


# --------------------------------------------------------------------------- water
def _near_pairs(d: np.ndarray, y: np.ndarray, reach: float) -> tuple[np.ndarray, ...]:
    """Every two drops that are nearer to each other than ``reach``, once: (i, j, the way from j to i
    along d and along y, its length). In order along the leaf, a drop has to look at the next k only:
    a few thousand pairs, where all of them are 39,060."""
    n, order = d.size, d.argsort()
    x = d[order]
    k = max(1, int((x.searchsorted(x + reach) - np.arange(n)).max()) - 1)
    gx, gy = (line[:, None] - np.ndarray((n, k), float, np.append(line, np.full(k, 1e6)), 8, (8, 8))   # the next k
              for line in (x, y[order]))
    away = gx * gx + gy * gy
    close = np.flatnonzero(away < reach * reach)
    i, ahead = np.divmod(close, k)
    return (order[i], order[i + ahead + 1], gx.ravel()[close], gy.ravel()[close],
            np.sqrt(away.ravel()[close]) + 1e-6)


def _read(at: np.ndarray, *lines: np.ndarray) -> list[np.ndarray]:
    """What every line says at these places, counted in its points, and level beyond its ends. As np.interp, but it
    looks for each place once and not once for each line."""
    at = np.minimum(np.maximum(at, 0.0), lines[0].size - 1.0)
    k = np.minimum(at.astype(np.intp), lines[0].size - 2)
    after, share = k + 1, at - k
    return [(low := line[k]) + (line[after] - low) * share for line in lines]


@lru_cache(maxsize=64)
def _pool(shape: str, height: float, droop: float) -> tuple[np.ndarray, float]:
    """(where each band beats, row 0 first; how far out a syllable has its full force) for the water
    in a vessel: the middles of five equal parts of the pool, and where the pool begins."""
    walls = vessel(shape, height, droop)
    pool = np.maximum(0.0, walls.bottom - walls.top - 6.0) * (walls.bottom > walls.bottom.max() - 9.0)
    filled = np.cumsum(pool) / pool.sum()
    return np.interp((0.9, 0.7, 0.5, 0.3, 0.1), filled, D), float(np.interp(0.03, filled, D))


@lru_cache(maxsize=64)
def _basin(shape: str, height: float, droop: float, cell: float) -> np.ndarray:
    """Where the soft body of the water may be, 0..1. No hard end where it flows into the stem."""
    walls = vessel(shape, height, droop)
    ds, ys = _cells(walls.height, cell)
    return _inside(walls, ds, ys, 1.0) * np.minimum(1.0, ds / 4.0)


class Water(LivingVoice):
    """Drops that act as water: they fall, press on each other and splash (double density
    relaxation, Clavet 2005). Each band of the voice beats under its own part of the pool, as a
    loudspeaker under a dish does, and a new syllable throws up what is next to the stem."""

    COUNT = 280
    DOT = 0.62                  # radius
    REACH = 3.615               # px at which two drops feel each other
    REST = 1.6                  # how many near ones a drop likes to have
    STIFF, NEAR = 0.0394, 0.1643    # how hard they press; these and REACH go with 1 / sqrt(COUNT)
    HOP = 0.5                   # px: the most that pressure moves a drop at once
    STEP = 1.0 / 60.0           # fixed, so the water does not depend on the frame rate
    PARTS = 2                   # they press this often in a step: with once, a still pool trembles
    GRAVITY, DRAG, VISCOSITY = 560.0, 0.45, 0.06
    LIFT, KICK, SPRAY = 9000.0, 17000.0, 9000.0     # px/s2 from a band, and from a syllable: up, and out
    SWAY, ROCK = 26.0, 240.0    # px/s2 along the leaf, in silence and while Odicto works
    SPEED = 260.0
    WALL, UNEVEN = 2.4, 0.8     # a drop's centre keeps this far from the wall, give or take: no neat rows
    BEATS = np.array([9.7, 8.3, 7.1, 5.9, 4.7])         # Hz
    CELL, BLUR, GAIN = 1.5, 4, 5.43                     # the soft body: px of a cell, passes, light of a drop

    def clear(self) -> None:
        super().clear()
        walls = vessel(self.shape, float(hl.LEAF_H), hl.DROOP)
        zones, _ = _pool(self.shape, float(hl.LEAF_H), hl.DROOP)
        # One big drop beside the stem (a sunflower's spacing). When the leaf opens, it falls.
        n = np.arange(self.COUNT)
        out, turn = np.sqrt((n + 0.5) / self.COUNT), n * 2.39996
        self.pos = np.stack([max(27.0, zones[2] - 7.0) + 21.0 * out * np.cos(turn), 14.0 * out * np.sin(turn)], 1)
        self.old = self.pos
        self.vel = np.zeros((self.COUNT, 2))
        rnd = hl.lcg(4)
        self.uneven = np.array([(next(rnd) * 2.0 - 1.0) * self.UNEVEN for _ in n])
        self.skin = np.zeros(self.COUNT)      # 1 at the surface, 0 inside
        self.floor = float(walls.bottom.max())
        self.debt = 0.0                       # time not yet simulated
        self.here = 0.0                       # it fades in, but never out: it flows into the stem
        self.start: Optional[np.ndarray] = None   # where the drops were when the stem called them in
        self.full = 1.0                       # and how much of the water was here then

    def _move(self, dt: float, frame: hl.LeafFrame, walls: Vessel) -> None:
        self.here = max(self.here, self.presence)
        floor = float(walls.bottom.max())
        if floor != self.floor:               # the leaf grows upward; the water stays on its floor
            down = np.array([0.0, floor - self.floor])
            self.pos, self.old, self.floor = self.pos + down, self.old + down, floor
            self.start = None if self.start is None else self.start + down
        called = frame.stem not in (hl.Stem.LISTEN, hl.Stem.WORK)
        if called and self.start is None:
            self.start, self.full = self.pos, max(self.presence, 1e-9)
        if self.start is not None:
            self._flow(dt, walls)
            if not called and self.presence >= self.full:
                self.start = None
            return
        if frame.opening.open_l < 0.5 and self.time < hl.ENTER_S:
            return                            # held until there is a leaf to fall into
        self.debt += dt
        while self.debt >= self.STEP:
            self.debt -= self.STEP
            self._step(frame, walls, self.time - self.debt)

    def _flow(self, dt: float, walls: Vessel) -> None:
        """Into the stem, the near drops first, all of them at the same end. A new recording that
        comes in the middle of it brings them back the same way."""
        gone = 1.0 - self.presence / self.full
        s = np.clip(gone * 1.6 - 0.6 * self.start[:, 0] / hl.VOICE_W, 0.0, 1.0)
        pos = self.start * (1.0 - s * s)[:, None]
        wall = self.WALL + self.uneven      # an F7 leaf shrinks around them meanwhile
        high, low = np.interp(pos[:, 0], D, walls.top) + wall, np.interp(pos[:, 0], D, walls.bottom) - wall
        middle = (high + low) / 2.0
        pos[:, 1] = np.clip(pos[:, 1], np.minimum(high, middle), np.maximum(low, middle))
        self.old = self.pos = pos
        self.vel = self.vel * math.exp(-dt / 0.05)      # only their glow: it does not go out at once
        self.debt = 0.0

    def _step(self, frame: hl.LeafFrame, walls: Vessel, t: float) -> None:
        n, dt, wall = self.COUNT, self.STEP / self.PARTS, self.WALL + self.uneven
        self.old, (d, y), (vd, vy) = self.pos, self.pos.T, self.vel.T

        # What moves it: weight, the bands under the pool, the syllable, the bead.
        zones, begins = _pool(self.shape, round(frame.height, 2), round(frame.droop, 4))
        beat = 0.12 + 0.88 * np.maximum(0.0, np.sin(2.0 * math.pi * self.BEATS * t + np.arange(5) * 1.9)) ** 2
        drive = np.array(frame.voice.rows) ** 1.3 * beat
        lift = (drive * np.exp(-((d[:, None] - zones) / 6.5) ** 2)).sum(1)
        deep = np.clip(1.0 - (_read(d, walls.bottom)[0] - wall - y) / 9.0, 0.0, 1.0)
        thrown = np.clip(1.0 - (d - begins) / 22.0, 0.0, 1.0) * self.onset
        along = (self.SWAY * math.sin(t * 1.9) * (1.0 - self.work)
                 + self.ROCK * math.sin(frame.now * BEAD) * self.work)
        faster_d = dt * (self.SPRAY * thrown + along)
        faster_y = dt * (self.GRAVITY - self.LIFT * lift * deep - self.KICK * thrown)
        drag = math.exp(-self.DRAG * dt)

        for _ in range(self.PARTS):
            was_d, was_y = d, y
            d = d + np.clip((vd + faster_d) * drag, -self.SPEED, self.SPEED) * dt
            y = y + np.clip((vy + faster_y) * drag, -self.SPEED, self.SPEED) * dt

            # How the drops press on each other. In a crowd a drop may not go far at once: it would
            # jump over the next one, into the next crowd, and shoot through a pool that lies still.
            i, j, gx, gy, r = _near_pairs(d, y, self.REACH)
            q = 1.0 - r / self.REACH
            press, push = q * q, q * q * q
            press = self.STIFF * (np.bincount(i, press, n) + np.bincount(j, press, n) - self.REST)
            push = self.NEAR * (np.bincount(i, push, n) + np.bincount(j, push, n))
            move = ((press[i] + press[j]) * q + (push[i] + push[j]) * q * q) / r
            dx, dy = (np.bincount(i, move * g, n) - np.bincount(j, move * g, n) for g in (gx, gy))
            less = self.HOP / np.maximum(self.HOP, np.hypot(dx, dy))
            d, y = d + dx * less, y + dy * less

            # The vessel holds them. A slope pushes at a right angle: straight up would lift a drop
            # that runs into it for free, and the pool would never come to rest. Its ends push along.
            for side, line, slopes in ((-1.0, walls.top, walls.top_slope), (1.0, walls.bottom, walls.bottom_slope)):
                edge, slope = _read(d, line, slopes)
                out = np.maximum(0.0, side * (y - edge) + wall) * side / (1.0 + slope * slope)
                d, y = d + out * slope, y - out
            near, far = _read((y / walls.height + 0.5) * (ACROSS.size - 1), walls.near, walls.far)
            d = np.clip(d, np.maximum(4.5 + self.uneven, near + wall), far - wall)
            vd, vy = (d - was_d) / dt, (y - was_y) / dt

        # They take each other along, and the ones with nothing above them shine.
        vel, thick = np.stack([vd, vy], 1), q * self.VISCOSITY * 0.5
        pulls = [thick * (v[j] - v[i]) for v in (vd, vy)]
        self.pos = np.stack([d, y], 1)
        self.vel = vel + np.stack([np.bincount(i, a, n) - np.bincount(j, a, n) for a in pulls], 1)
        below = gy / r * q
        above = np.bincount(i, np.maximum(0.0, below), n) + np.bincount(j, np.maximum(0.0, -below), n)
        self.skin = self.skin + (np.clip(1.0 - above / 0.55, 0.0, 1.0) - self.skin) * 0.36

    def _draw(self, p: QPainter, frame: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle,
              col: tuple[int, int, int], dpr: float, walls: Vessel) -> None:
        pos = self.old + (self.pos - self.old) * (self.debt / self.STEP)
        glint = np.array(style.palette.glint, float)
        inside = _basin(self.shape, round(frame.height, 2), round(frame.droop, 4), self.CELL)
        self._draw_body(p, geo, pos, np.array(col, float), glint, inside)
        d, y = pos.T
        quick = np.minimum(1.0, np.hypot(*self.vel.T) / 140.0)
        alpha = (0.42 + 0.33 * self.skin + 0.40 * quick) * (1.0 - 0.30 * d / hl.VOICE_W)
        alpha = alpha * np.minimum(1.0, d / 4.5) * self.here
        mix = (0.6 * quick * quick)[:, None]
        _sprinkle(p, geo, d, y, self.DOT, np.array(col, float) * (1.0 - mix) + glint * mix, alpha, dpr)

    def _density(self, pos: np.ndarray, w: int, h: int) -> np.ndarray:
        """How much water is around every cell of the soft body. Each drop is shared between the
        four cells next to it, and then it is blurred. (A matrix product would start threads,
        and on a busy machine the frame waited for them.)"""
        m = self.BLUR
        x, y = pos[:, 0] / self.CELL - 0.5 + m, pos[:, 1] / self.CELL + (h - 1) / 2.0 + m
        wide, high = w + 2 * m, h + 2 * m
        column = np.clip(np.floor(x), 0, wide - 2).astype(np.int64)
        row = np.clip(np.floor(y), 0, high - 2).astype(np.int64)
        fx, fy, at = x - column, y - row, row * wide + column
        dens = sum(np.bincount(at + step, share, wide * high) for step, share in (
            (0, (1.0 - fx) * (1.0 - fy)), (1, fx * (1.0 - fy)), (wide, (1.0 - fx) * fy), (wide + 1, fx * fy)))
        dens = dens.reshape(high, wide) * (self.GAIN * 0.25 ** (2 * m))
        for _ in range(2 * m):      # one pass is 1 2 1, and that is 1 1 done twice. It takes one cell from each side
            dens = dens[1:] + dens[:-1]
        for _ in range(2 * m):
            dens = dens[:, 1:] + dens[:, :-1]
        return dens

    def _draw_body(self, p: QPainter, geo: hl.LeafGeometry, pos: np.ndarray, col: np.ndarray,
                   glint: np.ndarray, inside: np.ndarray) -> None:
        """The water between the drops: a soft body with light on its surface."""
        rows, columns = inside.shape
        dens = self._density(pos, columns, rows)
        body = _smooth((dens - 0.45) / 0.5)
        rise = np.zeros_like(dens)
        rise[1:-1] = dens[2:] - dens[:-2]
        light = np.clip(rise * 1.4, 0.0, 1.0) * np.exp(-((dens - 0.62) / 0.28) ** 2)
        mix = (light * 0.5)[..., None]
        _spread(p, geo, col + (glint - col) * mix, (0.20 * body + 0.34 * light) * inside * self.here, self.CELL)


# --------------------------------------------------------------------------- fire
@lru_cache(maxsize=1)
def _lattice() -> np.ndarray:
    rnd = hl.lcg(21)
    return np.array([[next(rnd) for _ in range(64)] for _ in range(64)])


def _noise(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Smooth value noise in 0..1 that repeats after 64."""
    grid = _lattice()
    xi, yi = np.floor(x), np.floor(y)
    fx, fy = x - xi, y - yi
    fx, fy = fx * fx * (3.0 - 2.0 * fx), fy * fy * (3.0 - 2.0 * fy)
    x0, y0 = xi.astype(np.int64) & 63, yi.astype(np.int64) & 63
    x1, y1 = (x0 + 1) & 63, (y0 + 1) & 63
    a = grid[y0, x0] + (grid[y0, x1] - grid[y0, x0]) * fx
    b = grid[y1, x0] + (grid[y1, x1] - grid[y1, x0]) * fx
    return a + (b - a) * fy


# heat -> OKLCH (lightness, chroma, hue). Fire is the one voice that brings its own colours: a
# green flame does not read as fire. With the AI it burns blue, as gas does.
_WOOD = ((0.0, 0.36, 0.130, 25.0), (0.30, 0.56, 0.190, 34.0), (0.60, 0.74, 0.170, 55.0),
         (0.85, 0.90, 0.120, 88.0), (1.0, 0.97, 0.045, 100.0))
_GAS = ((0.0, 0.36, 0.110, 268.0), (0.30, 0.55, 0.150, 262.0), (0.60, 0.75, 0.110, 245.0),
        (0.85, 0.92, 0.050, 230.0), (1.0, 0.98, 0.015, 230.0))


@lru_cache(maxsize=2)
def flame_colours(ai: bool) -> np.ndarray:
    """64 colours from cold to hot."""
    stops = np.array(_GAS if ai else _WOOD)
    heat = np.linspace(0.0, 1.0, 64)
    light, chroma, hue = (np.interp(heat, stops[:, 0], stops[:, i]) for i in (1, 2, 3))
    return np.array([oklch_to_srgb(*c) for c in zip(light.tolist(), chroma.tolist(), hue.tolist())], float)


class Fire(LivingVoice):
    """A flame that burns from the stem to the tip. Each band feeds its own height of it, and a
    new syllable throws sparks. In silence a pilot flame is left. While Odicto works, the embers
    come back to the stem."""

    CELL = 1.5
    HOT_S = 0.06
    SPARK = 0.8                 # radius, px

    def clear(self) -> None:
        super().clear()
        self.hot = np.zeros(hl.ROWS)
        self.sparks: list[list[float]] = []     # thrown out: [d, y, speed out, speed down, age, life, phase]
        self.embers: list[list[float]] = []     # drawn in: [d, y, age, life] from where they glow up
        self.rnd = hl.lcg(8)
        self.wait = 0.0             # until the next spark or ember

    def _move(self, dt: float, frame: hl.LeafFrame, walls: Vessel) -> None:
        lit = 0.75 * math.exp(-self.time / 0.22) if self.time < 1.0 else 0.0   # it flares when it is lit
        fed = np.maximum(np.array(frame.voice.rows) * (1.0 - self.work), lit)
        self.hot = self.hot + (fed - self.hot) * (1.0 - math.exp(-dt / self.HOT_S))
        for s in self.sparks:
            s[4] += dt
            s[0] += s[2] * dt
            s[1] += (s[3] + 14.0 * math.sin(s[4] * 11.0 + s[6])) * dt
            s[2] *= math.exp(-1.4 * dt)
            s[3] -= 30.0 * dt
        for e in self.embers:
            e[2] += dt

        def room(d: float, keep: float) -> tuple[float, float]:
            top, bottom = walls.at(d)
            return top + keep, bottom - keep

        first, last = walls.line
        self.sparks = [s for s in self.sparks if s[4] < s[5] and s[0] < last - 2.0
                       and room(s[0], 2.0)[0] < s[1] < room(s[0], 2.0)[1]]
        self.embers = [e for e in self.embers if e[2] < e[3]]
        self.wait = max(0.0, self.wait - dt)
        if self.wait > 0.0 or self.presence < 1.0:
            return
        if self.work == 1.0:
            self.wait = 0.09
            d = first + 34.0 + (last - first - 40.0) * next(self.rnd)
            high, low = room(d, 4.0)
            self.embers.append([d, high + (low - high) * next(self.rnd), 0.0, 0.6 + 0.4 * next(self.rnd)])
        elif self.onset > 0.05 and self.work == 0.0:
            self.wait = 0.05
            r = [next(self.rnd) for _ in range(6)]
            self.sparks.append([first + 12.0 + r[0] * 16.0, (r[1] - 0.5) * 14.0, 70.0 + 90.0 * r[2],
                                -4.0 - 8.0 * r[3], 0.0, 0.35 + 0.4 * r[4], r[5] * 6.0])

    def heat(self, frame: hl.LeafFrame, walls: Vessel) -> np.ndarray:
        """0..1 for every cell of the vessel, rows from the top, columns from the stem."""
        t, (first, last) = self.time, walls.line
        ds, ys = _cells(walls.height, self.CELL)
        # The flame is made for a leaf 36 px high and 80 px long, and stretched into its vessel.
        d = (ds - first) * 80.0 / (last - first)
        u = np.clip(d / 80.0, 0.0, 1.0)
        y = (ys[:, None] - np.interp(ds, D, walls.middle)) * (hl.LEAF_H / walls.height)
        near = np.exp(-((y[..., None] - np.array([-10.0, -5.0, 0.0, 5.0, 10.0])) / 4.6) ** 2)
        loud = (near * self.hot).sum(-1) / near.sum(-1)
        lick = y + 4.6 * u * np.sin(t * 4.3 - d * 0.10) + 1.6 * u * np.sin(t * 7.9 - d * 0.19)
        tongue = (0.60 * _noise(lick * 0.17 + 5.5, d * 0.034 - t * 2.9)
                  + 0.28 * _noise(lick * 0.36, d * 0.080 - t * 5.4 + 3.3)
                  + 0.12 * _noise(lick * 0.80 + 9.0, d * 0.170 - t * 9.0))
        half = 15.5 * np.sin(np.pi / 2.0 * np.clip((d + 1.5) / 20.0, 0.0, 1.0)) * (1.0 - u) ** 0.62 + 0.4
        edge = np.clip(1.0 - (np.abs(lick) / half) ** 2.2, 0.0, 1.0)
        burn = (0.10 + 0.98 * loud) * (0.12 + 1.75 * tongue) * edge - 0.92 * u
        # The pilot flame: a small teardrop at the stem. It breathes with the bead while Odicto works.
        size = 1.0 + self.work * (0.5 + 0.18 * math.sin(frame.now * BEAD))
        flick = lick + (tongue - 0.5) * 5.0 * np.clip(d / 12.0, 0.0, 1.0)
        pilot = (0.55 + 0.5 * tongue) * (1.0 - np.hypot(np.maximum(0.0, d - 3.0) / (17.0 * size), flick / (5.0 * size)))
        burn = np.maximum(burn, pilot) - (1.0 - self.presence) * (0.2 + 1.2 * u)
        return (1.0 - np.exp(-1.7 * np.maximum(0.0, burn))) * _smooth((d + 3.0) / 6.0) * _inside(walls, ds, ys, 4.0)

    def _draw(self, p: QPainter, frame: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle,
              col: tuple[int, int, int], dpr: float, walls: Vessel) -> None:
        colours = flame_colours(frame.ai)
        heat = self.heat(frame, walls)
        _spread(p, geo, colours[np.minimum(63, (heat * 64.0).astype(int))],
                _smooth(heat / 0.34) * (0.55 + 0.45 * heat), self.CELL)
        dots = []                   # d, y, heat, alpha
        for d, y, _, _, age, life, _ in self.sparks:
            k = age / life
            dots.append((d, y, 1.0 - 0.75 * k, (1.0 - k * k) * self.presence))
        for d, y, age, life in self.embers:
            k = age / life
            way = 1.0 - k * k * k
            dots.append((d * way, y * way, 0.35 + 0.6 * k, min(1.0, 5.0 * k) * self.presence))
        if dots:
            d, y, hot, alpha = np.array(dots).T
            _sprinkle(p, geo, d, y, self.SPARK, colours[(63.0 * hot).astype(int)], alpha, dpr)


# --------------------------------------------------------------------------- silk
class Silk(LivingVoice):
    """Three fine threads in one colour, held at both ends. The low bands bend them, the high
    bands ripple them. In silence they lie together as one line."""

    STRANDS = 3
    SAMPLES = 48
    SWING = 15.0                # px, in a leaf 36 px high

    def clear(self) -> None:
        super().clear()
        self.sway = [0.0] * hl.ROWS
        self.phase = [0.0] * hl.ROWS

    def _move(self, dt: float, frame: hl.LeafFrame, walls: Vessel) -> None:
        k = 1.0 - math.exp(-dt / 0.045)
        for i, row in enumerate(frame.voice.rows):
            self.sway[i] += (row - self.sway[i]) * k
            self.phase[i] += dt * (3.2 + 5.4 * self.sway[i])

    def strands(self, frame: hl.LeafFrame, walls: Vessel) -> tuple[np.ndarray, np.ndarray]:
        """(d of the samples, y of every strand at them)."""
        first, last = max(7.0, walls.line[0] + 4.0), walls.line[1] - 3.0
        u = np.linspace(0.0, 1.0, self.SAMPLES + 1)
        d = first + (last - first) * u * _smooth(np.float64(self.presence))   # drawn out of the stem, and back
        s = np.linspace(-1.0, 1.0, self.STRANDS)[:, None]
        a, ph = [v ** 0.8 for v in self.sway], self.phase     # a quiet voice still shows
        low, mid, high = a[4], 0.6 * a[2] + 0.4 * a[3], 0.6 * a[0] + 0.4 * a[1]
        held = np.maximum(0.0, np.sin(np.pi * np.minimum(1.0, u * 1.02) ** 0.72)) ** 1.25
        wave = (0.62 * low * np.sin(5.2 * u - ph[4] + 0.55 * s)
                + 0.46 * mid * np.sin(9.6 * u - 1.5 * ph[2] + 1.15 * s + 1.0)
                + 0.24 * high * np.sin(17.0 * u - 2.2 * ph[0] + 1.9 * s + 2.1))
        calm = 1.0 - min(1.0, 6.0 * frame.voice.level)
        breath = 0.5 * calm * np.sin(self.time * 1.6 + 4.0 * u)
        for start in (0.0, 0.5):        # working: two waves on their way to the stem
            at = 1.15 - 1.3 * ((frame.now * BEAD / (2.0 * math.pi) + start) % 1.0)
            wave = wave + 0.5 * self.work * np.exp(-((u - at) / 0.13) ** 2) * np.sin((u - at) * 22.0 + 0.7 * s)
        y = held * (wave * self.SWING * (1.0 - 0.28 * np.abs(s)) + breath) * (walls.height / hl.LEAF_H)
        middle, top, bottom = (np.interp(d, D, line) for line in (walls.middle, walls.top, walls.bottom))
        room = np.minimum(middle - top, bottom - middle) - 1.0      # the nearer the wall, the harder to go on
        return d, middle + room * np.tanh(y * self.presence / room)

    def _draw(self, p: QPainter, frame: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle,
              col: tuple[int, int, int], dpr: float, walls: Vessel) -> None:
        ink = col if frame.ai else style.palette.ink
        d, ys = self.strands(frame, walls)
        xs = (geo.stem_x - d).tolist()
        p.setBrush(Qt.BrushStyle.NoBrush)
        middle = (self.STRANDS - 1) // 2
        for i in sorted(range(self.STRANDS), key=lambda n: n == middle):    # the main thread last
            main = i == middle
            path = QPainterPath(QPointF(xs[0], geo.cy + ys[i][0]))
            for x, y in zip(xs[1:], ys[i][1:].tolist()):
                path.lineTo(x, geo.cy + y)
            a = (0.95 if main else 0.36) * min(1.0, 4.0 * self.presence)
            fade = QLinearGradient(xs[0], 0.0, xs[-1], 0.0)
            for at, share in ((0.0, 1.0), (0.75, 0.7), (1.0, 0.12)):
                fade.setColorAt(at, hl.qcolor(ink, a * share))
            p.setPen(QPen(QBrush(fade), 1.25 if main else 0.9, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)


# --------------------------------------------------------------------------- ripple
class Ripple(LivingVoice):
    """A still field of fine dots, seen from above. Every syllable sends a ring through it. In
    silence a faint one goes out now and then."""

    PITCH = 2.0                 # px between two dots, made a whole number of device pixels
    SPEED = 105.0
    LIFE = 1.1
    WIDTH = 5.5
    PING_S = 2.4                # silence between two faint rings

    def clear(self) -> None:
        super().clear()
        self.rings: list[list[float]] = [[0.0, 0.6]]    # [age, strength]; the leaf opens with one
        self.since = 0.0            # since the last ring

    def _move(self, dt: float, frame: hl.LeafFrame, walls: Vessel) -> None:
        for ring in self.rings:
            ring[0] += dt
        self.rings = [r for r in self.rings if r[0] < self.LIFE]
        self.since += dt
        syllable = self.onset > 0.05 and self.since >= 0.13
        if syllable or self.since >= self.PING_S:
            self.rings.append([0.0, min(1.0, 0.35 + self.fast) if syllable else 0.22])
            self.since = 0.0

    def lit(self, frame: hl.LeafFrame, d: np.ndarray, y: np.ndarray) -> np.ndarray:
        """How much of a ring passes d, y at this moment, 0..1."""
        r = np.hypot(d, y * 1.25)
        lit = np.zeros_like(r)
        for age, strength in self.rings:
            lit += strength * np.exp(-((r - self.SPEED * age) / self.WIDTH) ** 2) * (1.0 - age / self.LIFE)
        lit *= 1.0 - self.work
        for start in (0.0, 0.5):        # working: two rings on their way to the stem
            turn = (frame.now * BEAD / (2.0 * math.pi) + start) % 1.0
            lit += self.work * 0.66 * np.exp(-((r - 100.0 * (1.0 - turn)) / self.WIDTH) ** 2)
        return np.minimum(1.0, lit)

    def _draw(self, p: QPainter, frame: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle,
              col: tuple[int, int, int], dpr: float, walls: Vessel) -> None:
        pitch = max(2, int(self.PITCH * dpr + 0.5))
        d, y = _dot_field(self.shape, round(frame.height, 2), round(frame.droop, 4), pitch / dpr)
        lit = self.lit(frame, d, y)
        size = 1 + ((pitch - 2) * np.minimum(1.0, 1.3 * lit) + 0.5).astype(np.int64)   # one pixel stays free
        here = np.clip(1.6 * self.presence - 0.6 * d / hl.VOICE_W, 0.0, 1.0)            # the tip goes first
        light = 0.12 + 0.88 * np.minimum(1.0, 1.7 * lit)     # on a 1x screen a dot cannot grow: there only its light makes the ring
        _squares(p, geo, d, y, size, col, light * here, dpr)


@lru_cache(maxsize=64)
def _dot_field(shape: str, height: float, droop: float, pitch: float) -> tuple[np.ndarray, np.ndarray]:
    """Every dot of the grid that has room to the walls, also to the left and to the right."""
    walls, keep = vessel(shape, height, droop), 1.6
    d = 5.5 + pitch * np.arange(int(hl.VOICE_W / pitch))[:, None]
    n = int(walls.height / 2.0 / pitch)
    y = pitch * np.arange(-n, n + 1)
    high = np.max([np.interp(d + side, D, walls.top) for side in (-keep, 0.0, keep)], 0) + keep
    low = np.min([np.interp(d + side, D, walls.bottom) for side in (-keep, 0.0, keep)], 0) - keep
    column, row = np.nonzero((high <= y) & (y <= low) & (d <= walls.line[1]))
    return d[column, 0], y[row]


VOICES: dict[str, type[LivingVoice]] = {"water": Water, "fire": Fire, "silk": Silk, "ripple": Ripple}


def field_for(style: hl.HudStyle) -> Optional[LivingVoice]:
    """The living voice of a style, or None for the pixel rows, which need no past."""
    kind = VOICES.get(style.waveform)
    return None if kind is None else kind(style.shape)
