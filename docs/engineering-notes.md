# Engineering notes — the efficient-modular experiment

Companion to [architecture.md](./architecture.md). That file describes **what the system is**;
this one describes **what was changed, why, what was deliberately not changed, and how it was
proved**. It is written to be transferable: the patterns and the review techniques matter more
than the specific diff.

Historical experiment: `feature/consolidation`. The sections below record the original
layout and accounting. The current layout is documented in [architecture.md](./architecture.md).

The later folder cleanup moves implementations to `app/`, tests to `tests/`, setup markup
to `assets/`, and OS helpers to `scripts/windows/` and `scripts/posix/`. Root launchers
preserve startup targets, and `app/paths.py` keeps the install root stable for settings,
logs, PID files, and the single-instance lock. Test fixture paths were updated without
changing their assertions; layout tests cover launching and loading assets outside the repo.

---

## 1. The honest accounting

The goal was "the least amount of code, with identical behaviour, made modular". This is what
actually happened.

| Measure | Before | After | Change |
|---|---|---|---|
| Python, all modules | 10,623 | **9,031** | **−1,592 (−15.0%)** |
| Setup page markup | 0 (inline in `setup_web.py`) | 1,564 (`setup_template.html`) | relocated |
| **Total code (Python + markup)** | 10,623 | **10,595** | **−28 (−0.3%)** |
| Genuine deletions (nothing moved) | — | — | **−106 lines** |
| Documentation written | 411 (`docs/research/`) | 853 | +442 |
| Verification code written | 0 | 849 | +849 |

**The single most important line is the third one.** Python fell 15%, but total code barely
moved, because 1,487 of those lines were **moved** into an HTML template, not deleted. Reporting
only the Python number would be misleading.

**Genuine deletions were 106 lines**, against a plan that projected 390–520. The plan was
roughly **4× optimistic**, and the adversarial reviews had already flagged the estimates as
inflated *before* implementation. They were right, and still not pessimistic enough — because
review also *removed* several planned changes as unsafe, and each removal cut the projected
saving.

### Per-phase: predicted vs actual

| Phase | Predicted | Actual | Why the gap |
|---|---|---|---|
| 1 — dead code | −40 … −70 | **−44** | at the low end; honest |
| 2b — `refiner.py` | −60 … −70 | **−27** | the client-construction factory was dropped as unsafe (see §3) |
| 2c–2f — `setup_web`, `config`, `indicator`, `main` | part of −350 … −450 | **−35** | the tables that replace repeated code cost lines themselves; `effective_max_output_tokens` turned out not to be a repeated ladder at all |
| 2a — platform layer | −120 … −150 | **not done** | largest single saving, but unverifiable on this machine (see §6) |
| 3 — template | ≈0 (declared LOC-neutral) | **−1,487 Python / +1,564 markup** | as declared — a relocation |
| 4 — declared `__all__` | +60 … +90 | **not done** | explicitly droppable; buys no behaviour and costs lines |
| 4 — `tools/module_graph.py` | — | **+129** | makes one diagram incapable of drifting |

**Lesson 1 — a plan that says "we will remove N lines" is guessing.** The reliable version is
"these specific duplications exist, with file:line evidence; that is the candidate set." Size the
set, don't size the outcome.

**Lesson 2 — the safe subset is much smaller than the duplication you can find.** Roughly half of
the duplication identified was *not* safely removable, because the whiteness of the test suite
makes it load-bearing (§3).

---

## 2. Where the modest savings came from

| File | Before | After | What happened |
|---|---|---|---|
| `setup_web.py` | 2,368 | **877** | markup moved to a template |
| `refiner.py` | 978 | 951 | 4 guards + 3 warnings + 7 history blocks collapsed |
| `transcriber.py` | 635 | 614 | 2 dead functions deleted |
| `main.py` | 1,396 | 1,375 | dead code, a beep helper, a dead parameter |
| `config.py` | 1,291 | 1,277 | two cascade ladders become tables |
| `indicator.py` | 1,022 | 1,008 | a byte-identical chip painter now delegates |
| `platforms/windows.py` | 357 | 353 | dead duplicate of a mutex-name helper |

Verification now costs more than the deletions saved — which is the correct trade for a
"same behaviour, provably" exercise, but it is a real trade and worth naming.

---

## 3. The decision log — what was NOT changed, and why

This is the most transferable part of the work. Every item below was *identified* as duplication
or dead code, and deliberately left alone.

### 3.1 The log plumbing and lock gate in `main.py` — rejected

They look like obvious extractions (`log.py`, `lock.py`). They cannot be moved, because
`test_units.py` contains:

```python
with patch.object(main_mod, "_LOG_MAX_BYTES", 40), patch.object(main_mod, "_LOG_KEEP_BYTES", 24):
    main_mod._trim_log(path)
...
main_mod._INSTANCE_LOCK_HELD = True
```

`patch.object` on a **module attribute** only affects code that reads that module's global by
name. Extract `_trim_log` into `log.py` and it reads `log._LOG_MAX_BYTES` — the patch silently
stops working, the test still passes, and the rotation thresholds become untested. **A patch
target is a coupling.** Before extracting anything, grep the tests for `patch.object` on its
module.

### 3.2 `effective_api_key` and `effective_llm_api_base` — rejected

They look like the same repeated ladder as `effective_llm_model`. They are not:

- they contain **no `_explicit()` call at all**;
- their attributes (`OPENROUTER_API_KEY`, `META_API_KEY`, `GEMINI_API_KEY`) are **absent from
  `_IMPORT_SNAPSHOT`** — verified, `config.py` lists exactly seven names.

So an override only wins when the *environment* provided the key at import. Routing them through
the new `_provider_override()` helper would have made `patch.object(Config, "OPENROUTER_API_KEY",
"sk-or")` a no-op. That would have **failed in CI, which never creates `.env`, while passing
locally** where a real `.env` masks it. This is the single most dangerous class of bug in the
whole exercise: an environment-dependent test failure.

**Rule adopted: never change `_IMPORT_SNAPSHOT` membership, and always run the suite once with no
`.env`.**

### 3.3 A shared client factory in `refiner.py` — rejected

`TextRefiner.__init__` and `test_provider` construct the same clients. But what they share is
*declarative per-provider configuration*, not logic, and:

- centralising it hides `base_url` / `api_key` / `model` / headers from the call site, where a
  reader wants them;
- it would reorder the openrouter *package* check to after the *api-key* check, changing which
  error string wins when both fail.

The guard (`_require_openai`) and the warnings *were* extracted, because those are behaviour.

### 3.4 Folding the three live-teardown sites — rejected

The three teardown sites look identical. They are not:

| Site | Behaviour |
|---|---|
| `on_live_toggle` already-in-field path | restore clipboard → set event → `_finish_cycle()` |
| `_cleanup_live_session` | **epoch-guarded** restore + `recorder.clear()`, **no** `_finish_cycle()`, **unconditional** `set()` |
| `_finish_live_session` | `_finish_cycle()` on success/error, `set()` only in `finally` |

Folding them would make the **stale-epoch** path acquire `state_lock` and drive a *new* recording
back to `IDLE` — a real double-finish bug. Separately, `_live_cleanup_done.set()` is awaited while
`on_live_toggle` holds `state_lock`, so it must never move under that lock.

**Rule adopted: two code blocks are duplicates only if their *difference* is a parameter. If the
difference is a condition, they are different behaviours that happen to look alike.**

### 3.5 HUD paint: one design, checked by eye — no pixel gate

The HUD is the "leaf": a stem, the voice on its left side, and on its right a short label or the F7
words. Four modules make it, and each one knows only the ones before it:

- `app/hud_shapes.py`: the six outlines as numbers (numpy, no Qt). `vessel()` reads off the outline itself
  where the walls of the voice side are, so what is drawn and what holds the voice cannot differ.
- `app/hud_leaf.py`: the painter. `LeafPainter.paint(p, LeafFrame, HudStyle)` draws the shadow, the body, the
  voice, the label and the AI mark in one call. It is pure: no widget, no timer, no config. Reach and Stream
  are drawn here, from the frame alone.
- `app/hud_voices.py`: the living voices. Water that was thrown up has to fall, so a living voice is an object
  with a past: the widget moves it once per tick, the frame carries it, the painter lets it draw.
- `app/indicator.py` owns the rest: the state and the stem it maps to (`orb_kind`, `STEM_FOR_ORB`), the clock,
  the springs of the leaf's size, the voice envelope, the F7 words and the window.

The five `HUD_*` keys choose the style (`HudStyle`); the widget reads them once.

The pill no longer mirrors the Odicto Mobile voice bubble. The phone app is unchanged. The colours with a
meaning stay equal: the pale jade of the logo, amber, red and the moon of `_Theme` must equal the setup page's CSS
tokens (`TestBrandLook`), and the painter's colours must equal `_Theme` (`tests/test_hud_leaf.py`), so the desktop
HUD, the setup page and the phone cannot drift apart silently. The text and the grounds of the page are its own: they
follow the theme that the person picks.

**No test stores a picture.** A pixel-hash gate is not a viable substitute — Qt renders differently
per platform, so the gate would fail on CI for reasons unrelated to the change. One test compares two
pictures that one Qt makes in one run: what the setup page draws, and what the HUD paints (below). The
others pin what can be pinned without pixels: what the widget hands the painter (the stem for every state
and status, the AI mark, the style, the label font, the label width), the entry and exit
timelines (an exit that starts in the entry never grows), the label width spring (frame-rate
independent, no overshoot, settles exactly, no window resize per frame), the voice rows (the
highest band lights the top row; a broken recorder reads as silence), the tip droop, and that a
finished frame goes static. A living voice is pinned by its numbers too: the drops stay in the vessel, a pool
comes to rest, a ring travels, and after Done nothing at all is left. Check a look change by rendering the real widget offscreen
(`QT_QPA_PLATFORM=offscreen`, `hud.grab()`; add `QT_SCALE_FACTOR=2` for a 2x screen) and looking
at each state. `tools/hud_snapshots.py` renders the painter alone.

Every animation rate is per second (`_on_tick` measures `dt`, capped at `_DT_MAX`). A rate per
tick would run slower whenever the timer is late. Each animated value must still reach its end
value **exactly**: `enter_opening(ENTER_S) == OPEN`, `leave_opening(LEAVE_S).fade == 0`, the
spring's snap, the stem timeline's `min(1.0, …)`, and the tip droop, which equals its goal once
the stem timeline is past `_DROOP_S`. `_is_static` drops a finished leaf to the 250 ms tick
only when nothing moves: the entry and its vein sweep, the stem's check, cross and seed, both
springs, the voice and the living voice (`at_rest`) have all ended.

The grain is one 128 px noise tile drawn over the body. `HUD_TEXTURE=plain` draws no veins and
draws that tile at `PLAIN_GRAIN` (0.4) of the Veins strength, through `grain_strength(texture)`,
so the owner's "slightly nano textured, but not so much" is one named number. The setup preview
holds the same number (`HUD.K.PLAIN_GRAIN`), and the parity test keeps the two equal. Until December the
preview enlarged the grain together with the leaf, so Plain still looked textured there, and the owner took it for a
broken switch. Now a grain cell has the size it has on the screen. Spread of the grain on the same patch, in levels of
255: 3.73 (Veins) and 1.64 (Plain) on the page, 3.63 and 1.65 in the HUD. A test counts the veins and the grain.

When the F7 Live call fails while recording, the app sets `last_status` to `live_key_rejected`
or `live_unavailable`. In the place of the words the leaf then says the cause and what still happens
(`live_failure_message`). The owner
was confused by the old "Live off" label because it did not say that the text still arrives. For a
rejected key it names the service that makes the text. That name comes from
`Config.live_key_rejected_stt_provider()`, which `_run_stt` also uses to choose its path (Gemini
gives way to local Whisper, because a batch call with the same key fails too), so the message and
the pipeline cannot disagree. The message takes the place of words that are already there: old words would stand there as
if they were still being heard. They come back after the second tap, while the text is made.

`HUD_SIZE` (1x, 1.3x, 1.5x) scales the whole HUD without a second set of numbers. Every constant
in `hud_leaf.py`, `hud_shapes.py` and `hud_voices.py` stays in design pixels. `LeafPainter.paint` draws under
`QPainter.scale(s)` and takes `pixel_ratio(device ratio, style)` (device ratio times `s`) as the ratio
for every snap and every layer image. A layer image is `dpr x s` device pixels per design pixel,
so under the scale it maps to the device 1:1. The pixel voice therefore still lands on whole
device pixels at any size and display scale (tested at 1.3x and 1.5x on 1, 1.25, 1.5 and 2).
The caches key on
the ratio and the size. The widget builds the frame in design pixels (`cx` and `bottom` divided by
`s`) and `_paint_words` draws the F7 words under the same scale. The grain and the shadow blur scale with it, so a
larger HUD is the same HUD enlarged, not a different look.

Three things in the widget look odd and are on purpose:

- **`_glyph_fade` is the stem's timeline** (0 to 1 over `_STEM_SETTLE_S`), kept under the name
  of the old status disc cross-fade because `tests/test_resource_use.py` sets it. A stem change
  restarts it. The painter's `since_state` and the droop ease both read it, so one number says
  "this stem is finished".
- **`_h_tw` is the spring of the leaf's height.** Only a second F7 line moves it. The rows of words rise with it
  (`drop` in `_paint_caption`), so the leaf's top edge carries the older line up and no text slides against it.
- **The widget holds no shadow cache.** The painter keeps its settled layers, keyed by the
  geometry. A frame that is not fully open, or whose size moves, builds its layers fresh, so a
  stale layer is never shown. Such a frame needs the same outline about ten times (two shadows, the body, the rim, the
  clip), so `leaf_path` keeps the last ones: with six shapes as polygons, building it each time had doubled the cost of the
  entry.

The label text changes at once and the leaf's width eases to fit. While the leaf is still
narrower than the new word, the painter clips the word to the leaf (it reveals as the leaf
widens). The widget does not hold the width back until the word has faded in, as the old pill
did.

The window is a fixed canvas. It holds the leaf, the painter's shadow (up to 28 px on every
side, so `_BLEED` is 32, a multiple of 4) and the entry rise. `HUD_SIZE` multiplies the canvas
and its margin by the scale (`_bleed` is `round(_BLEED * scale)`, whole pixels, so the leaf's
bottom edge stays on a whole pixel and keeps its distance from the screen bottom). It is always high enough for the
tallest leaf, the one with two F7 lines, so nothing resizes the window while the user reads. The leaf grows upward: its
bottom edge keeps its screen position (`_BOTTOM_GAP`).

`time.monotonic()` ticks every 15.6 ms on some Windows builds. A test that needs time to pass
sleeps 30 ms, or passes an explicit `now`.

**Theme colour (`THEME_COLOR`).** A theme changes the hue and the chroma of the leaf, never its lightness.
Each themed colour of the Forest leaf is converted to OKLCH, gets the theme's hue, has its chroma scaled by `k`,
and is clamped into sRGB by lowering chroma (`app/theme.py`). Lightness is fixed on purpose. The leaf body is
translucent and the label is light on dark, so the label contrast depends on the lightness of the body and
barely on its hue. If a theme moved lightness, a yellow theme would need its own label colour and a pale one
would break the shadow and the rim. With lightness fixed, `tests/test_theme.py` checks the label on the body
once for every preset and for the extreme custom colours (pure red, green, blue, yellow, white, black, grey).
Chroma is the only thing a clamp may take away, so a very vivid pick gives a calmer leaf, not a brighter one.

Forest is defined by today's RGB constants, not by `hud_palette("forest")` through a round trip. A round trip
moves a channel by one step here and there, and then Forest would no longer be the leaf the owner approved.
`FOREST` in `app/theme.py` is those constants, `hud_palette("forest")` returns it, and a test pins the
sixteen values. The change that added themes also rendered 48 Forest cells before and after (states, styles,
a card, 1x and 2x) and found them byte-identical. `WARN`, `DANGER`, `INK` and `MOON` mean
notice, error, text and AI; they stay the same in every theme. The painter takes every colour from
`HudStyle.palette`, and the style is part of the body cache key, so a theme
change never shows a stale layer. The page repeats the maths in JavaScript because the setup page has no way to
call Python while you choose; the parity tests read both sources, and a one-off run of the page's maths in Node
against `app/theme.py` on 1000 random colours found no difference.

**The F7 words are on the leaf (December).** They used to sit in a card above it. That is two surfaces for one thing:
the eye jumps between the words and the voice, and the card had its own look, shadow and fade to keep equal. Now the
words stand where the label stands. Three rules make them readable while they arrive: the leaf is long at once (it does not
grow with every word), the newest line never moves (a second line makes the leaf taller upward), and a word is written from
left to right instead of being switched on. Rejected: a ticker in one line (the text runs away while you read it), and a
leaf as long as its text (its end, and so its centre, moves with every word).

**The F7 words are never shortened (December).** The painter used to cut a line that was too wide and to put "…" at its start.
Two places measured the same line: the wrap added up words in whole pixels, and the painter measured the text. When they
disagreed by a pixel, the line lost its first letters. Now nothing shortens. `caption_words` cuts the text into words that
all fit a line, and the painter draws the lines it gets. The words come from Unicode's rules for a line break
(`QTextBoundaryFinder`), not from `split()`. A text without spaces used to be one word: it went blank at every update and never
got a second line.

**A line is measured as it is drawn (December).** The wrap still added up the words, now in exact widths, and Hindi lines ran
into the rim of the leaf. Between two Hindi words Qt takes the space of the font that has the letters (4.3 px); a space alone
comes from the brand font (2.9 px). So the sum is up to 15 px short. To add up each word with its space is still wrong by up to
6 px at a bracket or a full stop. `wrap_words` therefore asks how wide the whole line is, and so does the page's `wrapWords`.
That is one measurement for each word, so a text is laid out once, when it changes, and a tick only cuts the lines: more words
at the end leave the lines before them as they are. With 1,500 words a tick went from 0.065 to 0.009 ms (median of 5 runs each).

**What makes a voice look alive (December).** The first water had forty large drops and read as balls; 280 small ones read
as water. When motion must look continuous, make the parts smaller, not the movement larger. The faults on the way, because
each one looks like a tuning problem and is not:

- **The pool never came to rest.** The floor pushed a drop straight up out of a slope, which lifts it for free: energy from
  nothing, at every step. A wall has to push at a right angle.
- **A drop shot through a still pool.** Pressure moved it so far in one step that it jumped over its neighbour into the next
  crowd, which pushed again. So pressure moves a drop by 0.5 px at once at the most (`HOP`).
- **Drops left through the round end.** A wall above and below every column does not close a leaf at its ends. A vessel also
  knows, for every height, where it begins and ends (`near`, `far`).
- **The drops lay in neat rows** along the floor, like beads. Each one now keeps its own distance from the wall (`UNEVEN`).
- **A frame waited for a thread.** The soft body was one small matrix product. The library started threads for it, and on a
  busy computer the frame waited for them. Sums and small blurs do the same work without a thread.
