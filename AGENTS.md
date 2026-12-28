# Agent install guide — Odicto

This file is for coding agents (and power users) automating setup on a **fresh machine**.

For the end-user installation, use root `install-managed.ps1` / `install-managed.sh`
and the installed `odicto` command, as documented in `README.md`. The source setup
below is for development and disposable CI. See `docs/development.md` for manual
dependencies and advanced source configuration. On an owner's machine, the project
verification skill governs live migration, UAC and application lifecycle actions.

The test gate rejects routing through the real checkout's migration boundary.
Lifecycle fixtures must use isolated roots or mock routing when they test another
component. `tests/test_migration_guard.py` exercises the real guards on owned
fixtures and checks fixture containment. A migrated checkout must never make a
test forward into the installed runtime.

> **Before changing code, read [`docs/architecture.md`](docs/architecture.md)** — the canonical
> module map, diagram set, "where do I change X?" cookbook, and the invariants not to break.
> [`docs/engineering-notes.md`](docs/engineering-notes.md) records why the code is shaped this way,
> including refactorings that were deliberately rejected and the coupling that makes them unsafe.
> Run `.\tools\verify.ps1` after any change; it is the whole safety net in one command.

## Faults that came back, and what stops each

Each of these happened more than once. Fix a new case where its rule says, and add the case to its test. A fault that
comes back without a row here gets a row and a test in the same change.

| Rule | What fails without it |
|---|---|
| **Each fact has one home.** The installer, the manager, Odicto and the page read the same table or function; where they cannot, a test compares them. `.env` is read and written only through `app/settings_file.py`. | `test_settings_file`, `test_setup_page_truth.TestThePageAndOdictoAgree`, `test_easy_install.TestEasyInstallerBuild`, `test_leaf_preview_parity` |
| **A message says only what the code knows.** A lost answer, or an error after the write, proves nothing. The status of a service decides the sentence, not the words in its answer. Never show the text of an exception in the answer to a key test: it is a programmer's sentence, a web page, or an address with a password. | `test_setup_page_truth.TestALostAnswerProvesNothing`, `test_managed_apply`, `test_key_check` |
| **Any step can be the last one.** Ask of each write what a power cut, a second click or an error right after it leaves behind. A new step of an install, a start or an update is a new event in the random walk. | `test_managed_trial.TestAnyOrderOfEvents`, `test_comes_back.TestAStopWins` |
| **Old and new releases meet.** The manager of the older release can run the first start of a newer one, and after a rollback the older release finds the files of the newer. | `test_managed_open`, `test_managed_distribution` |
| **An extra never stops the main thing.** Dictation, the start, Setup and an update go on without AI, an icon, a shortcut or a readable settings line. | `test_config_validation.TestEverySavedLineCanBeRead`, `test_startup_waiting` |
| **What a person wrote, changed or deleted stays theirs.** A choice that works never gives way to a recommendation, and an answer counts in a window that is older than the settings. A question saves only what it showed. | `test_settings_file.TestASaveLeavesTheRest`, `test_linux_menu`, `test_easy_install.TestWindowsStartMenuShortcuts`, `test_setup_sheet` |
| **What runs has one owner and an end,** also when Setup closes, the network goes or nobody answers. A stop leaves nothing of it. A page can outlive its Setup: the next one at the same address has another token (`followRun`). | `test_model_jobs`, `test_setup_sheet`, `test_setup_updates`, `test_setup_page_truth.TestTheOllamaDownloadEnds` |
| **Every service walks through every step.** A step tried with one service is not proven for the others: a new service is one row of the table `SERVICES` in the test. | `test_setup_sheet.TestAKey`, `test_key_check` |
| **Measure the thing itself.** An F7 line is as wide as it is drawn: the sum of its words is up to 15 px short in Hindi. A rule about what floats over the Setup page is for every element: a list of tags misses the next one. | `test_hud_motion.TestLiveCaption`, `test_setup_structure.TestAppearanceView` |
| **A press arrives and keeps the focus.** A control of the Setup page that works gets `setWorking`, never `disabled`. A list that is drawn anew uses `keepFocus`. A drawing takes no click. A picture shows none of this. | `test_setup_focus`, `page_sweep.mjs` of the verify skill (needs Chrome) |
| **A page test does what a person does,** on the whole page (`use_page` in `tests/page_fakes.py`). Its stand-in browser knows no styles, so the page hides a part only with `hidden`. | `test_setup_page_look.TestPageShell` |
| **Mend the place that every way goes through.** Setup leaves the administrator itself (`odicto._setup_for_normal_user`), whoever starts it; a child waits for the end of its parent only through `app/parent_pipe.py`; a Python child on Windows gets `CREATE_NO_WINDOW`, never `DETACHED_PROCESS`. Two of these were first mended at one caller, and came back through another. | `test_setup_survives_restart.TestSetupLeavesTheAdministrator`, `test_parent_pipe`, `test_comes_back` |
| **Code for another system counts after it ran there.** Open a draft pull request early, and read all three platform jobs before you call the work ready. A test that plays another system patches `sys.platform` itself. | CI on Windows, macOS and Linux |

## Goal

Make the app runnable end-to-end: venv, Python deps, optional Ollama LLM,
Whisper weights, `.env`, then verify with unit tests / a dry launch.

## Constraints

- Cross-platform: **Windows**, **macOS**, and **Linux**.
- Never commit `.env` (may contain API keys).
- Prefer the project installer (`install.ps1` on Windows, `install.sh` on
  macOS/Linux) over ad-hoc steps.
- Installers are **uv-first** (fast, hash-verified, no system Python needed);
  they fall back to pip when uv cannot be obtained.

## One-shot install (preferred)

From the repository root.

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Flags: `-Ollama` (opt-in: install Ollama + pull the default local model),
`-OllamaModel qwen2.5:1.5b-instruct`, `-WhisperModel tiny.en`, `-NoShortcuts` (skip the
Start Menu folder "Odicto" with Odicto, Odicto Setup and Stop Odicto; the installer
refreshes it on every full run).

### macOS / Linux

```bash
bash install.sh
# or: bash install.sh -Ollama
```

Ollama + its model are **opt-in** (`-Ollama`); without the flag nothing
local-AI related downloads. The setup page has a "Download local model"
button that pulls the model only when the user picks Ollama as provider.

## Manual checklist (if the script fails)

