"""The living voices of the HUD (hud_voices): what they do, never how they look.

A picture is used only to ask a question about it (is anything there, is it inside the leaf, does
it move), never compared with a stored one. The looks are checked by eye with
tools/hud_snapshots.py (docs/engineering-notes.md, section 3.5).
"""

from __future__ import annotations

import functools
import itertools
import math
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

import hud_leaf as hl
import hud_voices as hv
from hud_shapes import SHAPES, D, outline
from app_state import AppState
from config import Config
from tests.test_hud_motion import _close, _hud

W, H = 240, 110
SILENCE = (0.0,) * hl.ROWS
LOUD = (1.0,) * hl.ROWS
ROOMS = tuple(itertools.product(SHAPES, (float(hl.LEAF_H), float(hl.CAPTION_H))))     # one line, two lines


def setUpModule() -> None:
    global _APP
    _APP = QApplication.instance() or QApplication([])


def syllables(t: float) -> tuple:
    """The bands of someone who speaks: four and a half syllables a second."""
    swell = max(0.0, math.sin(math.pi * ((t * 4.5) % 1.0))) ** 0.8
    return tuple(swell * (0.35 + 0.6 * abs(math.sin(t * 2.3 + 1.7 * i))) for i in range(hl.ROWS))


class Film:
    """One voice in one shape, on a clock of its own."""

    def __init__(self, kind: str, shape: str = "leaf", height: float = hl.LEAF_H, ai: bool = False) -> None:
        self.style = hl.HudStyle(kind, shape=shape)
        self.voice = hv.field_for(self.style)
        self.envelope = hl.VoiceEnvelope()
        self.height, self.ai, self.t, self.stem = height, ai, 0.0, hl.Stem.LISTEN

    @property
    def frame(self) -> hl.LeafFrame:
        return hl.LeafFrame(cx=W / 2, bottom=H - 20.0, label_w=60.0, opening=hl.enter_opening(self.t),
                            stem=self.stem, ai=self.ai, label="Listening", since_state=5.0,
                            since_enter=self.t, now=self.t, voice=self.envelope, height=self.height)

    @property
    def geo(self) -> hl.LeafGeometry:
        return hl.leaf_geometry(self.frame, self.style.shape)

    @property
    def walls(self):
        return hv.vessel_of(self.frame, self.style.shape)

    def run(self, seconds: float, bands=SILENCE, stem: hl.Stem = hl.Stem.LISTEN, fps: int = 60, each=None) -> "Film":
        self.stem = stem
        for _ in range(round(seconds * fps)):
            self.t += 1.0 / fps
            self.envelope.advance(1.0 / fps, bands(self.t) if callable(bands) else bands)
            self.voice.advance(1.0 / fps, self.frame)
            if each:
                each(self)
        return self

    @staticmethod
    def draw(paint, dpr: float = 1.0, smooth: bool = True) -> np.ndarray:
        """What this paints on nothing: rgba as (rows, columns, 4)."""
        img = QImage(round(W * dpr), round(H * dpr), QImage.Format.Format_RGBA8888)
        img.setDevicePixelRatio(dpr)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, smooth)
        paint(p)
        p.end()
        return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4).copy()

    def picture(self, dpr: float = 1.0) -> np.ndarray:
        """The voice alone, without the body and its clip."""
        pal = self.style.palette
        return self.draw(lambda p: self.voice.paint(p, self.frame, self.geo, self.style,
                                                    pal.moon if self.ai else pal.jade, dpr), dpr)

    def light(self) -> float:
        """How much of the voice there is to see."""
        return float(self.picture()[..., 3].sum()) / 255.0

    def room(self) -> np.ndarray:
        """The pixels a voice may touch: the body and a pixel and a half around it, for soft edges. On its
        way into the stem it may also cross the gap of the split shape."""
        def paint(p):
            path = hl.leaf_path(self.geo)
            p.fillPath(path, QColor("black"))
            p.strokePath(path, QPen(QColor("black"), 3.0))
            if self.stem not in (hl.Stem.LISTEN, hl.Stem.WORK):
                p.fillRect(round(self.geo.stem_x) - 20, round(self.geo.cy) - 4, 20, 8, Qt.GlobalColor.black)
        return self.draw(paint, smooth=False)[..., 3] > 0

    def motion(self, seconds: float, **kw) -> float:
        """How much the picture changes from one tick to the next, on average."""
        seen: list[np.ndarray] = []
        self.run(seconds, each=lambda f: seen.append(f.picture()[..., 3].astype(float)), **kw)
        return float(np.mean([np.abs(b - a).mean() for a, b in zip(seen, seen[1:])]))


