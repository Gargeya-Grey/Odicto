"""The Setup page's preview as a whole: a choice shows at once, and only what should move moves.

The page's own markup and script run in Node with a stand-in for the browser. Its canvas keeps every call with the
state it was made in, so a test reads what was drawn, and where. That it is the HUD's own pill is proved in
tests/test_leaf_preview_parity.py (the numbers) and tests/test_leaf_preview_picture.py (the pictures).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from pathlib import Path

import hud_leaf
import hud_shapes
from tests.test_equivalence import _render_page
from tests.test_setup_structure import functions, view

PAGE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
KEYS = (PAGE[PAGE.index("var IS_MAC = "):PAGE.index("// What a screen reader should say for a key.")]
        + PAGE[PAGE.index("function keyLabel("):PAGE.index("function renderKeycaps(")])
HOME = "\n".join(re.findall(r"^var HERO_LEAF(?:_MOVES)? = .*?;", PAGE, re.M)) + "\n" + functions("setHeroLeaf") + "\n"
SCRIPT = KEYS + HOME + PAGE[PAGE.index("// ------------------------------------------------------------------- theme\n"):
                            PAGE.index("function initThemePicker(")]

CANVAS = r"""
class Path2D {
  constructor() { this.parts = []; } moveTo(x, y) { this.parts.push([[x, y]]); } lineTo(x, y) { this.parts.at(-1).push([x, y]); } closePath() {}
  get points() { return this.parts.flat(); }
}
let puts = 0; // how many small pictures the voices have made
let measure = (px, text) => ({ width:px * 0.5 * text.length }); // the page asks a browser for nothing else: a letter is not as high on every system
function canvas(c, wide, high) { // c.log: every call of the last picture, with the state it was made in. state.clip: where in it each clip in force is
  let state = { globalAlpha:1, m:[1, 0, 0, 1, 0, 0], clip:[] };
  const stack = [], note = (call, ...args) => c.log.push([call, args, { ...state }]);
  const gradient = (...box) => { const g = { box, stops:[], addColorStop:(at, colour) => g.stops.push([at, colour]) }; return g; };
  const own = {
    save() { stack.push({ ...state }); }, restore() { state = stack.pop(); },
    setTransform(...m) { state.m = m; }, translate(x, y) { const [a, b, p, q, e, f] = state.m; state.m = [a, b, p, q, e + a * x + p * y, f + b * x + q * y]; },
    clearRect() { c.log = []; c.pictures++; }, clip(path) { note('clip', path); state.clip = [...state.clip, c.log.length - 1]; },
    measureText:(text) => measure(parseInt(state.font.split(' ')[1]), text),
    createLinearGradient:gradient, createRadialGradient:gradient, createPattern:(from) => Object.defineProperty({ tile:from.width }, 'log', { value:from.log }),
    createImageData:(w, h) => ({ w, h, data:new Uint8ClampedArray(4 * w * h), toJSON() { return { w, h, data:Buffer.from(this.data).toString('base64') }; } }),
    putImageData(image) { c.log = []; note('putImageData', image); puts++; }, drawImage(from, ...where) { note('drawImage', from.log, ...where); },
  };
  const ctx = new Proxy(own, { get:(_, k) => k === 'canvas' ? c : k in own ? own[k] : k in state ? state[k] : (...args) => note(k, ...args),
    set:(_, k, v) => { state[k] = v; return true; } });
  Object.assign(c, { width:wide, height:high, clientWidth:wide, clientHeight:high, log:[], pictures:0, getContext:() => ctx });
  return c;
}
"""

BROWSER = CANVAS + r"""
class El { // an element of the page, from its markup
  constructor({ tag, attrs, kids }) {
    Object.assign(this, { tag, attrs, on:{}, state:'', style:{ setProperty() {} }, classList:{ toggle() {} }, kids:kids.map((k) => new El(k)) });
    if (tag === 'input') Object.assign(this, { value:attrs.value, checked:'checked' in attrs });
    if (tag === 'canvas') canvas(this, +attrs.width, +attrs.height);
  }
  is(q) { return q[0] === '.' ? (this.attrs.class || '').split(' ').includes(q.slice(1)) : q[0] === '#' ? this.attrs.id === q.slice(1) : this.tag === q; }
  querySelectorAll(q) { return this.kids.flatMap((k) => [...(k.is(q) ? [k] : []), ...k.querySelectorAll(q)]); }
  querySelector(q) { return this.querySelectorAll(q)[0] || null; }
  getAttribute(name) { return this.attrs[name]; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(type, f) { this.on[type] = f; }
  matches(state) { return this.state === state; } // ':hover' or ':focus-visible'
  closest() { return this; }
}
async function open(markup, { motion = 'full', reduced = false, dpr = 1, leaf = 0, voice = 0 } = {}) { // the page as it is after it has loaded; leaf: ms that a leaf takes, voice: ms for each small picture of its voice
  let clock = 0, next = null, changed = 0; puts = 0;
  const body = new El({ tag:'body', attrs:{}, kids:markup }), root = new El({ tag:'html', attrs:{ 'data-motion':motion }, kids:[] }), watchers = [], eyes = [];
  const pictures = () => body.querySelectorAll('canvas').reduce((n, c) => n + c.pictures, 0);
  const performance = { now:() => clock + leaf * pictures() + voice * puts }, requestAnimationFrame = (f) => { next = f; return 1; }, setTimeout = () => {}, markDirty = () => { changed++; };
  const system = { matches:reduced, addEventListener(type, f) { this.changed = f; } }; // its setting for less motion
  const window = { devicePixelRatio:dpr, on:{}, addEventListener(type, f) { this.on[type] = f; }, matchMedia:() => system, MutationObserver:true, IntersectionObserver:true };
  const MutationObserver = class { constructor(f) { watchers.push(f); } observe() {} }, IntersectionObserver = class { constructor(f) { eyes.push(f); } observe() {} };
  const document = { documentElement:root, createElement:() => canvas({}, 300, 150), querySelectorAll:(q) => body.querySelectorAll(q) };
  const el = (id) => body.querySelector('#' + id);
//SCRIPT//
  initLeafPreview();
  await new Promise(setImmediate);
  const canvases = body.querySelectorAll('canvas'), main = el('leaf_preview'), hero = el('hero_leaf'), looks = canvases.filter((c) => c !== main && c !== hero);
  return { body, root, window, main, hero, looks, canvases, HUD, LEAF_SPOKEN,
    get changed() { return changed; }, get idle() { return next === null; },
    odicto(state) { setHeroLeaf(state); return this; }, // as Home's status says it
    motion(level) { root.attrs['data-motion'] = level; watchers.forEach((f) => f()); },
    reduce() { system.matches = true; system.changed(); },
    scroll(near, away) { eyes.forEach((f) => f([...near.map((c) => ({ target:c, isIntersecting:true })), ...away.map((c) => ({ target:c, isIntersecting:false }))])); return this; },
    run(seconds, each, hertz = 60) { // frames of the screen; it ends early when the page asks for no more
      for (let n = 0; n < Math.round(seconds * hertz) && next; n++) { const f = next; next = null; clock += 1000 / hertz; f(clock); if (each) each(clock / 1000); }
      return this;
    },
    count(seconds) { const before = canvases.map((c) => c.pictures); this.run(seconds); return canvases.map((c, i) => c.pictures - before[i]); }, // new pictures on each canvas
    click(button, box) { box.on.click({ target:button }); return this; },
    choose(key, value) {
      const box = [...body.querySelectorAll('.looks'), ...body.querySelectorAll('.hud-seg')].find((b) => b.attrs['data-hud-key'] === key);
      const button = box.querySelectorAll('button').find((b) => b.attrs['data-value'] === value);
      if (button) return this.click(button, box);
      box.querySelectorAll('input').forEach((i) => { i.checked = i.value === value; });
      box.on.change({ target:box.querySelectorAll('input').find((i) => i.checked) });
      return this;
    },
    show(name) { const box = el('leaf_view'); return this.click(box.querySelectorAll('button').find((b) => b.attrs['data-view-name'] === name), box); }};
}
const words = (c) => c.log.filter(([call, , now]) => call === 'fillText' && now.globalAlpha > 0).map(([, [text]]) => text);
const say = (value) => process.stdout.write(JSON.stringify(value));
"""


class _Tree(HTMLParser):
    """The markup as nested {tag, attrs, kids}."""

    VOID = {"input", "br", "img", "hr", "path", "circle", "line", "rect", "use"}

    def __init__(self) -> None:
        super().__init__()
        self.top: list = []
        self.stack: list = [self.top]

    def handle_starttag(self, tag, attrs) -> None:
        node = {"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "kids": []}
        self.stack[-1].append(node)
        if tag not in self.VOID:
            self.stack.append(node["kids"])

    def handle_startendtag(self, tag, attrs) -> None:
        self.stack[-1].append({"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "kids": []})

    def handle_endtag(self, tag) -> None:
        if tag not in self.VOID:
            self.stack.pop()


def markup(**saved: str) -> list:
    """Home and Appearance, as the server gives them out when these settings are saved."""
    page, tree = _render_page({"env": saved}), _Tree()
    tree.feed(view("overview", page) + view("appearance", page))
    return tree.top


def run(body: str, **pages: list) -> object:
    """Run a test's own script; ``pages`` are the markups it opens. It says one value."""
    source = (BROWSER.replace("//SCRIPT//", SCRIPT) + "".join("const %s = %s;\n" % (k, json.dumps(v)) for k, v in pages.items())
              + "(async () => {%s\n})();" % body)
    done = subprocess.run(["node", "-"], input=source, capture_output=True, text=True, encoding="utf-8", timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr[-4000:])
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the page's script")
class TestLeafPreview(unittest.TestCase):
    CHOICES = {"HUD_WAVEFORM": "fire", "HUD_SHAPE": "slate", "HUD_TEXTURE": "plain", "HUD_EDGE": "soft", "HUD_SIZE": "1.5x"}