### Windows

1. Install **uv** (`winget install astral-sh.uv`), or install **Python 3.10+**
   (`winget install Python.Python.3.12`) for the pip path.
2. uv path: `uv venv .venv` then `uv pip install --python .venv -r requirements.txt`
   pip path: `py -3 -m venv .venv`, `.\.venv\Scripts\python.exe -m pip install -U pip wheel`, `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`
3. `copy .env.example .env`
4. Optional AI: install [Ollama](https://ollama.com/download), then `ollama pull qwen2.5:1.5b-instruct`
5. Warm Whisper: `.\.venv\Scripts\python.exe -c "from faster_whisper import WhisperModel; WhisperModel('tiny.en', device='cpu', compute_type='int8')"`
6. Tests: `.\.venv\Scripts\python.exe -m unittest tests.test_units -v`
7. Start: `.\start_dictation.bat` or `.\scripts\windows\run_debug.bat`
   (root entry points: `start_dictation.bat`, `setup.bat`, `stop_dictation.bat`)

### macOS

1. Install **uv** (`curl -LsSf https://astral.sh/uv/install.sh | sh`), or install
   **Python 3.10+** (`brew install python`) for the pip path.
2. uv path: `uv venv .venv` then `uv pip install --python .venv -r requirements.txt`
   pip path: `python3 -m venv .venv`, `.venv/bin/python -m pip install -U pip wheel`, `.venv/bin/python -m pip install -r requirements.txt`
3. `cp .env.example .env`
4. Optional AI: `brew install ollama && ollama pull qwen2.5:1.5b-instruct`
5. Warm Whisper: `.venv/bin/python -c "from faster_whisper import WhisperModel; WhisperModel('tiny.en', device='cpu', compute_type='int8')"`
6. Tests: `.venv/bin/python -m unittest tests.test_units -v`
7. Start: `bash start_dictation.sh` or `bash scripts/posix/run_debug.sh` (grant Accessibility + Input Monitoring when prompted)

### Linux

1. Install **uv** (`curl -LsSf https://astral.sh/uv/install.sh | sh`), or install
   **Python 3.10+** with your distro package manager for the pip path.
2. uv path: `uv venv .venv` then `uv pip install --python .venv -r requirements.txt`
   pip path: `python3 -m venv .venv`, `.venv/bin/python -m pip install -U pip wheel`, `.venv/bin/python -m pip install -r requirements.txt`
3. `cp .env.example .env`
4. Optional AI: install Ollama from [ollama.com/download](https://ollama.com/download), then `ollama pull qwen2.5:1.5b-instruct`
5. Warm Whisper: `.venv/bin/python -c "from faster_whisper import WhisperModel; WhisperModel('tiny.en', device='cpu', compute_type='int8')"`
6. Tests: `.venv/bin/python -m unittest tests.test_units -v`
7. Start: `bash scripts/posix/run_debug.sh` (normal desktop user, X11 session)

## Verify success

| Check | Expected |
|-------|----------|
| Import check (`import PySide6, faster_whisper, keyboard`) | No import error |
| `python -m unittest tests.test_units -v` | All tests OK |
| `scripts/windows/run_debug.bat` / `bash scripts/posix/run_debug.sh` | Log shows `Application ready!` and `HUD enabled` |
| Hold hotkey | Bottom-center pill shows **Listening** |

## Setup page

After install, configure a provider and API key without hand-editing `.env`:

```bash
# Windows
.\setup.bat
# or: .\.venv\Scripts\pythonw.exe odicto.py setup

# macOS / Linux
bash setup.sh
# or: .venv/bin/python odicto.py setup
```

The page writes `.env` atomically, preserves unsubmitted keys, and can test the
selected provider before saving. AI-mode instructions live in `prompt.txt` when
that file exists (private, gitignored); otherwise `prompt.txt.example` (the
shipped default). The setup textarea shows that same text. Save writes
`prompt.txt` and restarts Odicto; Restore default then Save deletes `prompt.txt`.

Inspect the fully-resolved configuration (every value plus the `.env` key that
supplied it) with:

```bash
.venv/bin/python odicto.py config    # Windows: .\.venv\Scripts\python.exe odicto.py config
```

## Runtime notes for agents

- Default hotkeys: tap **Ctrl+`** (`HOTKEY=ctrl+grave`) for dictation;
  tap **Ctrl+Shift+`** (`AI_HOTKEY=ctrl+shift+grave`) for a **fresh** AI reply
  (no previous conversation). Tap the same chord again to stop and paste
  (`HOTKEY_TOGGLE=true`). Set `HOTKEY_TOGGLE=false` to hold the chord while
  speaking instead. Hold **F6** + **Ctrl+`** (`CTRL_KEEP_CONTEXT_KEYS`)
  to keep / continue AI memory. Tap **F7** (`LIVE_HOTKEY`) to start live
  dictation; tap again to finalize and insert once. Interim Gemini words appear
  on the HUD leaf itself, right of the stem. Stop remains PROCESSING through finalization. It returns when the
  first final after the end of speech arrives (the service sends the whole utterance
  as one final), or after ~2.5s without one. A final or draft skips batch STT
  (`docs/engineering-notes.md`, "F7 stop wait").
  When the Live call fails while you speak, the leaf says why, in the place of the words, and that
  the text still arrives. A rejected
  Gemini key names the service that makes the text, `Config.live_key_rejected_stt_provider()`
  (Groq, OpenRouter or local Whisper; Gemini gives way to local Whisper only with
  `LOCAL_SPEECH_BACKUP=true`, else `""` and the leaf says the words are kept for the
  recovery key), the same call `_run_stt` makes. F7 leaves its final text on the clipboard outside terminals; no
  caret worker, tail replacement or delayed clipboard restoration remains.
  Keyboard lib name for `` ` `` is `grave`.
  Avoid Alt chords (browser focus loss on Alt release).
- **Shortcut rules live in `app/shortcuts.py`,** and nowhere else: which keys each system can bind, which
  keys a shortcut may take, and the one sentence that says why not. Setup asks `refusals` (when a shortcut is
  recorded, `POST /shortcuts/check`, and again at Save); the start asks `usable` once, in
  `main.use_usable_shortcuts`, before anything reads a shortcut. A saved shortcut never stops the start: a
  refused one takes its built-in default when that passes, else it is off, and Home says so
  (`config.notice`, view `controls`) for a shortcut the user had chosen. A new key or backend needs a row in
  `shortcuts.KEYS` that matches what the backend can bind (`tests/test_shortcuts.py`).
- **Terminals are typed into, not pasted into.** No paste chord is universal
  (`Ctrl+V` on Windows Terminal/conhost, `Shift+Insert` on mintty/Git Bash,
  `Ctrl+Shift+V` on most Linux terminals, `Cmd+V` on macOS, and a TUI claims
  the chord outright), and `Ctrl+C` is SIGINT there. So when the focused window
  is a terminal, `paste_text` calls `send_text_bulk` and never touches the
  clipboard, and the AI selection probe sends `Ctrl+Shift+C`
  (`send_copy_terminal`) instead of Ctrl+C. Detection is best-effort:
  `platforms.base.is_terminal_identifier` matches window class / process name /
  macOS bundle id against the tables in `app/platforms/base.py`; Windows reads them
  in `app/platforms/_keyboard.py`, Linux via `xdotool`/`xprop` in
  `app/platforms/linux.py` (X11 only — Wayland returns False), macOS via
  `NSWorkspace` in `app/platforms/macos.py`. An unresolved window falls back to the
  chord, so it must never raise. `TYPE_IN_TERMINAL=false` disables the whole
  path; `EXTRA_TERMINAL_APPS` adds a terminal the tables miss. Newlines are
  typed as-is, so a multi-line dictation into a shell runs each line.
- **A start never ends on what a person can fix while Odicto runs.** The AI service is prepared after
  dictation is ready (`DictationApp._prepare_ai`), and again at the next Ask AI or Polish while it has no
  client; until then Ask AI gives the spoken words and a notice says why. Shortcuts that cannot be bound are
  the waiting state `hotkeys` (exit 22, `init.detail` holds one sentence): every half-bound hook is removed
  and Odicto tries again. Polish and Bring back speech are extras: Odicto starts without them, and Home says so.
  A key that this keyboard does not have never comes free, so it turns off only its own shortcut (`hook_beside`),
  except the one of Dictate.
  A saved line never refuses a start either (see "Config cascade"). A refused start prints
  `Cannot start Odicto [code]: <plain sentence>`, and Setup shows that sentence.
- **The Setup page is made for a person who has never heard of an API key.** `DESIGN.md` holds its rules, its words and
  how to add to it. Read it before you change `assets/setup_template.html`.
- **Home** (`renderStatus` in `assets/setup_template.html`): one row per notice above everything else
  (`config.notice(code, message, view)`), one state (ready, starting, waiting, stopped, stopped by itself with
  `crashed_at`), at most one lit button, a quiet Restart while Odicto runs (`POST /restart`), and the leaf
  shows the state (it moves for 3 s after a change, and on while Odicto starts, listens or transcribes and
  somebody is at the page). An error message stays until closed.
  Rendering the same state again writes nothing.
- **The letter on Home** says in six sentences how Odicto works for this person. A word opens one question
  (`openSheet`, `SHEET_STEPS`). A question never writes into the form, and its button saves by itself. A fresh install
  starts with two questions; the server decides that (`data-fresh`). The question downloads Cohere's model before it
  saves, because Odicto never downloads it by itself.
- **STT is independent of `LLM_PROVIDER`:** `STT_PROVIDER=whisper|cohere|gemini|groq|openrouter|auto`
  (default `whisper`). The resolved provider **and model** are used for raw
  dictation and for AI mode. AI mode only adds the LLM on top of that transcript.
  `LIVE_STT_PROVIDER=auto` follows the same provider, and so does a cloud live choice
  without a key. Cohere without its model gives way to local Whisper, never to a cloud
  service. Gemini STT reuses
  `GEMINI_API_KEY` and does **not** require `LLM_PROVIDER=gemini`. Groq uses
  `GROQ_API_KEY` and `GROQ_STT_MODEL` (default `whisper-large-v3-turbo`).
  Whisper decodes one language per window, so unless one language is listed a Groq clip
  that has pauses is also cut at them (`app/speech_pieces.py`) and the pieces
  go in parallel with the whole clip. A piece that hears another language wins
  over the whole clip, which would translate or drop that part
  (`docs/engineering-notes.md`, "Speech keeps the spoken language"). With under 200 Groq requests left today
  no pieces go out, and `whisper-large-v3` at its limit gives way to Turbo (`transcriber._GroqAllowance`).
  OpenRouter speech uses `OPENROUTER_API_KEY` and `OPENROUTER_STT_MODEL`
  (default `openai/whisper-large-v3`), separate from the chat model. Grok
  speech models are selected there by slug (for example `x-ai/grok-stt-1.0`).
  `GEMINI_TRANSCRIBE_MODE=verbatim|smart` (default `verbatim`; `smart` can leave words
  out) applies only when the speech backend is Gemini. `auto` uses Gemini when a Gemini
  key is saved, otherwise Whisper. A choice that cannot run (a cloud service with no key,
  Cohere with no model on the disk) uses Whisper. When no engine
  makes text, a local one included, or an engine answers without a word though the
  detector heard a voice, the audio stays in
  RAM (`app/speech_recovery.py`, at most 5 captures, 10 minutes each) and the HUD shows
  "Speech failed · F9 to retry" (or "see tray" when no recovery key bound). With
  `LOCAL_SPEECH_BACKUP=true` (default `false`) local Whisper is asked before that when every
  cloud service fails. `RECOVER_HOTKEY=f9` brings back what you said: it
  acts on the newest capture — retrying kept audio now and pasting it (Esc cancels), or pasting
  the last spoken text of the last 10 minutes (raw, F7, and AI mode all preserve spoken words
  before paste). The tray also offers "Retry kept speech" without pasting. Audio and text never
  reach disk or the log. First Whisper load downloads model weights (~75MB for
  `tiny.en`) only when Whisper is the active or chosen backup backend.
- **Speech rules** (reasons and numbers: `docs/engineering-notes.md`, "Speech repairs and the engine switch"):
  - **Noise after the last voice is cut** before an engine hears it, and a Groq piece holds at least 2 s of voice
    (`app/voice_detector.py`), because Whisper writes phrases for noise. Any doubt keeps the whole recording. The
    detector hears no voice in a whisper, so a possible whisper is a doubt, and local Whisper runs without its own
    voice filter for a whispered recording (`only_whispered`).
  - **Stop waits for a word that still sounds**, half a second at most (`DictationApp._let_the_last_word_end`).
  - **Listed languages** serve every engine: `GEMINI_TRANSCRIBE_LANGUAGE` (legacy name) takes names or codes with
    commas (`app/spoken_languages.py`). One is a hint for all engines. With several, Gemini gets the list and local Whisper takes the most
    likely listed one. A cloud Whisper answer in another language is asked for once more only when it is clear in
    which one (`better_fit`), because a wrong forced language gives nonsense.
  - **An extra never costs the text.** Language, vocabulary and the longer answer are extras. A service that refuses
    a request with them (400, 404, 422) is asked once more with the audio alone (`_extras_refused`). A second
    question has its own time limit, and the first answer stays when it fails.
  - **An answer without words proves nothing.** Ask with `has_words`, never with `if text`. The other engines go on,
    and the recording is thrown away only when every engine heard no word and `voice_heard` finds no voice.
  - **A slow cloud engine gets one helper** after 3 to 10 s: the next provider with a saved key. The first text wins.
  - **`cohere` runs on this computer**, always word for word, without Hindi or Tamil. Only Setup downloads its model.
    Its F7 captions are captions only; the whole recording makes the text at stop.
  - **The tray menu's Speech engine** switches between two dictations, without a restart
    (`DictationApp.use_speech_engine`), and saves `STT_PROVIDER`. So the running app writes `.env` too: every writer
    holds `setup_web._one_env_writer` from its read to its replacement. A normal click on the icon opens the menu.
    Setup's Save never sends an engine that was not chosen on the page.
- **HUD style:** five keys choose how the HUD leaf looks:
  `HUD_WAVEFORM=water|fire|silk|ripple|reach|stream` (the voice), `HUD_TEXTURE=veins|plain`, `HUD_EDGE=rim|soft`,
  `HUD_SHAPE=leaf|capsule|drop|sprout|split|slate` and `HUD_SIZE=1x|1.3x|1.5x` (the first value of each is the
  default). A blank or unknown value uses the default, with one warning. The widget reads them once at start.
  `HUD_SIZE` scales the whole HUD (leaf, voice, label, AI mark, F7 words, shadow); its distance from the
  bottom of the screen and its centring stay. `plain` draws no veins and keeps a faint grain: 40 % of the Veins grain strength
  (`hud_leaf.PLAIN_GRAIN`). The painter is `app/hud_leaf.py`, the six outlines are `app/hud_shapes.py` (numbers, no Qt), the
  four living voices are `app/hud_voices.py` (`water`, `fire`, `silk`, `ripple`; `reach` and `stream` are pixel rows in the
  painter); the state, clock, F7 words and window are `app/indicator.py`. The setup page's Appearance view sets the five
  keys, with a live preview: `const HUD` in `assets/setup_template.html` is a port of the shapes and voices, and
  `tests/test_leaf_preview_parity.py` runs both sides and compares them, and `tests/test_leaf_preview_picture.py` compares
  their pictures, so change both together.
  The HUD's frames take about a third of one processor core at most: it measures them and paints 60, 45, 30, 20 or 10 times a
  second (`indicator._Pace`). `tools/hud_frames.py` measures them on a real screen. Motion reads `indicator.clock()`, never
  `time.monotonic()`, which goes in steps of 15.6 ms on Windows. A hidden HUD paints nothing. The page has its own ceiling (`leafFrame`: 60 pictures a second
  down to 10, about a third of one core for all that the browser does for them), draws no leaf that is scrolled away, and
  rests a minute after the last pointer, key or scroll.
- **Theme colour:** `THEME_COLOR=forest|ocean|plum|ember|graphite|#rrggbb` (default `forest`) sets the colour of
  the HUD and of the setup page. A value is stripped and lower-cased; blank or unknown uses `forest`, with one
  warning; `merge_env` writes only an allowed value. `app/theme.py` (no Qt) holds the maths. A theme is a hue and a
  chroma factor `k` (a custom colour takes its own hue and `k = clamp(chroma / 0.13, 0.08, 1)`). The page gets them
  as `--h` and `--k`, seeded in the HTML. The HUD gets a `Palette` (`HudStyle.theme`): each themed colour of the
  Forest leaf keeps its OKLCH lightness, takes the theme's hue and scales its chroma by `k`, clamped into sRGB by
  lowering chroma. Forest is today's constants, not a round trip. `WARN`, `DANGER`, `INK` and `MOON` never change.
  The HUD reads the theme once at start, so a change applies after the restart that Save does. The Appearance
  view's Colour panel picks it (five leaf swatches and a custom colour) and changes the page and the preview at
  once; its JavaScript maths equals `app/theme.py` (`tests/test_theme.py`).
- **Setup page scheme:** `SETUP_SCHEME=system|light|dark` (default `system`; `config.SETUP_SCHEMES`) is the Setup
  page's own colour scheme, set on Appearance under "This page" (Mode). It is independent of `THEME_COLOR` and
  never touches the HUD, which is dark in every scheme. `system` follows the operating system's light or dark
  setting live; `light` and `dark` win over it. The server seeds `<html data-scheme>` and the `color-scheme` meta
  from the saved value, so the first paint is already right. A click applies at once and is remembered by
  `POST /page-scheme` (token-checked, 1 MiB cap, only `light|dark|system` accepted), which rewrites that one line
  of `.env` and leaves every other byte alone (`setup_web.set_env_key`). It never restarts Odicto and never raises
  the save bar, and Save neither carries nor changes it. Each colour is one line in
  `assets/setup_template.html`, `light-dark(light, dark)` (`DESIGN.md` 2.3.1); `tests/test_setup_page_look.py` and
  `tests/test_theme.py` compute the contrast of both schemes for every preset and the custom colours. Motion (Off,
  Reduced, Full) lives beside Mode and stays in the browser's `localStorage`.
- **Subtitles (Setup page):** a user drops an audio or video file on Setup's Subtitles view and gets
  timed lines plus SRT, VTT and text downloads. The user picks the speech engine: **On this computer**
  (a local model chosen from a picker) or a cloud engine whose key is saved (Groq, Gemini, OpenRouter).
  The page shows one thing at a time: the drop zone, the question, the running job, the failure, or the result. The drop zone
  says where the audio goes. One closed line below it says how Odicto listens; it holds the engine cards, the local model and
  the language, and it opens by itself when the chosen engine cannot run. A cloud engine without a key says "Needs a key" and
  has one "Add key" button. The first upload to a cloud engine asks "Send the audio to <Provider>?"
  (buttons "Not now" and "Send the audio") and shows the destination origin in mono in the question itself.
  The page shows before the upload where the audio goes (the origin, `scheme://host[:port]`, that the saved API
  address names, from `GROQ_API_BASE`, `OPENROUTER_API_BASE` or Gemini's `GOOGLE_GEMINI_BASE_URL`; never a user
  name, path or query) and who bills it, asks once per cloud engine **and origin** in the browser before its first
  upload (a moved address asks again). Audio and keys go over https only: an address that is not https makes the
  engine not ready ("This address is not encrypted (https)...") and nothing runs. The upload carries `destination`
  (the origin the user approved); the server refuses a stale one, passes it to the worker in its stdin job line,
  and the worker compares it with the origin its own fresh settings give, refusing (`destination_changed`)
  before it sends a byte or a key. Every cloud request goes through one guarded HTTP client
  (`speech_engines.guarded_client`): it never follows a redirect, refuses before sending any request whose origin
  is not the approved https origin, and treats any 3xx answer as an error (`redirected`), so a redirect can
  never carry audio or a key to another host. Gemini's Subtitles client is built for the Gemini API at that origin,
  uses that same guarded client, and ignores the SDK's Vertex and enterprise environment switches. The consent
  prompt is a frozen snapshot of the engine (id, origin, label, provider): its text, the remembered consent and
  the upload's `destination` come from it alone, and an engine-list refresh that finds another origin closes
  the prompt. Starts on
  the dictation engine when that is ready, and never switches engine unless the user clicks: an engine that
  stops being ready stays selected, shown as not ready, with Start off (a failure offers each other ready
  engine as a button). Cancel is done only when the server accepted it and the job reports settled (its
  worker has exited, which was seen: a worker that ignores terminate and kill keeps the job unsettled and its
  model leased while the server keeps trying); until then the page says "Cancelling" and a failed cancel offers
  "Cancel again". Every child process (a worker, a download) has one owner, `supervised_child.SupervisedChild`:
  only its `on_exit_observed` releases the slot, folder and model lease, the exit is also checked on every
  status poll, sweep and shutdown, and stop and kill are retried on a timer whether or not the child's output is
  open. Setup's once-a-second lifetime loop also calls `TranscriptionJobs.maintain()` and `ModelJobs.maintain()`
  (exit looked for, a wanted stop repeated, a failed delete or a crash leftover retried every 5 s at most), so
  ownership never depends on a page polling. A page job that reports `cancelled` or `error` is polled until `settled`,
  for a recovered upload too, and so is any upload reply that names a job: a start that failed after its worker
  existed answers `{"ok": false, "error": ..., "job": id}` and the page follows and can cancel that job. When the answer to an upload is lost the page shows "Checking", asks `POST /transcribe/status`
  for the job by its upload id, retries, and says the upload was interrupted only when the server has no job. Engines
  and models are data: `app/speech_engines.py` (`ENGINES`, one row and one adapter per cloud engine) and
  `app/local_models.py` (`LOCAL_MODELS` rows; `FAMILIES` classes). The page draws every list from
  `POST /subtitles/engines` and `POST /local-models`, so it names no engine or model. A cloud recording is
  cut at quiet moments into parts under the provider's size limit; text-only answers give a text file
  and no SRT or VTT; a failure after some parts (of any kind) keeps their lines for download; words or segments
  that do not spell all of the provider's text never replace it (the whole text stays as one phrase over the
  part). One rule in `subtitles.build_cues` serves every engine, local too: a segment's word times are used
  only when the words, joined, reproduce the segment's text exactly apart from white space (case, punctuation
  and symbols count); otherwise the segment's own text and timing are used. Even then the cue text is always cut from
  the segment's own text (each word is mapped to its character span there and gives only its times), so spacing,
  digits and symbols stay as written (`Pay $10.50 now.` is never `Pay $ 10 .`), and a cue never starts inside a
  token the text has no space in. The timing label is the weakest segment with text: `word` only when all have usable
  words, `segment` when one has only a time span, else `none`. The result screen says "keeps no
  copy of the recording" only once the server reports the temporary copy deleted (`cleanup_pending` false); while
  it is true the line says the copy is not deleted yet and is retried. Local models are managed
  on the Speech page, in a "Manage downloaded models (N of M)" disclosure that is closed until a download runs
  (`/local-models/download|cancel|delete`; a download is one child process; delete
  goes through the family, warns when dictation uses the model, and is refused while a job or download holds
  the model's lease: a Subtitles job holds it until its worker has exited, a download until its process has; a
  lease has one holder with its own token and is not re-entrant, so a second delete is refused too).
  A stopped download deletes all of that unfinished model (`delete_unfinished`), unless another process loads it now or
  has just finished it. A failed one deletes only its parts:
  the complete files stay for the next try, and the row names their size and offers Delete.
  A delete plan is made from the selected repository alone and checked before it runs, and the outcome is read
  back from that repository's own folder (not the scanner's view), so a locked file, or a folder that cannot be
  examined (an access error is not "absent"), is reported as busy or failed, never as done.
  The worker gets its job as one JSON line on stdin and reads keys from its own `.env`: no key is ever in
  a command line, a log or a page payload. `POST /transcribe/upload` is the one route with a raw file body
  (`X-Odicto-Token` header checked before any byte is read; 2 GiB cap; every other route keeps the 1 MiB
  cap) and takes `engine`, `model`, `language` and (for a cloud engine) `destination`; a local model
  this computer cannot run is refused before the file is stored. Each upload gets a new private folder under
  `DATA_ROOT/transcribe-spool/` (0700; on Windows a protected access list from
  `tools.distribution.manager.private_directory`), deleted when the job ends. A folder that cannot be
  deleted yet is retried on every status poll and at shutdown, and the page says so; Setup start sweeps
  the rest. The page sends its own upload id, so Cancel reaches a job whose id it never received.
  One job at a time runs in its own process (`app/file_transcription.py`), which exits when Setup's pipe
  closes. PyAV opens only an allow-list of demuxers, so playlist and concat scripts cannot read other files.
  An elevated Setup refuses uploads, downloads and deletes. So a Setup that finds itself elevated lets the
  desktop's normal user open it (`windows_admin.hand_to_normal_user`, with the desktop shell's token), whoever
  started it: the tray of an admin-mode owner, a terminal, the installer. Only when that fails does it open elevated. Transcripts live in memory only and are never logged.
