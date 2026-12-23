---
name: verify-odicto
description: Prove Odicto behaviour (Windows desktop dictation app: global hotkeys, bottom-center HUD pill, paste into the focused app) on this machine. Use after any change to hotkeys, HUD, recorder, STT/LLM pipeline, paste or process lifecycle, and whenever the user reports lag, a wrong mode, double letters or a missing paste.
---

# Verify Odicto

Odicto has no window to click. A user taps a global chord (raw dictation or AI), speaks,
taps again, and text appears in the focused app. The bottom-center pill (HUD) shows
Listening → Working → done. Evidence comes from the owner's `dictation.log` (timings and
lengths only, never transcript text) and `dictation-health.json` (heartbeat every 2 s).

## Hard limits (read first)

- **This machine runs Odicto for real.** An agent never runs `start_dictation.bat`,
  `stop_dictation.bat`, `odicto.py start|stop|restart`, `schtasks`, `admin_mode.ps1`, or
  setup Save (it restarts Odicto). The owner restarts Odicto; the agent asks them to.
- **Never start a second Odicto `main.py`**, from any checkout: a second global keyboard hook
  stacks on the first and doubles every typed letter system-wide. The install lock is per
  folder, so a worktree copy is NOT blocked by the owner's lock. There is no isolated
  instance; do not try to make one.
- Never read `.env`. Use `odicto.py config` output only if the owner asks, and never paste it.
- Instances cannot run side by side, so the live journeys below need the owner's hands.

## Where things are

- Owner install (`-Root`): the main checkout, here `W:\AI-Projects\Odicto`. Agents work in
  `.claude/worktrees/<name>`; that folder has no `.venv`, no log and no pid file.
- Python for helpers and tests: `<Root>\.venv\Scripts\python.exe`. In a worktree, link it once:
  `cmd /c mklink /J .venv <Root>\.venv` (`.venv/` is gitignored; delete only the junction).
- Owner runs elevated when admin mode is on: its command line and priority are unreadable
  from a normal shell. That is expected, not a fault.

## Launch

There is no agent launch. The owner's Odicto is the instance. To pick up new code the owner
runs their own restart (Start Menu "Odicto", or `start_dictation.bat` / setup Save). Ready =
`dictation.log` shows `Application ready!` after a `----- session <time> pid=<pid> -----`
header whose time is after the change, and `Code version: git <sha>` names the new commit.

