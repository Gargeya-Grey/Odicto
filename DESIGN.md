# Odicto design system

How Odicto looks, moves and speaks. It covers the **Setup page** (the web page on `127.0.0.1`) and the **pill** (the
leaf at the bottom of the screen, which the code calls the HUD).

When this file and the code disagree, the code is right. Repair the file in the same change.

| What | File |
|---|---|
| Setup page: markup, styles, script | `assets/setup_template.html` |
| Theme maths (Python) | `app/theme.py` |
| Pill: painter (all drawing) | `app/hud_leaf.py` |
| Pill: outlines (six shapes, as numbers) | `app/hud_shapes.py` |
| Pill: living voices (water, fire, silk, ripple) | `app/hud_voices.py` |
| Pill: window, state, timing, F7 words | `app/indicator.py` |
| Font | `assets/fonts/InstrumentSans-VF.ttf` (OFL, `OFL-InstrumentSans.txt`) |
| Logo | `assets/odicto-mark.svg`, `assets/odicto-icon.svg` |

The numbers of the page are not repeated here, unless a rule needs one. They stand in the styles at the top of the
template, one part of the page after the other.

---

## 1. The idea (read this first)

### 1.1 Who it is for

Odicto is for a person who has never heard of a speech engine or an API key. They open it, press two keys, speak, and
their words stand in the app in front of them. Every choice on the page is made for that person.

- **Home is enough.** It says which keys to press, shows where they are, and lets the person try it on the spot. The
  first start asks two questions (3.6).
- **The main path has no technical word.** Home and its questions never say engine, model, provider, prompt, GPU, local
  or cloud. "API key" appears there only as the name of a button that the person must find on the page of a service.
- **Everything else is one level down, never gone.** What most people need is in sight. What few people need stands behind
  "More choices" or in a closed list, on the page where they would look for it.
- **A wrong press costs nothing.** Closing a question saves nothing, a refused Save changes nothing, and what cannot be
  undone asks first.

### 1.2 The page is a keyboard in soft light

Odicto is a key that a person presses. So the page is made of keys, and light says which one is next.

1. **What you can press looks like a key.** It is a soft cap with a 3 px lower edge and no outline. A press moves it down
   and the edge goes. Everybody knows a key, and the page shows the one gesture that the product needs.
2. **A chosen key stays down.** It has a tint, no edge, and a lit disc with a check. So a choice is told by its place, by
   its mark and by its tone, and it can be seen without the colour.
3. **The lit key is the one to press next. A view has one at most.** While Odicto is off, **Start Odicto** is lit and the
   drawn keyboard is dark. While it is on, the keys of the shortcut are lit on the drawn keyboard and no button is. In a
   question the button that uses the answer is lit. The save bar and a question are layers of their own, so each may
   have a lit key. When everything is lit, nothing says what to do.
4. **Light, not lines.** Parts differ by tone and by a soft shadow. There are no outlines, rims, hairlines, sunken fields
   or glowing bars, and no labels in capitals. A 3 px gap keeps the rows of a list apart. Lines made the earlier page
   hard and busy. They come back only for a person who asks the system for more contrast (3.11).
5. **Under the pointer only the tone changes.** It changes at once and fades out in 160 ms after the pointer has left.
   Nothing moves and no ring appears, because a pointer crosses many parts on its way to one.
6. **What needs the person comes first.** On Home a notice stands above everything else. A dot, and amber, stand only where
   something is missing. A new version is good news, so its dot is blue.
7. **One thing at a time.** A question, a running job, a result, or a service without a key hides what it does not need.
8. **A wait says how far it is and how long it still takes.** A line that only moves is for a wait that nobody can measure.
9. **One colour, one dial.** Everything themed comes from a hue `--h` and a chroma factor `--k` at a fixed *lightness*. So
   a new theme changes the taste and never the contrast. Amber, soft red, moon blue and the logo keep their hue in every
   theme, because they carry a meaning.
10. **A mark is never colour alone.** Good is a filled dot, a warning a ring, an error a diamond, news a blue dot. Words
    stand beside it.
11. **Motion answers a touch, or shows that something lives.** A key goes down, a knob slides, a layer arrives. Only four
    things repeat: a spinner, a line without a measure, a switch that waits, and the pill.
12. **What lies over the page never moves the page.** The save bar, messages, menus and questions are fixed layers with a
    lighter tone.
13. **No press loses the focus, and every click arrives.** A control that works is switched off with `aria-disabled` and
    keeps the focus. A drawing takes no click.
14. **The page hides a part in one way, with the `hidden` attribute.** So a test, a screen reader and the eye agree on
    what is there.

What holds these rules: `tests/test_setup_page_look.py` (1 to 5, 9), `test_setup_structure.py` (3, 6, 7, 10),
`test_setup_home.py`, `test_setup_sheet.py` and `test_setup_subtitles_use.py` (1.1, 6 to 8, on the whole page),
`test_setup_narrow.py` (widths), `test_setup_focus.py` (13), and `page_sweep.mjs` of the verify skill (13 and the contrast,
in a real browser).

### 1.3 The pill is a leaf that lives

The pill floats over other people's windows while the person looks at their text. Its rules are its own, and section 4
gives the numbers.

1. **A leaf is soft and precise at once.** Glass and light for the soft part, veins, a stem and whole pixels for the
   precise part. The stem is the 2 px bar that says "here".
2. **Pixels land on pixels.** The small marks (voice squares, counting dots, the AI glyph) have every edge on a whole
   *device* pixel. The stem's place and the line of the text are snapped to the device grid too, so they do not shimmer.
3. **Time, not frames.** Entry, exit and size follow the time that has passed, with exact end values, so they look the
   same at 30 and at 144 pictures a second. The clock of the voice and of the stem is capped just above the longest normal
   wait (4.11), so a frame that comes late makes them pause and never leap.
4. **It leaves the way it came, in reverse.** It opens seed, stem, bud, words, and closes words, bud, stem, seed (4.8). An
   exit that starts in the middle of an entry never grows first.
5. **Idle is quiet.** When nothing moves it ticks four times a second on a finished picture. The canvases of the page stop
   when nobody looks, and the page asks for the status once a minute while its tab is hidden.
6. **It is dark in every scheme.** Its glass is built for a dark body. On the page it therefore stands on a dark stage.

### 1.4 Quick checks for anything new

1. Can a person who has never used Odicto say within two seconds what to press next?
2. Squint. Is one thing lit, or do several compete?
3. Set `--k` near 0 (Graphite). Can you still see what is chosen?
4. Has it a look for each state: at rest, under the pointer, pressed, focused, chosen, working, off, failed?
5. Is there a line? Use a tone.
6. Does it hold at 390 px, in light and in dark, with motion off, and in High Contrast?
7. Read its words to somebody who does not work with computers.

Then run `page_sweep.mjs` (`.agents/skills/verify-odicto/SKILL.md`). A picture does not show that something lies over a
button.

---

## 2. Foundations

### 2.1 Font

- **Instrument Sans** (variable, 400 to 700), shipped with the app. The page makes no request to the network.
- `--font` and `--mono` hold the fallbacks. Mono is for what a person copies or compares letter by letter: a key, an
  address, the id of a model, a log.
- Sizes are in `rem`, so the text size that a person sets in the browser counts. A box with text has no fixed height.

### 2.2 Type scale (Setup page)

| Role | Size | Weight |
|---|---|---|
| Title on Home | 2 to 3.25 rem, with the window | 600 |
| Title of a page | 1.75 to 2.25 rem | 600 |
| Title of a question | 1.625 rem | 600 |
| The letter on Home | 1.25 to 1.625 rem, line 2.25 | 500, its keys 600 |
| Section | 1.25 rem, sentence case | 600 |
| Row title, name on a card | 1.0625 rem | 600 |
| Body, input, button | 1 rem (big button 1.125, small 0.9375) | 400, button 600 |
| Support text | 0.9375 rem, `--muted` | 400 |
| Second line of an option, hint under a name | 0.875 rem | 400 |
| Chip, key in a text, time stamp | 0.8125 rem | 500 to 600 |

Reading text is 0.9375 rem (15 px) or more. Headings are balanced (`text-wrap: balance`) and never cut with an ellipsis.

### 2.3 Colour tokens