def every_voice(test):
    """Run a test once for each living voice."""
    @functools.wraps(test)
    def run(self):
        for kind in hv.VOICES:
            with self.subTest(voice=kind):
                test(self, kind)
    return run


class TestEveryVoice(unittest.TestCase):
    def test_every_choice_is_a_living_voice_or_a_pixel_row(self):
        self.assertEqual(hl.HUD_STYLE_CHOICES["waveform"], (*hv.VOICES, "reach", "stream"))
        for rows in ("reach", "stream"):
            self.assertIsNone(hv.field_for(hl.HudStyle(rows)))
        self.assertEqual(hv.field_for(hl.HudStyle("silk", shape="capsule")).shape, "capsule")

    @every_voice
    def test_it_comes_out_of_the_stem_and_goes_back_in_exactly(self, kind):
        film = Film(kind)
        self.assertTrue(film.voice.at_rest)
        self.assertFalse(film.picture().any())
        self.assertEqual(film.run(0.4, syllables).voice.presence, 1.0)
        self.assertTrue(film.picture().any())
        for end in (hl.Stem.DONE, hl.Stem.NOTICE, hl.Stem.ERROR):
            film.run(hv.PRESENCE_S + 0.05, stem=end)
            self.assertTrue(film.voice.at_rest, end)          # exactly: a finished leaf may stop repainting
            self.assertFalse(film.picture().any(), end)
            film.run(0.5, syllables)                          # the next recording, in a leaf still open
            self.assertEqual(film.voice.presence, 1.0)

    @every_voice
    def test_an_interruption_never_makes_it_jump(self, kind):
        """A recording that ends while the voice still comes in, and one that starts while it goes."""
        for way in ("ends", "starts"):
            film, light = Film(kind), []
            look = lambda f: light.append(f.light())                        # noqa: E731
            if way == "starts":
                film.run(1.0)
            film.run(0.18, stem=hl.Stem.LISTEN if way == "ends" else hl.Stem.DONE, each=look)
            turn = len(light) - 1
            film.run(0.15, stem=hl.Stem.DONE if way == "ends" else hl.Stem.LISTEN, each=look)
            step = np.abs(np.diff(light))
            self.assertLess(step[turn], 2.0 * np.delete(step, turn).max(), way)

    @every_voice
    def test_there_is_something_to_see_in_every_state_that_waits_for_the_user(self, kind):
        for ai, dpr in itertools.product((False, True), (1.0, 1.25, 1.5, 2.0)):
            film = Film(kind, ai=ai)
            for state, seconds, bands, stem in (("speech", 0.9, syllables, hl.Stem.LISTEN),
                                                ("silence", 2.0, SILENCE, hl.Stem.LISTEN),
                                                ("work", 0.9, SILENCE, hl.Stem.WORK)):
                film.run(seconds, bands, stem)
                self.assertGreater(film.picture(dpr)[..., 3].max(), 30, (state, ai, dpr))

    @every_voice
    def test_speech_moves_it_silence_calms_it_and_work_moves_it_again(self, kind):
        film = Film(kind).run(0.6, syllables)
        speech = film.motion(1.0, bands=syllables)
        film.run(1.5)
        silence = film.motion(0.8)
        film.run(0.6, stem=hl.Stem.WORK)
        work = film.motion(1.0, stem=hl.Stem.WORK)
        self.assertLess(silence, 0.4 * speech)
        self.assertLess(silence, 0.7 * work)

    @every_voice
    def test_it_never_leaves_the_body(self, kind):
        """Loud speech in every shape, while the F7 words make it grow and shrink around the voice."""
        def look(f):
            out = np.argwhere((f.picture()[..., 3] > 40) & ~f.room())
            self.assertEqual(out.tolist(), [], (f.style.shape, f.height, f.stem, round(f.t, 2)))

        def grow(f):
            f.height = min(float(hl.CAPTION_H), f.height + 2.0)
            look(f)

        def shrink(f):
            f.height = max(float(hl.LEAF_H), f.height - 2.0)
            look(f)

        for shape in SHAPES:
            film = Film(kind, shape).run(0.7, LOUD)
            film.run(0.8, lambda t: LOUD if int(t * 8) % 2 else SILENCE, each=grow)
            film.run(0.4, stem=hl.Stem.WORK, each=look)
            film.run(0.35, stem=hl.Stem.DONE, each=shrink)

    @every_voice
    def test_speech_shows_in_every_shape(self, kind):
        """No shape hides a voice: loud speech is about as bright as in the leaf."""
        def brightness(shape):
            seen = []
            Film(kind, shape).run(0.6, syllables).run(1.0, syllables, each=lambda f: seen.append(f.light()))
            return float(np.mean(seen))

        leaf = brightness("leaf")
        for shape in SHAPES:
            self.assertGreater(brightness(shape), 0.6 * leaf, shape)

    @every_voice
    def test_a_fresh_show_starts_from_the_beginning(self, kind):
        used = Film(kind, height=hl.CAPTION_H).run(1.3, syllables).run(0.7, stem=hl.Stem.WORK)
        used.voice.clear()
        used.t, used.height, used.envelope = 0.0, hl.LEAF_H, hl.VoiceEnvelope()
        fresh = Film(kind)
        self.assertTrue(np.array_equal(used.run(0.6, syllables).picture(), fresh.run(0.6, syllables).picture()))

    @every_voice
    def test_no_input_breaks_the_numbers(self, kind):
        for shape, height in ROOMS:
            film = Film(kind, shape, height)
            with np.errstate(invalid="raise", divide="raise", over="raise"):
                for bands, fps in ((LOUD, 10), (SILENCE, 240), (lambda t: LOUD if int(t * 20) % 2 else SILENCE, 60)):
                    film.run(0.8, bands, fps=fps)
                    film.run(0.3, bands, hl.Stem.WORK, fps=fps)
                    film.picture()
                film.voice.advance(0.0, film.frame)           # two ticks in the same instant
                film.run(0.2, stem=hl.Stem.ERROR).picture()