    def test_a_choice_draws_what_a_page_with_that_choice_saved_draws(self) -> None:
        got = run("""
const pictures = (page) => page.run(3).canvases.map((c) => JSON.stringify(c.log)), still = { motion:'off' }, out = {};
const before = pictures(await open(fresh, still));
for (const [key, [value, page]] of Object.entries(saved)) {
  const chosen = pictures((await open(fresh, still)).run(3).choose(key, value)), loaded = pictures(await open(page, still));
  out[key] = { same:chosen.map((p, i) => p === loaded[i]), changed:chosen.map((p, i) => p !== before[i]) };
}
say(out);""", fresh=markup(), saved={k: [v, markup(**{k: v})] for k, v in self.CHOICES.items()})
        # Home's leaf, the preview, then six pictures of voices and six of shapes.
        voices, shapes = range(2, 8), range(8, 14)
        for key, seen in got.items():
            self.assertEqual(seen["same"], [True] * 14, key)
            changed = {i for i, one in enumerate(seen["changed"]) if one}
            self.assertEqual(changed, {"HUD_WAVEFORM": {0, 1, *shapes}, "HUD_SHAPE": {0, 1, *voices}, "HUD_SIZE": {1}}.get(key, set(range(14))), key)

    def test_plain_has_no_veins_and_keeps_a_faint_grain(self) -> None:
        got = run("""
const out = {}, page = await open(fresh, { motion:'off', dpr:2 });
for (const texture of ['plain', 'veins']) {
  page.choose('HUD_TEXTURE', texture).run(3);
  out[texture] = page.canvases.map((c) => ({
    veins:c.log.filter(([call, , now]) => call === 'stroke' && now.strokeStyle.stops && now.strokeStyle.stops[0][1].startsWith('rgba(205,245,222,')).length,
    grain:c.log.filter(([call, , now]) => call === 'fillRect' && now.fillStyle.tile).map(([, , now]) => [now.globalAlpha, now.fillStyle.tile])}));
}
page.choose('HUD_SIZE', '1.5x').run(3);
out.large = page.main.log.find(([call, , now]) => call === 'fillRect' && now.fillStyle.tile)[2].fillStyle.tile;
say(out);""", fresh=markup())
        for picture in got["plain"]:
            self.assertEqual(picture, {"veins": 0, "grain": [[hud_leaf.PLAIN_GRAIN, 256]]})
        for picture in got["veins"]:
            self.assertGreater(picture["veins"], 5)
            self.assertEqual(picture["grain"], [[1, 256]])          # 128 cells, each as large as on this screen
        self.assertEqual(got["large"], 384)