- **A ring of Ripple was invisible on a 1x screen.** A dot there is one pixel and cannot grow, so the light alone has to
  make the ring.
- **The check of Done stood in the gap** of the Split shape, on whatever is behind the HUD. The stem now stands on the body
  of the text, so a result has the same dark ground on every screen.

**The page draws the same leaf, and a test proves it.** The Setup page cannot call Python while the user chooses, so
`const HUD` in `assets/setup_template.html` is a port of the outlines and the voices. Reading both sources and comparing
constants proved nothing about what they do, so `tests/test_leaf_preview_parity.py` runs the page's code in Node, plays the
same speech through both sides and compares what they would draw, to a millionth of a pixel. Water is chaotic: a
difference of one rounding grows until the two pools have nothing in common but their look. So it is compared while it falls
and for some steps from the middle of a word, where both agree to about a billionth of a pixel. For that, both sides use
64-bit numbers.

**The drawing is compared as a picture (December).** Equal numbers can still be drawn in another way: a review made the Soft edge
too strong, the shade too dark and the stem disappear, and no test failed. So `tests/test_leaf_preview_picture.py` lets Qt play
every call that the page makes on its canvas, and compares the picture with the HUD's own, at 51 moments: every voice, shape,
texture and edge, three device ratios, the entry, the exit and the F7 words.

- **Two limits.** Inside the leaf 99.9 % of the pixels are within 5 of 255 (measured: 3.5). At the edge and around it every pixel is within 15
  (measured: 12), because there the HUD makes its shadow in a cheaper way. One limit for both would have to be the larger one, and
  then faint things inside could change unseen.
- **The grain is compared alone.** Its phase differs by design, so both sides lay a flat tile over the leaf.
- It was tried with 59 faults in the page's drawing, one at a time. It finds all of them.
- **The page asks the browser only how wide a text is.** To put an F7 line in the middle of its row, the page measured a drawn
  capital letter, and the HUD took its height from the font. On macOS both are 10.8 px. Where letters are fitted to whole pixels
  the drawn one is 11 px high, and at one of the 51 moments the page's line stood a pixel lower. The Linux and Windows jobs found
  it. Now the base line is one number on both sides (`CAPTION_BASE`), and the stand-in browser of the tests knows no heights.

**What the HUD costs (December).** The owner asked that the animation never becomes a burden. The answers:

- **A ceiling on what the frames take.** The widget measures what its own frames cost (`_Pace`): the tick and the paint.
  When they would take more than a share of one core at 60 frames a second (a fifth until v1.17.0, now a third), it paints 45,
  30, 20, then 10 a second. A faster pace must fit with 10 % to spare, or it would change all the time. Rejected: a setting for it
  (nobody knows what to choose), and a fixed 30 frames a second (a good computer pays for a slow one).
- **Coarser, never slower.** Everything moves by seconds. The longest step was 50 ms once, whatever the pace, so on a slow
  computer, where every wait ended a little late, the water moved in slow motion. Now the longest step is 1.5 times the wait.
  Water works out its small steps for all of that time, so one frame costs 1.8 ms at 60 a second and 4.0 ms at 10. Rejected:
  fewer solver steps on a slow computer, which is slow motion again.
- **Cheaper work where it was wasted.** Each solver step compared all 78,400 pairs of drops. In order along the leaf, a drop has
  to look at the next few dozen only (`_near_pairs`). Weight and voice now act once per frame, and only the pressure is
  solved twice. Solving that once, too, would save another third, but then a still pool trembles: a drop's speed changed by
  0.24 px per frame in silence instead of 0.01.

Measured on an M5 Ultra that was busy with other jobs: the whole process, in per cent of one core, median and range of 5 runs,
the old release and each voice in turns, offscreen, device ratio 1. Hidden, all of them take 0.0.

| | opens (0.7 s) | listens | works | done |
|---|---|---|---|---|
| v1.14.0, bars | 10.2 (8.6 to 10.9) | 4.1 (3.4 to 4.6) | 5.3 (4.7 to 5.4) | 4.6 (4.0 to 5.4) |
| Water | 17.6 (8.0 to 19.5) | 10.9 (5.2 to 11.9) | 7.7 (5.8 to 12.9), see below | 4.9 (1.9 to 5.9) |
| Fire | 13.9 (7.4 to 15.1) | 7.9 (2.6 to 8.9) | 9.3 (3.1 to 12.4) | 5.6 (1.9 to 6.2) |
| Silk | 12.5 (4.3 to 14.2) | 6.4 (2.2 to 6.5) | 7.7 (2.7 to 8.0) | 4.9 (1.8 to 5.2) |
| Ripple | 11.6 (6.1 to 12.1) | 5.6 (2.8 to 6.4) | 6.7 (3.6 to 7.4) | 5.1 (2.6 to 5.3) |
| Reach | 10.8 (5.8 to 11.7) | 4.2 (4.1 to 4.5) | 5.5 (5.3 to 5.9) | 5.1 (4.9 to 5.2) |

- In three of the five runs other jobs held the frames up, and while Water worked its pace went down to 30 or 20 frames a second.
  At 60 it takes 12.3 to 12.9.
- `F7` (3 runs): v1.14.0 takes 6.1 while it listens and 8.2 while it works. Reach takes 5.0 and 10.1, Water 11.3 and 17.9.
  The light that runs over two rows of words is the difference.
- On the real screen (60 Hz, 5 runs in turns): the pill takes 7.7 (7.2 to 7.8) in v1.14.0 and 14.5 (12.9 to 14.7) with Water. The
  window server takes 4.1 without a pill, 14.4 with the old one and 14.5 with Water. The graphics chip stood at 0 % in all runs.
- What limits it is Python, numpy and Qt's painter on one core. A frame of Water is 0.53 ms of solver (0.94 before) and 0.65 ms
  of drawing.
- How slow may a computer be? At 10 frames a second Water takes 4.0 % of a core here (median of 3 runs), so it stays under the
  ceiling on a computer that is five times slower than this one. Fire, Silk, Ripple and Reach do so on one that is more than
  ten times slower.

**What the preview costs (December).** The page's rule was the HUD's rule: it timed its own script. The review forced a slow
computer on it and found the ceiling broken, because a browser does far more for a canvas than the script says: it uploads
it, puts the page together and hands it to the screen. Measured in Chrome on the same computer, with the graphics chip, at
device ratio 2 and 60 pictures a second, all processes of the browser together, in per cent of one core: nothing moves 0.7, the loop runs and
draws nothing 3.0, one box is drawn 8.7, Reach 13.6, Water 27.6. Over 24 cases (voice, size, ratio) the whole is 13 times the
script that draws the leaf plus twice the script that moves and draws its voice, within 10 %. So:

- **It counts what the browser does** (`leafVoice`, `LEAF.spent`), and waits three times as long between two pictures: a third
  of one core, 60 pictures a second down to 10. Rejected: a timer in place of `requestAnimationFrame` between pictures that
  are far apart (no gain measured).
- **Drops are cheaper to draw.** The page wrote each pixel of the voice's box for every picture. Now it writes the ones that a
  drop touches, into a canvas that keeps its size. With Water the largest preview took 32.8 (31.7 to 33.1) and takes 22.1
  now (10.8 to 22.9), 5 runs each, in turns. The pictures are the same.
- **It rests when nobody looks.** A leaf that is scrolled out of the window stands still: 0 pictures, 0.7 % for the whole
  browser. A minute after the last pointer, key or scroll it stops at the next loud word.
  Home's leaf shows what Odicto does: it moves for 3 s after a change, and longer only while Odicto is busy and somebody is at
  the page. A change draws only that leaf again, so a day of dictation does not keep the preview awake. Rejected: `content-visibility` and
  its event, which needs a second way for older browsers.

### 3.6 Consolidating the `apply_window_exstyles` no-ops — rejected

Two identical 3-line no-ops in `linux.py` and `macos.py`. But `indicator.py` does
`from platforms import apply_window_exstyles`; moving the no-op to `base.py` would stop the
backends re-exporting it and break that import. **Two lines saved, an ImportError risked.**

### 3.7 Shrinking the test suite — rejected

`test_units.py` is 3,749 lines, ~29% of the repo. Consolidating its setup would cut hundreds of
lines. It was left untouched, because it is the equivalence oracle: shrinking the thing that
proves equivalence, at the same time as the code it guards, is circular.

### 3.8 Adding `__all__` to `platforms/_keyboard.py` — rejected

`_keyboard.py` is a star-import *source* for `windows.py` and `linux.py`. Giving it `__all__`
silently changes what they re-export — and a mistake there breaks **Linux only, at runtime**.

---

## 4. Patterns worth keeping

### 4.1 Data over code, when the rows are uniform

`effective_llm_model` was 39 lines of the same ladder four times. It is now a table plus one
helper:

```python
_MODEL_ATTR = {"ollama": "OLLAMA_MODEL", "openrouter": "OPENROUTER_MODEL",
               "meta": "META_MODEL", "gemini": "GEMINI_MODEL"}

@classmethod
def _provider_override(cls, attr_map: dict, require_nonblank: bool = False) -> str:
    attr = attr_map.get(cls.LLM_PROVIDER)
    if not attr or not cls._explicit(attr, (attr,)):
        return ""
    value = getattr(cls, attr)
    if require_nonblank and not value.strip():
        return ""
    return value if value else ""
```

Three things made this safe:

1. it still reads `getattr(cls, attr)` and still calls `cls._explicit(attr, (attr,))`, so
   `patch.object(Config, ...)` keeps working;
2. the *guard* uses `.strip()` while the *returned value* does not — a detail worth preserving
   exactly, and the kind of thing a "tidy-up" destroys;
3. tables were only introduced where the rows were **uniform**. Where they were not
   (`_handle_test`, `effective_max_output_tokens`), the repetition stayed.

### 4.2 Shared skeleton plus an injected primitive

The two platform backends duplicate a lock-file skeleton and a process-kill skeleton. The safe
form is not "move the body to `base.py`", it is **"move the body, and pass the platform-specific
callables in at call time"**:

```python
base._kill_others(pid_file, enumerate_odicto_pids, kill_process_tree)
```

Why call-time matters: two tests do

```python
with patch.object(platforms._posix, "kill_process_tree") as mock_tree:
    ...
mock_tree.assert_called_once_with(333)
```

If the shared skeleton resolved `kill_process_tree` in `base`'s namespace, those patches become
no-ops and the tests pass while testing nothing. **Import-time capture silently defeats mocks.**

### 4.3 Preserve differences inside a de-duplication

The Windows orphan sweep keeps an **8-second `tasklist` poll** that POSIX does not have, because
that poll is what stops a new instance booting while the old one still holds the keyboard hook —
the double-hook hazard. It sleeps 0.45 s where POSIX sleeps 0.15 s. Both differences survived the
de-duplication, and both are now documented. **A de-duplication that erases a deliberate
difference is not a refactor, it is a regression.**

### 4.4 Move generated artifacts out of the language that generates them

`setup_web.py` built a 1,570-line HTML page as a Python f-string, which meant every CSS/JS brace
had to be written `{{`/`}}`. That doubling is precisely what produced the bug documented in
`test_setup_web_page_js_parses`:

> a Python f-string escape bug once emitted a raw newline inside a string literal, breaking the
> whole script

Moving the markup into `setup_template.html` removes the hazard *class*. Python no longer
contains the HTML; the HTML is editable with HTML tooling; and the token contract is explicit.

### 4.5 Extract generated text with an AST, not by hand

The template had to move without changing one byte. Hand-copying the f-string and "un-escaping
it" is where this goes wrong: the source contains `'Custom\\u2026'`, whose *rendered* bytes are
`\u2026`, and `".\\setup.bat"`, whose rendered bytes are `.\setup.bat`. Miss one and the page
changes.

Instead: `ast.parse` the module, find the `page = <JoinedStr>` assignment, and write each
`ast.Constant` **verbatim** — the parser has already applied Python's escape rules *and* converted
`{{`→`{`. Each `ast.FormattedValue` became a `__TOKEN__`, and the token→expression map was emitted
straight from the AST, so **no expression was ever retyped**.

Payoffs, all in one run: escapes correct, braces correct, 53 tokens from 53 sites correct, and
14 golden page hashes **byte-identical on the first attempt**.

Three details that mattered:

- **Select the node by target name.** A first version collected the first `JoinedStr` in `_page()`
  — which is the unrelated `server_status` f-string.
- **Assert what you assume.** The script asserts `format_spec is None` and *handles* `!r`/`!s`
  rather than assuming their absence. The assertion fired during development.
- **Never retype an expression.** The mapping was pasted from the AST, not transcribed.

### 4.6 Hash, don't fixture, when the artifact is huge

The equivalence oracle pins the setup page with **SHA-256 per environment state**. Committing a
1,564-line HTML fixture per state would have dwarfed the savings this refactor was chasing. On
mismatch the page is written to disk and the diff command is printed, so diagnosis is still easy.

---

## 5. How the change was proved (and how the proof was itself tested)

Four layers, cheapest first:

1. **`test_units.py` — 150 tests, untouched.** Its SHA-256 is asserted by the gate, so no phase
   could quietly "fix" a test to pass.
2. **`test_equivalence.py` — an independent oracle**, 466 lines. It pins the setup page by hash
   across 14 environment states, the cascade resolvers for every provider, and the pure helpers.
   It imports **only `setup_web` and `config`** — never `main`, which writes to the log at import.
3. **A clean-environment run.** The suite is run once with `.env` and `prompt.txt` moved outside
   the repo. This exists because the local `.env` and CI disagree; several bugs of this class pass
   locally and fail in CI.
4. **A mutation test of the oracle.** An oracle nobody has seen fail is worthless, so two
   deliberate breaks were introduced:
   - changing `<html lang="en">` → **all 14 page hashes failed**, with a dump path for diagnosis;
   - adding a backend `__all__` that omitted `KEY_DOWN` → the export guard failed, **and** two
     unrelated tests errored because `platforms.send_text` had vanished.

   That second result is the whole justification for the guard: the mutation did not merely fail an
   assertion, it broke a real interface — and it would have broken it **only in production**,
   because `KEY_DOWN` is read inside hotkey handlers that never run under test.

### 5.1 A machine-dependent golden, caught in the act

The first oracle capture produced `eff_openrouter = [..., "high"]`. The second produced
`"none"` — same code, same run command. The cause: `OPENROUTER_REASONING_EFFORT` is **not** in
`_IMPORT_SNAPSHOT`, so `patch.object(Config, ...)` alone does not make it "explicit"; the first
capture had picked up the value from the developer's own `.env`. That golden would have passed
here and failed on CI.

The fix was to pin `config._PRESENT_AT_IMPORT` to a fixed frozenset in the oracle. **If a golden
can depend on ambient environment, it is not a golden.**

### 5.2 A latent defect found while gating

The clean-environment gate hung once at 180 s, then passed twice, then hung again. The cause is
**pre-existing**, not introduced here: the suite prints `Ran 150 tests / OK`, then the interpreter
can stall at shutdown with

```
Exception ignored in: <function BaseEventLoop.__del__>
AttributeError: 'ProactorEventLoop' object has no attribute '_ssock_'
```

`transcriber.GeminiLiveSession` manages an asyncio proactor loop; whether the finalizer blows up
depends on GC timing. **It is not fixed here** — the live path has no test coverage and cannot be
exercised without a real Gemini session, so changing it would be unverifiable. What was fixed is
the *gate*: python now runs in a child job with a timeout, streaming to a file, and verdicts are
output-based, so a shutdown linger is a warning while a genuine hang (which never prints `OK`)
still fails. A self-healing step restores a stashed `.env` at start-up, so a killed run cannot
strand your configuration.

---

## 6. What is left, and why it was left

| Item | Why it is not done | Risk if done blind |
|---|---|---|
| **Phase 2a — platform de-duplication** (~120–150 lines) | it is the largest single saving, but `platforms/macos.py` and `platforms/linux.py` **cannot be imported on this Windows machine**, and the POSIX branches of the tests never execute locally. The only real gate is the 3-OS CI job, which requires a push. | a silent macOS/Linux regression that passes every local gate |
| **Phase 4 — declared `__all__`** (~60–90 lines *added*) | it changes no behaviour and costs lines; the value is a declared interface. The `ast`-scan guard for it is already written and passing, so it can be added later with a safety net. | low |
| **Unified `providers/` layer** | the largest structural simplification available — one table-driven provider registry across `refiner`, `transcriber`, `config`, `setup_web`. Declined as scope. | medium |
| **`test_units.py` consolidation** | it is the oracle. | circular |

**Phase 2a is the one that needs your decision.** It is the biggest remaining code reduction and
the least verifiable thing in the repo. Verifying it means pushing the branch and reading the
macOS/Linux CI results.

---

## 7. How to evaluate a refactor plan — the checklist this exercise produced

Derived from what the adversarial reviews actually caught. Apply in order; each item killed a real
defect here.

**Numbers**
1. Does the plan **net** unrelated budgets together? (It mixed documentation lines into a
   production-code delta, and the figure did not reconcile.)
2. Is every deletion justified by **pasted grep evidence**, or by an assertion that it is dead?
   (A function whose docstring claimed "used by tests" had zero references. The docstring was
   wrong; the grep was right.)
3. Are line references treated as **hints**? Re-read every region before editing it. Three ranges
   in this plan were wrong, and two would have deleted working code — one would have frozen an
   animation with no test coverage.

**Coupling**
4. Did you grep the **tests** for the symbols you plan to move? `patch.object(module, "NAME")` and
   `from module import name` are coupling, not decoration.
5. Does anything read the **environment at import**? An import-time snapshot makes behaviour depend
   on the machine, and produces tests that pass locally and fail in CI.
6. Are there **two environments** in play (developer machine vs CI)? If so, one gate must run in
   the cleaner one.

**Verification**
7. Is the equivalence argument **durable**? A scratchpad golden is not a proof. Commit it.
8. Has the oracle been **seen to fail**? Mutation-test it. An oracle that cannot fail is decoration.
9. Does any gate **silently skip**? Here, the JavaScript syntax check self-skips when `node` is
   missing, so a bare `OK` was not a sufficient gate — the skip count had to be asserted.
10. Which changes have **no gate at all**? (HUD painting, lock acquire/release, the terminal-typing
    cap.) Either add a minimal gate or declare them out of scope — do not silently refactor them
    and call the result "proved".

**Judgement**
11. For each "duplicate": is the difference a **parameter or a condition**? If a condition, they
    are different behaviours.
12. Is the plan's **modularity ceiling** stated? (No package moves, because tests import by
    top-level module name.) An unstated ceiling becomes an invisible constraint later.
13. Does the plan say what it will **not** do, and does it say **why**? The rejected seams in §3
    are more valuable than the accepted ones.

---

## 8. If you want to continue

1. Push `feature/consolidation` and read the macOS/Linux CI result — that alone validates the
   existing work on platforms this machine cannot exercise.
2. Then attempt Phase 2a with that CI gate in place: share the lock-file scaffolding and the
   `_kill_others` prologue, passing platform callables as call-time arguments, and keeping the
   Windows epilogue intact.
