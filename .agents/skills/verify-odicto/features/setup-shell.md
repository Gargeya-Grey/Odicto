# Setup shell

Setup is one page with a sidebar of views. It shows whether Odicto is running and moves between views without
a reload; the address hash names the current view.

## Sub-features

- `shell-load` serves the page with its per-launch token and the Instrument Sans font from the install.
- `shell-nav` switches views from the sidebar and from the `#<view>` hash.
- `shell-status` shows the run card ("Not running" in an isolated run).

## How to get to it (user POV)

- Run `odicto setup` (installed) or `bash setup.sh` / `setup.bat` (source). Verification uses `serve_setup.py` instead.
- Open `http://127.0.0.1:<port>/#<view>` directly.

## Driving it with T3 preview tools

Preconditions:

- The doctor reports healthy on port 18765.

- **Load.** `preview_open` `http://127.0.0.1:18765/` with `open: false`. The snapshot shows the heading
  `Welcome to Odicto` and the run card text `Not running`; network entries show `GET /status?c=…` with 200.
- **Navigate.** Click the nav button named `Subtitles`. The heading `Subtitles` is visible and the URL ends in
  `#subtitles`.
- **Hash entry.** `preview_open` `http://127.0.0.1:18765/#appearance`. The heading `Appearance` is visible.
- **Proof.** `preview_snapshot` with `save: true` on each view you claim; copy the PNGs to `$EVID`.

## Gotchas

- A hash-only `preview_open` on an already open tab does not reload it. Use `preview_evaluate`
  `location.reload()` after a server restart.
- The run card polls `/status` every few seconds; that polling keeps Setup alive (it exits 30 minutes after
  the last request, or a few seconds after the last tab says goodbye).