Each colour is one line in `:root` of the template, as `light-dark(on a light page, on a dark page)`. A themed colour is
`oklch(L calc(C * var(--k)) var(--h))`. The server writes `--h` and `--k` into the page, so the first paint has the right
colour.

| Tokens | What they are for |
|---|---|
| `--canvas`, `--sky` | the page and the light that falls on it from above |
| `--surface`, `--field`, `--float` | a list or a panel, a place to write, what lies over the page |
| `--raise`, `--raise-hi`, `--edge` | a key: its top, its top under the pointer, its lower edge |
| `--lit`, `--lit-hi`, `--lit-edge`, `--on-lit`, `--glow` | the lit key |
| `--cap`, `--cap-top`, `--cap-edge`, `--legend` | a drawn key: a keycap in a text, the keyboard on Home |
| `--press`, `--lit-press` | a drawn key, and a lit one, while the real key is held |
| `--text`, `--muted`, `--faint` | what a person reads, what supports it, a hint |
| `--accent`, `--tint` | a link, the caret, the word that can be changed; the ground of what is chosen |
| `--logo-stem`, `--warn`, `--danger`, `--moon` | the logo, amber, soft red, moon blue. The same hue in every theme |
| `--stage`, `--stage-glow` | the dark ground of the pill, in both schemes |
| `--hover`, `--row-hover`, `--chosen`, `--ring`, `--off`, `--knob`, `--shadow…`, `--scrim` | mixed from the ones above |

- A rule uses a token and never a colour of its own. The few exceptions are the video frame of Subtitles and the swatches.
- The page and the pill share only the colours with a meaning: in the dark scheme `--logo-stem`, `--warn`, `--danger` and
  `--moon` are the pill's. Everything else is chosen for a page that is read, not for a pill that is glanced at.
- **A light page is not white.** The page has the lightness 0.94, a list 0.964, and nothing is above 0.975. Pure white shone in the
  eyes. Every ground keeps a little of the theme's colour.
- An amber or red text needs a ground that it was measured on: a chip mixes 14 % of the colour into `--float`.

#### 2.3.1 Light and dark

`<html data-scheme="system|light|dark">` chooses the scheme. The server seeds it from `SETUP_SCHEME`, so nothing flashes.
`:root` has `color-scheme: light dark`, and a forced choice narrows it. The browser then picks the side of each
`light-dark()`, and its scroll bars and pickers follow.

- **No scheme is the base.** A new colour gets both values, and both are looked at.
- **A dark part on a light page** (the pill's stage, the small screens of the voices and shapes) sets `color-scheme: dark`
  together with its own background *and* its own text colour. Then every token inside takes its dark value.
- **The contrast is computed.** Text has 4.5:1 on every ground it stands on, in every state. A mark that says what a
  control is (the caret of a field, the disc, a dot, the knob) has 3:1. `tests/test_setup_page_look.py` and
  `tests/test_theme.py` compute it for both schemes, five themes and eight custom colours. `page_sweep.mjs` measures it on
  the drawn page.
- **The page needs a browser from May 2024 or later** (`light-dark()`, `oklch()`). An older one shows black on white, and
  everything works.

### 2.4 Themes

| Name | Hue | k |
|---|---|---|
| forest (default) | 165 | 1.0 |
| ocean | 232 | 1.0 |
| plum | 318 | 0.95 |
| ember | 32 | 1.0 |
| graphite | 230 | 0.12 |
| custom `#rrggbb` | the colour's own OKLCH hue | `clamp(chroma / 0.13, 0.08, 1)` |

- A custom colour with chroma below `0.02` is grey. It takes Graphite's hue (230) and `k = 0.08`.
- Setting: `THEME_COLOR=forest|ocean|plum|ember|graphite|#rrggbb`. Blank or unknown means forest.
- The colour is independent of the scheme: `SETUP_SCHEME=system|light|dark` (default `system`) is a separate setting
  for the page only. It is written by its own route (`POST /page-scheme`, token-checked, one key, no restart),
  never by Save, so it cannot be clobbered and never raises the save bar.
- Never changes with the theme: `--logo-stem`, `--warn`, `--danger`, `--moon`, and in the HUD
  `INK` (text colour). They carry meaning.
- The HUD uses the same idea in Python (`app/theme.py`). Each Forest leaf colour keeps its
  **lightness**, takes the theme's hue, and has its **chroma multiplied by `k`**. If the result
  leaves sRGB, **chroma** is lowered (by bisection, 24 steps). Lightness is never changed.
  So any theme keeps Forest's light and dark, and the label stays readable.
  The page repeats this maths in JS; `tests/test_theme.py` keeps the two equal.

### 2.5 Shape and space

| Radius | For |
|---|---|
| 30 and 24 px (`--r-group`) | a question; a list, a panel, the stage |
| 18 px | a card, a message, a menu |
| 14 px (`--r-control`) | a button, a field, an entry of the header or of a list |
| 10 px (`--r-option`) | a small thing inside a control |
| 999 px (`--r-pill`) | a chip, the track of a switch, a bar |

- An inner radius is the outer one minus the gap between them.
- Near things belong together: 3 px between the rows of a list, 12 px between cards, 14 px under a section title, 40 px
  between sections, 76 px between the parts of Home.
- A row is 72 px high or more. A button is 46 px high (big 56, small 40), a field 50 px, an entry of the header or of the
  list 44 px, a switch 60 × 44 px. With a finger (`pointer: coarse`) the small ones grow to 44 px. A control that must look
  smaller than 32 px gets its size from an invisible `::after`.

### 2.6 Motion

One curve, `--ease: cubic-bezier(0.23, 1, 0.32, 1)`, and three durations.

| Token | Value | For |
|---|---|---|
| `--t-fast` | 90 ms | a key goes down. The colour of a held key on Home comes at once, and goes in `--t-med` |
| `--t-med` | 160 ms | a tone fades out, a knob slides, a menu opens, a page fades in, a layer leaves |
| `--t-slow` | 280 ms | a layer arrives, a bar grows |

The check that draws itself and the short shake of a failed test take 360 ms.

- Only `transform`, `opacity` and colours move. Nothing in the flow of the page animates its size.
- A layer leaves faster than it comes. A menu closes at once, because a person who chooses is in a hurry.
- A question enters with `@starting-style`, and its `transform` stands inside `prefers-reduced-motion: no-preference`.

Appearance has three levels, kept in the browser as `odicto-setup-motion`:

| Level | Effect |
|---|---|
| **Full** (default) | as written |
| **Reduced** | `html[data-motion="reduced"]`: 60, 90 and 120 ms |
| **Off** | `html[data-motion="off"]`: no animation and no transition. A canvas draws one still picture |

When the system asks for less motion, the page stays still whatever level is chosen, and says so under the control.

### 2.7 Icons

- Thin and round, in the style of Lucide: `viewBox="0 0 24 24"`, no fill, stroke `currentColor` 1.75, 20 px.
- They are symbols at the top of the template and are used with `<use href="#i-…">`. A new one is a new `<symbol>`.
- An icon stands where it helps to find a place in a list: the settings. The three places in the header are words, and a
  button says what it does in words.
- The icon of Subtitles must not look like the one of Shortcuts, so Subtitles has none.

### 2.8 Logo

Five round-capped lines that fan out like the veins of a leaf (`assets/odicto-mark.svg`), in `--logo-stem`: `#8edcbb` on a
dark ground and `#237356` on a light one, the same hue. The logo never follows the theme.

In the header: the mark at 28 px, 10 px of air, the word `odicto` and a dot in `--logo-stem`. Under 720 px the word goes. The
favicon is the mark on a `#1b1d20` rounded square in both schemes.

---

## 3. Setup page

### 3.1 Places

```
┌──────────────────────────────────────────────────────────────┐
│ mark odicto.        Home  Subtitles  Settings          ● On  │  header, 84 px, stays
├──────────────────────────────────────────────────────────────┤
│   list of the settings   │   title and one sentence          │
│   (only on a setting)    │   sections                        │  column 760 px, Home 1000 px
└──────────────────────────────────────────────────────────────┘
```

- **Three places, in words.** Home is where a person starts and mostly stays. Subtitles is a tool of its own. Settings holds
  the rest.
- **The status** at the right says On, Starting or Off, with a dot, and leads to Home.
- **Settings** opens as a list that says what is set now (Speech: "Whisper on this computer, Higher"). A setting has that list at
  its left side. At 900 px and less it has a way back above its title instead.
- **One order everywhere**, in three groups: Speech, Shortcuts. AI, Polish, AI prompt. Connections, Appearance, Updates,
  System. First how a person speaks, then what the AI does, then the rest.
- **The header covers what scrolls under its words** and fades out only below them.
- Under 720 px the word of the logo and the word of the status go, rows wrap, and a control stands under its text. Nothing
  is wider than the window at 390 px.
- A change of the page scrolls to the top, fades in, writes the address (`#speech`) and the title of the window, and gives the
  focus to the new title.

### 3.2 Keys

All of these take their press, their tone under the pointer and their chosen state from one rule. A new kind of key joins
the selectors of that rule and of the block "under the pointer", and sets `--top`, `--top-hi`, `--low` and `--drop`.

| Kind | Look |
|---|---|
| `.btn` | a cap. `.big` on Home, `.small` in a row |
| `.btn.primary` | the lit key, with a glow under it |
| `.btn.tertiary` | words only, a tone under the pointer. For the way out (Skip, Discard, Restart) |
| `.btn.danger` | red words |
| `.btn.recording` | it listens for keys: the tint, "Press keys..." |
| `.word` | a word of the letter on Home that can be changed, in the accent. Amber when something is missing |
| `.pick-card`, `.provider-card`, `#sub_engines .choice` | a choice with a name, a sentence and a disc |
| `.tongue` | a language |
| `.look` | a voice or a shape of the pill: a key with a small dark screen that shows it |

- **A key that works** says so (a spinner and a word in "-ing"), takes no second press and keeps the focus:
  `setWorking(control, on)`. It is never `disabled`, because a browser takes the focus away from a disabled control.
- **`disabled` is for what cannot be done now**, and the reason stands beside it.

### 3.3 Fields, switches and lists

- **A field** is a soft fill with a caret that waits at its start. The caret goes when the real one is there. In use it has a
  soft 2 px ring. A key field is mono and has Show and Hide.
- **A list** is a drawn button over a real `<select>`, so the form, its values and its events stay the browser's own. The menu
  lives on `<body>`, opens upwards when there is no room below, and has a search field from eight options on and for every
  list of models.
- **A switch** is lit when it is on, with its knob at the right. While it works its knob breathes, and it shows the true state
  when the answer is there.
- **Two or three choices** stand side by side. One knob lies under the words and slides.
- **More choices that must be seen** are pictures (`.look`): a native radio lies over each, so arrow keys, value and name come
  from the browser.
- **Keycaps**: a shortcut is always shown as keys, `[Ctrl] [Shift] [F7]`, and named in words for a screen reader ("Backtick",
  not `grave`). On a list they stand on a small ground of their own.

### 3.4 Sections and rows

- A page has a title and one sentence. A section has a title in sentence case, at most one note at its right, and a list.
- A list is one shape in parts: `.group` with rows. The gap between the rows shows the page.
- A row has a title, one line of help and a control at its right. A wide control goes under the text (`.row.block`).
- `details.more-choices` holds what few people need. `details.disclosure` is a long list that says how much is in it
  ("Manage downloaded models (2 of 6)").
- **Chips** say what a thing is: tint for good, neutral for a fact, amber for what is missing.

### 3.5 Home

From the top: what needs the person, what to do, the keyboard, the paper, the letter, more that Odicto can do.

- **The title is the answer.** "Odicto is off." with a lit **Start Odicto**. "Press [Ctrl] [`] and speak." with the two keys lit
  on the keyboard. "Odicto finds no microphone." with a lit **Choose a microphone**. One line below says what to do, and one
  button does it. `renderStatus` has one entry for each state, and `tests/test_setup_home.py` holds the words.
- **Start answers at once.** The page says "Odicto is starting." before the first answer, asks every second until it runs, and
  then puts the caret into the paper.
- **The keyboard** is a picture of *this* computer's keyboard where the browser tells its layout. It shows the keys to press,
  and a key that is pressed on the desk goes down on it and takes colour (`--press`) in the same picture. When the shortcut needs a key that this keyboard does not have, Home
  says so and offers other keys. It takes no click. In a narrow window it moves until the lit keys are in sight.
- **The paper** is a real field to try it in, with the pill standing on it.
- **The letter** says the whole setup in a few sentences: "When I press [Ctrl + `], write what I say. I speak [English]. Listen [on
  this computer]." A press on a word changes it, mostly with one question (3.6). Nobody needs to know on which page a setting
  lives.