- First Ollama pull downloads the LLM (size depends on model). Odicto only
  starts/calls Ollama when `LLM_PROVIDER=ollama`.
- **Config cascade:** saved generic `LLM_*` keys (`LLM_MODEL`, `LLM_MAX_TOKENS`,
  `LLM_REASONING_EFFORT`) apply to whichever provider `LLM_PROVIDER` selects;
  per-provider keys (`META_*`, `GEMINI_*`, `OPENROUTER_*`) are optional
  overrides that win only when set. The built-in default provider is `none`
  (raw dictation until a key is picked). Blank values behave like
  commented-out lines: the next tier applies. A blank shortcut is the exception: it is off.
  The readers in `config.py` make every saved line usable, because the start, an update and Setup
  all read the same file: a word outside its table (`AI_CHOICES`, `HUD_CHOICES`) gives the default, and a
  number out of range the default or the nearest limit, both with one warning in the log. `true|1|yes|on|y|t` is yes,
  `false|0|no|off|n|f` is no, and another word is no with a warning. The page and Save read a number with the
  same `read_number`.
  A new setting takes one of these readers and never raises (`TestEverySavedLineCanBeRead`).
- **`.env` has one reader and one writer, `app/settings_file.py`,** for Odicto, Setup, the tray and Subtitles. A Save lays
  the file out as `.env.example` is, and keeps the text and the meaning of every setting that was not changed. A line
  that nobody can read stays too, with `#? ` before it, and the log names it.
