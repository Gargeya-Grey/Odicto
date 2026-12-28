# Odicto — Architecture

**This file is the canonical architecture reference.** `README.md` and `AGENTS.md` link here
rather than repeating it. If you are an agent or a new contributor, read this first, then
[engineering-notes.md](./engineering-notes.md) for why things are shaped this way.

Odicto is a **push-to-talk dictation tool with optional AI reframing**. You hold (or tap) a
global hotkey, speak, release, and the text is pasted at your cursor. With a second hotkey the
transcript is first sent to an LLM as a prompt, and the model's reply is pasted instead.

---

## 1. The 60-second tour

| Question | Answer |
|---|---|
| Entry point | Root `main.py` / `odicto.py` launch the implementations in `app/`; `app/setup_web.py` serves setup |
| How it starts | Installed `odicto start` selects the active managed release; source debug helpers launch `main.py` |
| Where config comes from | `.env` → `ENV_DEFAULTS` in `config.py` (single source of defaults) |
| How text reaches your cursor | `typer.py` — clipboard paste, or **typing** when the target is a terminal |
| Speech to text | `transcriber.py` — local Whisper or Cohere, or cloud Gemini, Groq, or OpenRouter. Chosen in Setup or in the tray menu |
| Optional LLM | `refiner.py` — `none` / `ollama` / `openrouter` / `meta` / `gemini` / `groq` |
| Audio capture | `recorder.py` — a persistent `sounddevice` stream + 0.4 s pre-roll |
| The bit that bites you | a **global keyboard hook with suppression**, hence the single-instance lock |

**Installed application**

Run `install-managed.ps1` (Windows) or `bash install-managed.sh` (macOS/Linux),
then use `odicto setup`, `odicto start`, and `odicto stop`. The [README](../README.md)
is the customer journey. The [development guide](development.md) documents source
installation and advanced configuration.

**Source development**

```bash
.\scripts\windows\run_debug.bat            # Windows: foreground, console logging
bash scripts/posix/run_debug.sh             # macOS / Linux
.\scripts\windows\setup.bat                # configure a provider + API key in a web form
.venv\Scripts\python.exe odicto.py config   # show every resolved value and its source
```

---


## Project folders

```text
app/                Application modules and platforms/ OS backends
assets/             Setup page HTML, CSS, and JavaScript
tests/              Unit, reliability, equivalence, and layout tests
scripts/windows/    Windows setup, debug, stop, and startup helpers
scripts/posix/      macOS/Linux setup, debug, stop, and startup helpers
tools/              Verification and architecture tooling
docs/               Architecture, engineering notes, and research
```

The root keeps the README, dependency list, installers, settings templates, and small
`main.py`, `odicto.py`, and `start_dictation.*` launchers. Existing startup shortcuts can
continue to use those entry points. Private `.env` and `prompt.txt`, and ignored runtime
logs, PID, and lock files belong at `DATA_ROOT`. Source installs use the install
root; managed versions share a stable data directory outside release folders.
`ROOT` always identifies the current release's code and assets.

`tools/distribution/manager.py` owns release staging, activation, rollback and
stable launch reservations. It also reads the release manifest before the GitHub API and
retires old release folders (renamed to `.trash-` under `manager.lock`, deleted after the
lock is released). `migration.py` represents a source handoff with typed
plans and reciprocal transaction receipts. It leases both roots, copies only
known configuration files without interpreting them, and retires only proven
startup ownership. The manager loads three small modules from the active release: `mac_app.py` (the
Odicto app of a Mac and the commands that run inside it), `linux_menu.py` (the entries in the
applications menu) and `watch.py` (one process per start that starts Odicto again after a crash).
Reasons: `docs/engineering-notes.md`, "An icon, a start at sign-in, and a way back after a crash".
`app/managed_updates.py` is what Setup and the running app know about
updates: it reads the manager's files and starts its commands through `launcher.py`
(see `docs/engineering-notes.md`, "Updates that need no second start").
`app/migration_guard.py` blocks pending source launches and
forwards completed handoffs through the stable managed launcher. The source
guard also runs after acquiring the runtime lock, before hooks can bind.

On Windows, `tools/distribution/managed_admin.py` and
`scripts/windows/managed_admin.ps1` manage a home-specific elevation task targeting
the stable `bin/odicto.ps1 admin-task` command. A private reservation and startup
pipe bind elevated readiness to the initiating launch. The task has no login
trigger; `app/managed_autostart.py` owns the single stable login entry (the switch on System and its word on Home,
`odicto autostart` and `odicto remove-autostart`). Enabling
admin mode requires compatible release capabilities during update and rollback.
The elevated task rechecks readiness before spawning, since a medium-integrity
caller can be denied access to an existing elevated owner's command line.
Private managed directories (home, data, releases, each release and each migration
transaction) come only from `manager.private_directory`; the source admin receipt folder
uses it too. On Windows a new directory is created atomically (`CreateDirectoryW`) with an
explicit protected DACL: SYSTEM, Administrators, OWNER RIGHTS and the token user, inheriting
nothing on any Python version. An existing directory gains one explicit inheritable grant
for the token user (after leading explicit denies, before inherited entries; an inherited or
non-propagating grant does not count, and a junction is refused), so files that
an elevated process owns stay readable to the same account. The grant is not treated as
proof of effective access: deny entries are not modelled (CREATOR OWNER substitution, logon
and deny-only groups), and a reader that is still denied reports "access denied" with the
folder to check. The elevated helper adds the same grant before it writes, and refuses
approval by another account. Decision record: `docs/engineering-notes.md`, "Private
directory deny entries".
Application lifecycle, migration and admin commands bind the active release's
verified dependencies after checking the Python ABI. They keep the same supervisor
process and startup pipes. Installation, updates, rollback and metadata commands
remain independent of application dependencies.
Migration records every known file, including its
absence, and revalidates that inventory when a transaction resumes. Prompt-reference
validation uses the same dotenv grammar as the application and exposes no values.
An elevated release receipt can retire an abandoned reservation after its supervisor
exits. The runtime and Setup leases still block activation while an owner is active.
An explicit admin stop can signal the owner before reservation cleanup.

Application modules keep their existing import names. The launchers and `tests/__init__.py`
put `app/` on Python's import path; no installation or package build is required.
Run tests from the project root with `python -m unittest discover -s tests -t .`.
The optional microphone diagnostic is `python tools/manual_pipeline_check.py`.

### Runtime recovery and diagnostics

An ordinary start first acquires both ownership locks and exits if another owner
holds them. Only the exclusive owner sweeps orphan processes before binding hooks.
The Windows root has three entry points: `start_dictation.bat`, `setup.bat` and
`stop_dictation.bat`, thin wrappers over `scripts/windows/` (macOS and Linux: `.sh`
wrappers over `scripts/posix/`). A double-click on the root `start_dictation.bat` is an
ordinary start that leaves a running owner alone; it shows the result, closes after about
three seconds on success and stays open on failure. `/min` and `/nostartup` are ordinary
starts; the internal Windows launcher also supports explicit `/restart`.
`setup.bat` starts `pythonw odicto.py setup` and exits; the setup server ends when its page
closes. `install.ps1` refreshes the Start Menu folder "Odicto" (Odicto, Odicto Setup, Stop
Odicto, with `assets/odicto.ico`) unless `-NoShortcuts` is given.
The launcher waits for a fresh heartbeat from the verified owner and recent
microphone callbacks before reporting ready (`odicto.py wait-ready`). A managed start that
does not follow an update also counts a verified owner that is still starting but runs: it
waits for a microphone (`mic`), its speech model did not load (`speech`) or it downloads the
model (`speech-download`), or a shortcut cannot be bound (`hotkeys`). `wait-ready
--report-waiting` names that state (`ODICTO-WAITING <state>`, exit 20, 21 or 22), and the start
succeeds with a one-line notice. A start after an update is strict: a fully ready owner counts,
or one that waits for a microphone or downloads its speech model, and anything else rolls the
update back. A Windows
virtual environment normally has a launcher PID and a child interpreter PID;
stop output counts processes, not independent app instances. Any failed or
unconfirmed termination cancels restart and retains ownership metadata.
Process matching checks the executed Python script, rather than mentions of
`main.py` inside an agent command. A stale PID file cannot authorize killing an
unverified process. An intentional restart remains an explicit stop followed by
start; debug launchers and setup Save perform that explicit restart.

A normal-integrity Odicto cannot hook keys typed into an elevated window, such as an
Administrator Windows Terminal. **Admin mode** is therefore a per-install switch, off by
default, on the setup page. The switch is the gitignored, install-specific marker
`.odicto-admin-enabled`. `windows_admin.set_admin_mode(root, enabled)` runs
`scripts/windows/admin_mode.ps1` once through UAC (one prompt per change). On: register the
user's own highest-privilege `Odicto` logon task, point the Startup shortcut at it, write the
marker, restart Odicto elevated. Off (`-Action Disable`): refuse unless the task and shortcut
are exactly this install's shape, stop the elevated owner, remove the task, point the shortcut
back at direct `pythonw`, delete the marker; then a normal Odicto starts. The helper never
approves UAC itself.