3. Consider a `providers/` registry if the if/elif ladders in four modules start drifting.
4. Run `.\tools\verify.ps1` after every change. It is the whole safety net in one command.

## September 30 reliability build

The adversarial review changed the F7 contract: previews live in the HUD, followed by
one final insertion. The app remains PROCESSING until that insertion completes. This
removes the long-lived caret worker, speculative backspaces, clipboard restoration and
two cleanup branches; delayed callbacks carry a capture epoch and cannot edit a later
session. Listener removal compares bound callbacks by equality, and the five-second
audio ring counts frames in a deque rather than comparing sample counts with bytes.

Direct Groq chat reuses the saved speech key but has its own model. Optional transcript
polish reuses existing provider transports with a fixed prompt and separate model
override. It waits at most two seconds, allows one outstanding request, and cannot
change assistant memory or deliver a late result. Raw text remains available on failure.
Gemini Smart already edits its transcript and skips the extra call. Screenshot context
is explicit and its Qt access runs on the GUI thread. The Windows INPUT union now
matches the native ABI; partial injection raises instead of replaying the entire text.
WM_COPY is bounded to 100ms. Auto Whisper probes CUDA once (at most two seconds), uses
CPU if unavailable, and always uses CPU on macOS; explicit CUDA waits briefly and fails
without loading an unready native driver. Capture is validated at 16kHz.

Historical unit-test checkpoints were intentionally updated for these changed contracts;
three tests were removed with the deleted caret editor and unused context helper. The independent reliability
suite covers the races, failures, SDK image schema and polish isolation. The setup page
goldens were regenerated for Groq and the new controls; config/platform goldens remain
unchanged. No language rewrite was needed: inference runs in native libraries, and the
reliability costs came from orchestration and resource policy.

The HUD follow-up reproduced stale F7 captions when a later ordinary or AI capture
entered PROCESSING. Clear capture-owned preview and committed text at ordinary capture
start and on every pipeline exit. Keep current F7 captions visible until finalization ends.

## F7 stop wait (November)

**The rule.** After the second F7 tap, `GeminiLiveSession` returns at the first
non-empty `input_transcription` that arrives after `activity_end`, or at the 2.5 s limit.
That final is the authoritative text. The assumption behind it: the service answers
`activity_end` with the whole utterance in one final.

**Measured on the real service** (`gemini-3.5-transcribe-live`, SMART mode, 9 runs of 13 s,
108 s and 123 s of synthetic speech):

- No final arrives while the user speaks. After `activity_end`, three messages arrive in
  the same millisecond: one `input_transcription` with the whole text, `generation_complete`,
  and a `voice_activity` message of type `ACTIVITY_END` with the audio end offset.
- The final arrives 0.4 s after stop for 13 s of speech and 1.1 s for 123 s. Stop took
  2.6 s before this change (waiting for a `turn_complete` that never comes).
- `Transcription.finished` is never set, and `turn_complete` never arrives.
- Leaving out `audio_stream_end` changed nothing in 4 runs. The SDK says to send it only
  with automatic activity detection; Odicto uses manual activity detection and still sends
  it, because a hash-frozen test pins it and no difference was measured. Open item.

**What does not mark completion.** `generation_complete` and `turn_complete` belong to the
model turn. The SDK says the input transcription has no order relative to the model turn,
and `receive()` ends at each turn end, so the receiver listens again until the final comes.

**Rejected, after three review rounds.** A quiet period after `generation_complete`, and a
check that the final holds 80 % of the preview's words. Both guess at a completion that no
message proves, so a reviewer could always build a valid message order that beat them. The
word check is also wrong for SMART mode, which rewrites text: a 123 s run gave 260 final
words for a 300-word preview, and repeated sentences collapsed from 1535 characters to 192.
Do not ask a review to prove that no word is lost; no message the service sends can show
it. Review against the rule above.

**Residual risk.** If the service ever splits one utterance into several finals, text after
the first would be lost. The committed code before this change had the same exposure at its
2.5 s limit. Transcribing the full recording after every F7 removes the risk at the cost of a
batch call on every stop.

## October review: decision record

- **The gap rule was reversed.** An overflow or callback gap used to discard the capture.
  The invariant "dictation never fails" outranks the risk of one bad segment, so the audio is
  now kept, processed, and flagged. The user sees "Mic gap · check text" in the HUD and can
  judge the text. Only a dead stream with no audio errors.