- **API keys are per provider and remembered:** `META_API_KEY`,
  `OPENROUTER_API_KEY`, and `GEMINI_API_KEY` are independent; the setup page
  saves whichever provider you configured, masks stored values, and never
  requires re-entry of a saved key. A legacy `LLM_API_KEY` in an old `.env`
  is ignored with a one-line deprecation warning.
- **Defaults live in one place:** `ENV_DEFAULTS` at the top of `config.py` is
  the single source of built-in defaults; `.env.example` must agree with it.
  `test_units.TestEnvExampleParity` fails when an uncommented `.env.example`
  value drifts from a default, when a known key is undocumented, or when the
  example documents a key the app does not read. Update both together.
- **Prompt files:** `prompt.txt` is the private live prompt (gitignored). If it
  is missing, or equals the standard prompt of any released version, `prompt.txt.example`
  is used. Changing `DEFAULT_SYSTEM_PROMPT` means adding the old text's SHA-256 to
  `config._OLDER_PROMPT_HASHES`. That example must match
  `DEFAULT_SYSTEM_PROMPT` in `config.py` byte-for-byte. `config.ai_prompt` is the one rule for which
  prompt counts: `prompt.txt`, then the file that an old `.env` names, then the text in it, then the example.
  Setup Save writes `prompt.txt` and sets `SYSTEM_PROMPT_FILE=prompt.txt` with `SYSTEM_PROMPT`
  empty, and any Save moves an older prompt there. Do not store a second copy of the body in `.env`.