class TestWater(unittest.TestCase):
    @staticmethod
    def speeds(film: Film, seconds: float, **kw) -> np.ndarray:
        """The speed of every drop in every tick, px/s."""
        seen: list[np.ndarray] = []
        film.run(seconds, each=lambda f: seen.append(np.hypot(*f.voice.vel.T)), **kw)
        return np.array(seen)

    @staticmethod
    def clearance(film: Film) -> float:
        """How near the nearest drop is to the outline, px."""
        geo, nearest = film.geo, []
        at = np.stack([geo.stem_x - film.voice.pos[:, 0], geo.cy + film.voice.pos[:, 1]], 1)[:, None]
        for corner in outline(geo):
            side = np.roll(corner, -1, 0) - corner
            along = np.clip(((at - corner) * side).sum(2) / np.maximum((side * side).sum(1), 1e-9), 0.0, 1.0)
            nearest.append(np.hypot(*(at - corner - along[..., None] * side).T).min())
        return min(nearest)

    # Every limit below is far from what the water does, over ten different starts, and from what
    # it does with the fault: the numbers of a splash are not the same on every processor.
    def test_the_pool_comes_to_rest_in_every_shape(self):
        """It did not when a slope lifted a drop straight up (docs/engineering-notes.md, 3.5)."""
        for shape, height in ROOMS:
            with self.subTest(shape=shape, height=height):
                still = self.speeds(Film("water", shape, height).run(1.2, syllables).run(3.0), 1.0)
                self.assertLess(still.mean(), 15.0)
                self.assertLess(np.percentile(still, 99), 60.0)

    def test_no_drop_shoots_through_a_still_pool(self):
        """One did now and then, when pressure could move it over the next one in a single step."""
        for start in range(4):
            film = Film("water", "split").run(1.0 + 0.1 * start, syllables).run(1.5)
            self.assertLess(self.speeds(film, 1.5).max(), 200.0, start)

    def test_no_drop_touches_the_edge(self):
        """The water ends as the shape does: round, slanted or in a tip."""
        for shape, height in ROOMS:
            seen: list[float] = []
            Film("water", shape, height).run(0.8, syllables).run(0.7, syllables,
                                                                 each=lambda f: seen.append(self.clearance(f)))
            self.assertGreater(min(seen), 1.0, (shape, height))

    def test_the_drops_never_lie_in_neat_rows(self):
        """On a floor that is straight for a long way."""
        def in_one_row(f):
            y = np.sort(f.voice.pos[:, 1])
            return int((np.searchsorted(y, y + 0.1, "right") - np.arange(y.size)).max())

        for shape in ("capsule", "slate"):
            seen: list[int] = []
            Film("water", shape).run(0.6, syllables).run(1.5, syllables, each=lambda f: seen.append(in_one_row(f)))
            self.assertLess(max(seen), 22, shape)

    def test_the_louder_the_voice_the_more_the_water_moves(self):
        """Of a tone that lasts, after the splash of its start is over."""
        speeds = [self.speeds(Film("water").run(2.5).run(2.0, (loud,) * hl.ROWS), 1.5, bands=(loud,) * hl.ROWS).mean()
                  for loud in (0.0, 0.35, 0.7, 1.0)]
        self.assertEqual(speeds, sorted(speeds))
        self.assertGreater(speeds[-1], 6.0 * speeds[0])

    def test_a_syllable_throws_the_water_higher_than_a_vowel_that_lasts(self):
        film = Film("water").run(0.5, syllables).run(2.5)
        surface = lambda f: float(np.sort(f.voice.pos[:, 1])[:15].mean())     # of the highest drops; y is down
        calm, start, lasts = surface(film), [], []
        film.run(0.3, LOUD, each=lambda f: start.append(surface(f)))
        film.run(0.7, LOUD).run(1.5, LOUD, each=lambda f: lasts.append(surface(f)))
        self.assertLess(min(start), np.mean(lasts) - 8.0)
        self.assertLess(np.mean(lasts), calm - 4.0)

    def test_a_syllable_throws_the_water_beside_the_stem_up_and_out(self):
        """The voice comes in at the stem. Without its own push the water there hardly moved."""
        film = Film("water").run(0.5, syllables).run(2.5)
        beside = film.voice.pos[:, 0] < 24.0
        start, out, top = film.voice.pos[beside, 0].mean(), [], []
        film.run(0.3, LOUD, each=lambda f: out.append(f.voice.pos[beside, 0].mean() - start))
        self.assertGreater(max(out), 17.0)

        def highest(f):
            d, y = f.voice.pos.T
            top.append(np.sort(y[d < 30.0])[:10].mean())

        film.run(1.0).run(2.0, syllables, each=highest)
        self.assertLess(np.mean(top), -3.5)

    def test_the_water_stays_on_the_floor_of_a_leaf_that_grows(self):
        film = Film("water").run(0.5, syllables).run(2.5)

        def above_the_floor(f):     # of the lowest drops
            d, y = f.voice.pos.T
            return float(np.sort(np.interp(d, D, f.walls.bottom) - y)[:20].mean())

        before, seen = above_the_floor(film), []

        def grow(f):
            seen.append(above_the_floor(f))
            f.height = min(float(hl.CAPTION_H), f.height + 200.0 / 60.0)

        film.run(0.5, each=grow)
        self.assertLess(max(seen), before + 1.0)

    def test_it_is_the_same_water_at_every_frame_rate(self):
        speeds = [self.speeds(Film("water").run(0.8, syllables, fps=fps), 2.0, bands=syllables, fps=fps).mean()
                  for fps in (10, 30, 60, 120)]
        self.assertLess(max(speeds), 1.25 * min(speeds))

    def test_a_new_recording_brings_the_water_back_the_way_it_went(self):
        film = Film("water").run(1.0, syllables)
        pool, light, way = film.voice.pos.copy(), film.light(), []
        film.run(0.18, stem=hl.Stem.DONE, each=lambda f: way.append(f.voice.pos.copy()))
        self.assertLess(way[-1][:, 0].mean(), 0.75 * pool[:, 0].mean())
        self.assertGreater(film.light(), 0.7 * light)               # it flows away, it does not fade
        for before in way[-2::-1]:
            self.assertLess(np.abs(film.run(1.0 / 60.0).voice.pos - before).max(), 0.01)
        self.assertGreater(self.speeds(film.run(0.1), 1.0, bands=syllables).mean(), 20.0)      # and it is water again