    def test_with_motion_off_every_leaf_is_one_finished_picture(self) -> None:
        for name, how, begin in (("off", "{ motion:'off' }", ""), ("reduced by the system", "{ reduced:true }", ""),
                                 ("turned off", "{}", "page.run(0.4).motion('off');"), ("then reduced by the system", "{}", "page.run(0.4).reduce();")):
            with self.subTest(name):
                got = run("""
const page = await open(fresh, %s); %s
page.body.querySelectorAll('.look')[3].state = ':hover';
const pictures = page.count(5), out = { idle:page.idle, pictures, dictate:words(page.main) };
page.show('live').run(5);
say({ ...out, live:words(page.main), spoken:page.LEAF_SPOKEN.join(' ') });""" % (how, begin),
                          fresh=markup())
                self.assertTrue(got["idle"], "no frame is asked for")
                self.assertEqual(got["pictures"], [1] * 14)
                self.assertEqual(got["dictate"], ["Listening"])
                self.assertEqual(len(got["live"]), 2, "two lines of words")
                self.assertIn(" ".join(got["live"]), got["spoken"])

    def test_only_two_leaves_move_and_a_picture_plays_while_it_is_pointed_at(self) -> None:
        got = run("""
const page = (await open(fresh)).odicto('listen'), label = page.body.querySelectorAll('.look')[1], input = label.querySelector('input'), seen = [page.count(2)];
label.state = ':hover'; seen.push(page.count(1.4)); label.state = ''; seen.push(page.count(9), page.count(2)); input.state = ':focus-visible'; seen.push(page.count(2));
say(seen);""", fresh=markup())
        resting, hovered, left, later, focused = got
        self.assertEqual(resting, [120, 120] + [1] * 12)
        self.assertEqual(hovered, [84, 84, 0, 84] + [0] * 10)
        self.assertGreater(left[3], 0)                              # left in a pause, it goes on to the next loud word
        self.assertLess(left[3], 540)
        self.assertEqual(later, [120, 120] + [0] * 12)
        self.assertEqual(focused, [120, 120, 0, 120] + [0] * 10)