- **OpenRouter:** set `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY`, and
  `OPENROUTER_MODEL`. Localhost `LLM_API_BASE` is auto-rewritten to
  `OPENROUTER_API_BASE`. Every chat call sends `provider.sort=latency` (lowest
  time-to-first-token host, not cheapest) and `reasoning.effort=none` (skip
  thinking when the model allows it). Override with `OPENROUTER_PROVIDER_SORT`
  (`latency|throughput|price`) and `OPENROUTER_REASONING_EFFORT`
  (`none|minimal|low|medium|high|xhigh|max`). Models that require reasoning
  reject `none`. Odicto fetches OpenRouter `GET /api/v1/models` (cached) and
  clamps effort to that model's `supported_efforts` / `mandatory` flag; GLM-5.3
  is only a fallback when the catalog has not loaded. A 400 "reasoning is
  mandatory" still retries at `low`. Odicto will **not** spawn Ollama in this
  mode.
- **Meta:** set `META_API_KEY` and `META_MODEL`. Default
  model is `muse-spark-1.3-contributor` — do not silently fall back to the
  base `muse-spark-1.3` SKU.
- **Gemini:** set `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`,
  and `GEMINI_MODEL` (default `gemini-3.5-flash-lite`). Uses the GA Interactions API
  via the `google-genai` SDK (`client.interactions.create`). Optional
  `GEMINI_THINKING_LEVEL` (`minimal|low|medium|high`, default `minimal`).
  Odicto will **not** spawn Ollama in this mode.
