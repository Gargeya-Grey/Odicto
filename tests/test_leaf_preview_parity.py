"""The Setup page's preview draws the pill from the same numbers as the HUD.

The page cannot import app/hud_shapes.py and app/hud_voices.py, so its script has a port of them (const HUD in
assets/setup_template.html). Node plays a voice through the port, Python plays the same voice through the real
classes, and what the two would draw must be the same. A constant, a formula or an order that differs shows here.

Water is chaotic: a rounding difference grows until two pools have nothing in common but their looks. So it is
compared while it falls, and again for a few steps from one state in the middle of a loud word.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QFontMetricsF
from PySide6.QtWidgets import QApplication

import hud_leaf as hl
import hud_shapes as hs
import hud_voices as hv
import indicator
from app_state import AppState
from tests.test_hud_motion import _close, _hud

PAGE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
DT = 1.0 / 60.0
HEIGHTS = (36.0, 44.5, 56.0)            # one line, on its way, two lines
DISTANCES = [0.5 + 4.0 * i for i in range(21)]
TIMES = [0.015 * i for i in range(45)]  # until it is open, and until it is gone

DRIVER = r"""
const pal = themePalette('ember'), out = {};
const frame = (s, stem, t, voice) => ({cx:300, bottom:s.bottom || 105, labelW:s.label, height:s.height, stem, now:t, sinceEnter:t, voice,
  opening:s.leave === undefined ? HUD.entering(s.enter === undefined ? t : s.enter) : HUD.leaving(s.leave, HUD.entering(s.enter))});
