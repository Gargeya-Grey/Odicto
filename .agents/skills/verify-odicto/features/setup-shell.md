# Setup shell

Setup is one page with three places in its header (Home, Subtitles, Settings). It moves between its views without a
reload; the address hash names the current view.

## Sub-features

- `shell-load` serves the page with its per-launch token and the Instrument Sans font from the install.
- `shell-nav` switches views from the header, from the list of Settings (each entry says what is set now), from the list
  beside a setting (above 900 px) and from the `#<view>` hash.
- `shell-status` the status at the right of the header: `Off` in an isolated run, else `Starting` or `On`.
- `shell-scheme` switches the page between System, Light and Dark (Appearance, "This page") and remembers it.
- `shell-theme-radios` the theme swatches (Appearance, "Colour") are one radio group: one tab stop, arrow keys move and
  choose, the empty Custom swatch takes focus and opens the picker on Space or Enter.
- `shell-sticky-preview` the pill preview (Appearance) stays under the header of a window at least 700 px tall while the
  Colour and Dictation pill rows scroll under it.
- `shell-pill-pickers` the six voices and the six shapes (Appearance, "Dictation pill") are radio groups with a drawn
  picture of each. The picture under the pointer or the keyboard focus plays; the others stand still. The preview plays
  speech, then Transcribing and Done, and shows the pill close up ("Dictate") or long, as F7 opens it ("Live"). It stands
  still while it is scrolled away, and a minute after the last pointer, key or scroll (at a loud word; any of them starts it).
- `shell-keyboard` whatever takes the keyboard focus is scrolled clear of the header, the sticky preview and the save bar,
  and so is the line that is written in a text box. No press loses the focus.
- `shell-reset-dialog` System, "Reset…" opens an in-page dialog (never the browser's `confirm()`); it lists what the reset does.
- `shell-renewed` Setup was opened again while this page was open: within about 4 s a card at the bottom says so and offers
  **Reload the page**; an open question says it in its own place. To see it, stop the isolated Setup and start it again on the same port.

## How to get to it (user POV)

- Run `odicto setup` (installed) or `bash setup.sh` / `setup.bat` (source). Verification uses `serve_setup.py` instead.
- Open `http://127.0.0.1:<port>/#<view>` directly.

## Driving it with T3 preview tools

Preconditions:

- The doctor reports healthy on port 18765.

- **Load.** `preview_open` `http://127.0.0.1:18765/` with `open: false`. With a fresh data root the snapshot shows the heading
  `Talk instead of typing.` ([questions.md](questions.md)) and the status `Off`; network entries show `GET /status?c=…`
  with 200.
- **Navigate.** Click `Subtitles` in the header. The heading `Subtitles` is visible and the URL ends in `#subtitles`. Click
  `Settings`, then the entry `Speech`: the heading `Speech` has the focus.
- **Hash entry.** `preview_open` `http://127.0.0.1:18765/#appearance`. The heading `Appearance` is visible.
- **Scheme.** On `#appearance` click `Light`, `Dark`, then `System` (use `preview_set_appearance` to flip the
  operating system). The page recolours at once; `<html data-scheme>` follows; the save bar never appears and no
  `/save` or `/start` request is made. After `location.reload()` the choice is kept and the served HTML already
  carries it (`curl` the page and read `<html data-scheme>`). In the scratch data root's `.env` (that file is
  yours; never the owner's) exactly one line, `SETUP_SCHEME=<choice>`, changed. Forced `Light` stays light with a
  dark computer, forced `Dark` stays dark with a light one; `System` follows the computer live.
- **Swatches.** On `#appearance` focus the chosen swatch (`Tab`), press `ArrowRight`: the next colour is chosen, the
  page recolours, the save bar appears; `ArrowLeft` back to the first hides it again. Scroll the page: the preview
  stays under the header.
- **Pill choices.** On `#appearance` choose each voice and each shape: the preview changes at once and the save bar
  appears. Choose `Plain`: the veins go and only a faint grain is left. Press `Live`: the leaf is long. Set Motion (the same
  page) to `Off`: every picture and the preview stand still. Discard returns to the saved choices. Do not press Save.
- **Keyboard.** On `#appearance` choose the other `Edge`, so that the save bar is up. Press `Tab` from Motion down to Size, then
  `Shift+Tab` back up, and the arrow keys in Voice and Shape: no choice ends under the preview or the save bar. On `#polish`
  write eight lines in the text box while it is at the bottom of the window: the line you write stays above the save bar. Discard.
- **Reset dialog (look only).** On `#system` click `Reset…`: the dialog opens with "Keep my settings" focused; `Tab` stays
  inside it; `Esc` closes it and hands the focus back. **Never press "Reset everything"** (it rewrites `.env` and deletes
  `prompt.txt`; prove it with `tests/test_setup_lifecycle.py`).
- **Proof.** The sweep (`SKILL.md`, "Setup page") ends with `ok`, and `preview_snapshot` with `save: true` on each view you
  claim; copy the PNGs to `$EVID`.

## Gotchas

- A hash-only `preview_open` on an already open tab does not reload it. Use `preview_evaluate`
  `location.reload()` after a server restart.
- The page polls `/status` every few seconds; that polling keeps Setup alive (it exits 30 minutes after
  the last request, or a few seconds after the last tab says goodbye).