- **Gemini Transcribe 1 (STT):** unary `GEMINI_TRANSCRIBE_MODEL=gemini-transcribe-1`
  via `interactions.create`; live tap-to-talk uses
  `GEMINI_TRANSCRIBE_LIVE_MODEL=gemini-transcribe-live-1` (Live API, Manual VAD).
  Both released 10 Dec 2026 as drop-in upgrades of the 3.5 models. `app/gemini_models.py`
  owns the ids; a saved retired id (`gemini-3.5-transcribe`, `gemini-3.5-transcribe-live`)
  is read as its successor (one console line), in the app and in the Subtitles worker.
  Requires `google-genai>=2.20.0` for `AudioTranscriptionConfig.mode`.
  Free-tier audio may be used to improve Google products.
- **Ollama:** set `LLM_PROVIDER=ollama`, `OLLAMA_MODEL` (default `qwen2.5:1.5b-instruct`);
  per-provider keys — use `OLLAMA_MODEL` for Ollama only (hand-edit `LLM_MODEL` is
  the legacy generic tier that the setup page no longer writes).
- **OpenRouter default model** is `openai/gpt-5.6-luna` (override with `OPENROUTER_MODEL`).
  Default routing is lowest-latency + no thinking (`OPENROUTER_PROVIDER_SORT=latency`,
  `OPENROUTER_REASONING_EFFORT=none`).
- **Provider `none`:** raw dictation only; no LLM client; Ollama not started.
- **A missing AI key never stops Odicto.** OpenRouter, Meta, Gemini or Groq without a key starts and
  dictates; AI answers are off, Home says so (`config.notice`, view `connections`) and Save says the same.