With the marker present and no elevation, daily use shows no prompt. `run_if_needed`
(root `main.py`, `odicto.py start|restart|stop`, setup Save) decides:

- start (`Ensure`): a running, ready owner (`odicto.py wait-ready`) is left alone; otherwise
  `schtasks /Run /TN Odicto` starts it (the task is highest-privilege and belongs to this user),
  then `wait-ready --timeout 30`.
- restart (`Start`): `request_quit`, wait for the old PID to exit, then the task, then
  `wait-ready`. No new owner starts before the old PID is gone; the single-instance gate in
  `app/main.py` remains the final authority.
- stop: `request_quit` first. The elevated helper `Stop` runs only when the event is missing or
  the owner did not exit, and the fallback prints why.

The quit signal is a named event `Local\Odicto-quit-<12 hex of the install root hash>`. The
owner creates it only after it holds the single-instance lock (`windows_admin.start_quit_listener`,
called once in `app/main.py`). Its security descriptor
`D:(A;;0x100002;;;<user SID>)S:(ML;;NW;;;ME)` lets a Medium-integrity process of the same user
signal it. A daemon thread blocks on it (no polling) and posts the tray "Quit Odicto" steps
(tray hide, `QApplication.quit`) to the Qt thread, so `DictationApp._shutdown` runs as for the
tray menu. `odicto.py wait-ready` needs no elevation: it reads the heartbeat and treats an
unreadable working directory of an elevated owner as "unknown", still requiring the absolute
`main.py` path. Without the marker nothing changes and nothing elevates. The single-instance
gate in `app/main.py` is unchanged.

The microphone reuses one persistent stream during healthy operation. Startup
retains bounded retries for a device that is not ready at login. Windows logs
confirmed a Yeti endpoint disappearing and returning while its old stream stayed
stalled. If callbacks are more than three seconds stale at the next capture,
start closes the old stream before reopening the same device, then waits at most
one second for fresh callbacks. The same reconnect runs when the ring holds at least one
second of input whose peak stays below `AudioRecorder.DEAD_PEAK` (1e-3, about 33 steps of
16-bit audio): a Yeti stream was seen calling back for 12 hours at 1 to 15 steps while a
fresh stream on the same device read normally. Native stream operations are serialized
against shutdown; an unsuccessful close cannot authorize a second stream. There is no
background reopening: both checks run only at the next hotkey. Status reads never alter input.
Healthy hotkeys reuse the stream and pre-roll without opening a device.
On Windows, a stream on the MME host API opens with `AudioRecorder.MME_LATENCY_SECONDS` (1.0 s)
of host buffers; every other host API and system keeps `latency="low"`. A refused deep open tries
`"low"` in the same attempt (`_input_latency`, `_open_persistent_stream`). The deeper buffer stops
the overflows that a busy interpreter causes, but heavy starvation still loses audio, and the
gap flag still reports it (`docs/engineering-notes.md`, "Microphone host buffers").
Input overflow or a callback gap keeps the captured audio and flags the capture; Stop
processes it and the HUD shows "Mic gap · check text". Only a dead stream with no audio
errors. A capture longer than `MAX_RECORDING_SECONDS` stops itself and is processed.
Reconnect refreshes PortAudio and falls back to the default device. Quiet speech remains valid.
When PortAudio has no default input device but has input devices (WSLg, whose ALSA layer offers a
`pulse` device and no default), a start that has no chosen device uses the input named `pulse`, then
`pipewire`, then `default`, then the first input device, and logs which (`AudioRecorder._fallback_input_device`,
queried in `_open_persistent_stream`; metadata only). A system with a default input, a cached or chosen
device index, or no input device at all keeps the old behaviour. The device that opens is cached as
before, and a lost device falls back again through the same rule.
Native driver calls cannot be forcibly interrupted within Python; a driver that
hangs during close/open can still require an explicit process restart.
The production keyboard hook only snapshots the chord and enqueues an action;
one daemon worker performs ordered capture actions, including reconnect. Device
work never waits inside the global hook. Start/Stop order and modifier snapshots
survive queued input, and shutdown discards queued work. Both dictation modes
announce recording only after capture starts. Failed starts appear in the HUD.

`python odicto.py status` reads a metadata heartbeat in `dictation-health.json`:
PID, readiness, capture state, microphone closure state and callback age.
Published readiness is false when callbacks are stale or input is closed; the
internal initialized state still permits the next hotkey to reconnect input.
The heartbeat publishes that state as `initialized`, and what start-up waits for as
`init` (`stage`: `mic`, `speech`, `speech-download` or `hotkeys` while a step runs;
`reason`: the code of the last failed attempt, cleared when that step works; `detail`: one
plain sentence, only for a shortcut that cannot be bound). `notices` lists what Home says
below its hero (`config.notice`, taken back with `config.clear_notice`). The AI service is
not a start-up step: `_prepare_ai` runs after the app is ready, and again at the next Ask AI
or Polish while it has no client. `odicto run status` prints one `Start-up:` line from it. Device name, host API and input peak/RMS are included; last completed capture
duration and RMS survive ordinary pipeline cleanup. These are magnitude
statistics, not recorded audio or a speech-quality verdict. Status reads never change
the stream; only a hotkey press can reconnect a dead-quiet one. The obsolete status-command-local lock flag is
omitted because it did not describe ownership in the running app. A
PID mismatch or heartbeat older than ten seconds is reported as stale. This
proves monitor liveness, not Qt/hook/provider responsiveness. It contains no
audio, transcript or credentials. Existing running versions need a restart to
publish it. A managed install starts Odicto again after a crash (`tools/distribution/watch.py`).
Nothing ends a process that hangs. An explicit stop or Quit must stay stopped, and a
timed-out worker must never paste a late result.

Audio status logging runs outside the real-time callback; assembling a finished
capture also runs outside its buffer lock. `tools/verify.ps1` runs clean-config
tests in an isolated source copy, without moving live `.env` or `prompt.txt`.
Test instances explicitly omit runtime PID/heartbeat publication. Shutdown removes
only its own PID while holding the install lock, invalidates live callbacks, and
shares a gate with final text insertion so a late provider result cannot paste
after Quit. Existing insertion finishes before shutdown takes that gate.

Valid empty cloud speech responses remain empty instead of invoking another
recognizer. Exact digital silence bypasses local Whisper decoding; no amplitude
threshold suppresses quiet speech. A recording with more than 2 s after its last voice is
cut 1 s after that voice, because Whisper invents words for noise (`voice_detector.py`).
Any doubt, such as an ending that may be a whisper, keeps the whole recording. Local
Whisper filters recordings of 8 s or more with its own detector, except a whispered
one, which that detector cannot hear. Gemini unary speech requests use a 15-second
HTTP timeout without SDK retries; Gemini AI requests default to 30 seconds. Selection
polish waits 4 s plus 1 s per 100 characters, at least 10 s, capped at
`LLM_DEADLINE_SECONDS`. These are HTTP phase/inactivity bounds,
not absolute whole-cycle deadlines including retries or local model loading.

Gemini Live owns a bounded audio queue. Overflow, transport errors or stop timeout
mark the session incomplete: both its final and its HUD preview are discarded in
favor of batch transcription of the complete in-memory recording. On timeout,
the session cancels its async task on its owning loop, with at most 0.5 seconds
additional cleanup. Synchronous native code cannot be forcibly cancelled; a
noncooperative transport remains a limitation rather than being declared stopped.

The verification gate requires clean process exit, complete expected test counts,
expected skips and an exact successful summary. A printed `OK` followed by a
timeout or failing exit no longer counts as a pass. Component-boundary tests also
run in the three-platform CI workflow; local Windows success does not establish
macOS/Linux runtime behavior.

## 2. System context