out.tables = {K:HUD.K, water:HUD.WATER, fire:HUD.FIRE, silk:HUD.SILK, ripple:HUD.RIPPLE};
out.openings = job.times.map((t) => [HUD.entering(t), HUD.leaving(t, HUD.OPEN), HUD.leaving(t, HUD.entering(0.3))]);
out.shapes = Object.entries(HUD.SHAPES).map(([name, s]) => [name, s.inset, s.waist, s.droops, s.level, s.whole(36), s.whole(56)]);
out.flame = HUD.flameColours();
out.boxes = job.boxes.map((s) => {
  const geo = HUD.geometry(frame(s, 'listen', 5), s.shape, s.dpr);
  return {geo:['left', 'top', 'w', 'h', 'stemX', 'cy', 'tip', 'openH'].map((k) => geo[k]), outline:HUD.outline(geo), cells:HUD.voiceCells(geo, s.dpr),
    rows:job.distances.map((d) => HUD.rowsAt(d, geo)), edges:job.distances.map((d) => [HUD.edgeAt(-1, d, geo), HUD.edgeAt(1, d, geo)])};
});
out.vessels = job.vessels.map(([shape, height]) => HUD.vessel(shape, height));
out.scenes = job.scenes.map((s) => {
  const voice = new HUD.Voice(), field = HUD.field(s.voice, s.shape), seen = [];
  if (s.state) for (const [k, v] of Object.entries(s.state)) (k in field ? field : voice)[k] = Array.isArray(v) && field[k] instanceof Float64Array ? Float64Array.from(v) : v;
  s.bands.forEach((bands, i) => {
    const t = (s.first + i + 1) * job.dt, f = frame({...s, height:s.heights[i]}, s.stems[i], t, voice), geo = HUD.geometry(f, s.shape, s.dpr), log = [];
    voice.advance(job.dt, bands);
    field.advance(job.dt, f);
    if (!s.look.includes(i)) return;
    field.paint({
      soft:(cols, rows, cell, rgb, alpha) => log.push(['soft', [cols, rows, cell], rgb.map((c, k) => [...c, alpha[k]])]),
      dots:(radius, dots) => dots.length && log.push(['dots', [radius], dots.map(([d, y, rgb, a]) => [d, y, ...rgb, a])]),
      squares:(col, squares) => log.push(['squares', col, squares]),
      thread:(d, y, width, alpha, rgb) => log.push(['thread', [width, alpha, ...rgb], d.map((v, k) => [v, y[k]])]),
    }, f, geo, pal, pal.jade, s.dpr);
    seen.push({log, voice:[voice.level, ...voice.rows, ...voice.hist.flat()], field:[field.presence, field.work, field.onset].map((v) => v === undefined ? 0 : v)});
  });
  return seen;
});
out.springs = job.springs.map(([from, goals]) => { const s = new HUD.Spring(from); return goals.map((g) => { s.goal = g; s.advance(job.dt); return s.x; }); });
out.lines = job.lines.map(([words, widths, room]) => HUD.wrapWords(words, (line) => widths[line], room));
const words = new HUD.Words(), [spoken, widths] = job.lines[0];
out.words = job.heard.map((n) => { words.advance(job.dt, spoken.slice(0, n), (line) => widths[line]); return [words.shown, words.scroll, words.lines]; });
process.stdout.write(JSON.stringify(out));
"""


def _between(start: str, end: str) -> str:
    at = PAGE.index(start)
    return PAGE[at:PAGE.index(end, at) + len(end)]


def run_page(job: dict) -> dict:
    # Through standard input: a command line on Windows is too short for this script.
    script = (_between("// ------------------------------------------------------------------- theme\n",
                       "// ----------------------------------------------------- appearance preview\n")
              + _between("const HUD = (function () {\n", "\n})();\n") + "const job = %s;\n" % json.dumps(job) + DRIVER)
    done = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-4000:])
    return json.loads(done.stdout)


# --------------------------------------------------------------------------- the same in Python
DPR = dict(zip(hs.SHAPES, (1.0, 1.5, 2.0) * 2))       # the shapes share the kinds of screen


def said(t: float) -> list[float]:
    """Five bands of a made-up voice: silence, syllables, a pause, and every band with its own way of moving."""
    loud = max(0.0, np.sin(np.pi * ((t * 4.3) % 1.0))) ** 0.8 * (0.0 if t < 0.2 or 1.0 < t < 1.3 else 1.0)
    return [float(np.clip(loud * (0.45 + 0.6 * np.sin(t * (2.1 + i) + 1.7 * i) ** 2), 0.0, 1.0)) for i in range(hl.ROWS)]


def scene(voice: str, shape: str, ticks: range, look: list[int], work: int = 10 ** 6, done: int = 10 ** 6,
          again: int = 10 ** 6, grow: int = 10 ** 6) -> dict:
    """A voice in a shape. It listens; from tick ``work`` it works, from tick ``done`` it is done, and from tick
    ``again`` it listens again. From tick ``grow`` the leaf gets taller, as for a second line of F7 words."""
    stems = ["listen" if n < work or n >= again else "work" if n < done else "done" for n in ticks]
    return {"voice": voice, "shape": shape, "label": 80.0, "dpr": DPR[shape], "first": ticks.start, "stems": stems,
            "look": [n - ticks.start for n in look],
            "heights": [min(hl.CAPTION_H, hl.LEAF_H + 2.5 * max(0, n - grow)) for n in ticks],
            "bands": [said((n + 1) * DT) if s == "listen" else [0.0] * hl.ROWS for n, s in zip(ticks, stems)]}


def frame(s: dict, stem: str = "listen", t: float = 5.0, voice: hl.VoiceEnvelope | None = None) -> hl.LeafFrame:
    opening = hl.enter_opening(s.get("enter", t))
    if "leave" in s:
        opening = hl.leave_opening(s["leave"], opening)
    return hl.LeafFrame(cx=300.0, bottom=s.get("bottom", 105.0), label_w=s["label"], height=s["height"], opening=opening, stem=hl.Stem(stem),
                        ai=False, label="", since_state=5.0, since_enter=t, now=t, voice=voice or hl.VoiceEnvelope())


class Player:
    """Plays a scene with the real classes and keeps what they hand to the painter."""

    def __init__(self, s: dict) -> None:
        self.scene, self.voice = s, hl.VoiceEnvelope()
        self.style = hl.HudStyle(waveform=s["voice"], shape=s["shape"], theme="ember")
        self.field = hv.field_for(self.style)
        self.painter = hl.LeafPainter(hl.label_font(indicator.load_brand_font()))
        self.at = s["first"]

    def tick(self, stem: str, bands: list[float], height: float) -> hl.LeafFrame:
        self.at += 1
        f = frame({**self.scene, "height": height}, stem, self.at * DT, self.voice)
        self.voice.advance(DT, bands)
        if self.field is not None:
            self.field.advance(DT, f)
        return f

    def look(self, f: hl.LeafFrame) -> dict:
        s, field, log = self.scene, self.field, []
        geo, pal = self.painter.geometry(f, self.style, s["dpr"]), self.style.palette
        if field is None:
            log.append(["squares", list(pal.jade), _rows(self.painter, f, geo, self.style, s["dpr"])])
        elif s["voice"] == "silk" and not field.at_rest:
            d, ys = field.strands(f, hv.vessel_of(f, s["shape"]))
            here = min(1.0, 4.0 * field.presence)
            for i, width, alpha in ((0, 0.9, 0.36), (2, 0.9, 0.36), (1, 1.25, 0.95)):
                log.append(["thread", [width, alpha * here, *pal.ink], np.stack([d, ys[i]], 1)])
        else:
            def soft(p, g, rgb, alpha, cell):
                log.append(["soft", [alpha.shape[1], alpha.shape[0], cell],
                            np.concatenate([rgb.reshape(-1, 3), alpha.reshape(-1, 1)], 1)])

            def dots(p, g, d, y, radius, rgb, alpha, dpr):
                log.append(["dots", [radius], np.concatenate([np.stack([d, y], 1), rgb, alpha[:, None]], 1)])

            def squares(p, g, d, y, size, col, alpha, dpr):
                log.append(["squares", list(col), np.stack([hv._on_pixels(g.stem_x - d, size, dpr), hv._on_pixels(g.cy + y, size, dpr), size, alpha], 1)])

            with mock.patch.multiple(hv, _spread=soft, _sprinkle=dots, _squares=squares):
                field.paint(None, f, geo, self.style, pal.jade, s["dpr"])
        v = self.voice
        return {"log": log, "voice": [v.level, *v.rows, *(x for h in v.hist for x in h)],
                "field": [0.0, 0.0, 0.0] if field is None else [field.presence, field.work, field.onset]}

    def play(self) -> list[dict]:
        seen = []
        s = self.scene
        for i, now in enumerate(zip(s["stems"], s["bands"], s["heights"])):
            f = self.tick(*now)
            if i in s["look"]:
                seen.append(self.look(f))
        return seen


class _Fills:
    """Stands in for the painter of the pixel rows: keeps x, y, size and alpha of every pixel."""

    def __init__(self) -> None:
        self.pixels: list[tuple[float, float, float, float]] = []

    def setRenderHint(self, *_) -> None:  # noqa: N802
        pass

    def fillRect(self, rect, colour) -> None:  # noqa: N802
        self.pixels.append((rect.x(), rect.y(), rect.width(), colour.alphaF()))


def _rows(painter: hl.LeafPainter, f: hl.LeafFrame, geo: hl.LeafGeometry, style: hl.HudStyle, dpr: float) -> np.ndarray:
    """What Reach and Stream fill, in device pixels. (A pixel that nobody would see is left out.)"""
    p = _Fills()
    painter._paint_voice(p, f, geo, style, style.palette.jade, dpr)
    return np.array(p.pixels).reshape(-1, 4) * (dpr, dpr, dpr, 1.0)


# --------------------------------------------------------------------------- the comparison
BOXES = [dict(shape=shape, height=height, label=label, dpr=dpr, **way) for shape in hs.SHAPES
         for height, label, dpr in ((36.0, 24.0, 1.0), (56.0, 384.0, 1.5))
         for way in (*({"enter": t} for t in (5.0, 0.1, 0.18, 0.21, 0.25, 0.3, 0.35, 0.4)), {"enter": 0.31, "leave": 0.04},
                     *({"enter": 5.0, "leave": t} for t in (0.06, 0.1, 0.17, 0.3)))]
SPOKEN = ("So here is the plan for the week. We finish the new pages first, then we show them to three people who have never "
          "seen the app, and we write down every place where they stop. On Friday we meet at four and decide what to change.").split()
HINDI = "\u0938\u0941\u092c\u0939 \u0926\u0938 \u092c\u091c\u0947 \u0924\u0915 \u0915\u093e\u092e \u092a\u0942\u0930\u093e \u0915\u0930".split()
VESSELS = [(shape, height) for shape in hs.SHAPES for height in HEIGHTS]


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's script")
class TestLeafPreviewParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])
        cls.scenes = {(voice, shape): scene(voice, shape, range(142), [3, 8, 20, 30, 40, 45, 60, 80, 100, 112, 118, 122, 127, 140],
                                            work=90, done=113, again=124, grow=50)
                      for voice in ("fire", "silk", "ripple", "reach", "stream") for shape in hs.SHAPES}
        for voice in ("ripple", "reach"):
            silence = scene(voice, "leaf", range(160), [140, 150, 158])
            cls.scenes[(voice + " in silence", "leaf")] = {**silence, "bands": [[0.0] * hl.ROWS] * 160}
        for dpr in (1.25, 1.75):                    # here the places of many dots are whole pixels but for a rounding error
            cls.scenes[("ripple at %s" % dpr, "leaf")] = {**scene("ripple", "leaf", range(46), [20, 30, 45]), "dpr": dpr,
                                                          "bottom": round(101.7 * dpr) / dpr}
        cls.scenes.update({("water", shape): scene("water", shape, range(34), [6, 18, 26, 33]) for shape in hs.SHAPES})
        cls.python = {}
        for shape in hs.SHAPES:                     # and water in the middle of a loud word
            before = Player(scene("water", shape, range(78), []))
            before.play()
            f, v = before.field, before.voice
            state = {"d": f.pos[:, 0], "y": f.pos[:, 1], "oldD": f.old[:, 0], "oldY": f.old[:, 1], "vd": f.vel[:, 0], "vy": f.vel[:, 1],
                     "skin": f.skin, **{k: getattr(f, k) for k in ("time", "presence", "work", "fast", "slow", "here", "floor", "debt")},
                     "rows": v.rows, "level": v.level, "hist": v.hist, "histT": v._hist_t}
            s = scene("water", shape, range(78, 114), [80, 84, 86, 89, 93, 96, 102, 109, 113], work=85, done=87, again=97, grow=81)
            before.scene = s
            cls.scenes[("water in a word", shape)] = {**s, "state": {k: np.asarray(x).tolist() for k, x in state.items()}}
            cls.python[("water in a word", shape)] = before.play()
        cls.springs = [[36.0, [56.0] * 12 + [36.0] * 40], [60.0, [384.0] * 30], [10.0, [10.0] * 3]]
        cls.heard = [min(len(SPOKEN), 3 * (n // 50) + (26 if n > 220 else 0)) for n in range(400)]    # a few at a time, then many at once
        cls.app, cls.hud = _hud(state=AppState.RECORDING, live_active=True)
        cls.addClassCleanup(_close, cls.hud)
        cls.lines, lines = [], []
        for words, width, room in ((SPOKEN, cls.hud._text_width, hl.CAPTION_W), (HINDI * 6, cls.hud._text_width, hl.CAPTION_W),
                                   ("aaaa bbb cccccccccc dd eeeeeeeeeeeeeeeeeeeeeeeeeeeeee f g".split(), len, 10.0), ([], len, 10.0)):
            asked = {}      # the page may only ask how wide the same lines are
            cls.lines.append(indicator.wrap_words([" " + word for word in words], lambda line: asked.setdefault(line, width(line)), room))
            lines.append([words, asked, room])
        page = run_page({"dt": DT, "times": TIMES, "distances": DISTANCES, "boxes": BOXES, "vessels": VESSELS, "scenes": list(cls.scenes.values()),
                         "springs": cls.springs, "lines": lines, "heard": cls.heard})
        cls.page, cls.played = page, dict(zip(cls.scenes, page["scenes"]))

    def assert_near(self, page, python, delta: float, what=None) -> None:
        a, b = np.asarray(page, float), np.asarray(python, float)
        self.assertEqual(a.shape, b.shape, what)
        if a.size:
            self.assertLessEqual(float(np.abs(a - b).max()), delta, what)

    def test_every_constant_is_the_one_of_the_same_name(self) -> None:
        homes = {"K": hl, "water": hv.Water, "fire": hv.Fire, "silk": hv.Silk, "ripple": hv.Ripple}
        for table, home in homes.items():
            self.assertGreater(len(self.page["tables"][table]), 2)
            for name, value in self.page["tables"][table].items():
                self.assert_near(value, getattr(home, name), 1e-12, (table, name))

    def test_the_sizes_and_the_fonts_are_the_same(self) -> None:
        sizes = re.search(r"const LEAF_SIZE = \{(.*?)\};", PAGE).group(1)
        self.assertEqual({k: float(v) for k, v in re.findall(r"'([0-9.]+x)':([0-9.]+)", sizes)}, hl.HUD_SIZE_SCALE)
        weight, px, family, caption = re.search(
            r"const LEAF_FONT = '(\d+) (\d+)px \"([^\"]+)\"[^\n]*LEAF_FONT\.replace\('\2px', '(\d+)px'\)", PAGE).groups()
        label, words = hl.label_font(indicator.load_brand_font()), self.hud._font_caption
        self.assertEqual((int(weight), int(px), family), (label.weight().value, label.pixelSize(), label.family()))
        self.assertEqual((int(weight), int(caption), family), (words.weight().value, words.pixelSize(), words.family()))
        self.assertAlmostEqual(hl.CAPTION_BASE, QFontMetricsF(words).capHeight() / 2.0, delta=0.15)     # a capital letter stands in the middle of its row

    def test_the_shapes_have_the_same_table(self) -> None:
        self.assertEqual([tuple(row) for row in self.page["shapes"]],
                         [(name, s.inset, s.waist, s.droops, s.level, s.whole(36.0), s.whole(56.0)) for name, s in hs.SHAPES.items()])

    def test_it_opens_and_leaves_along_the_same_curves(self) -> None:
        for t, page in zip(TIMES, self.page["openings"]):
            for how, a, b in zip(("enters", "leaves", "leaves before it was open"), page,
                                 (hl.enter_opening(t), hl.leave_opening(t, hl.OPEN), hl.leave_opening(t, hl.enter_opening(0.3)))):
                names = [re.sub("[A-Z]", lambda m: "_" + m.group().lower(), name) for name in a]
                self.assertEqual(set(names), {field.name for field in dataclasses.fields(b)})
                self.assert_near(list(a.values()), [getattr(b, name) for name in names], 1e-9, (how, t))

    def test_the_outline_the_rows_and_the_veins_are_the_same_while_it_opens_and_leaves(self) -> None:
        for s, page in zip(BOXES, self.page["boxes"]):
            style = hl.HudStyle(shape=s["shape"])
            geo = hl.LeafPainter(hl.label_font(indicator.load_brand_font())).geometry(frame(s), style, s["dpr"])
            self.assert_near(page["geo"], [geo.left, geo.top, geo.w, geo.h, geo.stem_x, geo.cy, geo.tip, geo.open_h], 1e-9, s)
            outline = hs.outline(geo)
            self.assertEqual(len(page["outline"]), len(outline), s)
            for a, b in zip(page["outline"], outline):
                self.assert_near(a, b, 1e-6, s)
            self.assert_near(page["rows"], [hl._rows_at(d, geo) for d in DISTANCES], 1e-6, s)
            self.assert_near(page["edges"], [[hl._outer_y(side, d, geo) for side in (-1, 1)] for d in DISTANCES], 1e-6, s)
            self.assert_near(page["cells"], [(i, j, r.x() * s["dpr"], r.y() * s["dpr"]) for i, j, r in hl.voice_cells(geo, s["dpr"])],
                             1e-6, s)

    def test_a_voice_finds_the_same_walls(self) -> None:
        for (shape, height), page in zip(VESSELS, self.page["vessels"]):
            walls = hs.vessel(shape, height, hl.DROOP)
            for name, value in (("top", walls.top), ("bottom", walls.bottom), ("topSlope", walls.top_slope), ("bottomSlope", walls.bottom_slope),
                                ("middle", walls.middle), ("near", walls.near), ("far", walls.far)):
                self.assert_near(page[name], value, 1e-6, (shape, height, name))
            self.assertEqual((page["height"], page["first"], page["last"]), (walls.height, *walls.line), (shape, height))

    def test_the_flame_has_the_same_colours(self) -> None:
        self.assert_near(self.page["flame"], hv.flame_colours(False), 0.0)

    def test_a_voice_would_draw_the_same(self) -> None:
        for key, s in self.scenes.items():
            python = self.python.get(key) or Player(s).play()
            self.assertEqual(len(self.played[key]), len(s["look"]), key)
            for look, a, b in zip(s["look"], self.played[key], python):
                with self.subTest(voice=key[0], shape=key[1], tick=look):
                    self.assert_near(a["voice"], b["voice"], 1e-9)
                    self.assert_near(a["field"], b["field"], 1e-9)
                    self.assertEqual([x[0] for x in a["log"]], [x[0] for x in b["log"]])
                    for (kind, head, page), (_, want, marks) in zip(a["log"], b["log"]):
                        self.assert_near(head, want, 1e-6, kind)
                        self.assert_marks(kind, np.array(page), np.asarray(marks), key[0])

    def assert_marks(self, kind: str, page: np.ndarray, python: np.ndarray, voice: str) -> None:
        if voice.startswith(("reach", "stream")):       # Qt keeps the alpha of a pixel in 255 steps
            page = page[page[:, 3] > 0.01]
            self.assert_near(page[:, :3], python[:, :3], 1e-6)
            return self.assert_near(page[:, 3], python[:, 3], 0.51 / 255.0)
        self.assert_near(page, python, 1e-6)

    def test_the_f7_words_break_and_grow_the_same(self) -> None:
        self.assertEqual(self.page["lines"], [[list(line) for line in lines] for lines in self.lines])
        for (start, goals), page in zip(self.springs, self.page["springs"]):
            spring, seen = indicator._Spring(start), []
            spring.value(0.0)
            for n, goal in enumerate(goals):
                spring.to(goal, n * DT)
                seen.append(spring.value((n + 1) * DT))
            self.assert_near(page, seen, 1e-9)

    def test_the_f7_words_arrive_the_same(self) -> None:
        rows = set()
        for n, (heard, (shown, scroll, lines)) in enumerate(zip(self.heard, self.page["words"])):
            self.app.live_preview, hud = " ".join(SPOKEN[:heard]), self.hud
            hud._advance_caption(DT)
            self.assert_near([shown, scroll], [hud._cap_shown, hud._cap_scroll], 1e-9, n)
            arriving = shown % 1.0 > 0.0
            self.assertEqual([SPOKEN[a:b] for a, b in lines],
                             [line.split() + ([hud._cap_fading] if arriving and line is hud._cap_lines[-1] else []) for line in hud._cap_lines], n)
            rows.add((len(lines), scroll > 0.0))
        self.assertEqual(rows, {(0, False), (1, False), (2, False), (3, False), (3, True)})     # it saw all of them


if __name__ == "__main__":
    unittest.main()