class TestFire(unittest.TestCase):
    @staticmethod
    def heat(film: Film) -> np.ndarray:
        return film.voice.heat(film.frame, film.walls)

    def length(self, film: Film) -> float:
        """How far the flame reaches from the stem, px, over half a second of flicker."""
        seen = []
        film.run(0.5, film.envelope.rows and tuple(film.envelope.rows),
                 each=lambda f: seen.append(np.nonzero(self.heat(f).max(0) > 0.25)[0].max(initial=0)))
        return float(np.mean(seen)) * hv.Fire.CELL

    def test_silence_leaves_a_small_pilot_flame(self):
        film = Film("fire").run(1.0, syllables)
        speech = self.heat(film).sum()
        silence = self.heat(film.run(1.5)).sum()
        self.assertGreater(silence, 0.0)
        self.assertLess(silence, 0.3 * speech)

    def test_the_louder_the_voice_the_longer_the_flame(self):
        lengths = [self.length(Film("fire").run(1.5, (loud,) * hl.ROWS)) for loud in (0.0, 0.35, 0.7, 1.0)]
        self.assertEqual(lengths, sorted(lengths))
        self.assertGreater(lengths[-1], 2.0 * lengths[0])

    def test_each_band_feeds_its_own_height(self):
        def middle(bands):
            film = Film("fire").run(1.5, bands)
            seen = []
            film.run(0.5, bands, each=lambda f: seen.append(self.heat(f)[:, 8:20].sum(1)))
            rows = np.mean(seen, 0)
            return float((rows * np.arange(rows.size)).sum() / rows.sum())

        self.assertLess(middle((0.9, 0.5, 0.0, 0.0, 0.0)) + 1.5, middle((0.0, 0.0, 0.0, 0.5, 0.9)))

    def test_syllables_throw_sparks_and_work_draws_embers_in(self):
        film, sparks = Film("fire"), []
        film.run(1.5, syllables, each=lambda f: sparks.append(len(f.voice.sparks)))
        self.assertGreater(max(sparks), 1)
        self.assertEqual(film.run(1.5).voice.sparks, [])            # none in silence
        self.assertEqual(film.voice.embers, [])
        self.assertGreater(len(film.run(1.0, stem=hl.Stem.WORK).voice.embers), 2)

    def test_the_flame_is_warm_and_with_the_ai_it_burns_blue(self):
        for ai, strong, weak in ((False, 0, 2), (True, 2, 0)):
            pixels = Film("fire", ai=ai).run(0.9, LOUD).picture()
            lit = pixels[pixels[..., 3] > 60].astype(float)
            self.assertGreater(lit[:, strong].mean(), 1.5 * lit[:, weak].mean(), ai)