    def test_it_never_burdens_the_computer(self) -> None:
        """60 pictures a second at most, and fewer when they would take more than a third of one processor core. The script
        sees its own time only. All that Chrome does for a picture is 13 times that for the leaf, and twice for its voice."""
        table = {"silk": ((60, 0, 0, 60), (120, 0, 0, 60), (60, 0.2, 0, 60), (60, 0.3, 0, 30), (60, 0.5, 0, 20), (60, 1, 0, 12), (60, 20, 0, 10)),
                 "water": ((60, 0, 0.6, 60), (60, 0, 1.2, 30))}         # it makes two small pictures for every leaf
        for look, rows in table.items():
            got = run("""
const out = [];
for (const [hertz, leaf, voice] of rows) { // two leaves move: Home's and the preview
  const page = (await open(fresh, { leaf, voice })).odicto('listen');
  let done = null;
  page.run(9, (t) => { if (done === null && words(page.main).includes('Done')) done = t; }, hertz);
  const before = page.hero.pictures;
  out.push([done, (page.run(3, null, hertz).hero.pictures - before) / 3]);
}
say(out);""", fresh=markup(HUD_WAVEFORM=look), rows=rows)
            for (hertz, leaf, voice, pace), (done, seen) in zip(rows, got):
                with self.subTest(look, hertz=hertz, leaf=leaf, voice=voice):
                    self.assertEqual(seen, pace)
                    self.assertAlmostEqual(done, 6.2, delta=0.2, msg="coarser and not slower")
                    self.assertLessEqual(pace * 2 * (13 * leaf + 2 * 2 * voice), 1000 / 3 if pace > 10 else 1e9)

    def test_it_rests_a_minute_after_the_last_sign_of_a_person(self) -> None:
        got = run("""
const page = (await open(fresh)).run(30), card = page.body.querySelectorAll('.look')[4], out = [];
const lit = (c) => c.log.filter(([call, , now]) => call === 'fillRect' && now.m[0] === 1 && !now.fillStyle.tile).length; // squares of the voice
card.state = ':hover'; // the pointer lies on a picture
for (const sign of ['pointermove', 'pointerdown', 'keydown', 'scroll']) {
  let begins = null, ends;
  page.window.on[sign]();
  page.run(200, (t) => { begins = begins || { t, words:words(page.main) }; ends = t; }, 20);
  out.push({ sign, begins:begins.words, lasts:ends - begins.t, idle:page.idle, words:words(page.main), lit:[page.main, page.looks[4]].map(lit) });
}
say(out);""", fresh=markup(HUD_WAVEFORM="reach"))
        self.assertEqual(len(got), 4)
        for n, seen in enumerate(got):
            with self.subTest(seen["sign"]):
                self.assertTrue(seen["idle"], "no frame is asked for")
                self.assertTrue(59.9 <= seen["lasts"] < 66.0, seen)
                self.assertEqual(seen["words"], ["Listening"])
                self.assertTrue(all(squares > 20 for squares in seen["lit"]), "it stops where there is something to see: %s" % seen["lit"])
                self.assertEqual(seen["begins"], ["Listening"] if n else seen["begins"], "it goes on where it was")