- **More you can do** lists only what works now. Without an AI it has one line with **Turn on**, instead of three keys that
  would do nothing.
- **Notices** (`config.notice`) and a waiting update stand above the title, each as one sentence and one button.
- **The pill on Home** shows the true state: dim while Odicto is off, moving while Odicto starts, listens or writes, and
  otherwise still.

### 3.6 Questions, and the first minute

A question is a native `<dialog>` with a title that asks, choices as cards, and one lit button that uses the answer.

- It asks one thing: which keys, which languages, where Odicto listens, whether an AI helps, or the key of one service.
- It never writes into the form behind it. Its last button saves the answers, together with other edits that wait. Closing it
  with × or Esc saves nothing and stops a download that it started. A click beside it does nothing, because half an answer is
  easily lost.
- An answer that cannot work leads on. A person who chooses Hindi while an English model listens is asked where Odicto should
  listen, with the reason. A choice that needs a download shows the download, and saves by itself when it is complete.
- The step "Connect Groq" is the same for every service. It leads a person through the page of the service in three steps, and
  tries the key before it saves it. A service without a page for keys, or without a free account, does not promise one.
- An answer that works today stays the marked answer, also when another one would be recommended to a new person.
- **The first minute**: on a new install Home says "Talk instead of typing." and asks two questions, which languages the person
  speaks and where Odicto listens. It recommends what fits the languages. A last step comes only when the answer needs a
  download or an account. After **Skip** nothing asks again. After the last answer Odicto starts, and the caret waits in the
  paper for the first words.

### 3.7 The settings, page by page