```mermaid
graph TD
    User["User: hotkey + voice"] --> Hotkey["Global keyboard hook<br/>platforms.hook_key"]
    Hotkey --> App["DictationApp<br/>main.py"]

    App --> Rec["AudioRecorder<br/>recorder.py"]
    Rec --> Mic["Microphone<br/>sounddevice"]
    App --> STT["Transcriber<br/>transcriber.py"]
    STT --> Whisper["faster-whisper<br/>local, no network"]
    STT --> Cohere["Cohere Transcribe 2 Nano<br/>local, no network"]
    STT --> GeminiLive["Gemini Transcribe<br/>cloud, needs GEMINI_API_KEY"]
    STT --> CloudWhisper["Groq / OpenRouter<br/>cloud, needs a key"]
    App --> Ref["TextRefiner<br/>refiner.py"]
    Ref --> LLMs["Ollama / OpenRouter / Meta / Gemini"]
    Ref --> Prompt["prompt.txt<br/>else prompt.txt.example"]
    App --> Typer["Paste or type<br/>typer.py"]
    Typer --> Cursor["Focused window<br/>at the caret"]
    App --> HUD["DictationIndicator<br/>indicator.py, PySide6"]
    HUD -->|"tray: speech engine"| App
    App -->|"STT_PROVIDER, from the tray"| EnvFile
    App --> Plat["platforms package<br/>OS abstraction"]
    Plat --> OS["Windows / macOS / Linux"]

    Setup["setup_web.py<br/>loopback only"] --> EnvFile[".env"]
    EnvFile --> Config["config.py"]
    Config --> App
    Config --> Ref
    CLI["odicto.py<br/>setup/start/stop/status/config"] --> Plat
```

---

## 3. Module map

Application source lives in `app/`; root Python files are small launchers.
`assets/setup_template.html` holds the setup page: its styles, markup and script. `DESIGN.md` holds its look,
its words and the reasons. The header has three places (Home, Subtitles, Settings), and Settings lists nine
views (Speech, Shortcuts, AI, Polish, AI prompt, Connections, Appearance, Updates, System). All settings are one
form with a floating save bar. The letter on Home asks its questions in one sheet (`SHEET_STEPS`), which never
writes into that form. `setup_web._page()` fills the `__TOKEN__` placeholders in one pass. Every colour is a token
(`--h` and `--k` are the only theme inputs).
The Home hero, the Appearance preview and the pictures of the voices and shapes draw the leaf with one painter
(`leafDraw`), from the same numbers as the HUD: `const HUD` is a port of `hud_shapes.py` and `hud_voices.py`.