- macOS requires **Accessibility** and **Input Monitoring** permissions for
  `pynput` global hooks and synthetic copy/paste. In a managed install the small app
  `~/Applications/Odicto.app` holds them, and `start`, `setup` and `restart` run inside it
  (`tools/distribution/mac_app.py`). Never change its script or `Info.plist` without need: a new
  `mac_app.VERSION` makes every person give all permissions again.
- Linux uses rootless X11 grabs through python-xlib; Wayland fails preflight.
- GPU: `WHISPER_DEVICE=auto` keeps **tiny/base on CPU** so login does not pay a
  ~1GB CUDA context for a 75MB model. Larger models (`small` and up) still try
  CUDA first. A card that does not load or decode is left for the processor; a chosen `cuda` then says so
  on Home, and Setup offers Graphics card only when a background check finds an NVIDIA card (or it is the
  saved choice). Set `WHISPER_DEVICE=cuda` to keep the chosen model resident in
  GPU memory from startup. That load runs one silent warmup so the first
  hotkey does not wait on CUDA kernel setup. macOS uses CPU (int8).
  faster-whisper has no Metal backend.
- Stop with `stop_dictation.bat` / `bash stop_dictation.sh`, or
  `.venv/bin/python odicto.py stop`.
- **Admin mode (Windows)** is off by default and is a switch on the setup page. On means the
  gitignored marker `.odicto-admin-enabled`, a highest-privilege logon task named `Odicto`, and a
  Startup shortcut at that task. Only `scripts/windows/admin_mode.ps1` writes them, through UAC
  once per switch change (`windows_admin.set_admin_mode`). With the switch on, `start_dictation.bat`,
  `odicto.py start|restart|stop` and setup Save show no UAC prompt: start runs `schtasks /Run /TN
  Odicto`; stop and restart signal the per-install quit event (`Local\Odicto-quit-<12 hex>`, made
  by the owner after it holds the lock) and wait for the owner PID to exit. A missing task or event
  falls back to the helper (UAC) and says why. Never run `admin_mode.ps1`, `schtasks`, or any start
  or stop script in a test or an agent session on a machine that runs Odicto for real.

## STRICT: single instance only (never stack keyboard hooks)

The full lock → hook-bind gate diagram and the invariant list live in
[`docs/architecture.md`](docs/architecture.md) (§7 and §13). The operational rules below are the
short version.

**Why normal typing is related to Odicto:** the hold-to-talk hotkey installs a
**system-wide** keyboard hook with suppression. While Odicto is running,
**every keypress in every app** goes through that hook — not only the chord and
not only while recording. A second Odicto process installing a second hook can
deliver each character twice (`tthhiiss`). That is not the mic, Whisper, or paste
path; it is the global hook layer.

The Windows mutex + lockfile layering is preserved. On macOS/Linux the
equivalent install gate is an exclusive `fcntl.flock` on `dictation.lock` plus
process enumeration. From 1.5.0 a second lock, the session hook lock, is shared by
every install in the user session (a source checkout and the managed install): a
`Local\Odicto_KeyboardHooks_<scope>` mutex on Windows, an X selection on the X server
on Linux, and an flock on `~/Library/Application Support/.odicto-keyboard-hooks-<scope>.lock`
on macOS, where a root copy is refused. A busy lock exits 75 (`EXIT_ANOTHER_OWNER`; the
managed command prints "Another copy of Odicto is running"); a lock error exits 2.
A copy older than 1.5.0 does not take the session hook lock, so it can still hook beside a
newer copy: retire its startup entries and stop it before a newer copy starts.
Tests isolate the lock with `ODICTO_HOOK_LOCK_SCOPE` (`tools/run_tests.py` sets it).

**Hard rules for agents and operators:**

1. **Never run two Odicto `main.py` processes** for the same install.
2. Before a new start, prefer the stop/start scripts (they stop first).
3. Startup **must** acquire the install-scoped lock and the session hook lock (one per
   user session, for every install), and kill orphan `main.py` processes; if a lock cannot
   be taken, **exit without** installing hooks.
4. **Never** install global hotkey hooks unless both locks (install and session hook) are held.
5. On shutdown, always release hooks and the lock so typing returns to normal.
6. If the user reports **double letters while typing**, assume stacked instances
   first: stop all, confirm no `main.py` left, start **once**.
7. Do **not** “fix” orphan kill by restoring the old WMIC
   `for /f tokens=2 delims==` batch loop.

## Do not

- Do not read, view, open, or publish `.env` or API keys (`OPENROUTER_API_KEY`, etc.); inspect `.env.example` or `config.py` instead.
- Do not hardcode OS-specific paths in docs/scripts; use `platforms.base`.
- Do not replace the hotkey/paste behavior without user request.
- Do not assume Ollama is stopped system-wide just because `LLM_PROVIDER` is not
  `ollama` — only Odicto’s own spawn path is skipped.
- Do not allow multiple Odicto instances / stacked keyboard hooks.

## Transcript polish and Groq chat

`LLM_PROVIDER=groq` uses `GROQ_API_KEY`, `GROQ_API_BASE` and `GROQ_MODEL`
(default `openai/gpt-oss-20b`), separately from `GROQ_STT_MODEL`. The setup page
offers an editable chat model on AI. The one saved key of Groq stands on Connections and serves speech and AI.
`POLISH_HOTKEY=f8` requests polish separately from dictation. A blank disables it;
a default `F8` that another shortcut already uses is off, with no notice.
`POLISH_MODEL` blank uses the selected AI model. Polish replaces the selection in place
(one paste; Ctrl+Z undoes it), only when the window and the selected text are unchanged
when the result arrives. It never touches AI memory.
`POLISH_DICTATION` is an ignored legacy key. `AI_CLIPBOARD_IMAGE=false` makes screenshots
explicit; when enabled the HUD reads them on Qt's GUI thread. Auto Whisper uses
CPU when its bounded CUDA probe fails, and always on macOS. `SAMPLE_RATE` is always
16000, whatever is saved. Run `.\tools\verify.ps1` (or `python tools/run_tests.py`); it is the full gate.

## Reliability behaviour