- **Speech**: microphone, languages, speech engine, names and special words, live captions, the settings of the chosen engine,
  local models. The order is how many people need it. The same model has one name on the whole page ("Draft (English) · 75
  MB"); its id is the second line of an option.
- **Shortcuts**: how to start and stop, then the keys in the order of use. The keys that this page does not change stand in a
  group of their own, "Fixed keys", with the name of the setting in a tooltip only.
- **AI**: the services as cards. A service without a key shows one button, **Connect Groq**, and hides model and options. The
  options that few people need stand behind "More choices".
- **Connections**: one row for each key, with what it is used for. "Get a key" opens the question of 3.6.
- **Updates**: one row with the version and one button. The button names the next step ("Install 1.17.0 and restart").
- **System**: start with the computer, administrator mode (Windows), about, and Reset. **Reset** asks in a dialog that lists
  everything it does, with the safe button first and focused.

### 3.8 Appearance

The page where a person chooses the look. "This page changes at once; the pill changes when you save."

1. **This page**: Mode (System, Light, Dark) and Motion. They apply at once and need no Save.
2. **Preview**: the pill on its stage. The stage stays under the header while the choices below it scroll, on a window that is
   700 px high or more, and only in the block it serves (`.pill-zone`). A small switch shows **Dictate** (a close-up: enter
   0.62 s, Listening 5 s, Transcribing 1.2 s, Done 1.2 s, exit 0.5 s, then a gap of 0.5 s) or **Live** (the long F7 leaf with
   its words, 4.10: Listening 8.6 s, Transcribing 1.1 s, Done 1.2 s).
3. **Colour**: six leaves as swatches, a `radiogroup` with one tab stop. The page and the preview change at once.
4. **Dictation pill**:

| Setting | Options (value: label, hint) |
|---|---|
| Voice `HUD_WAVEFORM` (six pictures) | `water`: Water, "drops that jump with every syllable" · `fire`: Fire, "a flame that grows with your voice" · `silk`: Silk, "three fine threads, calm and clean" · `ripple`: Ripple, "rings across a field of dots" · `reach`: Reach, "rows that reach left" · `stream`: Stream, "your voice flows left over time" |
| Shape `HUD_SHAPE` (six pictures) | `leaf`: Leaf, "soft tip" · `capsule`: Capsule, "round ends" · `drop`: Drop, "a glass globe for the voice" · `sprout`: Sprout, "two leaves on one stem" · `split`: Split, "voice and text apart" · `slate`: Slate, "slanted ends" |
| Texture `HUD_TEXTURE` | `veins`: Veins, "fine leaf veins" · `plain`: Plain, "no veins, faint grain" |
| Edge `HUD_EDGE` | `rim`: Light rim, "a thin light edge" · `soft`: Soft, "almost no edge" |
| Size `HUD_SIZE` | `1x` normal · `1.3x` a little larger · `1.5x` larger |

- A picture of a voice shows it in the chosen shape, and a picture of a shape shows the chosen voice, so the pair is always
  seen together. It is still, at a loud word, and plays while it is pointed at or has the focus. Twelve leaves that all move
  would be noise.
- The voice is real: five bands of a spoken sentence, one value every 64 ms, as the recorder gives them.
- The canvases run with `requestAnimationFrame`, at 60 pictures a second or fewer (4.11), and rest when nobody looks: scrolled
  out of the window, in a hidden tab, or a minute after the last pointer, key or scroll. With motion off every leaf is one still
  picture at a loud word.
- The styles give a canvas its size. The script gives it the pixels that the screen has there, so nothing is squashed.

### 3.9 Subtitles

- **The recording comes first.** The drop zone is the page. Below it one closed line says how Odicto listens ("Odicto listens on
  this computer. Higher quality. It finds the language by itself."). It opens when a choice is needed.
- **One thing at a time**: the drop zone, or the question whether the audio may go to a service, or the wait, or the failure, or
  the result.
- **The question** names the service and shows the address in mono. Nothing is sent before **Send the audio**.
- **The wait** shows four steps, a bar and the percent, and Cancel.
- **The result** has one lit button, **Save subtitles**. The text can be read, played and corrected in place. Everything else a
  specialist wants (find, replace, shift the times, other files) is there, and quiet.
- **A failure** says what happened and what helps, with each other way as a button ("Use this computer"). What was finished
  before it stopped can be saved.

### 3.10 What lies over the page

All of it has the tone `--float`, the shadow `--shadow-float` and no line.

| Layer | Place | It goes when |
|---|---|---|
| Save bar | bottom, under the column | every field has its old value again, or after Save |
| Message | top right, under the header | after 7 s, and it waits while the pointer or the focus is on it. An **error** stays until it is closed |
| "Setup lost its connection" | bottom | the next answer comes. Shown after two failed polls |
| Menu | at its button | a choice, Esc, a click elsewhere |
| Question | middle | an answer, ×, Esc |
| Prompt editor, Reset | middle, with a scrim | its buttons, Esc, a click beside it |

The order from below: header 20, save bar 70, dialogs 90, messages 95, large prompt editor 96, lost connection 99, menus 200.
A question is in the browser's top layer, above all of them.

### 3.11 Focus, screen readers, contrast

- **The focus ring** is 2.5 px of the accent, 3 px away, for the keyboard only (`:focus-visible`). A row draws it inside, with
  round corners. A title that got the focus by script shows none.
- **After a press the focus stays where the person goes on.** A choice in a list gives it back to the button of the list, unless
  it opened a field. A list that is drawn anew gives it to the same place of the same row (`keepFocus`). A closed editor gives
  it back to the button that opened it. `tests/test_setup_focus.py` presses every control of every page.
- **The focus is never under something that floats.** The window has a `scroll-padding` for the header and the save bar, and the
  choices under the sticky stage have a `scroll-margin`.
- **More contrast** (`prefers-contrast: more`): the quiet texts get the colour of the text, and every control gets a line.
  **High Contrast** (`forced-colors`) paints over every tone, so lines say what a control is and a 3 px `Highlight` line says
  what is chosen or lit.
- Real buttons, inputs, `<dialog>` and `<details>`. A control that says only "Change" or "Download" has a name with its target
  ("Change the Dictate shortcut").
- A change of the state is said once (`role="status"`). The same state again writes nothing.
- The first Tab reaches "Skip to the page".

### 3.12 Behaviour to keep

- **Save.** The bar shows only while a field differs from what the page loaded with. Save sends only those fields. A refused
  Save changes nothing, says so, and puts each reason under its shortcut. A lost answer never claims a result.
- **Recording a shortcut.** The keys appear as they go down. The first key that is no modifier ends it, without a wait for the
  release, because macOS hides the release of a key under Cmd. Esc, a click elsewhere, another window or 8 s give the old
  shortcut back. The check comes at once, and a refused shortcut gives way to the one before it.
- **Keys of a service.** A saved key shows as dots, and the page never gets the key itself. The chip beside its name says the truth
  at every moment: No key, Saved, Not saved yet, Replaces saved key.
- **A connection test answers once**, beside its button: Testing, Connected, or Failed with a sentence that says why.
- **What needs the AI is offered only when the AI answers** (`aiWorks`).
- **A list that arrives late is no edit** (`withoutEdit`).
- **The page asks for the status** every 4 s, every second while a Start or Restart runs, every 0.6 s while the person tries it on
  the paper, and once a minute while the tab is hidden. It asks once more when the tab comes back.
- **A model list** has the newest first, says what the default is by name, and ends with "Custom...", which opens a field.
- **The prompt editor** fills the window, so there is no scroll field in a scroll field.
- **Closing the last tab ends Setup** (`/bye`). Odicto goes on.

---

## 4. HUD: the leaf

A small pill at the **bottom centre** of the screen. It opens like a bud, shows what Odicto
is doing, and closes. It is one frameless, always-on-top, **click-through** Qt window that never takes focus (so it can
never steal a keystroke or a click from the app you are dictating into), and that paints
a single `LeafFrame` per tick. `app/hud_leaf.py` paints, `app/hud_shapes.py` knows the six outlines, `app/hud_voices.py`
moves the living voices, and `app/indicator.py` owns the clock. "Leaf" is the name of the pill in every shape.

### 4.0 Why the HUD feels alive (the understanding behind the numbers)

The HUD is seen for one or two seconds at a time, while the user's attention is on something
else. It must therefore be **glanceable, honest, and gentle**. These ideas explain nearly every
number in this section.

- **It is a plant, so it grows and it breathes.** It opens like a bud and closes in reverse.
  While waiting, a light moves *along* it. While listening, its glow follows the voice. Nothing
  moves in lock-step: each of the five voice rows has its own rhythm, because the eye reads unison as a
  machine and offsets as life.
- **State is told three ways at once**: the **stem** (shape), the **label** (words), the
  **accent colour** (jade, moon blue for AI, amber, soft red). Any one is enough, so the
  HUD works on a small, bright, or colour-blind screen.
- **Sound becomes something alive, inside the leaf.** The energy of the speech goes into a small thing that is held in the
  leaf: water that splashes, a flame that is fed, threads that swing, a field of dots that a ring runs through. Each has a
  past: what was thrown up has to fall. So it moves like matter, not like a meter. The voice never leaves its vessel.
- **Fine marks, many of them.** Two hundred and eighty small drops read as water; forty large ones read as balls. When
  motion must look continuous, make the parts smaller, not the movement larger.
- **Waiting is quiet, results are sharp.** While Listening/Working the label ink is dimmer
  (`0.78`); when there is a result it brightens (`0.92`). The eye is pulled to the answer.
- **Mood lives in the tip.** The tip droops a little (6 % of the height). On error it droops
  more (11 %) and the body takes a faint red wash. A notice takes a faint amber wash. This is
  a small, human cue: a leaf that sags.
- **Done is a small celebration, not a fanfare.** The stem folds into a check that draws
  itself, and one seed of light drifts up and fades. It lasts about a second.
- **Never in the way.** Click-through, no focus, bottom centre, small, transparent, and it
  leaves fully after use. It does not bounce, flash or pulse at the screen edge.
- **Crisp over smooth where it matters.** What stands still or steps is crisp: the pixel rows, the dots of Ripple, the AI
  glyph and the label dots are drawn *without* antialiasing, on whole device pixels. What glides is smooth: a drop, a
  spark or a thread moves less than a pixel in a frame, and on whole pixels it would jump. So are body, shadow and glow.
- **It is a guest on the computer.** Its frames take about a third of one processor core at most, on a slow computer too (4.11),
  and nothing at all while it is hidden.
- **Length follows the words.** The pill's width follows its label (voice room + label +
  insets), and when the label changes the width *springs* to the new size. In normal use it
  does not jump, and a spring that starts from rest does not overshoot (the exact snap rule
  is in 4.9).

### 4.1 Anatomy

```
   ╭─────────────────────────────────────────────────────╮
  <  ≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈≈ the voice     │ stem   Listening ▪▪▪  )
   ╰─────────────────────────────────────────────────────╯
   tip (left)   voice room 84 px                 stem   12   label    inset (right, round)
```

Left to right: a **soft pointed tip** (drooping slightly), the **voice**, the **stem** (2 px bar with
halo), 12 px from the stem to the **label** (or, with F7, to the words, 4.10), 18 px inset, then a fully round right end.

The voice room is **84 px measured from the stem's centre to the leaf's left edge**. A living voice fills it up to the
walls. The pixel rows start 8 px from the stem's centre (about 7 px of air beside the bar), their 23 columns (pitch 3 px,
cell 2 px) span 68 px, and the last ~8 px are the tip end.