| Module | Responsibility | Public API other modules call |
|---|---|---|
| `app/main.py` | Process entry, orchestration, `DictationApp` state machine, hotkey handlers, pipeline, the speech engine switch | `DictationApp` (`speech_engines`, `use_speech_engine` for the tray), `acquire/release_single_instance_lock`, `ensure_can_bind_hotkeys` |
| `app/config.py` | `ENV_DEFAULTS`, cascade resolvers, the readers that make every saved line usable, hotkey parsing, which AI prompt counts | `Config`, `ENV_DEFAULTS`, `read_number`, `ai_prompt`, `parse_hold_hotkey`, `validate_hotkey_pair`, `config_warnings`, `prompt_live_path` |
| `app/settings_file.py` | The text of `.env`: how it is read (python-dotenv's grammar, any encoding) and how a line of it is written. Odicto, Setup, the tray and Subtitles all use it, so a line means the same to each, and a change of one setting leaves the others as they are | `load`, `read_text`, `values`, `settings`, `with_value`, `with_marks`, `marked`, `unreadable_lines` |
| `app/shortcuts.py` | Every rule about which keys Odicto takes as a shortcut: the key table per system, the refusal sentences, and what the app binds in place of a refused one. No Qt, no platform import; Setup and the start both read it | `refusals`, `usable`, `chosen`, `label`, `KEYS`, `FIELDS`, `NAMES` |
| `app/indicator.py` | PySide6 always-on-top, click-through HUD widget. Owns what the painter does not: state and stem, clock, the pace of the frames (`_Pace`: 60, 45, 30, 20 or 10 a second, so that they take at most a third of one processor core), the springs of the leaf's size, voice envelope, F7 words on the leaf, window. Also the tray icon and its menu: recent dictations, speech engine, log, Install update (managed install with a release waiting), Setup, Quit | `DictationIndicator`, `GuiState`, `status_label` |
| `app/hud_leaf.py` | The leaf HUD painter. Pure: no widget, no timer, no config. Entry and exit timelines, voice envelope, geometry, shadow, body, pixel rows (Reach, Stream), label, AI mark | `LeafPainter`, `LeafFrame`, `HudStyle`, `VoiceEnvelope`, `Stem`, `STEM_FOR_ORB`, `label_font`, `label_width`, `leaf_path`, `enter_opening`, `leave_opening` |
| `app/hud_shapes.py` | The six outlines of the HUD as numbers (numpy, no Qt), and where the walls of the voice side are | `SHAPES`, `LeafGeometry`, `outline`, `vessel`, `text_side`, `overhang` |
| `app/hud_voices.py` | The living voices: water, fire, silk, ripple. Each has a past, so it is an object that the widget moves once per tick and the painter lets draw | `field_for`, `LivingVoice`, `VOICES` |
| `app/theme.py` | The `THEME_COLOR` maths. No Qt. Presets, OKLab/OKLCH with a gamut clamp that lowers chroma, `hud_palette` (the leaf colours of a theme) and `page_theme` (`--h`, `--k` for the setup page). Forest is today's constants, not a computed colour | `parse_theme`, `hud_palette`, `page_theme`, `theme_hue_k`, `PRESETS`, `FOREST`, `Palette` |
| `app/refiner.py` | LLM clients and the refine call, conversation history, provider ping | `TextRefiner`, `test_provider`, `openrouter_effort_for_model`, `build_system_prompt_with_context` |
| `app/setup_web.py` | Loopback setup page server; reads/writes `.env` and `prompt.txt` atomically. Every writer of `.env` holds one lock (`.env.lock`) from its read to its replacement, because the running app writes the file too | `run_server`, `_page`, `merge_env`, `set_env_key` (also the tray's writer), `validate_provider_requirements` |
| `app/managed_updates.py` | A managed install's updates, for Setup and the running app: reads `pending.json`, the marker and `update-result.json`, starts `launcher.py update ...` outside its own process tree, and looks once an hour whether a check is due. Imports nothing from the manager | `waiting_release`, `take_result`, `install`, `Watch` |
| `app/subtitles.py` | Subtitle cues from timed words (two lines of 42 characters, 6 s, split at pauses and sentence ends), the SRT, WebVTT and text files, and the shared result types: `TranscribeResult` (segments, plain text, timing `word`/`segment`/`none`), `EngineError` (a code, an optional wait, what finished) and `merge_results`. Pure, stdlib only | `build_cues`, `format_srt`, `format_vtt`, `format_txt`, `format_timed_txt`, `Cue`, `Segment`, `Word`, `TranscribeResult`, `EngineError`, `merge_results` |
| `app/file_transcription.py` | The Subtitles worker process: bounded PyAV decode (demuxer and protocol allow-list, 2 h cap), then one `run_engine` call, then cues; reads its job as one JSON line on stdin, answers in JSON events on stdout, exits when its stdin closes | `run_job`, `decode_audio`, `main` |
| `app/transcription_jobs.py` | Setup's one Subtitles slot: the private upload spool, the worker process, its state (engine, model, part, timing, a failure's wait and kept lines); cancel and shutdown stop it and delete the upload; a job holds its model's lease until its worker's exit was seen; the approved destination origin goes to the worker in its job line; `job_for_upload` finds a job for a page that lost the upload's answer; `maintain()` is Setup's once-a-second tick (exit seen, a wanted stop repeated, failed deletes retried every 5 s at most) | `TranscriptionJobs`, `start_worker` |
| `app/local_models.py` | Registry of speech models that run on this computer (`LOCAL_MODELS` rows) and their families (`FAMILIES`; the `ModelFamily` methods: `available`, `inspect`, `download`, `delete`, `used_by_dictation`, `delete_warning`, `memory_note`, `languages`, `transcribe`). The faster-whisper family reads and deletes through the Hugging Face cache API, planning a delete from the selected repository alone and checking the outcome. `ModelLeases` (`LEASES`) is the one answer to "is anything using this model": one holder per model, each with its own token, never re-entrant. A delete is verified against the model's own folder. Also `python local_models.py download <id>`, the child process a download runs in | `LOCAL_MODELS`, `FAMILIES`, `inventory`, `ModelState`, `ModelBusy`, `ModelLeases` |
| `app/speech_engines.py` | Registry of Subtitles engines (`ENGINES`: this computer, Groq, Gemini, OpenRouter), the cloud adapters, `engine_states` (what the page draws; never a key) and `run_engine` (refuses an origin the user did not approve or that is not https, cuts a cloud recording into parts at quiet moments, keeps each upload under the provider's limit, joins the answers, keeps finished parts on any failure) | `ENGINES`, `Engine`, `engine_states`, `default_engine`, `run_engine`, `plan_parts` |
| `app/supervised_child.py` | The one owner of every child process Setup starts: holds the `Popen`; its `on_exit_observed` runs exactly once, after the exit was seen and the output read, and is the only place a job or download releases its slot, folder and model lease; the exit is looked for by an observer thread and by `poll()` on every status poll, sweep and shutdown; stop and kill are retried on a timer, independent of the child's output | `SupervisedChild` |
| `app/parent_pipe.py` | The other side of it: a child ends when its parent lets go of its stdin (`end_with_parent`), and waits for that without holding the pipe, which on Windows stops the loading of libraries (`wait_for_data`). Every child that watches its stdin uses it. Stdlib only | `end_with_parent`, `wait_for_data` |
| `app/model_jobs.py` | Setup's one local-model download at a time: a child process Cancel can end, progress read from the disk; holds the model's lease until its process has exited; `maintain()` is the same tick | `ModelJobs` |
| `app/speech_recovery.py` | Speech no service could transcribe yet: RAM only, bounded expiry, single-owner claims. Pure, no I/O | `SpeechKeeper`, `KeptSpeech` |
| `app/speech_pieces.py` | Pause cuts for Groq speech, so a language switch keeps each language. Each piece holds at least 2.5 s and 2 s of voice. Numpy only | `split_at_pauses`, `join_pieces` |
| `app/voice_detector.py` | Finds the voice in a recording with the Silero file that ships inside faster-whisper, on onnxruntime alone. Cuts seconds of noise after the last word, counts the voice in a piece, tells whether a voice still sounds at stop, tells whether anybody spoke at all, and tells a recording that may be whispered. With no detector or an error the recording stays whole | `cut_after_voice`, `voice_meter`, `voice_heard`, `speaking_at_end`, `only_whispered`, `prewarm` |
| `app/spoken_languages.py` | The languages a user can list: Whisper's code and name, and Gemini's documented locale. Which listed language to ask for when Whisper heard another one. Pure, stdlib only | `code_of`, `gemini_locale`, `better_fit`, `same_speech` |
| `app/transcriber.py` | The speech engines: Whisper, Cohere, batch Gemini / Groq / OpenRouter, Gemini Live; and the hand-over to another cloud provider when one fails or is slow | `WhisperTranscriber`, `CohereTranscriber`, `CloudTranscriber`, `GeminiTranscriber`, `GeminiLiveSession`, `transcribe_cloud_with_failover`, `engine_name`, `float32_to_wav_bytes` |
| `app/cohere_onnx.py` | Cohere Transcribe 2 Nano on onnxruntime. `cohere_folder` finds its files and never downloads; Setup's model download fetches them | `CohereOnnxModel`, `cohere_weights_cached`, `download_cohere_weights` |
| `app/local_live.py` | F7 captions from an engine on this computer. Captions only: the whole recording makes the text at stop | `LocalLiveSession` |
| `app/typer.py` | Clipboard snapshot/restore, paste chords, terminal typing, selection probe | `paste_text`, `get_selected_text`, `get_clipboard_image` |
| `app/recorder.py` | Persistent capture stream, pre-roll, preferred microphone resolution (`AUDIO_INPUT_DEVICE`), deduplicated device listing (`list_input_devices`), level/waveform, beeps | `AudioRecorder`, `list_input_devices`, `resolve_input_device`, `play_beep` |
| `app/openrouter_catalog.py` | Cached OpenRouter model catalog; reasoning-effort clamping | `ensure_openrouter_catalog`, `clamp_openrouter_effort`, `lightest_openrouter_effort` |
| `app/odicto.py` | Lifecycle CLI (`setup`/`start`/`stop`/`status`/`config`/`autostart`) | `main()` |
| `app/app_state.py` | The shared `AppState` enum, in its own module so `main` and `indicator` compare the *same* class | `AppState` |
| `app/platforms/` | Per-OS keyboard, clipboard, window, lock and process behaviour | see §3.1 |
| `app/paths.py` | Code root and stable private-data root | `ROOT`, `DATA_ROOT` |
| `app/session_log.py` | Who may attach the managed `dictation.log` (in-memory owner mark), the cross-process lock for log writes and the owner's trim, one-line append for managed starts that end early; stdlib only | `mark_managed_owner`, `LogLock`, `append_line`, `failure_text` |
| `app/windows_admin.py` | Admin mode: the switch (`set_admin_mode`), task start and quit-event stop with no UAC, helper fallback; stdlib only at import | `run_if_needed`, `set_admin_mode`, `admin_mode_enabled`, `request_quit`, `start_quit_listener` |

### 3.1 The platform layer

`app/platforms/__init__.py` picks a backend **once at import** and re-exports it, so `import
platforms` gives one consistent surface on every OS.

| File | Lines | Role |
|---|---|---|
| `app/platforms/__init__.py` | 51 | `sys.platform` dispatch + `__all__` |
| `app/platforms/base.py` | 168 | OS-agnostic: install paths, clipboard, terminal-detection tables and matcher |
| `app/platforms/_keyboard.py` | 481 | Shared `keyboard`-lib backend (Windows + Linux): hooks, key synthesis, SendInput batching |
| `app/platforms/_posix.py` | 228 | Shared POSIX lock (`fcntl.flock`) and process management |
| `app/platforms/windows.py` | 353 | Named mutex + `msvcrt` lockfile, `taskkill` orphan sweep, Win32 exstyles |
| `app/platforms/macos.py` | 352 | `pynput` hooks, `NSWorkspace` terminal detection |
| `app/platforms/linux.py` | 94 | X11 terminal detection via `xdotool`/`xprop`; re-exports the POSIX helpers |
| `app/platforms/preflight.py` | 271 | Start-up probes (`environment_problems`), the WSL rule, `guide_to_consent` (macOS) |

**Preflight, consent and WSL.** `environment_problems()` only reports; it never prompts and never
opens a window, because setup and status call it often. Setup polls Accessibility
in a fresh Python child because macOS can cache the result for the life of the
calling process. The one place that acts on a blocker is the
exit path of `app/main.py` (`stop_for_startup_blockers`): it prints each error first, then calls
`preflight.guide_to_consent`, then exits 2. No hook is bound before or after. On macOS, for a missing
Accessibility or Input Monitoring permission, `guide_to_consent` asks macOS to show its consent prompt
(`macos.request_accessibility_prompt`: `AXIsProcessTrustedWithOptions` with the prompt option;
`macos.request_input_monitoring_prompt`: `IOHIDRequestAccess`), opens the matching System Settings pane
(`macos.open_privacy_pane`, an `x-apple.systempreferences:` URL) and prints which switch to turn on, then
"start Odicto again". These calls go through ctypes and the Objective-C runtime, are best effort and never
raise, so the exit message and code do not depend on them. The microphone probe (`macos_microphone`,
severity `warning`) reads AVFoundation's authorization status: denied or restricted says where to turn it
on; not determined says nothing, because the first capture shows the system prompt. The real consent
dialogs and panes need a Mac to prove; the tests use fakes.

**WSL.** WSL (`WSL_DISTRO_NAME` or `WSL_INTEROP` is set) runs Odicto on WSLg's X server. WSLg sets
`WAYLAND_DISPLAY` and `DISPLAY` together and no `XDG_SESSION_TYPE`, so with `DISPLAY` set the Wayland
checks in `preflight._linux_wayland` and `_x11.require_session` (both use `preflight.wayland_blocks_x11`)
let the X11 backend run, and preflight adds one warning (`wsl_testing_only`): in WSL Odicto is for testing,
its shortcuts work only while a Linux window has focus, and it types only into Linux X11 apps. A real
Wayland desktop, and WSL without `DISPLAY`, are still refused, and the advice no longer promises an Xorg
login session (Ubuntu 25.10 and newer have none).

### 3.2 Module dependency graph (generated)

Regenerate with `python tools/module_graph.py --write`; `--check` fails when stale, and
`test_equivalence.py` runs that check.

<!-- BEGIN GENERATED: module-graph (tools/module_graph.py) -->
```mermaid
graph LR
    main --> app_state
    main --> config
    main --> indicator
    main --> paths
    main --> platforms
    main --> recorder
    main --> refiner
    main --> setup_web
    main --> shortcuts
    main --> transcriber
    main --> typer
    odicto --> config
    odicto --> platforms
    odicto --> setup_web
    config --> paths
    config --> settings_file
    config --> shortcuts
    config --> theme
    shortcuts --> config
    transcriber --> config
    refiner --> config
    refiner --> openrouter_catalog
    refiner --> transcriber
    typer --> config
    typer --> platforms
    indicator --> app_state
    indicator --> config
    indicator --> hud_leaf
    indicator --> hud_voices
    indicator --> paths
    indicator --> platforms
    indicator --> typer
    hud_leaf --> hud_shapes
    hud_leaf --> hud_voices
    hud_leaf --> theme
    hud_voices --> hud_leaf
    hud_voices --> hud_shapes
    hud_voices --> theme
    openrouter_catalog --> config
    setup_web --> config
    setup_web --> local_models
    setup_web --> model_jobs
    setup_web --> openrouter_catalog
    setup_web --> paths
    setup_web --> platforms
    setup_web --> recorder
    setup_web --> refiner
    setup_web --> settings_file
    setup_web --> shortcuts
    setup_web --> speech_engines
    setup_web --> theme
    setup_web --> transcriber
    setup_web --> transcription_jobs
    transcription_jobs --> local_models
    transcription_jobs --> subtitles
    transcription_jobs --> supervised_child
    file_transcription --> local_models
    file_transcription --> speech_engines
    file_transcription --> subtitles
    local_models --> config
    local_models --> subtitles
    local_models --> transcriber
    speech_engines --> config
    speech_engines --> local_models
    speech_engines --> paths
    speech_engines --> settings_file
    speech_engines --> subtitles
    speech_engines --> transcriber
    model_jobs --> local_models
    model_jobs --> speech_engines
    model_jobs --> supervised_child
```
<!-- END GENERATED: module-graph -->

Two things worth noticing: `config` is imported by nearly everything (it is the only place
defaults live), and `platforms` is imported by `typer` and `indicator` as well as `main` —
which is why the platform `__all__` lists must cover their needs too, not just `main`'s.

---

## 4. The critical path: hold the hotkey, speak, release

```mermaid
sequenceDiagram
    autonumber
    participant Hook as Hook thread
    participant App as DictationApp
    participant Rec as AudioRecorder
    participant Pipe as dictation-pipeline thread
    participant STT as Transcriber
    participant LLM as TextRefiner
    participant Typ as typer
    participant HUD as DictationIndicator (Qt thread)

    Hook->>App: on_press()
    App->>App: state_lock to IDLE to RECORDING
    App->>HUD: notify_state_changed (QueuedConnection)
    App->>Rec: start()
    Note over App,Rec: optional 880 Hz beep on a daemon thread

    Hook->>App: on_release()
    App->>App: while a voice still sounds, record on (0.5 s at most)
    App->>App: discard if hold under MIN_HOLD_MS
    App->>App: state_lock to PROCESSING
    App->>Rec: stop(filepath=None)
    App->>Pipe: start thread
    App->>HUD: notify_state_changed

    Pipe->>Pipe: submit _capture_selection to odicto-sel pool
    Pipe->>STT: transcribe(audio)
    STT-->>Pipe: transcript
    Pipe->>Pipe: join selection future, timeout 1.5s
    alt AI mode
        Pipe->>LLM: refine(transcript, context, image, keep_history)
        LLM-->>Pipe: reply
    end
    Pipe->>Typ: paste_text(text)
    Typ-->>Cursor: paste, or type when the window is a terminal
    Typ-->>App: on_delivered: paste_delivered, HUD shows Done
    Note over Typ: clipboard wait and restore, still PROCESSING
    Pipe->>App: _finish_cycle to IDLE
```

The selection/image probe overlaps transcription on purpose: clipboard waits must not delay
STT.

## 5. The live path (F7 tap-to-talk)

```mermaid
sequenceDiagram
    participant Hook as Hook thread
    participant App as DictationApp
    participant Sess as GeminiLiveSession
    participant HUD as Qt HUD
    participant Pipe as Finalization worker
    participant Typ as typer
    Hook->>App: first F7 tap
    App->>App: increment epoch, RECORDING
    App->>Sess: start, subscribe to recorder chunks
    loop while recording
        Sess-->>App: interim/final callback with capture epoch
        App-->>HUD: preview only (no target edits)
    end
    Hook->>App: second F7 tap
    App->>App: PROCESSING, detach listener, stop capture
    App->>Pipe: finish session off hook thread
    Pipe->>Sess: stop, drain PCM, wait for the first final after the end (2.5s limit)
    Sess-->>Pipe: authoritative transcript
    Pipe->>Typ: insert once, restore_clipboard=False
    Pipe->>App: clear recorder, IDLE
```

Only Gemini uses the streaming session. Cohere shows captions from this computer
(`local_live.py`), and the whole recording makes the text at stop. Other F7 providers
transcribe once at stop. Explicit `LIVE_STT_PROVIDER` choices are honored and lazily cached
independently of the ordinary speech provider. A cloud choice without a key follows the speech
provider. Cohere without its model gives way to local Whisper, because a choice of "on this
computer" must never send the recording to a service. A Gemini final or an available draft skips batch STT.
Only an empty Live result falls back to the selected speech engine. Callbacks from an old capture
are ignored by epoch; no callback or background cleanup edits the target field.

F7 stays PROCESSING through finalization and insertion, so both hotkeys reject a
new capture until completion. Preview text and committed fragments belong to that capture:
clear them on ordinary capture start and at every pipeline exit before returning to IDLE.
In non-terminals its final text stays on the clipboard for
asynchronous paste consumers. Terminals still receive typed Unicode without a clipboard
change. The deleted caret worker, tail backspacing and delayed F7 clipboard restoration
must not be reintroduced.

F8 (`POLISH_HOTKEY`) reserves PROCESSING without starting the recorder. A selected
passage takes precedence. With a caret and no selection, F8 reads the complete focused
editable field when the platform identifies it. Windows uses native Edit/RichEdit
messages or UI Automation text ranges, macOS uses accessibility text ranges, and Linux
X11 uses AT-SPI when its Python bindings and the editor expose editable text.
Password controls and terminals are excluded from whole-field capture. For an unsupported
editor the clipboard selection probe remains available, except in identified IDE hosts
where copying at the caret can return an unselected line.

F8 gives the text and the saved Polish guidance to a separate model request. It keeps
AI history and clipboard images out of the request. Before replacing a field it checks
the foreground window, control identity, caret and original text again, then selects the
range through the control and delivers one paste. Cancellation or a changed snapshot
discards the result. Clipboard-only selection checks compare the window and text and
cannot distinguish identical selections in different fields of the same window.
`POLISH_MODEL` defaults to the AI answers model. Raw and live dictation never run Polish.
AI answer failure similarly shows "AI failed · raw text" instead of "Done". Screenshot
context requires explicit `AI_CLIPBOARD_IMAGE=true`; the HUD marshals Qt image access to
the GUI thread. Remote AI providers do not generate a startup warmup reply; Ollama does,
right after the app is ready.

## 6. Application and HUD states

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> RECORDING: on_press
    RECORDING --> PROCESSING: on_release
    PROCESSING --> IDLE: _finish_cycle
    RECORDING --> IDLE: hold under MIN_HOLD_MS
    note right of PROCESSING
        _finish_cycle clears the recorder,
        returns to IDLE, and notifies the HUD
    end note
```

`AppState` (main) drives `GuiState` (indicator). The HUD polls the app on its tick (60 times a
second, fewer on a slow computer) and maps state plus `last_status` into `BOOTING / RECORDING / PROCESSING / SUCCESS / ERROR /
RESET / HIDDEN`. The leaf shows Done when the paste key is sent (PROCESSING with
`paste_delivered is True` maps to SUCCESS), and the clipboard wait still blocks the next
capture. Auto-hide starts only at IDLE: Done stays about 1.2 s in total, an error 1.5 s. Each
tick the widget moves the living voice (`hud_voices`) and builds one `LeafFrame` (stem, AI mark, label, label width,
opening, voice, droop, height), and `hud_leaf.LeafPainter` draws all of it. The state maps to a stem
(`orb_kind` then `STEM_FOR_ORB`). The leaf grows from a seed on entry (`enter_opening`, 0.62 s)
and closes in reverse on exit (`leave_opening`, 0.5 s, shorter). The label width follows the
critically damped `_Spring`. With F7 the words are on the leaf itself, in the place of the label: the
leaf is long at once, and a second line makes it taller upward, so nothing the user reads moves sideways. The
window has room for that from the start. Every animation rate is per second.

## 7. Single instance — the invariant that keeps typing sane

While Odicto runs, **every keypress in every app** passes through its global hook. Two
instances means two hooks and doubled characters (`tthhiiss`). Three gates enforce one
instance:

```mermaid
graph TD
    Start["main.py starts"] --> Lock{"acquire_lock()"}
    Lock -->|Windows| Mutex["Named mutex<br/>Global then Local, install-scoped digest"]
    Mutex --> LockFile["msvcrt lockfile on dictation.lock"]
    LockFile --> HookMutex["Session hook mutex<br/>Local Odicto_KeyboardHooks, every install"]
    Lock -->|macOS / Linux| Flock["fcntl.flock LOCK_EX and LOCK_NB<br/>on dictation.lock, pid written inside"]
    Flock --> HookFlock["Session hook lock<br/>Linux: X selection on the X server<br/>macOS: flock beside the managed home"]
    HookMutex --> Held["_INSTANCE_LOCK_HELD = True"]
    HookFlock --> Held
    Lock -->|cannot take| Exit["exit 75 if another copy holds it, else 2;<br/>hooks NOT installed"]
    Held --> Kill["platforms.kill_other_odicto_processes<br/>reap verified orphan script processes"]
    Kill --> Keep["platforms.keep_responsive()<br/>Windows: above-normal priority, normal memory and I/O priority,<br/>no EcoQoS, 192 MB hard minimum working set"]
    Keep --> Bind["_bind_hotkeys()"]
    Bind --> Gate{"ensure_can_bind_hotkeys()<br/>lock held AND platforms.lock_is_held()"}
    Gate -->|no| NoHooks["raise, refuse to install hooks"]
    Gate -->|yes| Hooks["platforms.hook_key"]
```

**Modifiers come from the OS on Windows.** `platforms.windows.is_pressed` and `is_pressed_exclusive`
answer `ctrl`, `shift`, `alt`, `cmd`, their `left`/`right` names and F1-F24 (the F6 keep key) from
`GetAsyncKeyState`, not from the `keyboard` library's table: a late hook loses key-ups, and a stuck
Shift turned the raw chord into the AI chord. Other names, a failing OS call, and a left Ctrl held
with Right Alt (AltGr injects one) use the library, which names the injected event `alt gr`.

**Never install hooks without the lock.** The install lock is scoped to one data root, so it
cannot see another install (a source checkout beside the managed install). The session hook lock
is the same for every install of this user session, so a second install is refused too.
`platforms.lock_is_held()` is true only when both are held. Windows: a `Local\` mutex, one per
logon session; an elevated owner's mutex that a normal process cannot open counts as held. Linux:
an X selection (`ODICTO_KEYBOARD_HOOKS_<scope>`) on the X server the hooks grab keys on, taken under
a server grab. Every DISPLAY spelling, SSH forward, user and root reach the same selection on one
server, a second server (VNC, a second session) has its own, and the server frees it when the
owner's connection closes. macOS: an flock on `.odicto-keyboard-hooks-<scope>.lock` directly in the
desktop user's Application Support folder, beside the managed home and never inside it, found
through the account database, not HOME. A file stands for the session only when every copy runs
as the desktop user, so macOS refuses a root copy (sudo, su, a helper) with exit 2. Windows keeps the session mutex after `release_lock()` while the native hook
exists (`unhook_all()` clears callbacks only; the hook goes at process exit), so a waiting copy
takes it, as abandoned, only when that process has exited. `platforms.lock_refusal()` says why a lock failed:
"busy" (another copy holds it) exits with `EXIT_ANOTHER_OWNER` (75), and the managed updater reports
"another copy is running" for start and restart and keeps the new release instead of rolling back;
"error" (the lock cannot be made) exits with 2, a failed start. A process that never hooked does
not call `keyboard.unhook_all()`, because that call starts the listener, which installs a hook. Copies
older than 1.5.0 do not take the hook lock, and a 1.4.x updater still rolls back on any refusal.
`ODICTO_HOOK_LOCK_SCOPE` gives tests their own lock (the gate sets it per run); a process with
a real owner drops it before it takes a lock (`main.use_the_session_hook_lock`), so an owner
launched from a test shell still locks against the session's real owner.

## 8. Threads and locks

| Thread | Created by | Lives for | Notes |
|---|---|---|---|
| `dictation-init` | `DictationApp.__init__` | start-up only | builds recorder/transcriber/refiner, binds hotkeys |
| `odicto-runtime-health` | `DictationApp` | process lifetime | metadata heartbeat; stops on shutdown |
| hook thread | `platforms.hook_key` | process | invokes `on_press` / `on_release` / `on_live_toggle` |
| `dictation-pipeline` | `on_release` | one cycle | `process_and_paste` |
| `odicto-sel` | `process_and_paste` | one cycle | `ThreadPoolExecutor(max_workers=1)`, shut down in `finally` |
| `odicto-live-stop` / abort worker | live teardown | one task | join the session off the hook thread, then insert once |
| `odicto-engine-switch` | `DictationApp.use_speech_engine` | one switch | loads the new engine, waits for IDLE, swaps, saves `STT_PROVIDER` |
| `odicto-polish` | `TextRefiner.polish` | one request | one outstanding worker; caller waits at most 2s |
| `beep-start` / `beep-stop` | `DictationApp._beep` | ~80 ms | never blocks the hot path |
| Qt thread | `indicator.start` | process | all painting; worker threads marshal via signals |

| Lock / primitive | Guards |
|---|---|
| `self.state_lock` | `state`, `_last_cycle_end`, `_record_started_at` |
| `self.state_lock` (live callbacks) | `_live_epoch`, `live_active`, `live_preview`, `_live_committed` |
| `self._engine_switch` | one speech engine switch at a time; `self.transcriber` itself changes under `state_lock`, only while IDLE |
| `_CLIPBOARD_LOCK` (`typer.py`) | paste and selection probes must not interleave |
| `_history_lock` (`refiner.py`) | `conversation_history` |
| `_polish_lock` (`refiner.py`) | prevents overlapping polish requests after a caller timeout |
| Qt signals `_wake`, `_hide_req`, `_reset_flash`, `_image_request` | worker → Qt thread |

## 9. Failure paths and recovery

```mermaid
graph TD
    Start["Capture stops"] --> Empty{"Transcript empty?"}
    Empty -->|yes| NoSpeech["last_status = empty<br/>paste nothing"]
    Empty -->|no| AI{"AI mode?"}
    AI -->|no| Raw["Paste raw transcript"]
    AI -->|yes| LLMCall{"Refine ok?"}
    LLMCall -->|yes| Reply["Paste model reply"]
    LLMCall -->|no| Raw
    Raw --> Pasted["Text always reaches the cursor"]
    Reply --> Pasted

    CloudSTT["Cloud STT chosen"] --> CloudOK{"Transcribe ok?"}
    CloudOK -->|"an error, or no answer after 3 s"| Helper{"Ask the next provider with a saved key.<br/>The first text wins"}
    Helper -->|text| Done
    Helper -->|"nobody answers"| Backup{"LOCAL_SPEECH_BACKUP?"}
    Backup -->|true| Whisper["Fall back to local Whisper"]
    Backup -->|false| Kept["Keep audio in RAM<br/>F9 or tray retries"]
    Whisper -->|"no text"| Kept
    LocalSTT["Whisper or Cohere chosen"] -->|"no text"| Kept
    LocalSTT -->|text| Done
    CloudOK -->|yes| Done["Transcript ready"]
    Whisper --> Done
    Kept --> Done
    WhisperFail["Whisper unavailable on the AI chord"] --> GeminiVerbatim["Fall back to Gemini verbatim"]
    GeminiVerbatim --> Done
```

Every fallback is deliberate: a dictation tool that can lose your words is worse than one that
pastes unimproved words.

## 10. Configuration

### 10.1 Resolution order

Three tiers, highest first. This is a **cascade**, not a merge:

| Tier | Example key | Wins when |
|---|---|---|
| 1. Provider-specific override | `META_MODEL` | the key was non-blank at import, or the class attribute was changed after import (this is how `patch.object(Config, ...)` counts as an override) |
| 2. Generic | `LLM_MODEL`, `LLM_MAX_TOKENS`, `LLM_REASONING_EFFORT` | saved with a value (the built-in `LLM_MODEL` is an Ollama model and counts for Ollama only) |
| 3. Built-in default | `ENV_DEFAULTS` in `config.py` | always |

A **blank value behaves like a commented-out line**: the next tier applies (a blank shortcut is off).
The override step
is table-driven now (`Config._MODEL_ATTR`, `Config._REASONING_ATTR`, `Config._provider_override`)
so adding a provider is a one-row change.

### 10.2 Provider dispatch

| Provider | LLM client | Credential | Notes |
|---|---|---|---|
| `none` | none | — | raw dictation; Ollama is not started |
| `ollama` | OpenAI-compatible, local | none | `num_ctx` / `num_predict` passed via `extra_body` |
| `openrouter` | OpenAI-compatible | `OPENROUTER_API_KEY` | sends `provider.sort=latency` and `reasoning.effort=none` by default; effort is clamped against the cached model catalog |
| `meta` | `_MetaClient` (Responses API) | `META_API_KEY` | no output cap; effort knob is the only control |
| `gemini` | `_GeminiClient` (Interactions API) | `GEMINI_API_KEY` | ignores `LLM_API_BASE`; has its own endpoint |

STT is **independent of `LLM_PROVIDER`**. The resolved provider and its model are
the same for raw dictation and AI mode. AI mode only adds the LLM on top of that
transcript. `LIVE_STT_PROVIDER=auto` follows the same resolution. An explicit live
value can still override F7.

| `STT_PROVIDER` | Raw dictation and AI chord | F7 when live is `auto` |
|---|---|---|
| `whisper` | local Whisper | local Whisper, batch on release |
| `cohere` | Cohere Transcribe 2 Nano on this computer, always word for word (14 languages, no Hindi or Tamil) | captions while you speak, then the same model over the whole recording |
| `gemini` | Gemini Transcribe (`verbatim`, or `smart` when saved) | Gemini Live |
| `groq` | Groq `GROQ_STT_MODEL`; unless one language is listed, pause pieces keep a language switch while 200 or more requests are left today. `whisper-large-v3` at its limit gives way to Turbo | same model, batch on release |
| `openrouter` | `OPENROUTER_STT_MODEL` (Grok speech models included, by slug) | same model, batch on release |
| `auto` | Gemini when a key is saved, else Whisper | the same resolution |

A choice that cannot run (a cloud service without a key, Cohere without its model) uses local
Whisper. The model is downloaded in Setup only, never by a dictation. The tray menu's
**Speech engine** changes `STT_PROVIDER` without a restart: `DictationApp.use_speech_engine`
builds the engine with the same function as a start, swaps it in between two dictations and
saves the key. `GEMINI_TRANSCRIBE_LANGUAGE` lists the languages the user speaks, for every
engine (`spoken_languages.py`). A cloud engine with no answer after 3 to 10 s gets help from
the next provider with a saved key. When no engine makes text, a local one included, the audio
stays in RAM for the recovery key and the tray (`app/speech_recovery.py`). An answer without words
counts as no text when `voice_detector` heard a voice in the recording. After a cloud failure,
local Whisper runs first with `LOCAL_SPEECH_BACKUP=true`.
`WHISPER_DEVICE=cuda` loads that fallback (or the active local model) into GPU
memory at startup and runs one silent warmup so the first hotkey is not cold.

### 10.3 Where the defaults live

`ENV_DEFAULTS` at the top of `config.py` is the **single** source of built-in defaults.
`.env.example` must agree with it, key for key, and `prompt.txt.example` must equal
`DEFAULT_SYSTEM_PROMPT` byte for byte. `test_units.TestEnvExampleParity` fails otherwise.

Groups: providers and models, hotkeys and timing, audio capture, Whisper, Gemini Transcribe,
terminal handling, prompt files, setup page port. Run
`.venv\Scripts\python.exe odicto.py config` for every resolved value **and the `.env` key that
supplied it**.

## 11. The OS surface

| OS | Hooks | Clipboard | Terminal detection | Lock | Process sweep |
|---|---|---|---|---|---|
| Windows | `keyboard` lib + Win32 `SendInput` | `pyperclip`, `WM_COPY` | window class + process image name | named mutex + `msvcrt` lockfile | `taskkill`, then `tasklist` until gone |
| macOS | `pynput` with `darwin_intercept` | `pyperclip` | `NSWorkspace` bundle id | `fcntl.flock` | `psutil`, then `os.kill` |
| Linux | rootless Python Xlib grabs with event replay | `pyperclip` / `xclip` | `xdotool` / `xprop` (X11 only; Wayland rejected at preflight, except WSLg's X server) | `fcntl.flock` | `psutil`, then `os.killpg` |

Subprocesses spawned: `tasklist` / `taskkill` (Windows), `xdotool` / `xprop` (Linux), `ollama
serve` (only when `LLM_PROVIDER=ollama`), plus `powershell` from the start scripts.

## 12. Where do I change X?

| I want to… | Change |
|---|---|
| add an LLM provider | `app/config.py` (`ENV_DEFAULTS` + one row in `_MODEL_ATTR`), `app/refiner.py` (`TextRefiner.__init__` + `refine` + `test_provider`), `app/setup_web.py` (`EDITABLE_KEYS`, the page, `validate_provider_requirements`), `.env.example` |
| add a speech provider | `app/config.py` (`ENV_DEFAULTS`, `STT_PROVIDER_NAMES`, `normalize_stt_provider`, `stt_has_credentials`), `app/transcriber.py` (the class, `engine_name`), `app/main.py` (`_build_speech_engine`, and its row in `_speech_engine_names` for the tray), `app/setup_web.py`, `assets/setup_template.html`, `.env.example` |
| change the tray's speech engine switch | the rules in `DictationApp.speech_engines` / `use_speech_engine` (`app/main.py`), the menu in `DictationIndicator._refresh_engines` and the pill's words in `ENGINE_STATES` (`app/indicator.py`). Proof: `tests/test_engine_switch.py` |
| add a language to the list, or change how a wrong one is corrected | the table and `better_fit` in `app/spoken_languages.py`; `CloudTranscriber._ask` asks again, `_listed_instead` serves local Whisper. Proof: `tests/test_spoken_languages.py` |
| add a hotkey | `ENV_DEFAULTS`, a name in `shortcuts.NAMES`, `main._match_active_chord` and `_bind_hotkeys`, and its row on the Shortcuts view with `reason_<SETTING>`. Proof: `tests/test_shortcuts.py` |
| change which keys may be a shortcut | `app/shortcuts.py` only. A key added to `KEYS` must be one the backend of each listed system can bind (`platforms/_x11.py`, `platforms/macos.py`, the `keyboard` library on Windows) |
| change the HUD look | `app/hud_leaf.py` (colours, shadow, materials, pixel rows, label, AI mark, entry and exit curves). The colours with a meaning in the widget's `_Theme` (logo, amber, red, moon) must equal the dark side of the setup page's tokens (`TestBrandLook`), and the painter's must equal `_Theme` (`tests/test_hud_leaf.py`). Change the page's drawing (`leafDraw` in `assets/setup_template.html`) with it: `tests/test_leaf_preview_picture.py` compares the two pictures. No test knows how it should look: render each state offscreen and check it by eye (engineering notes §3.5) |
| change a living voice or a shape of the HUD, or add one | a voice is one class in `app/hud_voices.py` and its row in `VOICES`; a shape is one function in `app/hud_shapes.py` and its row in `SHAPES`. Change the port in `const HUD` (`assets/setup_template.html`) with it: `tests/test_leaf_preview_parity.py` plays the same speech through both sides and compares them. Then the choice itself (the row "HUD style choice" below), `DESIGN.md` 4.3 or 4.4, and a look at it by eye |
| change when the HUD moves: state, timing, window, F7 words | `app/indicator.py` (`_transition_to`, `_on_tick`, `_Pace`, `_is_static`, the springs `_w_tw` and `_h_tw`, `_canvas_size`, `_paint_words`) |
| change a theme colour or add a preset (`THEME_COLOR`) | `app/theme.py` (`PRESETS`, `hud_palette`, `page_theme`). The setup page repeats the maths in the `THEME` block of `assets/setup_template.html` (`THEME_PRESETS`, `THEME_FOREST`, the matrices), and `tests/test_theme.py` keeps the two equal. The page seeds `--h` and `--k` in `setup_web._theme_tokens`; the Colour panel is in the Appearance view. The painter reads colours only from `HudStyle.palette`, so a new HUD colour is a new `Palette` field plus its row in `THEME_FOREST` (the preview) |
| add or change a HUD style choice (`HUD_WAVEFORM`, `HUD_TEXTURE`, `HUD_EDGE`, `HUD_SHAPE`, `HUD_SIZE`) | `app/hud_leaf.py` (`HUD_STYLE_CHOICES`, `HudStyle`) and `app/config.py` (`HUD_CHOICES`, `ENV_DEFAULTS`), `.env.example`, and the setup page's Appearance view in `assets/setup_template.html` (its radios with their pictures, and the port of the leaf, which `tests/test_leaf_preview_parity.py` and `tests/test_leaf_preview_picture.py` keep equal to the HUD). The widget reads them once, in `DictationIndicator.__init__` |
| change the setup page | `assets/setup_template.html` for markup, styles and script; `app/setup_web.py` only for tokens and handlers. `DESIGN.md` says how it looks and why, and its section 6 how to add a setting, a question or a state of Home. Proof: `use_page` (`tests/page_fakes.py`) runs the whole real page in Node, and `page_sweep.mjs` of the verify skill looks at each page in a real browser |
| change the setup page's light or dark colours (`SETUP_SCHEME`) | `assets/setup_template.html`: each colour is one line in `:root`, `light-dark(light, dark)`. A rule uses the token, never a colour of its own. The server seeds `<html data-scheme>` (`setup_web._scheme_tokens`) and remembers a click through `POST /page-scheme` (`_handle_page_scheme`, `set_env_key`). Proof: `tests/test_setup_page_look.py`, `tests/test_theme.py` (contrast, both schemes), `tests/test_setup_scheme.py` |
| change Subtitles (file transcription) | cue rules and file formats in `app/subtitles.py`; decoding and the job in `app/file_transcription.py`; the engine call, part planning, cloud adapters and the one guarded HTTP client (`guarded_client`: no redirects, only the approved https origin) in `app/speech_engines.py`; the child process owner in `app/supervised_child.py`; the slot, spool and worker in `app/transcription_jobs.py`; the routes `/transcribe/upload`, `/transcribe/status`, `/transcribe/cancel`, `/subtitles/engines` in `app/setup_web.py`; the view in `assets/setup_template.html` (`view-subtitles`, `SUB_*`). Proof: `tests/test_subtitles.py`, `test_file_transcription.py`, `test_transcription_jobs.py`, `test_setup_transcribe.py`, `test_speech_engines.py`, `test_engines_round3.py`, `test_setup_speech_models.py`, and the verify-odicto Subtitles journey |
| add a local model (an existing family) | one `LocalModel` row in `LOCAL_MODELS` (`app/local_models.py`): `id`, `family`, `label`, `spec` (what that family needs, for faster-whisper the size name or a repository id), `approx_bytes`, `note`. Nothing else: the model shows in the Subtitles picker, the Local models list, the worker and the status payload. Check: the registry test that every row is complete, and `test_every_registered_spec_is_known_to_the_installed_library`. Then run the live check in `features/local-models.md` |
| add a local model family (ONNX, MLX, ggml, anything not faster-whisper) | one class with the `ModelFamily` methods (see `FasterWhisperFamily` in `app/local_models.py`), one entry in `FAMILIES`, and rows in `LOCAL_MODELS` that name it. `download` runs in a child process; `delete` raises `ModelBusy` when the system refuses; `transcribe` returns a `TranscribeResult`. Prove it the way `tests/test_engine_registries.py` does: register a fake family only in a test and follow it through inventory, engine states, the worker and the status payload |
| add a cloud engine for Subtitles | one `Engine` row in `ENGINES` (`app/speech_engines.py`: label, provider, who bills, pricing link, `key_setting`, `model_setting`, part length, payload cap, upload format, timing) and one adapter `adapter(PartCall) -> TranscribeResult` that turns the provider's answer into segments with times clamped to the part and raises `EngineError` with a code (`classify_status` does HTTP). Add the key and model settings to `ENV_DEFAULTS` and `.env.example`. Prove it with recorded answer shapes in `tests/test_speech_engines.py`, then run it with a real key on a file long enough for two parts |
| change what the AI is told | `prompt.txt` (private, gitignored); the shipped default is `prompt.txt.example` **and** `DEFAULT_SYSTEM_PROMPT` — keep both in sync |
| change paste behaviour | `typer.paste_text` and the clipboard helpers |
| add a per-OS behaviour | `app/platforms/base.py` if OS-agnostic, otherwise the backend, and add the name to that backend's `__all__` |

## 13. Invariants — do not break these

1. **One instance, one hook.** Never install global hooks unless the install lock and the
   session hook lock are both held (`main.ensure_can_bind_hotkeys`). Double letters while typing almost always means two
   instances; stop all, confirm no `main.py` remains, start once.
2. **Dictation never fails.** Every STT and LLM error path must fall back to pasteable text.
3. **`ENV_DEFAULTS` is the only place defaults live.** `.env.example` mirrors it;
   `test_units.TestEnvExampleParity` enforces that both directions.
4. **`prompt.txt.example` == `DEFAULT_SYSTEM_PROMPT`** byte for byte.
5. **`_IMPORT_SNAPSHOT` membership is part of the behaviour contract.** Adding or removing a name
   changes when a `patch.object(Config, ...)` counts as an override.
6. **Blank means unset, and no saved line stops anything.** A blank value must fall through to the next
   cascade tier; a blank shortcut is off. A reader in `config.py` turns a wrong value into one that works.
7. **`.env` is the only secret store** and is written `0600` on POSIX. Never log key material;
   `Config.explain()` and the setup page mask it.
8. **`test_units.py` is the equivalence oracle.** Read it to learn the behaviour contract; do not
   weaken it to make a change pass.
9. **Terminal targets are typed into, not pasted into.** No paste chord is dependable there and
   `Ctrl+C` is SIGINT.
10. **Session-scoped runtime files** (`dictation.lock`, `dictation.pid`, `dictation.log`) live in
    `DATA_ROOT` and are gitignored. The code root stays release-specific.

## 14. Deliberate trade-offs (read before "improving" this)

These are known, chosen limits — not oversights:

- **Stable entry points and module names.** Implementations live in `app/`, while root
  `main.py` / `odicto.py` launchers preserve startup targets. Tests and application code
  still import by top-level module name so patched globals keep their existing behavior.
- **`main.py` keeps its logging and lock plumbing** even though they look extractable:
  `test_units.py` patches `main._LOG_MAX_BYTES` and `main._INSTANCE_LOCK_HELD`, which only works
  if the *reading* code lives in `main.py`.
- **Provider dispatch is still if/elif** in `refiner.py`, `transcriber.py`, `config.py` and
  `setup_web.py`. A unified `providers/` layer is the largest remaining simplification and is
  deliberately out of scope so far.
- **`transcriber.build_transcriber` and `cuda_is_safe_to_load` were deleted** as dead code;
  `cuda_is_safe_to_load`'s docstring claimed tests used it, and none did.
- **HUD paint has no automated coverage** (no pixel tests — Qt rendering differs per platform),
  so painting changes are verified by eye. The tests cover what the widget gives the painter, the outlines and the
  motion of the living voices, which are numbers.
- **`hud_leaf.py` stays pure.** It imports Qt, numpy, the standard library, `theme` and `hud_shapes` (no Qt in
  these two), and holds no clock. `hud_voices.py` imports it, and `indicator.py` imports both, never the other way round
  (`tests/test_hud_leaf.py` checks).
- **`app/platforms/macos.py` and `app/platforms/linux.py` cannot be imported on Windows.** Their only
  real gate is the 3-OS CI job.

## 15. Verification

```powershell
.\tools\verify.ps1        # every gate in one command
```

| Gate | What it proves |
|---|---|
| `tests/test_units.py` hash | the behaviour contract has not been edited |
| `-m unittest tests.test_units` | 153 tests, 0 unexpected skips |
| `-m unittest tests.test_equivalence` | the setup page renders identically to the recorded hashes; cascade resolvers unchanged |
| clean-environment run | the suite also passes with no `.env` present, the way CI runs it |
| `tools/run_tests.py` | discovery of every `tests/test_*.py`, a count floor that only rises, a per-platform skip allow-list (the one gate for CI and `verify.ps1`) |
| `-m unittest tests.test_layout` | Entry points and install-root paths work after relocation |
| import smoke test | every top-level module imports |
| backend syntax check | `app/platforms/macos.py` and `app/platforms/linux.py` compile |
| `tools/module_graph.py --check` | the diagram above is not stale |

Plus one manual check that no test can replace: launch with `scripts/windows/run_debug.bat`, confirm the log
shows `Application ready!` and `HUD enabled`, hold the hotkey, watch the pill show **Listening**,
release, and confirm the text lands. Then stop the app and confirm normal typing returns — that
is the single-instance invariant in practice.

Personal vocabulary uses the legacy `GEMINI_TRANSCRIBE_VOCABULARY` key. Commas, fullwidth commas
and newlines separate NFC-normalized terms, deduplicated case-insensitively, capped at 100.
Gemini receives the list; Groq and local Whisper receive whole terms within 224 UTF-8 bytes
through `prompt` and `initial_prompt`, and OpenRouter the same text in `prompt`. Cohere takes no hint.
Setup exposes vocabulary on Speech and a dedicated Polish page. These are recognition hints,
not deterministic substitutions.

Managed releases use a private startup pipe and token-bound health record before
releasing `launch.lock`. Setup hands off to `data/setup.lock`; a failed or unknown
owner keeps activation deferred until its exit is established (a waiting owner left by a
killed launcher counts as handed off only when it still runs after that launcher is gone). A newer version is on
trial until it has started once (`trial` in `active.json`): its start is `strict`, so it counts only when the owner
is ready or waits for a microphone or a model download, and otherwise the old release comes back. Any
other start also hands off an owner that waits for its speech model or for a shortcut, through
the same hand-off. The admin request records `strict`; a request without it stays strict.
`odicto install` prepares the launcher and dependencies. The first start that uses local
Whisper downloads the speech model if it is missing. On the start that updates from
1.5.0 the old manager supervises the new app, so this applies from the next start. See
`tools/distribution/README.md` for the pointer, ownership and rollback protocol.
X11 grabs the configured modifier masks plus lock-key variants, preserving desktop
shortcuts on unrelated masks. Typed text uses private stdin. Non-ASCII or control
characters that xdotool cannot deliver reliably are refused before any input and
offered in an explicit Copy/Dismiss recovery card. Clipboard paste remains Unicode.