class TestSilk(unittest.TestCase):
    @staticmethod
    def spread(film: Film) -> float:
        """The widest gap between the threads, px."""
        _, y = film.voice.strands(film.frame, film.walls)
        return float((y.max(0) - y.min(0)).max())

    def test_the_threads_part_with_the_voice_and_are_one_line_in_silence(self):
        film, seen = Film("silk"), []
        film.run(1.5, syllables, each=lambda f: seen.append(self.spread(f)))
        self.assertGreater(max(seen), 4.0)
        self.assertLess(self.spread(film.run(1.5)), 0.5)

    def test_the_threads_are_held_at_both_ends(self):
        film = Film("silk")

        def ends(f):
            if f.voice.presence < 1.0:
                return
            d, y = f.voice.strands(f.frame, f.walls)
            self.assertLess(np.abs(y[:, 0]).max(), 0.01)
            self.assertLess(np.ptp(y[:, -1]), 0.5)

        film.run(1.5, LOUD, each=ends)

    def test_it_is_drawn_into_the_stem_when_the_work_is_done(self):
        film, lengths = Film("silk").run(1.0, syllables), []
        film.run(hv.PRESENCE_S, stem=hl.Stem.DONE,
                 each=lambda f: lengths.append(float(np.ptp(f.voice.strands(f.frame, f.walls)[0]))))
        self.assertEqual(lengths, sorted(lengths, reverse=True))
        self.assertAlmostEqual(lengths[-1], 0.0, places=6)