| Constant | Value |
|---|---|
| Leaf height | 36 (F7 with two lines: 56) |
| Stem height / width | 32 / 2.0 |
| Voice room (stem centre to left edge) | 84 |
| Stem gap (stem centre to first voice cell) | 8 |
| Tip length | 58 (capped at 40 % of width) |
| Text gap (stem to label) | 12 |
| Right inset | 18 |
| Label font | Instrument Sans, 13 px, Medium |
| F7 words | 384 px of room, 15 px Medium, line pitch 20 |
| AI mark width + gap | 14 + 10 |
| Listening dots width | 17 |
| Entry rise | 12 px |
| Tip droop | 0.06 (error 0.11) × height |
| Tip soft-round radius | 4 |

Width = `84 + 12 + labelWidth + 18` (voice room from the stem's centre, stem to label, the
label, right inset), and 26 px more in Sprout, 11 px more in Slate. The pill grows and shrinks with its label.

### 4.2 Palette (Forest; other themes recolour via OKLCH)

| Name | RGB | Use |
|---|---|---|
| `jade` (accent) | 142, 220, 187 | the voice, stem, glow, seed |
| `surface_top` | 27, 64, 46 | body gradient, top |
| `surface_bottom` | 9, 31, 22 | body gradient, bottom |
| `cool` | 3, 18, 24 | darker, cooler tip |
| `vein` | 205, 245, 222 | vein lines |
| `sheen` | 225, 255, 238 | light along the top |
| `rim` | 215, 250, 230 | 1 px edge light |
| `glint` | 240, 255, 248 | label shimmer, seed core, light on water |
| `stem_hi` | 244, 255, 250 | stem centre line |
| `bead` | 238, 255, 248 | Transcribing bead |

Fixed in every theme: `warn` 242,194,122 · `danger` 242,163,155 · `ink` (label) 231,229,223 ·
`moon` (AI) 178,214,244. Fire is the one voice that brings colours of its own (4.4).

### 4.3 Materials, bottom to top

The body is built as three cached layers, all clipped to the leaf outline:

1. **Shadow** (under everything): a Gaussian of **σ 8, alpha 0.5, dropped 5 px**, plus a tight
   contact shadow of **σ 1.5, alpha 0.32, dropped 1 px**. The big one is a *real* blur (three
   box blurs on a grid a quarter of the size, then smoothly scaled up), not stacked outlines,
   because stacked outlines make a narrow tip as dark as a broad edge. A real blur lets the tip
   fade out naturally. While the leaf opens or resizes the shadow is rebuilt every frame; once
   the leaf settles it is cached and only rebuilt when the shape changes.
2. **Under layer**: vertical gradient `surface_top @ 227/255 → surface_bottom @ 240/255`.
   Then a horizontal **cool** gradient over the tip: `cool @ 107/255` at the left edge fading to 0 at the stem.
   Notice/error tint: a flat wash `rgb(130 95 20 / 15/255)` (notice) or `rgb(120 45 45 / 15/255)` (error).
3. **Pool**: a radial light (radius 52) centred 16 px left of the stem, in the **state accent**.
   Opacity breathes with the voice: `0.08 + 0.07 × level`.
4. **Over layer**:
   - **Veins** (texture "veins" only): five parallel veins that bend together toward the tip
     (the middle one brightest: alpha 0.2, width 0.9; others alpha 0.12, width 0.6; each fades
     with distance, 70 %), two edge veins (alpha 0.07, width 0.5, fade 60 %), and **30 short
     cross veins** (seeded LCG `9`, so they never move).
   - **Grain**: a 128 px noise tile (seed `3`, fleck alpha up to 16/255; light and dark flecks).
     Strength 1.0 for Veins, **0.4 for Plain**.
   - **Sheen and shade**: vertical gradient: `sheen @ 22/255` at the top → 0 at 38 % → clear at 70 % → black `51/255` at the bottom.
5. **Rim** (top layer): a 1 px outline with a vertical gradient: alpha `0.18` at the top,
   `0.054` at 55 %, `0.0216` at the bottom. In **Soft** edge, the base alpha is `0.07` instead of `0.18`.

**Six shapes.** Each is one closed polygon (Split: two) from `app/hud_shapes.py`. Every material above, the entry and the
exit, the veins and the voice ask that polygon where its walls are, so a shape is one function and nothing else knows its name.
The stem, the 36 px where the text is, and the 84 px of the voice room are the same in all of them.

| Shape | Outline | Why it is worth having |
|---|---|---|
| **Leaf** (default) | a drooping soft tip, a round right end | the mark of Odicto |
| **Capsule** | round ends, radius = half the height | the quietest: a pill |
| **Drop** | a globe 60 px long and 54 px high, whose middle is 46 px from the stem, flows without a corner into the 36 px bar | a dish for the voice: water and fire have the most room here |
| **Sprout** | two leaves on one stem: 0.72 of the height at the stem, full height 26 px from it, both ends pointed; the voice side droops | the plant once more, symmetrical |
| **Split** | a body 44 px high with 22 px corners for the voice, a 5 px gap, a bar with 18 px corners for the text. The stem stands at the head of the text | sound and words are two things; the check of Done stays on dark ground on every screen |
| **Slate** | both ends slant 13 px, corners rounded 6 px, level veins | the fast, sharp one |

A shape that is higher than its bar reaches out of it by the same amount above and below (Drop 9 px, Split 4 px); the text and the
bottom of the bar stay where they are. For a second F7 line every shape grows by 20 px at the text.