    def test_a_leaf_that_is_scrolled_away_stands_still(self) -> None:
        got = run("""
const page = (await open(fresh)).odicto('listen').run(2), out = {}, { hero, main, looks } = page;
page.scroll([hero], [main, ...looks]); out.away = page.count(1);
page.scroll([], [hero]).run(0.1); out.idle = page.idle;
page.choose('HUD_TEXTURE', 'plain'); out.chosen = page.count(1); out.still = page.idle;
page.scroll([main, looks[7]], []).run(1 / 60); out.back = words(main); out.near = page.count(1);
say(out);""", fresh=markup())
        self.assertEqual(got["away"], [60] + [0] * 13)
        self.assertEqual((got["idle"], got["still"]), (True, True))
        self.assertEqual(got["chosen"], [0] * 14)
        self.assertEqual(got["back"], ["Listening"], "it goes on where it was")
        self.assertEqual(got["near"], [0, 60] + [0] * 12)

    def test_nothing_runs_while_no_leaf_is_on_the_screen(self) -> None:
        got = run("""
const page = (await open(fresh)).run(2), sizes = page.canvases.map((c) => c.clientWidth), out = {};
page.canvases.forEach((c) => { c.clientWidth = 0; });
page.run(1); out.idle = page.idle;
page.canvases.forEach((c, i) => { c.clientWidth = sizes[i]; });
page.window.on.resize(); page.run(0.1); out.opens = words(page.main); page.run(1); out.open = words(page.main);
say(out);""", fresh=markup())
        self.assertEqual(got, {"idle": True, "opens": [], "open": ["Listening"]})

    def test_home_says_what_odicto_does_and_is_still_while_nothing_happens(self) -> None:
        got = run("""
const seen = [], page = await open(fresh), quiet = await open(fresh, { motion:'off' });
for (const { canvases, hero } of [page, quiet]) canvases.forEach((c) => { if (c !== hero) c.clientWidth = 0; }); // Home is open
for (const state of states) {
  const before = quiet.hero.pictures, turning = !page.odicto(state).run(0.5).idle;
  page.run(6); quiet.odicto(state).run(6);
  seen.push([state, words(page.hero)[0], turning, !page.idle, words(quiet.hero), quiet.hero.pictures - before, !quiet.idle]);
}
say(seen);""", fresh=markup(), states=["check", "off", "starting", "waiting", "ready", "listen", "work", "ready"])
        self.assertEqual(got, [[state, word, True, moves, [word], 1, False] for state, word, moves in (
            ("check", "Checking", False), ("off", "Off", False), ("starting", "Starting", True), ("waiting", "Waiting", False),
            ("ready", "Ready", False), ("listen", "Listening", True), ("work", "Transcribing", True), ("ready", "Ready", False))])

    def test_homes_leaf_rests_too_and_a_dictation_does_not_wake_the_preview(self) -> None:
        got = run("""
const only = async (name) => { const page = await open(fresh); page.canvases.forEach((c) => { if (c !== page[name]) c.clientWidth = 0; }); return page; };
const home = (await only('hero')).odicto('starting'), out = { home:[] }, look = (seconds) => { home.run(seconds); out.home.push([words(home.hero)[0], !home.idle]); };
look(59); look(5);
home.odicto('work'); look(1); look(5);
home.window.on.pointermove(); look(20);
const page = (await only('main')).run(70), before = page.main.pictures;
page.odicto('listen').run(5); out.preview = page.main.pictures - before;
say(out);""", fresh=markup())
        self.assertEqual(got["home"], [["Starting", True], ["Starting", False], ["Transcribing", True], ["Transcribing", False], ["Transcribing", True]])
        self.assertEqual(got["preview"], 0)