- **Timing keys** (invalid numbers log a warning naming the key and fall back to the default):
  `PASTE_DELAY_SECONDS` (default 1.0; wait after the paste chord before the clipboard restore, 0.15-10),
  `MAX_RECORDING_SECONDS` (600; auto-stop and process, 0 = no limit),
  `STT_DEADLINE_SECONDS` (20) and `LLM_DEADLINE_SECONDS` (30) are wall-clock limits per stage,
  `CANCEL_HOTKEY` (`esc`; cancels PROCESSING, never suppressed, blank disables),
  `LOG_TRANSCRIPTS` (`false`; `dictation.log` holds lengths and timings, never text),
  `POLISH_MAX_CHARS` (1200; polish is skipped above it, 0 = no limit). Polish waits 4 s plus 1 s per
  100 characters, at least 10 s, capped at `LLM_DEADLINE_SECONDS`. OpenRouter polish sends the lowest reasoning effort
  the model allows, not `OPENROUTER_REASONING_EFFORT` (measured: Haiku 3.0 s at high, 1.1 s at none).
- **Clipboard:** `platforms/clipboard.py` snapshots every format (Windows: all HGLOBAL formats;
  macOS: NSPasteboard items; Linux: text, and a non-text clipboard falls back to typing).
  Restore is synchronous: `paste_text` holds the clipboard lock, waits `PASTE_DELAY_SECONDS`,
  then restores only if the clipboard still holds Odicto's payload (Windows checks the change
  token inside the same OpenClipboard session that writes). A restore that still fails after
  ~2 s of retries (same guard) is dropped with a HUD notice (`typer.last_paste_restore_failed()`);
  no state carries to the next paste (the carry-over was removed after three review rounds).
  No background restore thread exists. The AI
  selection probe sends Ctrl+Insert in IDE hosts (VS Code, JetBrains) instead of Ctrl+C, and
  returns `""` when the clipboard cannot be saved.
- **Recorder:** an overflow or callback gap keeps the audio, processes it, and flags the HUD
  (`Mic gap · check text`). Only a dead stream with no audio errors. Reconnect refreshes
  PortAudio and falls back to the default device.
- **Pipeline:** speech that errors or times out, in the cloud or on this computer, keeps the audio
  for a retry (after local Whisper with `LOCAL_SPEECH_BACKUP=true`). An AI timeout
  keeps the raw text. Cancel and late results never paste. Init retries with backoff and leaves
  no zombie. Shutdown removes hooks before it takes the lifecycle lock (3 s timeout) and ends
  an in-progress paste's restore wait early. In toggle mode the AI selection probe starts at capture start. Whisper
  prewarms at capture start. Preflight problems print and show in the HUD.
- **Providers:** `http_clients.py` holds shared keep-alive clients with connect, read, write
  and pool timeouts. One shared Gemini client runs with SDK retries off. Groq and Gemini
  receive FLAC uploads; OpenRouter stays WAV.
- **Save:** the page sends only the fields that were changed on it (`changedFields`), with `fetch`, and gets
  `{saved, message, kind, shortcuts}`. So a new field must show what Odicto uses, and `merge_env` must leave a setting
  that it does not get as Odicto uses it (`TestThePageAndOdictoAgree`). A list that arrives after the page has opened
  fills its fields inside `withoutEdit`, so that is no edit. A refused Save
  writes nothing (neither `.env` nor `prompt.txt`) and leaves the page as it was, with each reason under its
  shortcut. An accepted one reloads the page on the same view, which then shows the message. Until the answer comes the
  form is `inert`. After the write every answer says `saved: true`, and a lost answer never claims a result (`NO_ANSWER`). A restart that
  fails is one sentence with its reason; `restart_odicto` raises `RuntimeError` with that reason only.
  `/status` carries `settings` (`setup_web.settings_stamp()`): a question in a window that is older than the settings sends
  every answer, also one that this page has as saved. An answer holds only what its question showed.
  `/status` also carries `run`, which is new with each Setup. When it changes, this page can do nothing any more (its token is
  old): it says so and offers Reload. Only a page that waited for an update loads itself again.
- **Start at sign-in (managed install):** off after an install. The switch on System and its word in the letter on Home
  (`POST /autostart`), `odicto autostart` and `odicto remove-autostart` all call `managed_autostart.switch`. An entry
  that Odicto did not make is named and kept. Windows gets a minimised `.lnk`; a `.cmd` of an older release is replaced after a start.
- **Icons (managed install, standard home only):** the install and a start make the Mac app when it is missing, or
  three Linux menu entries (`linux_menu.py`). A start makes the entries only once, so one that the person changed or
  deleted stays so. The installer brings back a missing one.
- **A crash is not a stop.** A quit, a sign-out and a requested stop remove `data/dictation.pid`; a crash leaves it.
  `tools/distribution/watch.py` (one per start) then starts Odicto again, at most three times in an hour, and Home
  says when. New code that ends Odicto on purpose must remove that file (`DictationApp.remove_pid_file`).
  Decisions for these three: `docs/engineering-notes.md`, "An icon, a start at sign-in, and a way back after a crash".
- **Updates (managed install):** `update --apply` is the one operation that installs a waiting release
  (Setup's **Install X and restart**, the tray's **Install update X**, and Setup's Start). Setup starts it
  through `app/managed_updates.py` and closes itself; the page reloads when the new Setup answers. Save's
  restart passes `--no-auto-updates` and never installs. A newer version is on trial until it has started once
  (`trial` in `active.json`): only `mic` and `speech-download` count as started, and a first start that fails, with an
  exit code or an error, brings the version before back. `BusyError`, `RefusedError` and another running copy say nothing
  about the version, so its trial goes on. Decisions: `docs/engineering-notes.md`, "Updates that need no second start".
  Never run it on a machine that runs Odicto for real.
- **Setup page:** each launch makes a CSRF token (`X-Odicto-Token` header or hidden field).
  The Host header is checked strictly. Bodies are capped at 1 MiB (411 no length, 400 bad
  length, 413 too large).
- **Status:** `odicto.py status` lists environment problems. POSIX start waits with
  `odicto.py wait-ready`.
- **Test gate:** `tools/run_tests.py` discovers `tests/test_*.py`, enforces a test-count floor
  that may only rise, and a per-platform skip allow-list. CI and `verify.ps1` both use it.
  `tests/test_units.py` is hash-frozen; a re-base needs a numbered reason line in
  `tools/verify.ps1`. The mic diagnostic is `tools/manual_pipeline_check.py` (manual, not in the gate).