## Doctor (run first, read-only)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .agents\skills\verify-odicto\scripts\doctor.ps1 [-Root W:\AI-Projects\Odicto]
```

For a managed runtime, pass its active release directory as `-Root` and the stable
managed `data` directory as `-DataRoot`. Run `log_report.py --root` against that
same data directory. The checkout is development code; it is not the installed
runtime after migration. Do not infer runtime acceptance from its source logs.

Prints the running build, the owner pid, its working set vs private memory, the heartbeat age,
the mic and its host API. Exit 1 with `PROBLEM:` lines when the owner is gone, hung (heartbeat
older than 10 s), not ready, or paged out (working set < 60 MB: the next hotkey waits on disk).

## Drive

1. **Live journey (owner's hands).** Note the time. Ask the owner to do the feature's steps from
   `features/` (for example: focus Notepad, tap Ctrl+Win, say one sentence, tap Ctrl+Win).
   Wait for them to say done. Do not type into their apps yourself.
2. **Read the result.**
   ```powershell
   & <Root>\.venv\Scripts\python.exe -I .agents\skills\verify-odicto\scripts\log_report.py --root <Root> --since "YYYY-MM-DD HH:MM:SS" --out <Root>\work\verify\<stamp>
   ```
   One row per capture: mode (raw/AI), `hud_lag` (seconds between the app's state change and the
   HUD seeing it; > 1 s is flagged LAG), STT seconds, paste seconds, mic overflows in the capture.
   The footer counts idle overflows (overflows while no capture ran) and restarts.
3. **Hook-free harness (agent alone).** Hotkey dispatch, mode choice, HUD motion and the pipeline
   run against fake hooks, offscreen Qt and no microphone:
   ```powershell
   & .\.venv\Scripts\python.exe tools\run_tests.py     # the gate; or .\tools\verify.ps1 for the full gate
   & .\.venv\Scripts\python.exe -m unittest tests.test_hotkey_dispatch -v   # one area
   ```
   These prove branch behaviour, not the live path. A live claim needs step 1.

## Evidence

- Keep the doctor output and `report.txt` / `report.json` from `--out`. Put them in
  `<Root>\work\verify\<YYYYMMDD-HHMMSS>\` (gitignored). Paste the relevant rows into the reply.
- Proof standard: the owner drove the real chord; the report row exists for that time with the
  expected mode, `hud_lag` ≤ 1 s, a paste time, and the owner confirms the text landed.
  A row with the wrong mode is a failure even if text pasted.
- For latency claims compare the same report before and after the change (same `--since`
  window length), and the doctor's working set before and after an idle period.

## Cleanup

Nothing to tear down: the agent starts no process. Remove only scratch files you created.
Never delete `work\verify\` (the evidence) or the owner's log, pid or health files. If you made
a `.venv` junction in a worktree, remove it with `cmd /c rmdir .venv` (removes the link only).

## Setup page (agent alone, isolated)

Unlike the dictation app, the Setup page *can* run beside the owner's Odicto: it installs no hook.
Run it from the checkout on its own port and data root, so the owner's `.env`, `setup.lock` and
Setup (port 8765) are never touched. `$DATA` is an absolute scratch folder you own; `$EVID` is an
evidence folder outside it.

- **Launch** (keeps the shell; run it in the background):
  `<python> .agents/skills/verify-odicto/scripts/serve_setup.py --port 18765 --data-root "$DATA"`.
  It sets `ODICTO_DATA_ROOT`, writes `$DATA/setup_serve.pid` and, once listening, the port it really
  bound to `$DATA/setup_serve.port` (it refuses to stand in for another Setup on that port), and opens no
  browser. Ready = `setup_serve.port` exists and `GET /` on that port answers 200. The server reads the template once: restart it after editing
  `assets/setup_template.html`, then reload the tab (the page token changes on every start).
  A fresh `.venv` comes from `tools/distribution/requirements.lock`, the versions that a release installs.
- **Models:** local speech models download to `~/.cache/huggingface` (the owner's, shared with dictation), not to `$DATA`. Start Setup with `HF_HOME=<scratch>` for any run that downloads or deletes a model (`features/local-models.md`), and delete that folder after.
- **Doctor:** `<python> .agents/skills/verify-odicto/scripts/doctor.py --port 18765 --data-root "$DATA"`.
  Exit 0 means the pid this run wrote is the process listening on the recorded port, the page is this
  build, and `/status` answers.
- **Drive:** T3 Code preview tools on `http://127.0.0.1:18765/#<view>` (`open: false`); set a file with
  `preview_act` `upload`, `selector: #sub_file`. Over HTTP, read the token from
  `<meta name="odicto-token">` and send it as `X-Odicto-Token`; `scripts/subtitles_journey.py` does this.
- **Never press Start, Save, Reset, the last button of a question, the admin switch or the sign-in switch** there: they
  launch or restart the dictation app or write a real startup entry (Hard limits). Prove those with
  `tests/test_setup_*.py`, which press them on the whole page with a stand-in server (`use_page` in
  `tests/page_fakes.py`). The isolated page hides the sign-in switch (System), its word in the letter on Home and the
  Updates page, because only a managed install has them. To look at the switch, show its row in the page:
  `document.getElementById('sign_in_start').hidden = false`.
- **Sweep:** `node .agents/skills/verify-odicto/scripts/page_sweep.mjs http://127.0.0.1:18765 "$EVID/sweep"` after any
  change of the page (about 90 s, needs Chrome). It opens every page, every state of Home and every question at 1200, 700
  and 390 px, light and dark. It checks that every control gets its click, that every text has its contrast, that nothing
  is wider than the window, and that no script fails. It presses and saves nothing. A picture shows none of this, so look
  at the pictures too. The README shows Home (`docs/images/home-*.webp`): take both again when Home looks different.
- **Test audio:** on macOS `say -o speech.aiff "..."` then `afconvert -f m4af -d aac speech.aiff speech.m4a`.
  Never use a recording of someone else or private content.
- **Evidence:** screenshots (`preview_snapshot` `save: true`), downloads (path from `preview_status`),
  journey folders, plus side effects: `$DATA/transcribe-spool/` contents and
  `pgrep -fl file_transcription.py` (Windows: `Get-CimInstance Win32_Process`).
- **Cleanup:** `kill "$(cat "$DATA/setup_serve.pid")"` (Windows: `Stop-Process -Id (Get-Content $DATA\setup_serve.pid)`; only that pid), confirm no
  `file_transcription.py` worker is left (it exits when Setup's pipe closes), delete `$DATA`, close
  your preview tabs. Keep `$EVID`. `kill` skips Setup's own cleanup; its next start sweeps the spool.
  Reusing `$DATA` for a restart: delete `$DATA/setup_serve.port` after the kill, or a wait loop sees the
  old file and drives a server that is not listening yet; the doctor is the ready check.

## Features

See `features/README.md`.