    def test_the_preview_goes_round_and_shows_the_f7_words(self) -> None:
        got = run("""
const page = await open(fresh), says = {};
for (const name of ['dictate', 'live']) {
  const seen = []; says[name] = seen;
  if (name === 'live') page.show(name);
  page.run(12, () => { const now = words(page.main).filter((w) => !page.LEAF_SPOKEN.includes(w) || w === 'Done').join('|'); if (now !== seen.at(-1)) seen.push(now); });
}
say({ ...says, spoken:page.LEAF_SPOKEN.join(' '), pressed:page.body.querySelector('#leaf_view').querySelectorAll('button').map((b) => b.attrs['aria-pressed']) });""",
                  fresh=markup())
        self.assertEqual(got["dictate"], ["", "Listening", "Transcribing|Transcribing", "Done", "", "Listening"])
        self.assertEqual(got["pressed"], ["false", "true"])
        live = got["live"]
        self.assertEqual(live[:2], ["", "Speak, then tap F7 to insert"])
        self.assertIn("Done", live)
        lines = [[line for line in now.split("|") if line] for now in live[2:live.index("Done")]]
        self.assertGreater(len(lines), 10, "the words come a few at a time")
        self.assertTrue(all(line in got["spoken"] for now in lines for line in now), lines)
        self.assertLessEqual(max(7.5 * len(line) for now in lines for line in now), hud_leaf.CAPTION_W)    # a letter of 15 px is 7.5 wide here
        self.assertEqual(live.count("Done"), 1)

    def test_every_leaf_fits_its_stage_and_a_size_keeps_its_middle_and_its_bottom(self) -> None:
        got = run("""
const out = [], page = await open(fresh, { motion:'off', dpr:1.5 });
[page.hero, ...page.looks].forEach((c) => { c.clientWidth = 0; });
page.choose('HUD_WAVEFORM', 'silk');
for (const wide of [696, 300]) for (const view of ['dictate', 'live']) for (const shape of shapes) for (const size of ['1x', '1.3x', '1.5x']) {
  page.main.clientWidth = wide;
  page.show(view).choose('HUD_SHAPE', shape).choose('HUD_SIZE', size).run(1);
  const [, [path], { m }] = page.main.log.find(([call]) => call === 'clip'), x = path.points.map((p) => (p[0] * m[0] + m[4]) / 1.5), y = path.points.map((p) => (p[1] * m[3] + m[5]) / 1.5);
  out.push({ case:[wide, view, shape, size], box:[Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)], pixels:[page.main.width, page.main.height] });
}
say(out);""", fresh=markup(), shapes=list(hud_shapes.SHAPES))
        self.assertEqual(len(got), 2 * 2 * 6 * 3)
        for one, two, three in zip(got[0::3], got[1::3], got[2::3]):
            (left, top, right, bottom), what = one["box"], one["case"]
            hangs = (hud_shapes.SHAPES[what[2]].whole(36.0) - 36.0) / 2     # Drop and Split are taller than the bar with the text
            near = 1.0 + hangs * (1.5 * 1.5 - 1.5)
            for other, factor in ((two, 1.3), (three, 1.5)):
                x0, y0, x1, y1 = other["box"]
                self.assertEqual(other["pixels"], [1.5 * what[0], 1.5 * 168], "as many as the screen has there: nothing is squashed")
                self.assertTrue(0 <= x0 and 0 <= y0 and x1 <= what[0] and y1 <= 168, other)
                self.assertAlmostEqual((x1 - x0) / (right - left), factor, delta=0.02, msg=other)
                self.assertAlmostEqual((x0 + x1) / 2, (left + right) / 2, delta=near, msg=other)
                self.assertAlmostEqual(y1, bottom, delta=near, msg=other)

    def test_homes_leaf_fits_its_stage_with_every_word(self) -> None:
        got = run("""
const out = [];
for (const shape of shapes) for (const wide of [239, 200]) for (const state of ['off', 'listen', 'work']) {
  const page = (await open(fresh, { motion:'off' })).odicto(state);
  page.canvases.forEach((c) => { c.clientWidth = c === page.hero ? wide : 0; });
  page.choose('HUD_SHAPE', shape).run(1);
  const [, [path], { m }] = page.hero.log.find(([call]) => call === 'clip'), x = path.points.map((p) => p[0] * m[0] + m[4]), y = path.points.map((p) => p[1] * m[3] + m[5]);
  out.push([[shape, wide, state], wide, Math.min(...x), Math.min(...y), Math.max(...x), Math.max(...y)]);
}
say(out);""", fresh=markup(), shapes=list(hud_shapes.SHAPES))
        self.assertEqual(len(got), 6 * 2 * 3)
        for case, wide, x0, y0, x1, y1 in got:
            self.assertTrue(0 <= x0 and 0 <= y0 and x1 <= wide and y1 <= 71, (case, x0, y0, x1, y1))


if __name__ == "__main__":
    unittest.main()