**Shape "leaf"** has a bezier tip that opens from a bud. The outline, for a box `x, y, w, h`
(the leaf's left, top, width and height at this moment):

```
r  = min(h/2, w/2)                     the round right end
tf = tip openness, 0 (bud) to 1 (full leaf)
ee = r + max(0, min(58, 0.4·w) − r)·tf  how far the pointed end reaches in from the left edge
ty = y + h·(0.5 + droop·tf)            the point sits a little below centre (droop 0.06; error 0.11)
rr = 4·tf                              the tiny rounded point;   k = 0.5523 (circle-arc constant)
lerp(a, b) = a + (b − a)·tf
b1 = lerp((x+ee−ee·k, y+h), (x+ee·0.62, y+h))
b0 = lerp((x, ty+(y+h−ty)·k), (x+ee·0.3, ty+(y+h−ty)·0.5))
t0 = lerp((x, ty−(ty−y)·k), (x+ee·0.3, ty−(ty−y)·0.5))
t1 = lerp((x+ee−ee·k, y), (x+ee·0.62, y))
path: move (x+ee, y) → line (x+w−r, y) → arc (top right) → line (x+w, y+h−r) → arc (bottom right)
      → line (x+ee, y+h) → cubic b1, b0 to (x+rr, ty+0.45·rr)
      → quad via (x−rr, ty) to (x+rr, ty−0.45·rr) → cubic t0, t1 to (x+ee, y) → close
```

### 4.4 The voice

Six ways to see the same five bands. Four are **living voices** (`app/hud_voices.py`): objects with a past, moved once per tick.
Two are **pixel rows** (Reach, Stream), drawn from the frame alone. All tell the same story, so a user can change one for
another and still read the state:

- **Listening**: the bands move it. A new **syllable** gives it a kick: the loudness followed quickly (20 ms) minus the loudness
  followed slowly (120 ms), so a vowel that lasts does not. In silence it is quiet and still alive.
- **Working**: nobody speaks, so it moves in time with the bead in the stem (over 0.25 s it changes from one to the other).
- **Done, notice, error**: it goes **into the stem** in 0.3 s and is then exactly gone; the check, the "!" or the cross has the stage.
  A new recording in the middle of it brings it back the same way.

**Water** (default). 280 drops of radius 0.62 px in the vessel, with a soft body of light between them.
- They fall (560 px/s²), press on each other and splash (double density relaxation, Clavet 2005), solved 60 times a second in two halves.
- Each band beats under its own fifth of the pool, the lowest next to the stem, as a loudspeaker under a dish of water does. A
  syllable throws up what is next to the stem.
- A drop is lighter at the surface (+0.33) and when it is fast (+0.40, and it turns to `glint`), from 0.42; it fades by 30 % towards the tip.
- In silence the pool sways a little. While Odicto works it rocks from end to end.
- It enters as one big drop beside the stem, and falls when the leaf has opened.

**Fire**. A flame that burns from the stem to the tip, on cells of 1.5 px, smoothly enlarged.
- Each band feeds its own height of it. A syllable throws sparks (radius 0.8 px, 0.35 to 0.75 s). In silence a pilot flame is left.
  While Odicto works, embers glow up in the leaf and come back to the stem.
- It keeps its natural colours in every theme, because a green flame does not read as fire. With the AI it burns blue, as gas does.

| Heat | 0 | 0.30 | 0.60 | 0.85 | 1 |
|---|---|---|---|---|---|
| Wood (OKLCH) | 0.36 0.130 25 | 0.56 0.190 34 | 0.74 0.170 55 | 0.90 0.120 88 | 0.97 0.045 100 |
| Gas (with AI) | 0.36 0.110 268 | 0.55 0.150 262 | 0.75 0.110 245 | 0.92 0.050 230 | 0.98 0.015 230 |

**Silk**. The clean one: three fine threads in one colour (`ink`; `moon` with AI), held at both ends.
- The low bands bend them (up to 15 px), the high bands ripple them. The nearer the wall, the harder it is to go on, so they never touch it.
- The main thread is 1.25 px at 0.95, the two others 0.9 px at 0.36; all fade towards the tip. In silence they lie together as one
  line that breathes by half a pixel. Working: two waves on their way to the stem.

**Ripple**. A still field of dots, 2 px apart, seen from above.
- Every syllable (at most one in 0.13 s) sends a ring from the stem: 105 px/s, 5.5 px wide, gone after 1.1 s. In silence a faint one
  goes out every 2.4 s. Working: two rings run back to the stem.
- A dot at rest is one device pixel at 0.12. A ring lights it up to 1 and lets it grow, but one pixel always stays free between
  two dots. On a 1x screen it cannot grow, so there the light alone makes the ring.

**Pixel rows** (Reach, Stream):

Five rows by 23 columns of **2 px squares**, pitch 3 px across, 4 px from one row's centre to
the next (a 2 px gap at 1x). They sit left of the stem, the first cell's right edge 8 px from
the stem's centre.

- In Leaf and Capsule the rows converge toward the tip like parallel veins. For a cell `d` px from the stem's centre,
  `s = smoothstep((d − 24) / 58)`: the rows stay parallel for the first 24 px, then close up.
  Row pitch is `4 × (1 − 0.62·s)` px, but never less than the cell size plus one device pixel, so
  neighbours never touch. The centre line sinks by `droop × height × tipOpen × s`. Every cell
  edge snaps to a **whole device pixel** (crisp at any DPI). In device pixels, with `dpr` the
  device pixel ratio **multiplied by the HUD size** (1, 1.3 or 1.5; `pixel_ratio()` in the
  painter), and `round(v)` meaning `floor(v + 0.5)` (halves go up, not to even):

```
cell    = max(1, floor(2·dpr))                         every cell has this size
x_dev   = round((stem − 8 − 3·(j+1) + 1)·dpr)          column j, counted from the stem
d       = stem − x_dev/dpr − 1                         then s = smoothstep((d − 24) / 58)
pitch   = max(cell + 1, round(4·(1 − 0.62·s)·dpr))
mid     = floor((cy + tipDrop)·dpr − cell/2 + 0.5)
y_dev   = mid + (i − 2)·pitch                          rows i = 0..4
```
- In Drop, Sprout and Split they spread and close with the walls; in Slate they stay level. A cell that has no room is left out.
  Split keeps the first four columns free. There `j` counts from the fifth, so silence and a quiet voice show as in every other shape.
- Rows are drawn **without antialiasing**. Neighbours always keep at least 1 device pixel apart.
- Row 0 is the top row and shows the **highest** frequency band. Five bands come from the recorder.
- Alpha falls with distance from the stem: `1 - 0.62 × (j / 23)`.
- **Reach** mode: row `i` lights columns up to `rows[i] × 23`, and the last, partly reached cell
  gets the fraction: `alpha = clamp(rows[i] × 23 − j) × fall(j)`, with `fall(j) = 1 − 0.62·(j / 23)`.
  It reads as a bar that reaches left with loudness.
- **Stream** mode: every column shows history (`hist[row][col] × 1.6`), newest at the stem,
  flowing left. History shifts every **45 ms**, 24 columns.
- **Idle in Listening**: when silent, the first pixel of each row pulses:
  `alpha = 0.26 + 0.1 × sin(now × 2.2 + row × 0.9)`.
- **Transcribing**: a travelling wave of light: `phase = (now × 1.1 + row × 0.23 + col × 0.055) mod 1`,
  alpha `max(0, 1 − |col − (1 − phase) × 23| / 1.4) × 0.6 × fall`.
- **Entry sweep**: during the open, a soft bright band runs outward through the veins
  ("sap fills the veins"): `sweep = seg(u, 0.6, 0.42) × 27 − 2`, alpha `0.6 × exp(−(sweep−col)²/2) × fall`.
- Envelope smoothing (exponential, frame-rate independent): rows attack **25 ms**, release **140 ms**;
  overall level attack **30 ms**, release **200 ms**.
- Voice colour is the state accent: jade, or **moon blue when AI**.

### 4.5 States

| State | Label | Stem | Accent | Extra |
|---|---|---|---|---|
| Starting (boot) | "Starting" | work | jade | the Work effects below |
| **Listening** | "Listening" | listen | jade (moon with AI) | 3 **dots** after the word; voice live |
| **Transcribing** / **Thinking** (AI) | "Transcribing" / "Thinking" | work | jade (moon with AI) | label **shimmer**, stem **bead**, voice wave |
| Polishing / Finalizing | "Polishing" / "Finalizing" | work | jade (moon with AI) | the Work effects below |
| **Done** | "Done" | done | jade | stem shrinks to a **check**; a **seed** floats up |
| Done with a caveat | e.g. "AI failed · raw text", "Mic gap · check text" | notice | amber | "!" stem; amber tint |
| Error / nothing inserted | "No speech", "Cancelled", "Speech timed out", "Mic unavailable", "Failed" … | error | soft red | cross stem; droop 0.11; red tint |
| Context cleared | "Context cleared" | notice | amber | |
| Speech engine loads (chosen in the tray) | "Loading Cohere" | work | jade | the Work effects below; stays until the engine is ready |
| Speech engine changed | "Speech · Gemini" | done | jade | after the Done of a dictation that just ended, never over it |
| Speech engine did not start | "Cohere did not start" | error | soft red | the old engine stays |
| F7 words, while they come | the words themselves (4.10) | listen, then work | jade (moon with AI) | the leaf is long, 36 or 56 px high |
| F7 words failed | "Captions off", or the reason in place of the words | listen | jade | muted ink; the recording goes on |

The label shimmer, the stem bead and the travelling voice wave belong to the **Work stem**, not
to a word. Every state that uses it (Starting, Transcribing, Thinking, Polishing, Finalizing)
gets all three.

Label ink: `ink` at **0.78** alpha while Listening/Working; **0.92** for the rest. Notice label =
`warn`; error label = `danger`.

**AI mark**: when AI is on (recording or processing), the voice, stem and glow use **moon blue**,
and a pixel **"A I"** glyph (3×5 pixel font, 2 px cells, 8 px per letter, alpha 0.74) sits before the label.

```
A: 010  I: 111
   101     010
   111     010
   101     010
   101     111
```

### 4.6 The stem

A 2 px rounded bar, 32 px tall, centred on the pill. It has:

- **Halo**: two soft rounded rects around it (grow 1.6 px and 3.2 px) at alpha `0.12 × halo × (1 − i/3)`.
  `halo = 0.5 + 0.5 × voiceLevel` while Listening (it **glows brighter as you speak**), else 0.6.
- A **centre highlight** line (1 px, `stem_hi` at 128/255) from 3 px below the top to 3 px above the bottom.
- Main fill alpha 0.94.

Per state:

- **Work**: the stem dims to alpha 0.45 and a **bead** (5 px tall, `bead` at 242/255) slides up and
  down it: `y = top + 3 + (h − 10) × (0.5 + 0.5 × sin(now × π × 1.4))`.
- **Notice**: a bar with a round dot below it, like "!" (bar height `h − 7`, dot radius 1.6).
- **Done / Error**: the stem **shrinks to 38 %** of its height over 0.28 s (`ease`) and fades,
  then a glyph **draws itself** (starts at 0.08 s, 0.3 s long, `ease`): a **check**
  (`(−4.5,+0.5) → (−1.2,+4.0) → (+5.0,−4.5)` from the stem centre) or a **cross** (two diagonals, each reaching 4 px from the centre each way, drawn one after the other).
  Glyph stroke 2.2 px, round caps/joins, alpha 0.98.
- **Seed (Done only)**: a tiny light leaves the stem and floats up 22 px (`ease`) while drifting
  `sin(prog × 6) × 1.5` px sideways, from 0.32 s for 1.0 s. A radial glow (radius 6, jade 0.45)
  with a 1.3 px `glint` core; alpha `(1 − p²) × min(1, p × 8)`.

### 4.7 The label motion

- **Transcribing shimmer** ("glossing over" the text): the word is drawn once in `ink`, then
  again with a 1 px pen filled by a **horizontal gradient** `accent@0 → glint@1 → accent@0`
  that is **36 px wide**, sweeping left to right. The band travels `wordWidth + 50` px, starting 25 px
  before the word, and loops every **2.5 s** (`at = ((now × 0.6) mod 1.5) / 1.5 × span − 25 + x`).
  Net effect: a soft light passes through the letters.
- **Listening dots**: three 2×2 px squares after the word, 4 px pitch, 5 px after the word.
  A counter `int(now × 4) mod 4` lights 0–3 of them (alpha 0.8 lit, 0.22 off). They **count up
  four times a second**, no antialiasing.
- The label slides in from the left by up to 4 px as the content fades in.
- Baseline: `cy + 4.5` snapped to device pixels.

### 4.8 Entry and exit timeline

Entry is **0.62 s**. Eight parts, each an eased segment `seg(u, start, span)` of `u = t / 0.62`,
all with `ease(0.2, 0, 0, 1)`:

| Part | Start | Span | What |
|---|---|---|---|
| `rise` | 0.00 | 0.22 | the whole growing form rises 12 px into place |
| `grow` | 0.14 | 0.20 | stem grows from a 2.5 px dot, 4.5 px wide |
| `open_h` | 0.26 | 0.26 | bud opens in height (5 px → 36 px) |
| `open_r` | 0.30 | 0.34 | opens to the right (label side) |
| `open_l` | 0.32 | 0.40 | opens to the left (voice side) |
| `tip` | 0.50 | 0.32 | the pointed tip forms |
| `content` | 0.42 | 0.30 | words and voice fade in |
| `fade` | | | 1.0 |

Story: **a seed rises, a stem grows, a bud opens into a leaf, and the words fade in as the tip
forms.** The stages overlap: the words start (at 0.42) just before the tip begins to form
(0.50 to 0.82).

Exit is **0.5 s**, the same parts **in reverse order**, each as `1 − accel(seg)` with
`accel = cubic-bezier(0.3, 0, 1, 1)`. The one exception is `fade`, which is linear (`1 − seg`):

| Part | Start | Span |
|---|---|---|
| `content` | 0.00 | 0.10 |
| `tip` | 0.02 | 0.12 |
| `open_l` / `open_r` | 0.06 | 0.18 |
| `open_h` | 0.14 | 0.14 |
| `grow` | 0.22 | 0.10 |
| `rise` | 0.26 | 0.14 |
| `fade` | 0.30 | 0.10, **linear**; gone by 0.40; the window is fully done at 0.5 |

Every part takes `min(current, exit curve)`, so an exit that starts mid-entry never grows. A
show during an exit resumes from the larger of the two. Every animated value **reaches its end
value exactly** (`enter == OPEN` from 0.62 s, `fade == 0` from 0.5 s).

### 4.9 Resizing: springs

When the label changes ("Listening" → "Transcribing") the pill does not jump.

- Width and height follow a **critically damped spring**, `ω = 20.5` (within 1 % in about 0.33 s).
  It is solved in closed form, so a 16 ms tick and a 250 ms jump land on the same value. It
  keeps velocity if retargeted mid-flight. It snaps to the target only when the distance is
  under 0.05 px **and** the speed is under 2 px/s. A critically damped spring from rest never
  overshoots; a retarget that keeps velocity can carry it slightly past a nearby new target
  before it settles.
- The stem's state timeline is **1.4 s**: morph 0.28 s, glyph to 0.38 s, seed to 1.32 s.
- The tip droop eases over **0.5 s** after a state change.
- A "Done" pill holds for about **1200 ms counted from delivery**, then exits. The exit waits
  until processing is idle (the clipboard restore, `PASTE_DELAY_SECONDS`, default 1 s, can still
  be running), so a slow paste keeps Done up longer. It does not leave early, unless a new
  recording or another state replaces it first.

### 4.10 The F7 words

With F7 the words appear **on the leaf itself**, right of the stem, in the place the label has. There is no second surface: what you
say, how loud it is and what Odicto does with it are in one place, and the eye has one thing to look at.

- **The leaf is long at once**: 384 px of room for the words, so they never move sideways while they arrive.
- **Instrument Sans 15 px Medium**, line pitch 20, `ink` at full strength. The base line is 5.398 px under the middle of the row, half
  a capital letter. The first line is in a leaf 36 px high. A second line makes the leaf 20 px taller **upward**: its bottom edge and
  the newest line never move.
- The **newest line is always the lower one**, at the same height. The older line recedes to 0.7. The next line slides up into place (decay
  τ = 70 ms) and the oldest fades out at the top.
- **A word is written, not switched on**: from left to right, behind an 18 px soft edge that is lit in the accent colour. At least 9
  words per second; a large backlog catches up faster (τ = 180 ms), so a chunk from the service never arrives as a block.
- **Every word is shown as it was said.** A word too long for a line goes on in the next one. A language without spaces breaks where its
  writers break it, between two characters. When a word gets longer ("Thu", then "Thursday"), the part that is written stays.
- **After the second tap** the words settle to 0.8 and a wide light (reach 70 px) runs over them until the text is inserted. Then the
  leaf shrinks to "Done".
- The label and the words trade places over 0.14 s, **one at a time**: the first half fades one out, the second half fades the other in.
- **Before the first word**, in muted ink (178,181,181): "Speak, then tap F7 to insert". If the live call fails, the same place says
  why, on one line or on two of about equal length ("Gemini key rejected. Your text still goes through … when you tap F7." / "Live
  captions failed. Your text still arrives when you tap F7.").

### 4.11 Window and rendering

- Canvas margin (bleed) **32 px** all round so the shadow (up to 28 px) is never clipped, plus what a shape reaches out of its
  bar (Drop 9 px, Split 4 px). Window size rounds up to a multiple of 4.
- The leaf's bottom edge sits **64 px above the work-area bottom**, centred horizontally. The window is always high enough for the
  tallest leaf (56 px), so a second F7 line grows upward without moving or resizing the window.
- **Size** (1x / 1.3x / 1.5x) scales the whole drawing (leaf, voice, label, words, shadow). Bottom
  gap and centring stay.
- **Pace.** While something moves: a frame every **16 ms**. A finished frame that only stands (a standing error): **250 ms**. Hidden:
  no frames at all, 0 % of the processor.
- **Ceiling: a third of one processor core.** The leaf measures what its own frames cost: the quickest quarter of the last 40, because a frame
  that waits for other programs is no work. When they would take more, on a slow computer, it paints every **22 ms**, then every **33**, **50**
  and **100 ms**, and goes back when there is room again (with 10 % to spare, or it would go up and down). All motion is in seconds, so it gets coarser, never slower: `dt` is the real time since the last
  frame, capped at 50 ms or at 1.5 times the wait, whichever is longer.
- **On the Setup page: a third of one core**, because a browser does far more for a picture than the page's own script: about 13 times what
  the script takes to draw a leaf, and twice what the voice's sums take. The page adds that up in the same way and waits three times as long
  between two pictures: 60 of them a second, down to 10.
- Pixel crispness: the stem's x and the base lines of the label and the F7 words are snapped to the **device grid**; voice
  cells, the dots of Ripple, the AI glyph and the label dots also have each edge on a whole device pixel. Body and shadow are cached images, rebuilt only when geometry changes;
  a settled frame is a few blits and the voice.
- Label font hinting is `PreferVerticalHinting` so paint and measurement agree.
- Tray: the Odicto mark as icon; the tooltip names the engines and the microphone. The menu, in order:
  `Copy last dictation`, `Recent dictations`, a line, **`Speech engine`**, `Open log`, `Setup…`, `Quit Odicto`.
  A normal click opens it, as a right click does. `Speech engine` is a submenu: one row for each engine that can
  run now, as "name · hint" ("Groq Whisper · very fast"), a mark at the running one, a line, then
  `Add an engine in Setup…`. A choice that cannot run is not listed. If the
  logo file cannot load, a plain rounded action-green square (16 px in a 24 px icon, radius 5).
- Window flags: frameless, always on top, tool window, transparent for input, does not accept
  focus; transparent background; shown without activating.

### 4.11b Lifecycle: when it shows, how long it stays

| Moment | Behaviour |
|---|---|
| App not ready | "Starting" (work stem) stays until ready |
| Recording starts | leaf opens (or morphs if already open); voice is cleared first |
| Processing | label becomes "Transcribing" / "Thinking" (AI); the pill springs to the new width |
| Text delivered | **Done shows at the moment of delivery**, while the clipboard restore still finishes. It stays about **1.2 s from delivery**; the exit waits until processing is idle, so a slow paste keeps it up longer |
| Done becomes a caveat | e.g. "AI timed out · raw text": it keeps the open leaf and just eases the width and recolours; the hold restarts at 1.2 s |
| Same Done reaches idle | **no replay** of the check; the leaf stays one leaf |
| Error | holds **1.5 s**, then exits |
| Setup problem (preflight) | holds **6 s** so a user who wonders why hotkeys are silent has time to read it |
| Init error ("Mic unavailable" etc.) | stays until init succeeds, and drops to the 250 ms tick |
| "Context cleared" | amber, holds **1.2 s** |
| Exit | the reverse of entry (0.5 s); the label stays the last word while it closes |

Why: the same leaf is reused for every state. An open leaf never re-plays its entry; it only
changes what it says. That keeps quick back-to-back actions calm instead of flickery.

### 4.12 The web port of the leaf

The setup page draws the same leaf on `<canvas>`: on Home, in the Appearance preview, and in the picture of every voice and shape.

- **The numbers** are one object, `const HUD` in `assets/setup_template.html`: the outlines, the vessels, the voices, the springs and the
  clocks, with the names they have in Python. It touches no canvas. `tests/test_leaf_preview_parity.py` runs it in Node, plays the same speech
  through the Python classes, and compares what the two would draw, to a millionth of a pixel. A constant that changes on one side
  only fails there. (Water is chaotic, so it is compared while it falls and for some steps from the middle of a word.)
- **The drawing** (`leafDraw` and what it calls) puts these numbers on a canvas, in the order of `app/hud_leaf.py`. The Qt painter is the
  reference. `tests/test_leaf_preview.py` runs the whole page part with a stand-in for the browser: a choice shows at once and as a
  saved one does, Plain has no veins and the faint grain, only what should move moves, and the ceiling of 4.11 holds.
  `tests/test_leaf_preview_picture.py` compares the two pictures: Qt draws what the page asked its canvas for, beside what the HUD
  paints at the same moment.

Known differences:

- **Shadow**: canvas `shadowBlur` is twice the Gaussian σ, so blur 16 / offset 5 / alpha 0.5 and
  blur 3 / offset 1 / alpha 0.32 give the same σ 8 and σ 1.5 as the Qt shadow.
- **Grain**: its cell is as large as on the screen itself, however much the preview enlarges the leaf. Enlarged with the leaf it
  looked like a texture of its own, also on Plain.
- **Still mode** (motion Off, or the system setting): one finished picture at a loud word. The state is told by shape and
  word, never by motion alone.
- It draws only four states (Listening, Transcribing, Done and the exit). Notice, error and the AI mark exist only in the real HUD.

---

## 5. Words

The words are part of the design. Odicto talks like a calm friend who knows computers.

- **Short, plain, sentence case.** No exclamation mark, no emoji, no technical word where a plain one works.
- **The title gives the answer.** "Odicto finds no microphone.", not "Microphone status".
- **Say what to do next**, and let the button have the same words. "Connect one, or choose another." with **Choose a
  microphone**.
- **An error says what happened, why, and what helps.** "This key does not work. Copy the whole key and paste it again."
  The status that a service answers decides the sentence (no answer, a wrong key, no credit, a limit, a problem there).
  Its own sentence only adds to it, after "Groq answered:". Anything else in an error (a web page, a program's text) is never shown.
- **A message says only what the code knows.** A lost answer proves nothing, so the page says "Setup did not answer. Reload the
  page to see whether this changed."
- **Say what it costs and where it goes**, before the press: "Free account. Your voice goes to Groq." "One download of 722 MB."
- **Never scare.** Say what will happen, not what could go wrong.
- **One name per thing.** Ask AI is the shortcut, AI its page, AI prompt its instructions. A key is Saved or No key. The two ways
  to dictate are "Press, speak, press again" and "Hold while you speak".
- **The pill says one to three words**, with a middle dot before a short reason: `Listening`, `Transcribing`, `Done`,
  `No speech`, `AI timed out · raw text`, `Mic gap · check text`.
- **A hint under a name is a small fragment** in lower case: *Water*, "drops that jump with every syllable".

## 6. To add something

**A setting.** Ask first who needs it. A person on their first day: a question from the letter on Home. Most people: a row on its
page. Few people: a row behind "More choices". Then a title, one line of help and one control (3.3). Give it a dot only when it can
be missing.

**A page.** One of the three places already has it. A new setting page gets an icon, a place in the one order of 3.1, a row in the
list of Settings that says what is set, a title and one sentence.

**A question.** A step of the sheet (`openSheet`): a title that asks, at most four answers, one lit button. The recommended answer
comes first and says why.

**A state of Home.** One entry in `renderStatus`: a title that says it, one line that helps, at most one button. Add it to
`tests/test_setup_home.py` and to `HOME` in `page_sweep.mjs`.

**A colour.** One line in `:root` with both sides of `light-dark()`, and a row in the contrast table of
`tests/test_setup_page_look.py`. A new meaning gets new words, not a new hue.

**An animation.** Which touch does it answer? If none, leave it out. Else `transform` or `opacity`, `--ease`, one of the three
durations, and it must be gone with motion off.

**A state of the pill.** Give it a stem, one to three words, an accent (jade, moon blue, amber or red), a time, and whether it cuts
the voice. The open leaf changes, and never enters again. Keep the spring of the label and the 0.28 s of the stem.

**A voice.** A subclass of `LivingVoice`: what the bands move, what a syllable does, what silence looks like, how it moves with the
bead, and how it goes into the stem. Ask the vessel for the walls. Write it in Python and in `const HUD`, and add its scene to the
parity test. Look at it at device ratio 1.0 as well: most screens are, and a mark under a pixel wide disappears there.

**A shape.** One function in `app/hud_shapes.py` and one row in `SHAPES`, the same in `const HUD`. Nothing else.

**A theme.** A hue and a `k`. Do not touch lightness. Check that one near Graphite (`k ≈ 0.1`) still reads.