class TestRipple(unittest.TestCase):
    @staticmethod
    def rings(film: Film, seconds: float, bands) -> int:
        """How many rings start in this time."""
        started = []
        film.run(seconds, bands, each=lambda f: started.append(f.voice.since == 0.0))
        return sum(started)

    def test_a_syllable_sends_a_ring_and_a_held_vowel_does_not(self):
        film = Film("ripple").run(0.5)
        self.assertGreaterEqual(self.rings(film, 2.0, syllables), 7)     # nine syllables
        film.run(1.0)
        self.assertLessEqual(self.rings(film, 2.0, LOUD), 3)

    def test_silence_sends_a_faint_ring_now_and_then(self):
        film = Film("ripple").run(1.0, syllables).run(1.0)
        self.assertIn(self.rings(film, 3.0 * hv.Ripple.PING_S, SILENCE), (2, 3))

    def test_every_dot_is_crisp_and_stands_alone(self):
        """In every step of the grid one row and one column of device pixels stays empty (two while no dot
        is at its largest). A dot that is not on whole pixels, or one that is too large, would spill into it."""
        ratios = {hl.pixel_ratio(dpr, hl.HudStyle(size=size)) for dpr in (1.0, 1.25, 1.5, 1.75, 2.0, 3.0) for size in hl.HUD_SIZE_SCALE}
        for shape, dpr, height in itertools.product(SHAPES, sorted(ratios), (hl.LEAF_H, hl.CAPTION_H)):
            light = Film("ripple", shape, height).run(0.9, syllables).picture(dpr)[..., 3]
            pitch = max(2, int(hv.Ripple.PITCH * dpr + 0.5))
            for lines in (light.max(0), light.max(1)):
                empty = [step for step in range(pitch) if not lines[step::pitch].any()]
                self.assertIn(len(empty), (1, 2), (shape, dpr, height))


class TestInTheWidget(unittest.TestCase):
    """The widget owns the clock: it moves the voice, hands it to the painter and lets it rest."""

    def _show(self, kind, clock):
        with patch.object(Config, "HUD_WAVEFORM", kind), patch("indicator.time.monotonic", lambda: clock[0]):
            app, hud = _hud(state=AppState.RECORDING)
            hud._sync_from_app()
        return app, hud

    def _run(self, hud, clock, seconds):
        with patch("indicator.time.monotonic", lambda: clock[0]):
            for _ in range(round(seconds * 60)):
                clock[0] += 1.0 / 60.0
                hud._on_tick()

    def test_the_painter_gets_the_voice_of_the_chosen_style(self):
        for kind in hl.HUD_STYLE_CHOICES["waveform"]:
            with self.subTest(voice=kind):
                clock = [1000.0]
                _, hud = self._show(kind, clock)
                try:
                    self._run(hud, clock, 0.5)
                    field = hud._leaf_frame(clock[0]).field
                    if kind in hv.VOICES:
                        self.assertIs(type(field), hv.VOICES[kind])
                        self.assertEqual(field.presence, 1.0)       # the ticks moved it
                    else:
                        self.assertIsNone(field)
                finally:
                    _close(hud)

    def test_a_finished_leaf_still_comes_to_rest_with_every_voice(self):
        for kind in hl.HUD_STYLE_CHOICES["waveform"]:
            with self.subTest(voice=kind):
                clock = [1000.0]
                app, hud = self._show(kind, clock)
                try:
                    self._run(hud, clock, 1.0)
                    app.state, app.last_status = AppState.IDLE, "empty"
                    self._run(hud, clock, 2.0)
                    self.assertEqual(hud._tick.interval(), 250)
                    if hud._field is not None:                      # as if it were still on its way
                        hud._field.presence = 0.5
                        self._run(hud, clock, 1.0 / 60.0)
                        self.assertEqual(hud._tick.interval(), 16)
                finally:
                    _close(hud)

    def test_a_new_show_starts_with_a_new_voice(self):
        clock = [1000.0]
        app, hud = self._show("water", clock)
        try:
            self._run(hud, clock, 1.0)
            app.state, app.last_status = AppState.IDLE, None
            self._run(hud, clock, 1.0)                              # the leaf leaves
            self.assertEqual(hud._phase, "hidden")
            app.state = AppState.RECORDING
            self._run(hud, clock, 1.0 / 60.0)
            self.assertLess(hud._field.time, 0.1)
        finally:
            _close(hud)


if __name__ == "__main__":
    unittest.main()