- **Clipboard restore is synchronous and guarded.** An immediate restore can run before the
  target app reads the paste, which pastes the old content, so the restore waits
  `PASTE_DELAY_SECONDS` and runs only if the clipboard still holds Odicto's payload. A deferred
  (background) restore was built first and rejected: three review rounds each found races in its
  pending-restore state (a retry adopting a user copy, a probe settling a newer paste early, a
  lost original on a second failure). Holding `_CLIPBOARD_LOCK` through the wait removes that
  state. The pill shows "Done" when the paste key is sent (`paste_text`'s delivery callback),
  but the clipboard wait still blocks the next capture, AI probe or paste for up to the delay. A restore that still fails after ~2 s of retries is dropped with
  a HUD notice; no state carries to the next paste. A carry-over record (retry the lost original
  before the next paste) was removed after three review rounds each found a fault in it (a stale
  original restored over a newer user copy, a fresh snapshot skipping the typing fallback).
- **Linux hotkeys without root stay unsupported.** No XGrabKey or evdev backend exists, and it
  cannot be tested on the development machine. The `keyboard` library needs euid 0; the `input`
  group is not enough. `odicto.py status` and the HUD report it.
- **Abandoned provider calls may keep running.** After a deadline or a cancel, the worker thread
  of a cloud call cannot be killed. It can finish in the background. Its result is dropped and
  is never pasted.

## Resting resource use (October)

Goal: Odicto costs as little CPU and memory as possible while it waits, with no change to
dictation behaviour. Every number below was measured on a Windows 11 laptop (i7-12650H,
16 threads, Python 3.11, PySide6, MME input at 16 kHz mono) with throw-away harnesses that
never bind a keyboard hook and never start `main.py`. CPU is process cycle counts divided
by a calibrated clock (`QueryProcessCycleTime`); the 15.6 ms tick of `GetProcessTimes` is too
coarse for sub-1 % loads. "Private" is Windows private bytes (committed memory); RSS is the
working set. A running install, sampled read-only for 30 s, showed 0.42 % of one core,
573 MB private, 37 MB working set and 30 threads while idle.

### What each part costs at rest

| Part | Idle CPU (% of one core) | Memory | Notes |
|---|---|---|---|
| Bare Python, sleeping | 0.001 | 18 MB RSS / 11 MB private | baseline |
| Capture stream (`AudioRecorder`, MME, 1024-frame blocks) | 0.58 | about 1 MB | 15.6 callbacks per second |
| ...of which the callback body | 0.013 | | 8 µs per call (`_callback`, called directly) |
| ...of which PortAudio and the Python-to-C hand-off | about 0.57 | | a no-op callback costs the same: 0.8 at 1024 frames, 0.47 at 4096, WASAPI 0.95 (single runs, about ±0.2) |
| Heartbeat thread (2 s) | 0.13 | negligible | 2.7 ms per beat: snapshot, JSON, write, replace |
| HUD hidden (tick stopped), offscreen or real platform | 0.015 | see the PySide6 row | tray included |
| HUD pill shown, offscreen | 6.7 to 8.4 | | 60 FPS repaint; a standing error pill did this forever |
| `import numpy`, default OpenBLAS | | +18 MB RSS / **+496 MB private**, +15 threads | one memory pool per CPU thread |
| `import numpy`, `OPENBLAS_NUM_THREADS=1` | | +18 MB RSS / +13 MB private, +0 threads | |
| PySide6 (QtWidgets, QtGui) | | 0.18 s, +14 MB RSS / +7 MB private | |
| `openai` | | 1.2 to 1.4 s, +31 MB RSS / +28 MB private | |
| `google.genai` (with types) | | 1.3 to 1.6 s, +40 MB RSS / +36 MB private | |
| `httpx` / `requests` / `pydantic` | | 0.25 / 0.37 / 0.13 s, +11 / +13 / +5 MB RSS | |
| `faster_whisper` + `ctranslate2` (after numpy) | | 0.4 s, +19 MB RSS / +20 MB private | |
| Whisper `tiny.en` CPU int8, loaded | within noise | 1.4 s warm (3.9 s cold disk), +100 MB RSS / **+741 MB private** | commit is the same at 1, 4 or 8 `cpu_threads` |
| `soundfile`, `keyboard`, `python-dotenv`, `sounddevice` | | each under 0.4 s and 8 MB RSS | |

Whole process, built like `DictationApp._init_attempt` (recorder, speech engine, refiner,
HUD hidden, heartbeat), 45 s idle window, offscreen Qt:

| Configuration | Private MB before / after | RSS MB before / after | Threads before / after | Idle CPU % before / after |
|---|---|---|---|---|
| Whisper speech, no AI | 1277 / 796 | 179 / 179 | 38 / 24 | 1.08 / 0.70 |
| Gemini speech, no AI | 551 / 69 | 100 / 101 | 28 / 13 | 0.87 / 0.79 |
| Groq speech and Groq AI | 547 / 66 | 98 / 97 | 28 / 13 | 0.87 / 0.80 |
| Persistent "Mic unavailable" pill (HUD alone) | 27 / 28 | 49 / 49 | 11 / 13 | **6.7 / 0.5** |

The CPU differences between the first three rows are within the run-to-run noise
(about ±0.15); the memory and thread differences are not.

### What changed, and why

- **`OPENBLAS_NUM_THREADS=1` before numpy loads** (`app/main.py`, `setdefault`, so an explicit
  value still wins). numpy's bundled OpenBLAS creates one worker and one large memory pool per
  CPU thread at import: about 480 MB of committed memory and 15 idle threads. Odicto does no
  large matrix work. Whisper decodes in ctranslate2, which has its own pool and is not
  affected. Checked: decode of 5 / 30 / 60 s of audio took 0.33 / 0.35 / 0.69 s with the
  default and 0.33 / 0.36 / 0.70 s with one thread. Whisper features differ by at most one
  float32 step (1.2e-7 on values near 1.0) because a threaded dot product sums in a different
  order; that is far below the int8 model's own rounding. Effect: 480 MB less commit and 15
  fewer threads, at no cost in speed. It does not change the working set (RSS), only the
  commit charge, which is the figure that task managers report as "committed" or "private".
- **A finished, unchanging HUD pill repaints at 4 FPS instead of 60** (`app/indicator.py`).
  A standing "Mic unavailable" or "Hotkeys failed" pill (`init_error` has no auto-hide) kept
  the 16 ms paint timer running forever for 6.7 % of a core. When the check or cross has
  finished fading in, nothing is resizing and no clock drives the glyph, every frame is
  pixel-identical, so the interval becomes 250 ms. Any app notification (`_sync_from_app`)
  or state change (`_sync_tick`) puts it back to 16 ms. Recording, processing and the
  entrance and exit animations are never slowed. A test compares a grab before and after
  forty skipped frames.
- **Tray icon is the Odicto logo.** `logo_icon()` loads `assets/odicto-icon.svg`, then
  `assets/odicto-icon-256.png`, from `paths.ROOT` (never the working directory). A file counts
  only if it renders, so a missing Qt SVG plugin or a damaged file moves to the next one. If
  neither loads, the old plain green square is still used so the tray never loses its icon.
  The app does not set a window icon (the HUD is a tool window with no taskbar entry), so
  there was nothing else to change.
- **`Odicto <version>` is logged** beside `Code version: git <rev>` at start.

### Already in place, now pinned by tests

- Provider SDKs load only when configured. After `import main` no SDK, no Qt and no Whisper
  is loaded. Cloud speech does not import `faster_whisper`; Gemini speech imports only
  `google.genai`; an OpenAI-compatible chat provider imports only `openai`. A configured
  provider still loads at startup, so first-use latency is unchanged.
- The HUD's paint timer already stops once the pill has left (hidden: 0.015 % of a core).

### Left as it is, and why

- **Capture block size (1024 frames).** A 4096-frame block saves about 0.4 % of a core, but
  `stop()` cannot see audio still inside the driver block, so a larger block clips up to
  256 ms (now 64 ms) off the end of the last word. The persistent stream and its 0.4 s
  pre-roll are what protect the first word; the block size protects the last.
- **Heartbeat interval (2 s).** `odicto.py wait-ready` requires
  `callback_age_s + heartbeat age < 3`, so the interval cannot grow without a change in
  `app/odicto.py`. The beat costs 0.13 % of a core. Not applied.
- **WASAPI instead of MME** costs the same (0.95 % against 0.86 %) and changes how device
  endpoints behave; the reconnect and recovery paths were exercised on the current host API
  only. Not applied.
- **The HUD at 60 FPS while it is genuinely animating** (recording, thinking). That is the
  design; it lasts seconds.
- **`soundfile`** is only needed for the debug WAV, but `test_units` patches `recorder.sf`, so
  the module-level import stays (1.4 MB).
- **`psutil`** (+6 MB RSS) is imported by the platform layer on Windows.
- **The 2.7 % idle figure** from an earlier sample could not be reproduced: the harness
  parts above add up to 0.7 to 1.1 %, and a read-only sample of the running install showed
  0.42 %. Typing system-wide through the keyboard hook, or a dictation in progress, would
  explain a higher short sample.

### Applied (owner decision, 12 Oct): the backup Whisper is released after 10 idle minutes

At this commit Whisper is already loaded lazily when a cloud engine is active:
`CloudTranscriber` and `GeminiTranscriber` build `WhisperTranscriber` only inside
`local_fallback`, so a Gemini, Groq or OpenRouter install pays nothing for it until the first
failure. Measured cost of that first failure, warm disk: import `faster_whisper` 0.3 to 0.5 s,
model load 1.4 s, then a 5 s clip decodes in 0.33 s: about 2.2 s in all. On a cold disk the
load took 3.9 s (about 5 s in all). Both fit inside the 20 s `STT_DEADLINE_SECONDS` that
the local retry gets. It adds +100 MB RSS and **+741 MB private**, and the model then stays resident until the
process exits (a process that has also decoded a clip holds 1.46 GB private before the BLAS
limit and 0.98 GB after it).

The proposal was to release the fallback model after a long idle period, so a rare cloud
failure does not leave 741 MB committed for the rest of the day. The owner chose 10 minutes.
The price is one more 1 to 5 s load on the next failure (0.9 to 2.0 s measured warm with
tiny.en on the i7-12650H, about 5 s on a cold disk). Pre-loading Whisper at startup for a
cloud install would be the opposite trade: +741 MB for a 2 s gain on a rare failure.

How it works (`_LocalWhisperFallback` in `app/transcriber.py`): each backup use restarts a
daemon `threading.Timer` (`WHISPER_FALLBACK_IDLE_SECONDS = 600`). The timer drops the model
only when no backup decode runs and no newer use has restarted it (a generation number), then
runs `gc.collect()`. The next failure loads the model again. Primary and live-only
Whisper use separate objects.

**MKL keeps memory per released model.** The first version released the model but kept
about 124 MB per load-and-release cycle: committed memory after each release went 262, 386,
511 MB (tiny.en, CPU int8). A load-only cycle did not grow (69, 66, 67, 68 MB); a decode did.
The cause is the fast memory manager of the MKL inside ctranslate2: with
`MKL_DISABLE_FAST_MM=1` the same decode cycles stay flat (104, 106, 104, 108 MB). Turning it
off costs decode speed (5 s clip, two runs each: 0.29 s with the cache, 0.36 to 0.37 s
without), so it is not set process-wide. `_backup_only_mkl_settings` sets it only for a
backup load, only when neither the dictation nor the live engine is Whisper, and only before
ctranslate2 loads (MKL reads it once); a value already in the environment wins. Measured
through the real `local_fallback` path with a cloud engine: 819 to 822 MB loaded, 104 to
108 MB after each of three releases.

Children inherit the environment: the tray's setup page, and the Odicto that its Save
starts. So the value goes with a marker, `ODICTO_SET_MKL_DISABLE_FAST_MM=1`, and the top of
`app/main.py` removes a marked value before anything can load ctranslate2. Without that, a
switch from a cloud engine to Whisper through Save would start a primary Whisper with the
cache off (about 70 ms slower per 5 s clip). A value the user set has no marker and stays.

### Idle release for the Windows primary Whisper model

Windows primary tiny and base Whisper models on CPU load at startup to confirm
the installation. Ten minutes after their last use, the runtime monitor releases
the model when dictation is idle. On the next capture, Odicto starts reloading it
while the user speaks. A decode that arrives first loads it itself. A reload uses
cached files without contacting the model host, and can fetch the model again
if those files were removed. The same lock protects decoding, reload and release.
Garbage collection after release reclaims cycles left by repeated reloads.

Odicto disables the MKL buffer cache for this case before ctranslate2 loads, so
repeated releases can recover the native memory. It honors an explicit MKL
override and keeps the weights loaded if ctranslate2 was already imported with
unknown settings.

### By eye

Tray icon at 16, 24, 32, 48 and 64 px (graphite rounded square, jade mark) renders cleanly
offscreen. Check it once on the real taskbar (light and dark), and check that a standing
error pill looks the same as before.

## Private directory deny entries (November, agent decision under the owner's autonomy grant)

Real 1.2.1 migration failed because Python's mode 0o700 gives a protected list without the
account itself, so files that an elevated step wrote were unreadable at medium integrity.
`manager.private_directory` now creates new Windows folders atomically with an explicit
protected list (SYSTEM, Administrators, OWNER RIGHTS, token user), and adds the token user's
explicit grant to an existing folder.

Three review rounds (Terra Max) then asked the code to prove effective access by parsing deny
entries. Each round found a new gap: object and callback denies, CREATOR OWNER substitution on
inheritance, logon and deny-only token groups, and canonical order around inherited denies.
Rejected: modelling Windows access evaluation in SDDL text. It keeps growing and still cannot
see future children. Chosen: no proof claim. Odicto's own new folders hold no deny entries; on
an existing folder the grant is added in canonical order; a reader that is still denied
reports "access denied" with the folder to check. Revisit only if a real install shows a deny
entry on an Odicto folder; then use Windows `AccessCheck` on a probe file, not SDDL parsing.

## Managed owner log (November, v1.2.3 and v1.2.4)

The managed owner always appends to `data/dictation.log`, also when its stdout is a hidden
console (admin mode). Three review rounds found the same two fault classes again and again
(provider text in the log, and races on the shared log), so v1.2.4 changes the premises
instead of patching lines:

- **Provider strings never reach the log** with `LOG_TRANSCRIPTS=false`. Errors go through
  `http_clients.error_summary` (type, plus an HTTP status found on the error or the exceptions
  it was raised from). Meta response lines print only allow-listed status, item type, role and
  reason values and integer token counts. A new log line about a provider call must follow the
  same rule: never interpolate provider text or an exception message from a provider call.
- **Only the owner process attaches the managed log.** `odicto.cmd_managed_owner` sets an
  in-memory mark (`session_log.mark_managed_owner`) around running main. The launcher's
  environment variables alone are not enough, so no child, test runner or other process that
  inherits them can write to the real data-root log.
- **One lock for every write and the trim** (`session_log.LogLock`, sidecar
  `dictation.log.lock`). The instance-lock holder trims only while it holds that lock, and skips
  the trim if it cannot get it within 1 s. Writers wait at most 0.25 s, then only 20 ms per write
  for 30 s, so a stuck peer cannot stall a hotkey path. Known limit: a writer in that short-wait
  window may write unlocked; if the owner trims in the same milliseconds, that writer's line can
  be lost. Both conditions together need a peer that held the lock over 0.25 s.
- **Uncaught exceptions print frames and type names only** (`session_log.safe_traceback`,
  installed for the main thread and other threads when the log is attached), and Gemini Live
  retrieves every task exception itself, so asyncio never prints one verbatim. Source lines in a
  traceback are code, not data. OpenAI-compatible response lines print a known finish reason and
  integer token counts only. One exception: an uncaught `SystemExit` with a text message in the
  main thread skips `sys.excepthook`, and Python prints that text (in other threads a plain `SystemExit` is ignored). In the app process the only such exit is the setup page's
  "No free port" message, which holds no user text (the managed launcher's own text exits go
  to the launcher's stderr, not to this log); never pass provider or user text to
  `SystemExit` or `sys.exit`.
- **Two limits stay by decision.** A headless process (pythonw, or stdout at NUL) of an install
  logs to that install's log: that is the source install's contract, so an unmarked headless
  child that inherits the data root also writes there. `faulthandler` writes a fatal crash dump
  straight to the file, outside the lock (a dying process cannot take it); a second process that
  crashes during the owner's millisecond trim can lose its dump.
- **Open design question for the owner.** Four review rounds kept finding new free-text paths
  into the log. The rule above is enforced by review and tests, not by structure. A structured
  event log (fixed event names and numeric fields, no free text when `LOG_TRANSCRIPTS=false`)
  would make the rule structural; it is a larger change and needs the owner's decision.
- **A managed start that ends early writes one line**: failures in the startup guard and
  launch receipt, a closed launcher pipe, and an exception or nonzero exit from main. OS errors
  keep their message; other exception types are named only (`session_log.failure_text`).

## Microphone host buffers (November)

Date: 13 November 2026. Machine: the owner's, with a USB microphone on the MME host API, 16 kHz,
block 1024. Every figure below is a measurement on that one machine.

- **Field evidence.** The installed copy's log held 46 gap warnings in about 870 captures. Each
  `input overflow` came right after a capture started.
- **Probe under load.** Six-second runs with 4 threads that hold the GIL. `latency="low"` lost
  2.31 s and 0.25 s of audio (13 and 4 overflows). `latency=1.0` lost none. With no load, every
  setting delivered one block each 64 ms, so the deeper buffer adds no delay. With 8 threads every
  setting lost audio.
- **Probe at a random stop.** With 3 and 4 threads, delivered audio with `"low"` was 214 ms and
  1730 ms behind the stop (median), with 3 and 23 overflows. With `1.0` it was at most 59 ms
  behind (under one block) and had no overflow. So on this microphone and these loads the deeper
  buffer added no delay at the end of a capture, and no wait was added to `stop()`. `stop()` still
  does not drain audio that the callback has not delivered yet (unchanged): the claim rests on the
  callback staying near real time, which the probe showed here and nowhere else.
- **Decision.** Windows MME opens with 1.0 s of host buffers (`AudioRecorder.MME_LATENCY_SECONDS`).
  WASAPI, WDM-KS, macOS and Linux keep `"low"`: nobody measured them. A failed read of the device
  or host API keeps `"low"`. If the deep open raises (the open or the start), the same attempt
  closes that stream, then tries `"low"` once, so a driver that refuses the deep buffer still
  records. A close that fails still ends the attempt with no second open. One helper decides; the
  reconnect path uses it too.
- **Limit.** Heavy starvation still loses audio (8 threads lost it at every setting). The gap flag
  and "Mic gap · check text" still report it. The probe ran on one machine and one microphone.

## Speech keeps the spoken language (December)

- **Symptom.** With Groq speech, a dictation that mixed languages came back in one language. The
  owner reported Hindi turned into poor English.
- **Cause (measured 9 Dec, synthetic edge-tts clips).** Whisper decodes each request in one
  language, chosen from the start of the audio. Groq offers only Whisper models. A clip that
  started in English and switched to Hindi came back with the Hindi translated to English
  (`whisper-large-v3`) or dropped (`whisper-large-v3-turbo` with no prompt). An English, Hindi,
  Spanish clip came back fully in Spanish once. Single-language clips (Hindi, Hinglish, Tamil,
  Spanish) kept their language and script.
- **Fix.** With no language hint, `CloudTranscriber` cuts a Groq clip at pauses of 0.45 s or more
  (`app/speech_pieces.py`: frame energy, at most 4 pieces of 2.5 s or more; since v1.14.0 each piece
  also holds at least 2 s of voice, see "Words nobody said"). The quiet
  floor is the quietest 0.2 s window that holds no digital silence, so one short pause in a long,
  even clip still counts. Exact zeros inside the clip (a noise-gated microphone) are a pause; zeros
  at either edge (padding) never form a cut. It
  sends the whole clip and the pieces in parallel with `verbose_json`, which names the detected
  language. When every piece hears the whole clip's language, the whole clip's text is used, so
  a single-language dictation is unchanged. When a piece hears another language, the pieces are
  joined in order. Hindi and Urdu count as one language here since v1.14.0.
- **Rejected: pieces alone.** A cut at a comma pause adds a sentence break ("next week. Because").
  The whole clip keeps the best punctuation, so it stays the default answer.
- **Rejected: a fixed language or a multilingual prompt.** `language=hi` wrote Spanish in
  Devanagari. A mixed-script prompt helped English and Hindi and mangled Spanish.
- **Failures.** One rule for an answer without words: it is a miss, for a piece and for the whole
  clip, because every piece holds a voice (since v1.14.0; before, an empty whole clip meant no
  speech, and the words of the pieces were dropped). Pieces get one fixed
  grace period after the whole clip answers or fails: 1.5 s, never past `STT_DEADLINE_SECONDS`
  less 0.5 s (the stage deadline is never shorter). A piece that fails, is late, has no words or names
  no language leaves the whole clip's text, and the first piece that cannot be used ends the wait.
  The pieces stand in for a whole clip without text only when every piece has words inside the grace
  period; its failure still goes to provider health, so a rate limit keeps its cooldown. When both
  fail, the existing failover and local fallback run with their time intact. Rejected: passing the
  stage deadline into the transcriber; it touches the pipeline, failover and about 8 test files to
  close a gap only a Groq answer slower than about 19 s opens. The whole clip waits only on the
  HTTP timeouts, as the single request does, so the
  pipeline's longer deadline for long recordings still applies. Uploads run on daemon threads, so
  a slow one never holds the process at exit.
- **Cost.** A split clip costs 1 + pieces requests (up to 5). Groq's free tier allows 20 requests
  a minute and bills each request at least 10 s of audio. A split runs only while every Groq speech
  request of the last minute, plus the split, stays within 12 (`SPLIT_REQUEST_BUDGET`); otherwise
  the clip is one request and the log says so. Any split upload that hits a rate limit, the whole
  clip or a piece, even one that answers too late to be used, pauses splitting for its Retry-After
  (45 s without one); the whole clip's own result still feeds provider health.
  Clips under 5 s, clips with no clear pause, and clips with exactly one listed language
  (`GEMINI_TRANSCRIBE_LANGUAGE`) stay one request.
- **A small day (December, v1.17.2).** The budget above counts a minute, and Groq also counts a day. Measured on
  the owner's account: 100 requests a day for `whisper-large-v3`, spent by 21:42 after 22 raw dictations and an unknown
  number of other requests. Until then a dictation under 15 s took 0.34 s (median), after it 3.16 s, because another
  service answered. The wait for the pieces was not the cause (0.13 s at most).
  - Every answer says how many requests are left today (`x-ratelimit-remaining-requests`). Under 200
    (`SPLIT_DAY_RESERVE`) a dictation is one request (one more when Groq hears a language that is not listed). A service that does not say it is split as before. So on an
    account with 100 a day a language switch can be translated or dropped. That is the price, and the owner took it.
  - A `whisper-large-v3` that is refused for its limit gives way to `whisper-large-v3-turbo` inside the same request
    (`GROQ_STAND_INS`), because each model has an allowance of its own. This holds at `api.groq.com` only. When the
    stand-in refuses the request itself, the first refusal counts, so the next service still makes the text. It comes back after Groq's `Retry-After`, 10
    minutes at most. Rejected: the other direction, because it would move a person to a model that costs more.
- **Limit.** A switch with no pause of 0.45 s stays in one piece and keeps the old behaviour.
  Intra-sentence Hinglish already works in one piece (Whisper detects Hindi and keeps the English
  words in Latin script).
- **Known gaps, left on purpose.** Each class below came back in three review rounds, so it waits for
  evidence instead of another patch.
  - A lead-in quieter than the room but above digital silence (for example -80 dBFS) sets the quiet
    floor low and can hide a later pause; the clip then stays whole. No real capture has shown it
    yet. Measure lead-ins on real microphones before the floor rule changes.
  - Closed in v1.14.0: a piece that holds only a cough or a click. This note expected an empty
    answer for it. Measured, Whisper wrote a phrase in another language instead, and that phrase won
    ("Words nobody said").
  - A stalled whole clip waits for its HTTP timeout even when every piece has answered, and the
    grace period counts from the request deadline, not from what is left of the stage deadline.
    The cost is a fallback only when Groq takes about 19 s or more.

## Subtitles from a recording (December)

Setup's Subtitles view turns an audio or video file into timed cues. Two outside design reviews
(Gemini 4 Neon at medium, GPT-6.2 Sol at max) were asked the same brief and agreed on the shape below.

- **Local only.** faster-whisper is already a dependency, gives word times, and keeps the recording on
  the computer. Groq `verbose_json` is the best cloud candidate later (native segment and word times),
  but its 25 MB direct-upload cap means chunking and re-stitching, and the audio would leave the
  machine. Gemini Transcribe returns text, not cue times, in Odicto's current call.
- **A worker process, not a thread.** Native inference cannot be cancelled inside a thread. A process
  can be terminated, returns all model memory when it ends, and cannot take Setup down with it. It
  reads its stdin until EOF and exits then, so it never outlives Setup, even after a SIGKILL. CPU
  threads are half the cores, because the dictation app may hold its own model at the same time.
- **A raw upload body.** The stdlib server has no streaming multipart parser, and one file needs none.
  The token must be a header, checked before any byte is read, so a cross-site form cannot store a
  file. The page uses `fetch` with an `AbortController`: `tests/test_setup_page_look.py` bans
  `XMLHttpRequest` in the page, and byte progress is not worth loosening that guard for a loopback
  upload that takes seconds.
- **Bounded decoding.** The upload cap bounds disk, not memory: decoded 16 kHz float audio is 230 MB
  per hour. The worker counts samples while it decodes and stops past 2 hours. PyAV opens files with a
  demuxer allow-list and `protocol_whitelist=file`: measured, without it PyAV opened an `ffconcat`
  script named `.mp3` that pointed at another local file; with it, the open fails.
- **Cues.** Words are grouped into cues of at most two 42-character lines and 6 seconds, split at a
  0.7 s pause, at a sentence end once the cue lasts 1 s, or at a clause end once it fills a line.
  Segments without word times keep their own times, shared out by length. Times are made ordered and
  non-overlapping by trimming the earlier cue. Measured on an Apple silicon Mac with `base`: 4.8
  minutes of synthetic speech became 107 cues in 85 seconds, all within the limits.
- **Review round 1 fixes (Codex, gpt-6.1-terra at max).** Each upload now gets a new folder from
  `private_directory`, so on Windows it never inherits a shared parent's access list. Deletion retries,
  remembers a folder it could not delete (an antivirus scan), retries it on each poll and at shutdown,
  and tells the page. Every way out of the upload handler starts the job or frees the slot, including a
  full disk at close. Each socket read waits at most until the overall deadline. The page sends its own
  upload id, so Cancel reaches a job whose 202 it never received, and a 202 that cannot be delivered
  cancels its job. The decoder fills a late track start and holes with silence: measured, a video whose
  sound starts at 3 s decoded with sound at 0 s before the fix and at 3.0 s after it. Cue text stays one
  line as spoken (only the SRT and VTT writers wrap), so the text file never splits a long word, and no
  cue lasts more than 6 s, even a single stretched word.
- **Review round 2: ownership, not patches.** Round 2 found the round 1 cleanup fixes still racing,
  because one shared "current job" slot was changed by the upload handler, the worker reader, cancel
  and the sweep. The job manager now works by ownership: the handler keeps its own job object for the
  whole request (so its path can never be missing), a registry holds every job whose folder is not yet
  deleted, a folder is deleted only by its own job once neither its writer nor its worker can touch it,
  and a result is published only after that deletion was tried, so the page always learns whether
  cleanup is pending. The sweep deletes only folders the registry does not know, under the same lock as
  `reserve`. A cancel that arrives before its upload is remembered (bounded, ten minutes) and refuses
  that upload. The worker's command line names a random folder, not the job id. The decoder checks the
  two-hour budget before it allocates padding, lets `MemoryError` through, and marks a damaged tail as
  `partial` (the page says where the subtitles stop) instead of passing it off as complete. A real word,
  however long, stays in one cue, so the text file never breaks it.
- **Review round 3.** No P0 left. Fixed: the folder stays held from the end of the upload until the
  worker has launched (one lock hands it over), so a status poll in that gap cannot delete it; shutdown
  refuses new reservations and, after the request threads end, a final pass settles every job; a
  finished result is kept until its own page reads it (at most 8, ten minutes), so a second tab cannot
  wipe it; status says when a job has `settled`, and the page keeps checking a cancelled job until it
  has, then warns if its upload could not be deleted; a space-free segment is cut only in scripts written
  without spaces, so a web address stays whole; the verification launcher records the port it really
  bound and the doctor checks that its pid is the listener there. A live cancel then showed a false
  "could not delete" warning: a delete still in progress counted as pending. Only a delete that was tried
  and failed counts now (`delete_failed`), and `settled` waits for the attempt.
- **Review round 4 (last).** Fixed in one pass, then the review loop ended, as the review rule caps
  it: `cancel` returns the id it hit under the same lock it cancels with; a crash leftover that cannot
  be deleted is remembered, retried on each poll and reported; the page's watch after Cancel retries
  network errors and says so when it cannot confirm the delete; a result is dropped only after the page
  acknowledges it (`ack=1`) or ten minutes pass, so a lost status answer cannot lose it; the
  verification launcher takes the data root's lock before it touches the pid and port files.
- **Known limit, not new.** Setup has no boundary between OS accounts: any local account can load the
  page and its token, as for every other Setup route. Subtitles results need the random job id, which
  only the page that uploaded holds, so another account cannot read them.
- **Not built here.** Cue editing, speaker labels, batch queues and saved history. Cloud engines and model management came next (below).

## Subtitles engines and local models (December)

The Subtitles view was fixed to local faster-whisper. The owner asked for a user's choice of any speech
engine, an honest account of where the audio goes, no silent engine switch, and model management, built so
that a new model, a new model family or a new cloud engine is data or one class. Tier 2: privacy (audio to
cloud providers, API keys), public API (new Setup routes), delete (model files).

- **Two registries, one pipeline call.** `LOCAL_MODELS` + `FAMILIES` (`app/local_models.py`) and `ENGINES`
  (`app/speech_engines.py`). The page, the worker, the status payload and the management routes read only
  them. `run_engine` is the single call for any engine; a family or an adapter returns a `TranscribeResult`
  (segments, plain text, timing `word`/`segment`/`none`). The proof is `tests/test_engine_registries.py`: a
  fake family and a fake cloud engine are registered only inside the test and flow through the inventory,
  the engine states, the worker and the status payload. Rejected: a `kind` switch in the worker (every new
  engine would edit it), and one class per cloud engine (a row plus a function is smaller; the row is where
  the page's wording lives).
- **The page names nothing.** A test fails the build if the Subtitles view, its script or the Local models
  section contain an engine or model name. Everything arrives as JSON after load, so `_page()` stays
  deterministic and the goldens in `tests/test_equivalence.py` change only by the added markup.
- **No money numbers.** Prices drift and were not measured. The page says who bills ("Billed by your Groq
  account.") and links the provider's pricing page from the registry row. Gemini's free-tier line comes from
  `AGENTS.md` ("free-tier audio may be used to improve Google products").
- **Measured answer shapes (9 December 2026, a 10 s speech file, the owner's keys).** Groq
  `verbose_json` with `timestamp_granularities[]` segment and word: top-level `segments[]` and a separate
  top-level `words[]` (28 words). OpenRouter `openai/whisper-large-v3` takes JSON with
  `input_audio` and returns the same two lists; other OpenRouter models may return text only, so that engine
  is marked `varies`. Gemini `gemini-3.5-transcribe` through `generate_content` with
  `AudioTranscriptionConfig(word_timestamp=True)` returns `audio_transcription.words[]` whose offsets are
  strings such as "0.400s"; the Interactions API ignores `word_timestamp` and Live rejects it, and
  `gemini-3.5-flash-lite` returns plain text. The adapters are proven against these shapes in
  `tests/test_speech_engines.py`; the long-file limits and prices were not measured.
- **Parts are bounded by the encoded payload, not by minutes.** The planner cuts at the quietest 100 ms
  within 5 s of the target length, so a cut rarely lands in a word. Each part is encoded; if the bytes (as
  base64 text where the provider takes that) exceed the cap, the part is split at the quietest moment of its
  middle half and retried, down to 2 s, then `part_too_large`. Defaults: Groq FLAC 600 s and 24 MB, OpenRouter
  WAV 300 s and 24 MB, Gemini FLAC 300 s and 18 MB (inline requests stop at 20 MB). A part's times are
  clamped to the part before its offset is added, so a provider that reports a time past the end of the audio
  cannot push a cue into the next part (the recorded Groq answer did name a word 0.7 s past a 10 s part).
- **A text-only answer is not an error.** If any part with words has no timings, the job finishes as text
  only: a text file and no SRT or VTT, and the page names the ready engines that return timings. A silent
  part is not text-only. After one part succeeded, a later failure keeps those lines (`partial_cues`) for
  download, and the page offers a re-run on each other ready engine as a button. There is no server-side
  resume in v1: a re-run starts from the beginning, and the page says so.
- **The engine never changes by itself.** The page starts on the dictation engine when it is ready, asks
  once per cloud engine (per engine id, in `localStorage`, guarded for blocked storage) before the first
  upload, and a test checks that every re-send sits in a click handler. A cloud engine with no key is shown
  and cannot be chosen.
- **Keys.** A key is read by the worker from its own `.env`. The job reaches the worker as one JSON line on
  stdin (never argv), `engine_states` returns booleans and labels, and tests assert that no route and no job
  line contains a key. Provider error text is never kept: an `EngineError` carries a code, and the cause is
  cleared (`from None`) because a provider message can quote the audio's words.
- **Setup reads settings at call time.** Setup runs for hours and the owner edits `.env`, so
  `speech_engines.merge_env(read_env_raw())` runs on every request; nothing is read at import.
- **Deleting a model.** The faster-whisper family deletes through `huggingface_hub.scan_cache_dir()` and
  `delete_revisions`, never by removing folders. The hub (2.4) keeps large files in a store shared by all
  repositories and links to them, so the size of a model counts a link as the file it points to (seen once
  per file). Measured: `tiny` is 78 MB on disk, and delete returned the cache to empty. A Windows file lock
  raises `ModelBusy`, shown as "Dictation has this model open. Quit Odicto, or wait until it frees the
  model." Deleting the dictation model is allowed with a warning (the owner's decision); it is refused while
  a Subtitles job or a download uses that model.
- **A download shows how far it is and how long it takes** (since v1.17.0). The hub's faster way (hf-xet) writes a large
  file to disk only when it has it all (measured: a 145 MB model showed 2.6 MB for six seconds, then 144 MB). So
  Setup's downloads use the hub's plain way (`HF_HUB_DISABLE_XET`), which writes 10 MB at a time and took as long. A
  value that the person has set wins.
- **A stopped download leaves nothing behind.** The hub cannot go on with a part (2.4): each try writes a new part file,
  and a killed process leaves its own for ever. Three stops of a 145 MB model left 97, 191, then 337 MB.
  `FasterWhisperFamily.delete_parts` deletes the parts of this model, except one that another process loads now (the
  hub holds a lock per file). A model of two files (Cohere) also left its complete first file, 152 MB that no row named.
  So a stop deletes all of the unfinished model (`delete_unfinished`), while it holds every lock of that model, because another
  process has no part on the disk between two files. A failure deletes only the parts: the complete files
  save the next try their download, and the row says how much they take and offers Delete. Measured with Cohere's real
  model: stopped, 0 bytes; killed, 153.6 MB that the row names; then Delete, 0 bytes.
- **Honest memory text.** The Subtitles worker is a process: it loads a model while a file runs and returns
  all memory when it exits. Dictation frees a small model on the processor after 10 idle minutes and keeps
  any other model while Odicto runs. Each row says which applies to it. No fake "Unload" button.
- **Why `faster_whisper` is faked in the gate.** `tests/test_units.py` puts a `MagicMock` in
  `sys.modules["faster_whisper"]` for the whole run, so tests that need the real library use
  `speech_fakes.real_faster_whisper()` and one test runs the real library in a subprocess to check every
  registered spec is known to it.
- **Risks left.** Cloud answers on very long files and the real part limits were not exercised against
  live providers in this change (the adapters match recorded shapes). Cloud Whisper hallucinations on
  silence are not filtered (local ones are). A rate limit restarts the file from the beginning.

### Engines review round 1 (December)

A Codex review of the engines and local models change found nine defects (three P0, six P1). Each has a test
that failed before its fix. The class fixes, not only the instances:

- **Delete stays inside the selected repository (P0, and its P1 twin).** `delete_revisions` on the whole cache
  matches by commit hash, and two repositories (a fork) can share one, so the scan could pick another
  repository first and delete it. The family now builds the plan from a cache view that holds only the selected
  repository, checks that every path in the plan lies under that repository's folder (`ModelDeleteRefused`
  otherwise), and reads the outcome back. The hub's executor catches `PermissionError` itself and logs it, so a
  quiet return did not mean "gone": any file left in the repository folder is `ModelBusy`, shown as "files are
  still in use". Rejected: deleting folders by hand (the hub owns the shared store and its manifest).
- **A model lease is the one answer to "who uses this model" (P1).** `ModelLeases` (`local_models.LEASES`, one per
  Setup server) holds one owner per `(engine, model)`: a Subtitles job from reservation until its worker has exited,
  a download until its process has exited, a delete while it runs. Reserve, download and delete all ask it. A
  cancelled job also keeps the slot until its worker is gone (`cancel` joins the reader thread), so no second
  worker starts beside a dying one. The job-ownership rules in `transcription_jobs.py` are unchanged (writer
  hold to launch, result after the delete attempt, sweep skips owned folders, final shutdown settles all).
- **Cancel needs the server's word (P0).** The page keeps the job, shows "Cancelling" and forgets it only when the
  cancel was accepted and the job reports `settled`. A refused or failed request says "Cancel not confirmed" and
  offers "Cancel again", because a worker may still be sending audio. The page state is `SUB.cancelling`.
- **The disclosure names the real host (P0).** `Engine.default_base`, `base_setting` and `base_environ` let
  `speech_engines.destination` read the same address the adapter uses (Groq and OpenRouter settings, Gemini's
  `GOOGLE_GEMINI_BASE_URL` from `.env` or the process, which its SDK reads). Only the host and a non-standard
  port are shown (round 2: now the whole origin, `scheme://host[:port]`), never a user name, path or query. A moved address says "and your key". Consent is stored per
  engine and host, the upload carries `destination`, and the server refuses a stale one (`destination_changed`).
  An address that is not http(s) makes the engine not ready and `run_engine` refuses it.
- **No silent engine or model swap (P1, two defects).** A reload keeps the user's engine even if it stopped being
  ready (shown "Not ready" with the reason, Start off). The default model is chosen from available rows only, and
  the server refuses a model this computer cannot run (`engine_unavailable`) before it stores the file.
- **Partial text survives a failure (P1).** A failure after text-only parts carries `partial_text`; the failure
  screen offers the text download (no SRT or VTT, since no timings exist).
- **Words must spell the segment (P1).** `subtitles.words_cover` compares letters only (case, spaces and
  punctuation ignored). A segment whose words do not spell its text falls back to the segment's text and timing,
  per segment, for Groq/OpenRouter and Gemini. If every segment falls back, the result is phrase timing.

### Engines review round 2 (December)

The second review found ten more defects (seven P1, three P2). Five of them were the second appearance of a
round 1 class, so each was fixed for the whole class and not at the one line named:

- **Consent is bound to the destination the worker sends to (P1; round 1 "disclosure names the real host").** Round 1
  checked the address before the upload streamed, but the worker read its settings again afterwards, so an address
  changed in between sent audio and key to the new host. The upload's approved destination now travels in the
  worker's stdin job line. `run_engine(..., approved=)` compares it with the origin the worker's own fresh
  settings resolve to, before the first byte and again before every part, and refuses with `destination_changed`.
  A caller that names no destination is refused for an engine that has an address (fail closed). Rejected:
  trusting the server check alone (the settings can change between that check and the worker's start).
- **A destination is an origin, over https only (P1).** Host-only consent let `http://h` and `https://h` share
  one answer. `speech_engines.origin_of` returns `scheme://host[:port]` (port only when not the default) and
  consent, `destination` and the privacy line all use it. A cloud base that is not https is not ready ("This
  address is not encrypted (https). Odicto does not send audio or keys over it."), the upload route answers
  `engine_unavailable` and `run_engine` refuses it. No loopback or proxy exception: a self-hosted proxy can use
  https. Rejected: warning and allowing http (consent cannot make a key safe on a plain connection).
- **Gemini calls the origin it disclosed (P1).** The SDK picks the Vertex host from `GOOGLE_GENAI_USE_ENTERPRISE`,
  `GOOGLE_GENAI_USE_VERTEXAI` and related variables, which the disclosure never read. The Subtitles adapter builds its
  own client with `vertexai=False` and `base_url` = the approved base (`speech_engines._gemini_client`), so the
  switches cannot move it; the test sets them and intercepts the request to prove the host and the Gemini API path.
  The dictation client in `transcriber.py` is unchanged.
- **A lost upload response never loses a job (P1).** The page treated a failed fetch as "interrupted" and hid
  Cancel while the server might have started the job. Now any ambiguous outcome (network error, no readable reply)
  shows "Checking" with Cancel visible and asks `POST /transcribe/status` with `upload=<id>` (`TranscriptionJobs.job_for_upload`).
  A job found is tracked as usual. Lookup errors are retried without end. Only a server that says "missing" ends
  the upload as interrupted, and the page first cancels by upload id so an upload still in flight is refused when
  it arrives (if a job appeared meanwhile, the page follows that cancel to its settled state). A refusal the
  server did send (`error` in a JSON body, or 403) is definite and shown at once.
- **A lease has one owner (P1; round 1 "lease is the one answer").** The lease allowed the same owner to take a
  model again, and every delete used the owner "delete", so two deletes and two downloads were not excluded.
  `ModelLeases.acquire` now fails for any held key. Every holder has its own token: `job:<id>`,
  `download:<random>`, `delete:<random>`.
- **Words that do not spell the text never replace it (P1; round 1 "words must spell the segment").** Round 1 checked
  words per segment, but with no segments the text was synthesized from the words. The provider's full `text` is
  now the reference in every parser: when the listed segments (or, with none, the words) do not spell it, the whole
  text is one segment over `[0, part_duration]` with phrase timing, which `build_cues` spreads over cues. Gemini does the
  same unless the answer gave its own span. Rejected: stretching the listed words' span, which guesses where the
  unlisted words fall.
- **Delete verifies the model's own folder (P1; round 1 "delete stays inside the repository").** The read-back used the
  scanner's entry, so a repository the scanner omitted (a corrupted one) skipped verification and returned
  success. The folder is now computed from the repository id; any file left is `ModelBusy`. A failed scan while the folder
  exists, or a read-back that raises, is `ModelDeleteRefused` (reported as failed), never success.
- **Settled means the exit was seen (P2).** `running` was set false after `stop_process` returned even if the worker
  was still alive, so its folder was deleted and its model released under it. The reader thread now loops (terminate,
  kill, close its stdin, wait `STOP_RETRY_S`) until `poll()` says it exited, saying so once on stderr. Until then the
  job stays unsettled, cancel stays unconfirmed, and the slot and the model stay owned. `stop_process` returns
  whether the exit was seen; `reap_process` retries it.
- **A child never runs without an owner (P2).** If the waiter thread of a download or the reader thread of a job
  cannot start, the child is stopped and reaped on the spot, the lease is released only after it exited, and the
  start reports failed. A download's waiter also no longer releases its lease if `proc.wait()` itself failed while
  the child still runs.
- **Unexpected failures keep finished parts (P2).** `run_engine` turned only `EngineError` into a result with a
  partial. Any exception after at least one finished part is now `EngineError("failed")` carrying that partial;
  the type name goes to stderr and the message is dropped (it can quote the audio's words).

Class check: every path that sends audio is `run_engine` for a cloud engine (the only caller is the worker), every
lease holder goes through `ModelLeases.acquire`, and every parser that builds segments from provider words is
`_verbose_json_result` or `_gemini_result`. Risks left: a worker that can never be killed (a process owned by
another user) keeps the job unsettled for the life of Setup and says so on stderr; the page then shows "Cancelling"
or "Cancel not confirmed" and closing Setup ends the worker through its stdin. Round 2 cloud answers were checked
against recorded shapes, not live providers.

### Engines review round 3: premises replaced (December)

Nine findings, in three classes that had each now appeared three times. Patching the instances had failed twice, so
each class got its failing premise written down, tested, and replaced by one choke point (the rule for a third
appearance: attack the premise, do not patch).

| Class | Old premise | New choke point |
|---|---|---|
| Destination (redirect, consent for an address not shown) | "Each adapter sends to the approved origin, and the worker checks the origin before it starts." True for the first request only: the client followed redirects, and the Gemini SDK built its own client. On the page, "the engine the user chose" was looked up again when the user answered. | `speech_engines.guarded_client(approved)` is the only HTTP client in the module. `follow_redirects=False`; a request hook refuses (before a byte is written) any origin but the approved one, or any non-https one; a response hook turns any 3xx into `redirected` without reading `Location`. The Gemini SDK gets the same client through `HttpOptions(httpx_client=...)`, so no REST re-implementation was needed. Page: `subSnapshot` freezes id, origin, label, provider and the privacy text when the question is asked; prompt, remembered consent and the upload's `destination` read only that copy, and an engine refresh that finds another origin closes the prompt. |
| Ownership (a child without an owner, a retry that waited on output, a job forgotten before it settled) | "The thread that reads the child's output is the owner: it releases the job when its loop ends." Any failure of that thread (not started, blocked on an open pipe, a failed stdin write before it existed) left the child running with its slot and lease dropped, or its retries never reached. On the page: "`cancelled` means over". | `supervised_child.SupervisedChild` owns the `Popen`. Its `on_exit_observed` runs exactly once, after the exit was seen and the output read, and is the only place a job or download releases anything. The exit is looked for by an observer thread and by a synchronous `poll()` on every status poll, sweep, reserve and shutdown; stop and kill retry on the observer's timer and on `poll()`, with the output pump a separate thread. A failed job line (`ChildStartError` carries the live process) or a failed thread start keeps the child owned until its exit is seen. Page: a job in `cancelled` or `error` is polled until `settled`, for direct and recovered uploads alike (they share `subPoll`). |
| Word coverage (words that "cover" a segment but lose speech or symbols) | "A coverage check per adapter, on letters only, is enough." Each parser had its own variant, local had none, and letters-only ignored `$`, `.` and `%`. | `subtitles.usable_words` / `spells`, called by `build_cues`: a segment's words are used only when joined they equal its text exactly apart from white space (case, punctuation and symbols count). `merge_results` uses the same test, so the timing label (`word` or `segment`) is honest, and the local family now goes through `merge_results` like a cloud recording. The per-adapter variants are deleted; the only rule left in an adapter is the provider's full text against the segments it listed, which uses `spells` too. |

Finding 8 (an unreadable folder read as deleted) was a one-line cause, `os.path.lexists`, which answers `False` for a
path it cannot examine. `local_models._present` uses `os.lstat` and raises for anything but "not there", so the
read-back fails closed (`ModelDeleteRefused`). Finding 9 (the result screen said "keeps no copy" while a delete was
pending) is now a function of the server's `cleanup_pending`, and a watcher changes the line only when it is false.

Rejected: calling the Gemini REST endpoint directly (the SDK accepts the guarded client, so the SDK's request building
and retries stay); a transport-level allow list in each adapter (it is what failed twice); closing the child's output
from the observer to unblock the pump (closing a buffered reader another thread is blocked in can hang on POSIX, so
the observer waits a bounded time for the pump instead and leaves the output open if a grandchild holds it).
Risks left: a grandchild that holds a worker's output open past `PUMP_JOIN_S` can lose a late line of that worker's
output, never its ownership; the guard compares origins, not IP addresses, so a host that resolves to a private
address is as trusted as the user's own saved address; a recovered upload whose job the server forgot (ten minutes
after a result) cannot show its cleanup watch, and the line then stays as first drawn.

- **Found in the author's own pass after round 3, not by review: word timing lost at segment boundaries.** The
  strict word rule (words must spell the segment exactly) was right, but the Groq/OpenRouter parser gave each word
  of the provider's flat word list to a segment by its time. A word at a boundary often carries a time inside the
  previous segment, so both segments failed the rule and fell back to phrase timing. Measured live on two minutes
  of natural speech: Groq kept word timing in 4 of 23 segments. `speech_engines.align_words` now walks the words
  and segments in order and gives each segment the run of words that spells its text; a segment that cannot be
  matched keeps none and the walk resumes where the next segment's text begins. After: 23 of 23 (Groq), 4 of 4
  (OpenRouter). The text always comes from the segment, so a miss costs timing precision, never words.

### Engines review round 4 (final)

Five findings; no new class, so no new choke point. Each is a gap in one of the three existing ones (the child owner,
the word rule, the page's job tracking), closed at that choke point.

| Finding | Cause | Change |
|---|---|---|
| A failed start hid a running worker (P1) | `start()` can fail after the worker exists (job line not written, thread not started). The child is owned and being ended, but the upload reply named no job, so the page hid Cancel and polled nothing. Separately, if the observer thread never started, nothing but a page poll looked for the exit. | The reply of a failed start is `{"ok": false, "error", "job"}`; `subBegin` follows any reply that carries a `job` with the normal `subPoll` (Cancel stays until `settled`). `TranscriptionJobs.maintain()` and `ModelJobs.maintain()` run from `setup_web._watch_lifetime` once a second (`_maintain_jobs`, never with a lock held, a failure never ends the watch): they ask each child for its exit (which repeats a wanted stop) and retry failed deletes and crash leftovers at most every 5 s. Correctness no longer depends on the page. |
| A cancel watcher stopped at "settled" (P2) | Result polling gave up after 30 tries and cancellation polling ended when the worker settled, even with a delete still failing. | Covered by the tick: a delete is retried while Setup runs, and the final shutdown still sweeps. The page shows the last state it saw; it has no say in whether the folder goes. |
| An old cleanup watcher changed a newer result (P2) | `subWatchResultCleanup` looked up `#sub_copy_note` when its answer arrived, not the one it was started for. | The watcher is bound to its job id: it asks and writes only while `SUB.result.job` is that job. |
| Word timing rewrote the transcript (P2) | `build_cues` joined the words, so a provider that lists `$`, `10`, `.`, `50` as four words gave `Pay $ 10 . 50 now.`, and the `.` word ended a cue inside the number. | The cue text is always cut from the segment's own text. `_word_starts` walks the non-space characters of the segment (the words spell them, `spells` proved it) and maps each word to its start; a word gives only its times. A piece with no space before it in the text, neither side in an unspaced script, is `glued`: `_group` never starts a cue there (unless the cue would pass `MAX_CUE_CHARS`). A segment with no text of its own is still its words. |
| A mixed result was labelled `word` (P3) | `merge_results` demoted a part only when NO segment had usable words. | `subtitles.observed_timing`: `word` only if every segment with text has usable words, else `segment` if one has a time span, else `none`; a part is the weaker of that and what the engine claimed. |

Rejected: a second poller on the page for deletes (the server owns the retry, and a page can close); a tick that
sweeps the spool every second (it only runs when a delete is known to have failed, and no more than every 5 s);
changing `Word` itself to carry `glued` (it is an input type of every adapter; the flag is private to `build_cues`);
cutting cues at a provider's word boundary even inside a number (the transcript is the product, the timing is a
hint). Risks left: a segment whose words spell its text but in another order of the same characters would map wrongly
(`spells` compares the joined string, so an order change fails it first); a glued run longer than `MAX_CUE_CHARS` is
still cut, inside the token, because a line must fit; the page's watcher for a delete that outlasts its 30 tries
(about a minute) leaves the line saying "not deleted yet" even if the tick deletes it later.

### Subtitle Studio UX upgrade (December)

Built on top of the verified backend without weakening any privacy, ownership, or registry invariant:

- **Personal vocabulary wired into file subtitles.** `speech_engines.vocabulary_terms` / `vocabulary_prompt` read
  `GEMINI_TRANSCRIBE_VOCABULARY` from the live `env` dict (100-term cap, 224-byte prompt cap, identical to dictation)
  and forward it to local Whisper (`initial_prompt` when `supports_prompt` is set), Groq (`prompt`), and Gemini
  (`custom_vocabulary`). `/subtitles/engines` returns only `vocabulary_count` (never the terms).
- **One thing at a time** (since v1.17.0). The question, the wait, the failure and the result each hide the drop zone and
  the engine cards. How Odicto listens is one closed line below the drop zone, and it opens when a choice is needed.
- **Browser-only synchronized media preview & inline editor.** The dropped `File` stays in browser memory via an
  `ObjectURL` (revoked on reset, new upload, or unload; never touches the server or disk). Users get an audio/video
  player with live caption overlay, click-to-seek timestamps, Space play/pause, inline click-to-edit cues, search with
  find-and-replace + undo, global timing nudge, and live SRT/VTT/Text/Timed-Text exports whose client-side formatters
  match `app/subtitles.py` byte-for-byte (verified in Node). Every studio surface uses Odicto's OKLCH theme tokens so
  every theme color keeps WCAG 4.5:1 text contrast.

## Your words are never lost (December)

- **Need.** A user who spoke for a minute and got no text, or a bad AI answer, felt the whole
  effort was wasted. The owner's rule: the raw transcript in the spoken language must always be
  recoverable without speaking again. A cloud user may have little RAM and must not get a local
  model unasked.
- **Before.** Every cloud failure loaded local Whisper (and downloaded it on first use). The
  default `tiny.en`/`base.en` models are English-only, so a Hindi speaker got bad English. In AI
  mode the recent ring kept only the AI reply, and a raw/F7 paste error lost the transcript.
- **Design.** `LOCAL_SPEECH_BACKUP=false` (default): when every cloud provider fails (after
  cloud failover on both ordinary and F7 captures), `_run_stt` keeps the audio in `SpeechKeeper`
  (`app/speech_recovery.py`, RAM only, at most 5 captures, 10-minute lifetime) and raises
  `speech_kept`. The HUD says "Speech failed · F9 to retry" (or "see tray" when no recovery key
  bound). There is no background retry scheduler. `RECOVER_HOTKEY` (F9) acts on the newest
  capture (ordered by one shared monotonic sequence number `_speech_seq`): retrying kept audio
  now through the normal pipeline (Esc cancels, pastes at the cursor) or pasting the last spoken
  text of the last 10 minutes. Raw dictation, F7, and AI mode all preserve spoken words in RAM
  before paste, so a paste failure or a bad AI reply never loses what was said. The tray offers
  "Retry kept speech" (transcribes into Recent dictations as "Spoken" without pasting) for users
  without a bound recovery key.
- **Rejected.**
  - **Automatic paste of late text** into "the window the user spoke into" (two review rounds,
    9 Dec): focus can change between any check and the keystroke, macOS names only the app, and
    the caret may have moved inside the same window.
  - **Automatic background retry without auto-paste** (four review rounds, 9 Dec): once
    auto-paste was removed, the user still had to press F9 to paste, yet the background scheduler
    and async claims accounted for 16 of 38 review findings (waking races, stale ready notices,
    F9 skipping a claimed capture, Clear history races). Dropping the scheduler keeps one F9
    press, removes the background thread, and keeps the code maintainable across all three OSes.
  - **Requiring two F9 presses on kept audio** (round 4): pressing F9 on kept audio is an
    explicit user action at the cursor with `Thinking` on the HUD and `Esc` to cancel, identical
    to normal dictation.
  - **Writing audio to disk** (personal data at rest), **clipboard-only delivery** without a
    request, and **Cohere as the only local engine** (no Hindi; see
    `docs/plans/local-speech-and-cloud-backup.md`).
- **Safety rules.** One shared monotonic `_speech_seq` orders spoken entries and kept audio
  without comparing clocks. One `_history_epoch` counter (under `_RECENT_LOCK`) plus cancelling
  active recovery cycles in `clear_recent_dictations()` coordinates Clear history with recovery
  delivery, and history/consumption commits before `paste_text()` so a cleared item never pastes
  or reappears and a paste failure never loses a transcript. `SpeechKeeper.remaining()` and
  `consume()` enforce the 10-minute lifetime even on claimed items, capping the STT deadline to
  the remaining lifetime and discarding expired results. From 1.14.0 a recording is kept
  whichever engine made no text, a local one too: a Whisper that was slow, broken or still
  downloading lost the words before. A kept F7
  capture keeps F7's clipboard behaviour (also when recovered through the tray and pasted via
  F9) and tries cloud failover before keeping audio. An empty or punctuation-only answer keeps
  the audio (`transcriber.has_words`). A Setup save keeps a blank `RECOVER_HOTKEY` or `CANCEL_HOTKEY`
  blank. The recovery key follows the rules of every shortcut (`app/shortcuts.py`), counts the legacy
  `AI_MODIFIER` when `AI_HOTKEY` is blank, gives way to every other shortcut, and leaves dictation bound
  if the OS rejects it.
- **Limits.** Kept audio dies with the process, and a Setup save restarts Odicto, so a rejected
  key cannot be fixed without losing kept words (the card says so). A cloud choice with no saved
  key still resolves to local Whisper (a setup gap, not a failure). AI mode is not rerun on
  recovered speech: the user gets their words, not a late reply.

## Preferred microphone control (December, v1.11.0)

- **Field cause.** Plugging in a camera (Sony ZV-E10) moved the Windows default input device to a
  near-silent camera mic (`input_peak = 3.1e-05`), starving dictation and degrading transcriptions
  with no visible indicator in the tray or Setup.
- **Design.** `AUDIO_INPUT_DEVICE` (blank = system default) stores a microphone name rather than a
  fragile PortAudio index. `recorder.list_input_devices()` filters to the OS default host API,
  hides Windows synthetic mapper/capture wrappers, and deduplicates names without opening a stream.
  `recorder.resolve_input_device()` matches exact names first, then handles Windows MME's 31-char
  truncation via bidirectional prefix match, then cross-API and unambiguous substring fallbacks.
  If the preferred mic is unplugged or refuses to open, `AudioRecorder` falls back gracefully to
  the system default (`device_fallback=True` in `health_snapshot()`) and re-resolves the preferred
  mic on the next reconnect/restart.
- **Visibility.** `indicator.tray_tooltip(mic_name)` shows the active microphone on a second line
  when known. Setup's Speech page queries `POST /audio/devices` (CSRF-protected, `no-store`) and
  reads the running owner's fresh `dictation-health.json` (zero extra audio streams) to display
  the live microphone and warn when `input_peak < DEAD_PEAK` or when fallback is active.
  `RECOVER_HOTKEY` is now editable and validated on Setup's Shortcuts page alongside `POLISH_HOTKEY`.

## Setup survives its own Save (December, v1.11.1)

A user on Windows saved an API key and the Setup page went away; the key was saved. The tray's
**Setup…** item started Setup as a plain child of the running owner. Save writes `.env`, then
restarts Odicto, and the stop ended the owner with its process tree: `taskkill /F /T` on Windows,
`children(recursive=True)` on macOS and Linux. Setup was in that tree, so it ended its own Save
(and, on the source path, before it started the new owner). On macOS and Linux the same Setup is
the owner's direct child, and the stop always spared the caller's parent (it exists for the
Windows venv launcher stub), so there the owner was never stopped and the new one could not take
the lock.

Two changes, each enough for its own case:

- The tray starts Setup through `platforms.base.spawn_independent`: a short-lived Python starts
  Setup and exits, so Setup's parent is gone and no tree stop of the owner reaches it (on macOS
  and Linux it also gets its own session).
- The stop spares its caller's branch (`base.caller_branch`): when an owner it stops is an
  ancestor of the caller, it stops that owner alone plus its other descendants, and leaves running
  the caller, every process between the caller and that owner (named from the ancestry read at the
  start, so one that exits meanwhile cannot drop the caller out of the kept set), and their
  descendants, read after the owner's descendants. This covers a Setup that an
  owner older than 1.11.1 started from its tray, and any other caller inside an owner's tree.
  On Windows those other descendants end through their own psutil handles (a reused PID is
  refused), and any refusal cancels the restart and keeps the PID file, as a refused owner does.
  Windows reads the descendants of every such owner before it stops any of them, then stops the
  owners nearest first: a venv launcher stub holds its interpreter in a kill-on-close job, so a
  stub stopped first ends the interpreter at once, and the interpreter's other children could no
  longer be found. The real-process test caught this on Windows CI when the stub's PID sorted first.
  When the caller's ancestry cannot be read, the restart is cancelled too: an unknown answer is
  never taken to mean "unrelated".
  `base.caller_may_stop_parent` lets a caller that is no owner (read from its own `sys.argv`,
  so no other process is asked) find and stop an owner that is its direct parent; an owner's own
  parent (the venv stub) stays spared. The lookup of the real process table reads the PID through
  a reference taken at import, because tests patch `os.getpid` to stand in for other processes.

`DETACHED_PROCESS` or a new session alone would not help on Windows: `taskkill /T` follows parent
PIDs, not consoles or groups. `tests/test_setup_survives_restart.py` proves it with real processes
in a private fixture root: a fake owner, one ordinary child (stopped) and one child that calls the
real stop (survives and reports the owner stopped). Before the fix it failed on macOS with the
owner left running.

## Setup from an admin-mode tray opens with normal rights (December, v1.11.x)

Owner report: deleting a local model from Setup said "Setup is running as administrator".
Cause: with admin mode on, the owner runs elevated, and the tray started Setup as its own
(independent) child, so Setup inherited the administrator token. The refusal itself stays:
an administrator process that deletes or writes folders can be steered by a planted junction
into system folders, and an elevated worker would parse an untrusted upload with full rights.

Chosen: fix the launch, not the guard. `windows_admin.spawn_independent_as_shell_user` copies
the desktop shell's (Explorer's) primary token, checks it is the same user and not elevated,
and starts the usual short-lived launcher with `CreateProcessWithTokenW` and this environment.
When `CreateProcessWithTokenW` fails the tray falls back to the old elevated launch and logs why.
Once the launcher exists, only its own non-zero exit code counts as failure; a timeout or an unreadable
exit code is `ShellLaunchUncertain` and starts no elevated twin. An elevated Setup that refuses
(model files or an upload) shows `ELEVATED_SETUP_MESSAGE` and its lifetime watcher closes it
`ELEVATED_CLOSE_S` later, whatever the pages do. Until then `/status` says `retiring`, and a new
Setup (`setup_web.take_setup_lease`, used by the source and the managed launch) waits for it to
let go of the lease instead of reusing it.

Rejected: allowing deletes when elevated (reopens the junction risk); a second "Odicto Setup"
logon task at limited rights (needs `admin_mode.ps1` changes and a switch re-toggle on every
install); `IShellDispatch2::ShellExecute` through the shell's COM view (more moving parts, same
result). Proof on Windows is by hand: admin mode on, tray → Setup, delete a model.

**It came back through another door (v1.17.1).** The owner deleted a model and Setup closed. This time an administrator
terminal had started Setup: the manager hands on the rights of its caller, and a later click on the icon showed the Setup
that was already open. The first fix was in the tray, one of several places that start Setup. Now Setup asks
itself, before it takes its lease or a port (`odicto._setup_for_normal_user`), so every place is covered, also the manager
of an older release. The tray, the updates and Setup share `windows_admin.hand_to_normal_user`. A process that was
handed over carries `ODICTO_NORMAL_USER` and never hands on again, so it cannot go in a circle.

## Full microphone names wait for WASAPI (December, v1.11.x)

Owner report: the picker showed `Microphone (Yeti Stereo Microph`. Windows MME cuts device names
to 31 characters, and Setup lists the default input's host API, which is MME.

Tried and withdrawn on the same branch, after three review rounds found the same fault class:
(1) save the full name and map it back to the MME device; (2) keep the MME name as the value and
show a guessed full name as a label. Both join an MME device to a WASAPI or DirectSound device by
name prefix, and PortAudio gives no identity that proves the two are one endpoint: a complete
31-character name, an MME-only device and two devices with one prefix each defeat it. A label
that can name another microphone is not acceptable in a picker that exists to stop hijacks.

Chosen: no guessing. The picker and status line show PortAudio's names as before. The real fix
is to list and open Windows microphones through WASAPI, where names are whole and are the
identity. It changes the stream layer (MME's `MME_LATENCY_SECONDS` tuning, the login-time
endpoint retry, `resolve_input_device`'s truncation matching for saved names), so it is its own
change with a live check on Windows. Kept from the branch: the picker's " · system default"
suffix, a redraw of the custom picker after refresh, and a prototype-free map of listed names.

The tray launcher keeps one deliberate line: a non-zero exit of the short-lived launcher is a
failure that allows the elevated fallback. That launcher only exits non-zero when Python raised
before `Popen` returned, so no Setup exists; treating it as uncertain would leave a user with no
Setup at all after a real failure.

## Vocabulary chips never drop a term the engines keep (December, v1.11.x)

The engines split terms, `strip()` them, normalise to NFC and dedupe by `casefold()`
(`speech_engines.vocabulary_terms`). The page cannot run Python's Unicode 15 tables, and the
browser's own NFC and case mapping are newer, so they merge spellings Python keeps apart (review
found `x\u0315\u0897` against `x\u0897\u0315`). The page therefore strips exactly Python's white
space, folds with a casefold table generated from Python (every code point is tested), and does
not normalise. It may show two chips the engines treat as one (composed and decomposed "Café");
it never drops one they keep.

Accepted with the review cap reached (round 4): an elevated Setup that refuses closes after
`ELEVATED_CLOSE_S` even if another of its tabs holds unsaved edits. It only exists when the
normal-rights launch failed, and its page says why it closes.

## Speech repairs and the engine switch (December, v1.14.0)

The owner reported four things: the end of a sentence is sometimes missing, words appear that nobody said
("thank you for watching", also in another language), Gemini is sometimes slow, and changing the speech
engine takes a trip to Setup. Each one was reproduced before anything changed. Whisper was measured on a Mac
with the weights that Groq names (`whisper-large-v3-turbo`, run by faster-whisper). Slow services were
stand-ins. No test called Groq or Gemini, so their live behaviour is the owner's check after the release.

### Words nobody said

- **Cause.** Whisper invents a phrase when it must write seconds of room noise, typing or breath. The rule
  that keeps a language switch made it worse. The noise after the last word became a piece of its own,
  Whisper wrote a Japanese "thank you for watching" for it, and a piece in another language wins over the
  whole clip. 23 of the first 25 invented endings came through that rule. `drop_hallucinated_segments` runs
  only for local Whisper, and Whisper gave such a phrase a "no speech" chance of 0.0, so it would not help.
- **Fix: one detector, two uses.** `app/voice_detector.py` runs Silero VAD, a 1.2 MB file inside the
  faster-whisper package, on onnxruntime alone. `cut_after_voice` cuts a recording 1 s after its last voice
  when more than 2 s follow it. `split_at_pauses` makes a piece only when it holds 2 s of voice.
- **Every doubt keeps the whole recording:** no detector, an error, no voice found at all, or an ending that may
  be a whisper.
- **A whisper is no voice to the detector,** and even less so right after a loud voice, because its state carries
  over. The first version cut a whispered ending away in 60 % of cases. So the part that would go is read once
  more, alone. A whisper gives small chances there, with a mean of 0.02 or more over one second. With 73 real
  whispers (FSD50K) in 36 versions each, 1.2 % still lost words. The price is some noise that stays: a quiet
  ending was cut in 100 % of cases, typing in 71 %, breathing in 50 %, coughing in none.
- **Local Whisper had the same fault before.** faster-whisper's own voice filter runs from 8 s on, and only 11 %
  of the words in a whispered dictation arrived. `only_whispered` now switches it off when a recording holds
  less than 1 s of voice and may be a whisper: 59 % arrive with `tiny.en`, 61 % with `base`. None of 138 normal
  dictations of that length lost the filter. Subtitles still filters every file.
- **Measured.** With at most 3 s after the last word, 0 of 424 recordings got an invented ending. With 3.5 to
  6 s, 75 of 348 did, and none of those 75 after the fix. All 36 real "Thank you" endings stayed. In 140
  dictations with real voices, 39 words in 30 dictations stood after the real end, now 8 words in 5.
- **Why these numbers.** A chance of 0.3 in two windows in a row missed 1 of 512 short words that were cut out
  of fluent speech (0.5 missed 11) and none of 136 words said alone. The detector can stop 0.6 s before a soft
  last sound ends, so 1 s is kept. With 1 s of voice Whisper named a wrong language for 29 of 80 real Hindi
  speakers, with 2 s for 8. It costs 7 to 10 MB of memory and about 1.8 ms per second of audio.
- **Rejected.** A list of phrases to delete: people do end a mail with "Thank you". A filter on Whisper's own
  certainty: it moved the language-switch figures by about 0.4 points. A guard against repeated phrases: 2 of
  140 dictations looped, and in both the first answer was nonsense too. For the whisper: a rule on loudness
  (58 % of the noisy endings stayed), a cut behind the last whisper-like second (words lost in 7 to 13 %), and
  no filter in local Whisper at all (word errors in English from 18.6 % to 24.6 %).

### The end of the last word

- **Cause 1: the stop key.** People press stop while the last word still sounds. Capture ended at the press,
  so a stop 0.1 to 0.4 s early lost the end of the word every time.
- **Fix.** `DictationApp._let_the_last_word_end` keeps recording while a voice sounds, in steps of 40 ms and
  half a second at most. It runs on the hotkey worker, before any lock. The same early stop now loses the end
  in 1 to 2 % of cases and waits 0.41 to 0.47 s on average. A stop after the voice has ended does not wait.
- **Cause 2: Gemini Smart.** Google documents that `smart` removes fillers, applies corrections and follows
  spoken edits. In an earlier live check it wrote 260 of 300 spoken words.
- **Decision.** `GEMINI_TRANSCRIBE_MODE` is `verbatim` by default, which is also Google's default. A saved
  `smart` stays: Setup always wrote the value, so the file cannot tell a choice from the old default. The
  switch in Setup now says that Smart can leave words out.

### Only the languages you speak

- **Cause.** Whisper names the language of a clip before it writes it. It named real Hindi "Urdu" in 26 of 80
  clips with 2 s of voice, and then wrote the Hindi in Urdu letters.
- **Fix.** Setup's Speech page has a **Languages** field. It keeps the key `GEMINI_TRANSCRIBE_LANGUAGE`, so old
  settings work, and takes names, codes or locales. With one language, every engine is told that language. With
  several, Gemini gets the list, local Whisper takes the most likely listed one, and a cloud Whisper answer in
  a language that is not listed is asked for once more. The second request runs beside its own clock: 5 s, or 1.5
  times as long as the first one took, and never past the end of the stage. The first answer stays when the second
  fails, is late or has no words. (An HTTP timeout limits each step of a request, never the whole. A slow line at
  70 KB/s lost a good first answer that way.)
- **Only when it is clear in which language:** the twin of Hindi or Urdu, or the one listed language beside
  English. With "English, Tamil, Hindi" an answer called Malayalam stays as it is. A language that is forced on
  other speech gives nonsense, and the first version took the first one in the list.
- **A wrong hint is worse than none.** Only the large-v3 models have Cantonese. Told "Cantonese", the `base` model
  wrote "Hello Hello Hello" for every sentence, so those models are told Chinese (`transcriber._model_languages`).
  Services get Javanese as `jv`, the code in Groq's list (Whisper itself says `jw`).
- **Nothing that is sent beside the audio ever costs the text.** The language, the vocabulary and the longer answer
  that names the language are extras. A service that refuses a request with extras (HTTP 400, 404 or 422; 404 is
  OpenRouter's answer when no host of the model takes one) is asked once more with the audio alone. That holds
  for Groq, OpenRouter and Gemini, and Gemini keeps the user's mode. Rejected: remembering a refusal, because
  OpenRouter can use another host for the next request.
- **`app/spoken_languages.py`** is one table: Whisper's code and name, and the locale Gemini documents. A word
  that is no language is left out, and Setup points at it. Hindi and Urdu are one spoken language in two
  alphabets, so neither is a switch from the other.
- **Measured on the same 140 dictations** (v1.13.0, then this version, then with "English, Hindi" listed): word
  errors 32.1 %, 32.1 %, 25.7 %; dictations with text in a wrong alphabet 46, 22, 0; requests 516, 464, 510.
- **Hindi needs the list.** Without it, Hindi that Whisper takes for Urdu comes out in Urdu letters from start to
  end (10 of 40 dictations), where v1.13.0 mixed both alphabets (22 of 40). Word errors in Hindi are 49.9 %
  without the list (47.7 % in v1.13.0) and 33.9 % with it.

### A slow speech engine

- **Cause.** The next provider was asked only after an error, so a person waited as long as a slow Gemini took.
- **Fix.** `transcribe_cloud_with_failover` asks the next provider with a saved key after 3 s without an answer
  (0.1 s per second of audio for a long recording, 10 s at most). Both keep working and the first text wins.
  One helper at most: more uploads at once would slow each other down. The pill says `Gemini slow · used Groq`.
- **Measured with stand-ins.** An engine that needs 1, 4, 8, 14 or 30 s cost 1.0, 4.0, 8.0, 14.0 and 15.4 s.
  Now it costs 1.0, 3.4, 3.4, 3.4 and 3.4 s.
- **An answer without words proves nothing.** The other provider keeps working, and its text is used. The recording
  is thrown away only when no asked provider failed, none heard a word, and `voice_detector.voice_heard` finds no
  voice in it. Otherwise it is kept for `F9`, for a local engine too. Any voice counts, with no
  threshold: the detector heard one in all 648 recordings of one short word alone, and in none of 202 recordings
  of a quiet room, typing, a mouse, breathing or footsteps. It takes most coughs (79 %) and sneezes (83 %) for a
  voice, so an empty answer after one of those shows "Speech failed". Nothing is lost by that.
- **One moment ends the whole stage** (`ends_at`), for the helper, the pieces and a second question about the
  language. A provider that is asked late has less than its own deadline left, and before this rule a good first
  answer could be lost while Odicto waited for a second one.
- **Being slow is no failure.** The slow provider is not put on a cooldown, and its late answer or error still
  reaches `provider_health`.
- **Privacy.** The rule is unchanged: a recording goes only to providers whose key the user saved. The README
  now says that a slow or failing service can hand it to the next one.

### Cohere for dictation

- **Found.** `normalize_stt_provider` did not know the word `cohere`, so from v1.12.0 to v1.13.0 dictation read
  that choice as Whisper. Once it ran, four more faults showed: F7 could lose the words, a recording just over
  28 s failed or gained a word, a letter without a piece of its own came out as a code such as `<0xE2>`, and the
  page promised 0.9 GB of memory.
- **The model is fetched in Setup only.** A dictation never downloads 722 MB. Without the model the choice gives
  way to Whisper, for `F7` too, and the start prints a warning. A choice of "on this computer" never becomes a
  request to a service. The first `F7` with Whisper can find its model still missing; the recording is then kept,
  and `F9` waits for the download that already runs (`DictationApp._live_build`).
- **A long recording is cut at a quiet moment** near 25 s (`speech_engines.plan_parts`), never at exactly 28 s.
- **Always word for word.** The Smart switch belongs to Gemini, so its saved value no longer changes Cohere.
- **F7 captions of a local engine are captions only.** The whole recording makes the text at stop. A caption can
  hold words for a cough, and a slow computer falls behind the speech.
- **Memory is about 2 GB while it runs** (1.9 to 2.2 GB on a Mac with onnxruntime 1.23). No session option
  lowered it. It is released after 10 idle minutes.
- **Measured.** 3.5 % word errors in English, 2.9 % in long recordings, no invented word in 48 noisy endings,
  about 50 times faster than the speech on this Mac. Hindi comes out as nonsense, as its row in Setup warns.

### The speech engine switch in the tray

- **Shape.** The tray menu has a **Speech engine** submenu with one row for each engine that can run now (a saved
  key, or a model on this computer), a mark at the running one, and "Add an engine in Setup…". The rules live in
  `DictationApp.speech_engines` and `use_speech_engine`; the menu only draws them.
- **The result equals a restart, without one.** The switch always builds a new engine with the function that a
  start uses (`_build_speech_engine`) and saves the one key with `setup_web.set_env_key`. Speech kept for `F9`
  and the AI memory survive.
- **Never in the middle of a dictation.** The old engine serves until the new one is loaded and Odicto is idle.
  The last click wins. When the new one does not start, the old one stays and the pill says so.
- **F7 follows when `LIVE_STT_PROVIDER=auto`.** An explicit live engine is not touched.
- **Light checks.** The menu opens on the screen's own thread, so it looks for a model's files on the disk and
  loads no speech library (`whisper_on_disk`, `cohere_weights_cached`).
- **Two processes write `.env` now,** Setup and the running app. Two that saved at once lost or failed a save in
  7 of 10 runs, and a switch in the tray could put back an old file without the key that Setup had just saved.
  One lock (`setup_web._one_env_writer`, the file `.env.lock`) is held from the read to the replacement, so
  every save starts from the result of the one before it. After that, 0 of 10 runs lost anything. A replace that
  Windows refuses while the other process reads is tried again for 0.8 s.
- **Save sends the engine only when it was chosen on the page** (since v1.15.0 this holds for every field). The page
  asks for the saved engine every 4 s, and a browser slows that down for a page in the background. A Save in between
  put back the engine from before.
- **A normal click opens the menu** on Windows and Linux. Before, only a right click did (macOS opens it by itself).
- **Rejected.** One more global shortcut (one more key to learn and to clash). A switch that restarts Odicto (it
  loses the kept speech and takes seconds). Rows for engines without a key (a choice that would fail).

## One shortcut check, and a Save that keeps what was typed (December, v1.15.0)

- **Field faults.** Setup accepted shortcuts that stopped typing (`G` for Polish), the start refused some
  that Setup had saved and then did not run, the recorder stayed on and took the next key typed anywhere, a
  refused Save reloaded the page and lost what was typed, and a Save froze the standard AI prompt as a
  private copy.

### Shortcuts

- **One module, three callers.** `app/shortcuts.py` answers the recorder (`POST /shortcuts/check`), Save and
  the start. The checks that lived in `Config` are gone, except `validate_hotkey_pair`, which a frozen test
  still calls.
- **Rules.** A key that types, edits or moves needs Ctrl, Alt or Win (Cmd). Shift alone is not enough:
  `Shift+A` is a capital letter. `F1` to `F24` may stand alone, except for Dictate and Ask AI. Ctrl or Cmd
  alone with A, C, S, V, X or Z stays with every app. A lone modifier is refused (rejected: allowing
  `right ctrl` for Live, because it takes that key from every app). A chord of modifiers only, such as
  `Ctrl+Win`, stays allowed. A letter of another layout is allowed, because it is a key on that keyboard.
- **Alt with a typing key may take a character away.** Option+L is @ on a German Mac, and Ctrl+Alt+Q is what
  AltGr+Q sends on a German Windows keyboard, also an @. A shortcut on it takes that character in every app.
  Rejected: refusing these, because most people never type that character and such shortcuts worked before.
- **The recorder stores what a key types alone on this keyboard,** because every system finds the key by that. It
  used to store the American name of the place: Ctrl+Ü became `[`, which is on the 8 key of a German keyboard.
  Chrome and Edge tell the layout (`getLayoutMap`). Safari and Firefox do not, so there a sign pressed with Shift or
  Option may still get its American name, and the row shows which. An accent key such as ´ is refused, because the
  browser gives it the name of another key ('). The accent ` is the exception: every system finds it by that sign.
  A Cyrillic or Greek letter is stored as the Latin one on its key.
- **The key left of 1 is the one of this keyboard:** ² on a French one, º on a Spanish one. Every press there was
  stored as `grave`, a key that these keyboards have in another place, so the shortcut on the page did nothing.
- **The key table is per system,** taken from what each backend binds. Linux learned the names of the sign
  keys and of Page Up and Page Down. The plus key is stored as `plus`, because `+` joins the keys of a chord.
- **A start never fails for a shortcut.** A refused one takes its built-in default, else it is off. Fallbacks
  are given after every accepted value has its key, so a fallback never takes a key the user chose.
- **Who gives way.** Keys go in one order (Dictate, Ask AI, Live, Polish, Bring back speech, then the three
  fixed keys), with two exceptions that keep working setups working: a Polish the user did not choose gives
  way to the fixed keys, and Bring back speech gives way to all. So `CANCEL_HOTKEY=f8` still cancels.
- **Chosen means different from the default,** not present in `.env`, because the template writes every key.
  A shortcut nobody chose changes without a notice.
- **The old `AI_MODIFIER`** counts only while Ask AI has no shortcut of its own. One that the Dictate chord already
  holds (`ctrl` with `ctrl+grave`, or `left ctrl`, the one that almost everybody presses) made every dictation an
  Ask AI, so the words went to the AI service. It is off now, and Home says so.
- **The page shows the saved value when the user chose it,** else what is bound, so a row never shows a key
  that nobody set and that does nothing.
- **The recorder** stops on a click elsewhere, a change of view, Save, a page that loses focus, and after 8 s.
  It still cannot record a chord of modifiers only; a saved one stays.

### Save

- **Save goes by `fetch`** and answers JSON. A refused Save writes nothing and changes nothing on the page. An
  accepted one reloads the same view; the message waits in `sessionStorage`. Rejected: keeping the form post
  and filling the page again from the server, which needs every field, secrets included, to come back.
- **The form is `inert` until the answer comes,** because the reload dropped what was typed during the restart.
  Rejected: staying on the page and keeping the newer text, because the page would then show keys, engines and
  notices from before the Save.
- **A lost answer proves nothing.** Setup can end, or the restart can raise, after `.env` is written. So the server
  answers `saved: true` whatever fails after the write, and a request that changes something never says "nothing
  changed" when no answer came (`NO_ANSWER`). Only a refusal before any work says that nothing was saved: 403 (this
  page belongs to an earlier Setup) and 413 (over 1 MiB).
- **The form is `novalidate`.** The browser cannot show its own bubble on a page that is not open, so a wrong number on
  the AI page made Save do nothing, without a word, on every other page. The server refuses it with a sentence.
- **The settings and the AI prompt are two files with one answer.** "Not saved" was shown after `prompt.txt` had
  changed, and a Reset that could not delete the prompt said it was done. The prompt is written first, and its old
  bytes come back when `.env` cannot be written. Rejected: `.env` first, because the file with the keys would then
  be the one to put back.
- **Save sends only the fields that were changed on this page.** The whole form put back what another tab, the tray
  or the settings file had changed since the page opened: an old tab that saved a colour deleted a new AI prompt.
  Rejected: a list of fields to protect (the next field has the same fault), and a refusal when the file has changed
  (the person has to reload and type again).
- **So a field must show what Odicto uses, and a Save must leave the rest alone.** `TestThePageAndOdictoAgree` checks
  both over older settings files. It found service names in another spelling, `HOTKEY_TOGGLE=on`, a Groq model from one
  `LLM_MODEL` line for all services, and a shortcut that was switched off by hand and came back with any Save.
- **What a late list puts in a field is no edit** (`withoutEdit`). The OpenRouter list changed what counts as loaded for
  the whole form, so the next Save sent a field that nobody had touched, or kept an empty shortcut. Now only the fields
  that the list itself changes count as loaded again.
- **One line for all AI services counts only when it was saved.** The built-in value of `LLM_MODEL` is an Ollama model,
  and OpenRouter, Meta and Gemini without a line of their own were asked for it. `merge_env` leaves a service's line
  empty while the line for all of them is saved.
- **Fixed keys keep their key at Save,** so the row that can be changed is the one named. Their rows show the key that
  Odicto uses. A saved value that cannot work (`RESET_CONTEXT_HOTKEY=ctrl+f5`) gives way to that key with the next
  Save, because the page has no button that repairs it. It stays when the Save itself makes it work again, and when no
  key takes its place. Rejected: a repair at the start, which would give up a key that the person can free first.
- **A missing AI key turns AI answers off** for OpenRouter, Meta, Gemini and Groq alike, and Save restarts.
  Before, OpenRouter without a key kept Odicto from starting, so dictation was lost with it.
- **The standard prompt is compared with LF line ends,** and the SHA-256 of each older standard prompt is
  listed. A `prompt.txt` equal to any of them counts as not changed, for reading and at the next Save.
- **A failed restart is one sentence with its reason,** and `restart_odicto` raises the reason only, so no
  caller can say "Settings saved" twice. A new copy that did not start is shown as an error.

### The settings file

- **`app/settings_file.py` reads and writes `.env`, for all.** The start read the file with python-dotenv and Setup read it
  line by line. So a Save cut a prompt over several lines to its first line, moved a value above the line that it takes
  a part from, and dropped a line with a missing quote. A file in another encoding stopped Odicto, Setup and Save.
- **A Save lays the file out as `.env.example` is,** as before. Settings that the example does not have go to the end, in
  the order of the person. Comments that the person wrote are lost. Rejected: changing the lines in place as the
  tray does, because then an older file never gets the notes of a newer release, and frozen tests expect this layout.
- **A value that takes a part from another line (`${NAME}`) is written out** when the new order would change it. A part
  from the computer's own environment stays a reference, because it may be another one at the next start.
- **A line that nobody can read stays, as a comment** (`#? `). Its open quote would take the lines after it along.
  The log names the line. It also names a word that is neither yes nor no.
- **One rule says which AI prompt counts** (`config.ai_prompt`). The page and Odicto each had their own, so after
  "Restore default" the page showed the old prompt again. The next Save moves a prompt from an old `.env`, or from the
  file it names, to `prompt.txt`. Until then the log says where the prompt comes from.
- **A number has one reader** (`config.read_number`), for the start, the page and Save. The page showed a context window of
  100, and Odicto used 256.

## Updates that need no second start (December, v1.15.0)

A person who installed with one click must get an update without a terminal. Before, a downloaded release
waited for a start from outside Setup (Setup's own lock refused it), and nothing said so.

- **One operation installs.** `launcher.py update --apply` waits up to 30 s for Setup to close, stops Odicto,
  then activates and starts through the same code as `run(["start"])`, with the same rollback. Setup and the
  tray both start it as their own process, so it outlives whoever asked. `apply.lock` lets one run at a time;
  the second one leaves and the first one reports. `manager.lock`, the launch lock, `setup.lock` and the
  instance lock still guard the activation itself. It leaves `update-result.json` (version, ok, one sentence,
  time), which Setup shows once and then deletes. The tray only reads it, and shows a failure once.
  Rejected: activating from inside Setup (it holds the lock that activation takes) or from the running app
  (it holds the other one).
- **It installs what the user asked for.** It takes the waiting release when automatic updates are off and
  when that version was rolled back before. Success clears `blocked_version`; a failure sets it as at every
  start. The tray does not offer a rolled-back release; Setup does, with "Try again".
- **The manager that runs the operation is the installed one.** So the rules below apply to updates made
  from the first release that has them.
- **Setup closes itself and comes back.** The route answers, then shuts the server down. The operation opens
  Setup on the same port without a second tab. The page asks `/status` every two seconds and reloads when the
  run id changes (the new server has a new page token). After three minutes it says how to open Setup. A
  Setup opened this way waits five minutes for its page.
- **The download stays one request.** `POST /updates` returns when the release is ready, and the page asks
  `GET /updates/progress` for the step meanwhile. `update --stage-only` names its steps and its reason for a
  failure on stderr; Setup owns the words. Rejected: a background job with its own state, for one button.
- **Start installs the waiting release** (with automatic updates on and no rollback), because Start from the
  menu does. With unsaved changes on the page it only starts, so a restart never loses them. Save's restart
  still passes `--no-auto-updates`.
- **After an update, `mic` and `speech-download` count as started**, nothing else. An unplugged microphone and
  a model that is still downloading say nothing about the new release. `speech` (the model did not load) does.
- **A new version is on trial until it has started once** (`trial` in `active.json`). Only the start that
  activated a release could undo it, so a broken one stayed after `odicto update`, after a start that another
  copy refused, and after a computer that went off too early. Every failure of the first start counts, an error as
  much as an exit code. While Setup or Odicto runs nothing can be switched,
  so a start then neither fails nor ends the trial for that reason. A release that never started is not the way back
  of the next one: the last release that did start stays it. Rejected: a restart that rolls back (Save asks for it,
  with Setup open).
- **Four things that this rule took for granted were wrong.** (1) The active release is good unless the caller says
  otherwise. The installer found the damage only after the update, when the damaged release was already the way back
  and the last good one was deleted. (2) A failed start ends with an exit code. An emptied file after a power cut,
  or an admin start that Windows never answers, is an error. (3) A release on trial has a way back. Its folder can be
  gone, or it can be the newer release that a rollback left. (4) A release that waits can be used. When its folder was
  damaged, the installer, `odicto update` and the check after a start all ended with an error, until a newer release
  was out. `tests/test_managed_trial.py` holds the rule now: it plays random orders of updates, starts, damage, power
  cuts and repairs, and checks after every event that a release that works is there to go back to.
- **The report names what is really there.** A check can bring a newer release while Odicto closes, so
  `update --apply` compares the active folder with the one before, not with the one that waited.
- **The newest release wins**, also over one that already waits. Without a connection the waiting one is used.
- **A release proves its files.** Staging writes `.odicto-files.json` (path, size and SHA-256 of every file,
  except `__pycache__`). `odicto install` installs the same version again, in a new folder, when a file is
  missing or changed, or when the release has no list. The damaged folder is never kept as the way back.
  Rejected: repairing in place (a half repair looks like a good release).
- **The running app looks for updates.** Every hour of wall-clock time it starts
  `update --automatic-stage`, which decides itself whether a check is due (every eight hours). Rejected:
  reading `automatic-check.json` in the app, a second copy of the manager's rule.
- **Windows command files stay readable.** Windows PowerShell 5.1 reads a script without a byte order mark in
  the old code page, and `cmd.exe` reads a batch file in the console's code page. So `bin\odicto.ps1` finds the
  private uv from its own folder (a uv from `PATH` with a letter outside ASCII is written with a byte order
  mark), and `%USERPROFILE%\.local\bin\odicto.cmd` names the launcher by the way from its own folder (`%~dp0`).
  When that way still has such a letter, the command is not added and the installer says so. Rejected:
  `chcp 65001` (it changes the user's console for good).
- **Proof.** `tools/ci_install_restart_check.py` asks Setup for Restart and for Install and restart in two staged
  releases, ends Odicto as a crash does, and stops it. CI runs it with real processes on all three systems. Only
  the dictation is a stand-in, because a CI machine has no microphone and gives no permissions. The page has no
  part in it. `tests/test_setup_security.py` asks every address that the page names through the page's own `fetch`,
  because the page once showed no token at two of them.

## A start that says what is wrong, and a Home that shows it (December, v1.15.0)

A person who installed with one click reads no log. Bugs 52, 53, 60, 62 and 63.

### The start

- **The AI service is not a start-up step.** It was step three of four, retried with backoff, so a
  stopped Ollama or a wrong setting kept dictation off. `_prepare_ai` now runs after "ready", and
  again at the next Ask AI or Polish while there is no client. Rejected: a background retry loop (it
  asks a slow or wrong service again and again when nobody wants AI); the step with a time limit (it
  still delays "ready"). Ollama is not started twice while the process we started still runs.
- **Ask AI without a client keeps a highlighted selection.** The words are an instruction about that
  text, so pasting them over it would destroy it. Without a selection the spoken words are pasted, as
  when the AI does not answer.
- **Shortcuts that cannot be bound are a waiting state** (`hotkeys`, exit 22), like a missing
  microphone. Every hook that did bind is removed before the next try, so no half set ever works.
  The sentence is made where the error is caught, because only there is the chord known. The health
  file carries `detail` only for this state. Polish and Bring back speech are extras: when another app has
  their key, Odicto starts without them and Home names the one that is off. A key that the keyboard does not
  have never comes free, so waiting for it kept dictation off for ever. It turns off only its own shortcut,
  because the rules in `app/shortcuts.py` cannot know every layout. Only the key of Dictate still waits.
- **Every refused start prints `Cannot start Odicto [code]:`.** The manager already reads that line.
- **A saved line never refuses anything.** The start, the check of a new release and Setup read the same
  `.env`, so one wrong word stopped all three, the page that could repair it included. The readers in
  `config.py` now make each line usable: a blank line is no line (a blank shortcut is off), an unknown
  word gives the default, a number out of range gives the default or the nearest limit. Rejected: a
  refused start with a sentence that names the page, because every other reader of the file needs the
  same sentence. Save still refuses such a number, because there the person sees the field.
- **Start, Save and Restart run the launcher in one place** (`_run_launcher`), so all three can show the
  reason it prints. It reads the output from a temporary file, not from pipes: the app that starts
  inherits the handles, so reading a pipe to its end would wait until Odicto quits.
- **Restart from Home is the restart that Save does.** `restart_odicto` raises only a reason, and each
  button puts its own sentence around it. Rejected: a second restart path to keep in step.

### Home

- **One state, at most one main button.** Restart is quiet, because a running Odicto needs nothing.
  A crash is shown with its time, and the date when it was not today.
- **The same state again writes nothing.** The page polls every few seconds; a rewrite would move the
  focus and make a screen reader repeat itself. Notice rows are rebuilt only when the list changes.
- **The leaf shows the state** (it was always "Listening"). It moves only while something happens;
  off is dim. Rejected: a leaf that is identity only (bug 60); motion in the ready state (movement
  with no news, and a frame loop while the page sits open).
- **An error message stays until it is closed.** 7 s was too short to read and act on. The same error
  again is one message. Esc closes the newest, unless a dialog, a menu or a recorder owns Esc.

### The graphics card

- **A saved `cuda` never stops the start.** It was a `RuntimeError` that the start retried for ever.
  No driver, a model that does not load, and a failed first decode (the usual missing CUDA library,
  which only shows there) all end on the processor, with a notice. `auto` falls back the same way and
  says nothing, because `auto` leaves the device to Odicto.
- **Setup offers Graphics card only after a check found one.** The check is the existing
  out-of-process probe, run in the background once per Setup, so no page waits for it; the page learns
  the answer from `/status`. A saved `cuda` stays in the list so it can be changed. A Mac is not
  asked. Rejected: probing while the page renders (seconds on a cold computer).

## An icon, a start at sign-in, and a way back after a crash (December, v1.15.0)

A person who installed with one line had a command and no icon. macOS gave the permissions to "Terminal", and
the start at sign-in ran as a helper named `uv` that had none of them. Bugs 1, 5 and 16 to 21.

### The Mac app

- **macOS gives a permission to the app that started a program,** and shows that app in System Settings. So
  `~/Applications/Odicto.app` starts everything: one name, one icon, one set of permissions.
- **Commands go through it.** `start`, `setup` and `restart` from a terminal, at sign-in or from a Setup whose app
  has closed leave a request file, open the app, and show the output and the exit code of what ran there
  (`mac_app.forward` and `serve`). `odicto open` in a terminal opens the app as a click does. A terminal that
  already has both keyboard permissions runs all of them itself, so nobody who used Odicto before must give a
  permission again.
- **It is built on the Mac** with `osacompile` and `codesign`, two programs of macOS itself. The same source gives
  the same signature on every Mac. macOS ties the permissions to it, so an update of Odicto never builds the app
  again. Only a new `mac_app.VERSION` does, and it costs every person three clicks. Rejected: a notarised app
  with an installer (a paid developer account); a Python bundle made with each release (new permissions with
  every update).
- **The app has no window and closes by itself.** Every 30 s it looks whether a program of this home runs.
- **Only the standard home has an app,** because the app finds the install through `$HOME`. An app of somebody else
  with this name is kept.
- **Proof.** `tools/ci_mac_app_check.py` opens the real app with a stand-in Odicto, on CI and on any Mac. It asks
  for no permission. Real consent dialogs need a person.

### One command behind every icon

- **Every icon runs `odicto open`:** start Odicto, and open Setup when it runs already or cannot start.
- **The Start Menu of an older install gets it too.** The first start that the manager of 1.15.0 runs changes the
  **Odicto** item from `start` to `open`, once (`install_shortcuts(refresh=True)`; the marker keeps a hash of what was
  written). Nothing else in the item changes, because its icon, name or key may be the person's own. It makes no item,
  because a missing one was deleted by the person.
- **After a rollback the icons still work.** 1.14 does not know `open`, so `launcher.py` turns it into `start` for a
  release before 1.15. For that, a start brings `launcher.py` itself up to date, on every system.
- **The installer repairs a damaged launcher.** It moves a file that Odicto did not write to `<name>.older`, or to
  `<name>.older2` when an earlier repair kept one there, and writes a new one. A start changes nothing then, because
  the person may have written that file.
- **Known limit.** On Windows 1.14 does not know the sign-in shortcut of 1.15. After a rollback its `odicto
  remove-autostart` leaves that shortcut in the Startup folder. 1.15 takes it over again.

### The Linux menu

- **Three entries, the same three as on Windows** (`manager.SHORTCUTS`). Each runs one command of the stable
  launcher, so an update never touches them.
- **A start makes them only once.** Their picture `odicto.png` in the managed home is written after them, and while
  it is there a start makes nothing. So an entry that the person changed or deleted stays so. The installer brings
  back what is missing, and keeps what was changed. Rejected: an owner mark in each file and a repair at every
  start, for files whose content never changes.
- **Only for the standard home,** so a second install never takes the entries of the first.
- **Known limit.** The desktop library of GNOME looks for the program before it turns `%%` into `%`, so it shows no
  entry when the path of the home has a percent sign in it.

### The start at sign-in

- **One switch and two commands, one function** (`managed_autostart.switch`), so all three say the same sentence. The
  page shows the switch on System and, since v1.17.0, as a word of the letter on Home. It is off after an install.
  Rejected: on by default, because nobody asked for it.
- **Windows gets a minimised shortcut.** The `.cmd` file of older releases opened a black window at every sign-in
  until Odicto was ready. The first start that the manager of 1.15.0 runs replaces it, when it is on and still the
  file that Odicto wrote.
- **A shortcut belongs to Odicto by its path in the receipt, not by its hash,** because Windows writes its own
  details into it. Every other entry is compared by hash, and a Linux entry also by its command, because the
  startup settings of a desktop write into the file.
- **The switch shows what the computer will do.** Task Manager and the startup settings of a Linux desktop can
  turn the entry off, and the switch reads both. Turning it on removes the mark of Task Manager.

### Odicto comes back after a crash

- **`data/dictation.pid` tells a crash from a stop.** A quit and a sign-out remove it, and a requested stop
  removes it after the process has ended. A crash leaves it. A stop after a crash removes it too, also with Admin
  mode on; without that the watcher started Odicto after the person had stopped it.
- **One small watcher for each start** (`tools/distribution/watch.py`, about 17 MB). It looks every 3 s whether
  the process lives, waits 3 s for a stop to finish, and starts Odicto as the icon does, without an update. After
  three starts in an hour it leaves Odicto off. `data/restarted.json` lets Home say for a day when it happened.
- **"Busy" is not a failed start.** A download of an update holds `manager.lock` for minutes. Every manager command that
  meets a held lock ends with code 76 (`EXIT_BUSY`). The watcher does not count such a start and asks again every 10 s,
  an hour at most, and Setup says that another command still runs.
- **A stop before the return wins.** The watcher passes `--after-crash`. With it the manager starts Odicto only when
  `dictation.pid` still names a dead process, and it looks while it holds `launch.lock`, which a stop holds too. A
  stop that comes while that start already runs is busy, as during every start.
- **A second watcher is harmless.** The start takes the locks, so one of the two finds a living Odicto and ends.
- **Known limits.** Ending Odicto in Task Manager or Activity Monitor counts as a crash. When a Linux session ends
  the X server first, Odicto cannot remove the file, and Home may name a stop that was a sign-out.
- **Rejected.** launchd's KeepAlive, a systemd unit and a Windows service: three systems that also bring Odicto back
  after the person stopped it. A guard inside the app, because the crash takes it along.

## The Setup page as a keyboard in soft light (December, v1.17.0)

The owner asked for two things: a look without hard borders and moving buttons, and a page that a person without
technical knowledge can use. `DESIGN.md` holds the rules of the page. This section holds the reasons, and what was
rejected.

### What a person meets

- **Home asks, the settings explain.** Home says which keys to press, shows them on a keyboard and lets the person try
  them. A letter of six sentences holds what most people change. Rejected: a switch for a "simple mode". A new person
  would have to find it, and there would be two pages to keep in step.
- **The server decides who gets the first questions** (`data-fresh`: no key is saved, and the engine, its model and the
  languages are the built-in ones). Only "Skip" is kept in the browser. Rejected: a mark in the browser alone, because an
  Odicto that works for months would ask again in another browser.
- **A question never writes into the form** (`openSheet`, `saveSheet`), so closing it costs nothing. It is a native
  `<dialog>`: the browser keeps the focus inside, closes it with Esc and gives the focus back. A click beside it does
  nothing, because the person may have typed a key. Its Save also sends the other changes on the page, because the page
  loads again after a Save.
- **A download comes before the Save.** Without its model Cohere gives way to local Whisper at the start, and a running
  Odicto does not change to it when the download ends.
- **What needs the AI is offered only when the AI can answer** (`aiWorks`). With a service chosen and no key saved, Home
  and Polish showed Ask AI and Polish as working.
- **A missing value is an error, never a silent yes.** A model without a list of languages counted as one that knows all
  of them, so a person who speaks English and Hindi was offered a model that does not know Hindi.
- **The page looks at the keyboard.** On many keyboards (German, French, Swedish) the sign `` ` `` has no key of its own, so
  the built-in shortcut cannot be pressed while Home said "Ready". Where the browser tells the layout, Home now says so
  and offers other keys. Rejected: another built-in shortcut, because nobody's keys may change with an update.

- **An answer counts in an older window.** `/status` carries a stamp of the settings. A question sends only what its page does
  not have as saved. When the stamp has moved, another window saved, and the question sends every answer. An answer is what the question
  showed: with the keys it also sent the AI shortcut and with "On this computer" the size of the model, so an older window put
  its own values over newer ones. Rejected: a reload by itself, because the person may have typed something.
- **A page can outlive its Setup.** Setup was opened again at the same address, and the older page got answers to `/status` but
  a refusal for everything else, because its token is old: a download bar stood still, and after an update that took more
  than three minutes the page never came back. The page now compares `run` in `/status` (`followRun`). It loads itself again
  only when it waited for an update and holds nothing unsaved. Else it says so and offers Reload, also inside a question.
- **What runs has one owner and an end.** Each wait of the page (a download, an update, a start, Ollama) has a limit, and
  says what to do when it is over. The server looks for the exit of a child process itself, not only when a page asks.
- **The status of a service decides the sentence of a key test** (`provider_health.connection_problem`). The words in the
  answer decided before, so a missing connection or missing credit was told as a wrong key. A test now asks real servers
  through the real libraries of each service. The text of the exception is never shown. It was the last resort, and showed
  `'ascii' codec can't encode characters` for a key with a curly quote, a web page of a proxy, or an address with its password.
  Only a sentence from a JSON answer is added, without the key in it. A text that can be no key (a space, a letter outside
  ASCII) is not even sent.
- **A new OpenRouter key is asked about itself** (`GET /key`) when no model is chosen. A chat with the standard model fails for
  an account without credit, although its key is right.

### The look

- **One line for each colour,** `light-dark(light, dark)`. A colour stood in four lists before, and tests kept them equal.
  The price is a browser from May 2024 or later (Chrome and Edge 123, Firefox 120, Safari 17.5).
- **The owner's wish is a test** (`TestLightInsteadOfLines`): no outline, no ring and no movement under the pointer. The
  lines come back only for "more contrast" and for High Contrast on Windows.
- **The stage of the pill sets `color-scheme: dark`,** so the dark side of the same tokens serves it on a light page.
  Rejected: its own set of colours.

### Focus and clicks

- **A control that works keeps the focus** (`setWorking` sets `aria-disabled`). With `disabled` the browser takes the focus
  away, so after a dozen kinds of presses a person who uses the keyboard stood at the top of the page again.
- **A list that is drawn anew gives the focus back** to the same place of the same row (`keepFocus`). While a download
  runs only its numbers change, because a list that was drawn anew each second could swallow a press on "Cancel".
- **A drawing takes no click.** In a draft the drawn keyboard lay over the main button of Home. Every picture looked right.

### How the page is tested

- **The whole page runs in Node** (`tests/page_fakes.js`): the real template, a small DOM and a clock, and a test that
  presses and types as a person does. Older tests take single functions out of the page and replace the rest by hand, so
  they never saw a fault between two functions. Rejected: jsdom or a browser in the gate, because the gate also runs on
  the owner's Windows computer and needs nothing but Python and Node.
- **The stand-in has the browser's bad manners too.** A control that was just hidden keeps the focus until the next paint,
  and then nothing has it. With that rule the tests found the lost focus at once. The stand-in knows no styles, so the
  page hides a part only with `hidden`.
- **`page_sweep.mjs` looks at the drawn page** in Chrome: it asks at five places of every control what the pointer would
  hit, and measures the contrast of every text. The gate knows only pairs of tokens, and two texts stood on a ground that
  nobody had paired. It is not in the gate, because it needs Chrome and 90 seconds.

### Known limits

- Safari and Firefox do not tell the layout of the keyboard. There Home cannot see that a key is missing.
- `Tab` in an open list goes through its options and leaves the list open after the last one.
- The Reset dialog and the large editor of the AI prompt are still overlays made by hand, which lock the scroll of the
  page behind them.

## What only the owner's Windows computer showed (December, v1.17.1)

v1.17.0 passed on three systems, and on its first day the owner reported a black window, a Setup that closed, a page that
was too bright and water that moved in jerks. Each cause was reproduced on that computer before anything changed. Setup that
closes is told above ("Setup from an admin-mode tray").

- **The black window was the crash watcher.** A venv's `python.exe` on Windows is a small launcher that starts the real one.
  With `DETACHED_PROCESS` the launcher has no console, so Windows makes a new, visible one for the real Python, and it stays as long
  as the watcher lives. It came only when the manager itself ran in the release's venv: after Save, an update or a crash.
  `CREATE_NO_WINDOW` gives a console that nobody sees and that the child inherits. The watcher outlives its starter all the
  same (12 of 12 heartbeats, four ways to start it). Rule: a Python child gets `CREATE_NO_WINDOW`, never `DETACHED_PROCESS`.
  The manager of the older release also makes the first start of v1.17.1, so `watch.close_window` closes that one window. On a busy
  computer it can be seen for up to 0.4 s, once: Windows opens it before any of our code runs.
- **A model download stood at 0 bytes.** Its thread that waits for the end of Setup sat in a read of stdin, and Windows holds
  every other use of that pipe until the read is over. Loading numpy looks at stdin. Without the thread the same download took
  14 s. The start of Odicto had this fault once, and only that place was mended. Now all children wait in one place
  (`parent_pipe.py`), and `test_parent_pipe` runs both workers with an open pipe.
- **Water jumped between 30 and 60 frames a second.** With other work on the computer a frame cost 5 to 6 ms there (1.3 ms on the Mac it
  was made on), above a fifth of a core (3.2 ms), and back under it as soon as there were fewer frames. Four changes: the ceiling is a third of one core, as on the
  Setup page; there is a step at 45 a second; the cost is what the quickest quarter of the last 40 frames took, because a frame that waits
  for other programs is no work; and a frame takes about a tenth less (the blur of the soft body, the light of the drops, the walls).
  Measured there in turns with `tools/hud_frames.py`, old then new: idle 55 to 63 and 62 to 63 frames a second, half of the
  processors busy 43 to 49 and 63, all of them busy 41 to 42 and 62 to 63, for 25 to 34 % of one core.
  The physics is the same, so the page's copy did not change. Rejected: fewer drops, which looks different, and more than
  60 frames on a screen of 160 Hz, which costs twice as much for a small pill.
- **The clock went in steps.** `time.monotonic()` moves every 15.6 ms on Windows (Python below 3.13), so about 3 % of the frames moved
  nothing and the next one twice as far. Motion now reads `perf_counter` (`indicator.clock`). A wait of 33 ms also took 47,
  because Qt's coarse timer rounds to the same steps, so the timer is a precise one while something moves.
- **The light page is softer.** The page went from a lightness of 0.966 to 0.940 and a list from 0.995 to 0.964, with a little more of the
  theme's colour. Text went darker by as much, and `test_setup_page_look` computes every pair again. The dark scheme did not change.
- **A held key takes colour at once.** It only went down by four pixels, which is easy to miss when the eye is on the desk. The colour
  lies in a layer of its own over the key, so it comes in the same picture as the press and fades after it.
