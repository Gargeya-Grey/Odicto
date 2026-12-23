# Subtitles

A user picks a speech engine (on this computer with a chosen local model, or a cloud engine whose key is saved),
then drops or picks an audio or video file. Odicto transcribes it there and shows timed lines, with SRT, VTT and
plain-text downloads and a copy button. One file at a time; the upload is deleted when the job ends. The engine
list and the model picker come from `POST /subtitles/engines`; the page names no engine or model.

## Sub-features

- `sub-one-thing` the page shows the drop zone, or the question, or the running job, or the failure, or the result, and
  never two of them.
- `sub-engine` one closed line below the drop zone says how Odicto listens (`#sub_engine_details`; it opens by itself when
  the chosen engine cannot run). It lists the engines (`#sub_engines`, radio rows) with where the audio goes and
  who bills it; the dictation engine is preselected when ready ("Same as dictation"); an engine with no key shows one
  "Needs a key" chip and one "Add key" button, and cannot be chosen.
- `sub-model` the Local model picker (`#sub_model`) shows for the local engine when it has more than one model, and
  the language list narrows to what the chosen model can do.
- `sub-consent` the first upload to a cloud engine stops at "Send the audio to <Provider>?" with the address in mono (buttons "Not now" and "Send the audio"; remembered
  per engine in this browser); nothing is sent until the user clicks.
- `sub-failure` a job that stops shows one generic screen: wait-and-retry (when the engine said how long), a button
  per other ready engine, the lines that finished, Discard. The page never re-sends by itself.
- `sub-text-only` an engine that returns no timings gives a text file; SRT and VTT are off.
- `sub-pick` starts a job from the file picker (`#sub_file`) or a drop on the target (`#sub_drop`).
- `sub-progress` shows the 4-step visual stepper (Upload → Read audio → Transcribe → Subtitles), live percentage, elapsed clock, Uploading, Reading the audio, Downloading or Loading the speech model, Transcribing, with a progress bar and Cancel.
- `sub-result` "Your subtitles" with a summary (`#sub_summary`), local in-browser audio/video playback with live caption overlay and click-to-seek times, timed lines (`#sub_cues`) that a click corrects, and find and replace with undo.
- `sub-download` "Save subtitles" (`<file name>.srt`), "Save text" (`.txt`) and "Copy text" stand first. "More choices" holds the VTT file, text with times (`.timed.txt`), the SRT to paste, moving all times, and the numbers. Every file has the corrections and the moved times.
- `sub-vocab` forwards saved Personal vocabulary terms (`GEMINI_TRANSCRIBE_VOCABULARY`) to local Whisper, Groq and Gemini, and shows a count pill linking to Speech.
- `sub-cancel` stops the worker and deletes the upload.
- `sub-errors` explains unreadable files, no sound track, over 2 hours, over 2 GB, model download failure,
  a busy slot, an elevated (administrator) Setup and a stale page token.
- `sub-isolation` keeps the Save bar hidden: no Subtitles control changes a setting.

## How to get to it (user POV)

- `Subtitles` in the header, or `#subtitles` in the address.
- Click the drop target to open the file picker, or drop a file onto it.

## Driving it with T3 preview tools

Preconditions:

- The doctor reports healthy on port 18765.
- A short speech file you own, for example `speech.m4a` made with `say` (see the skill's Setup page section), and a
  junk file (`echo 'not audio' > junk.mp3`). For Cancel, a file of a few minutes (`say -f long.txt`).

- **Pick a file.** `preview_act` `upload`, `selector: #sub_file`, `paths: [<abs speech.m4a>]`.
  `preview_wait_for` text `Your subtitles` (60 s). Beside it stands `<n> lines · English`, and
  `#sub_cues` lists lines with times like `0:00.0 – 0:03.4`. The drop zone is gone until `New recording`.
- **No settings touched.** `preview_evaluate`
  `({dirty: DIRTY, savebar: document.getElementById('savebar').hidden})` returns `dirty: false, savebar: true`.
- **Download.** Click `Save subtitles`. `preview_status` lists `speech.srt` under downloads; copy it to
  `$EVID` and check it starts `1` / `00:00:00,000 --> …`.
- **Bad file.** Upload `junk.mp3`. Text `Not transcribed` and `This file could not be read.` appear.
- **Cancel.** Upload the long file, wait for text `Transcribing`, confirm `pgrep -fl file_transcription.py`
  shows one worker and `$DATA/transcribe-spool/` holds one `.upload`. Click `Cancel`. Within 2 seconds the
  worker is gone, the spool is empty, and the toast reads `Transcription cancelled.`
- **Choose an engine and model.** The local engine is selected by default with no keys saved. Pick a model with
  `preview_evaluate` `(() => { const s = document.getElementById('sub_model'); s.value = 'tiny'; s.dispatchEvent(new Event('change', {bubbles: true})); })()`
  (use an id from the picker), then upload as above. The result's "Made with" line names the engine and model.
- **Cloud consent (no network).** Put placeholder keys (`GROQ_API_KEY=placeholder`) in `$DATA/.env` (your scratch root,
  never the owner's), reload, upload a file: the consent screen appears and `performance.getEntriesByType('resource')`
  holds no `/transcribe/upload`. Click "Not now". Real cloud runs need the owner's keys and belong to the parent
  session.
- **HTTP journey (fast regression).**
  `.venv/bin/python .agents/skills/verify-odicto/scripts/subtitles_journey.py --port 18765 --data-root "$DATA" --file <abs speech.m4a> --out "$EVID/subtitles" --engine local --model tiny`
  exits 0 with `"state": "done"`, `cues > 0` (or text for a text-only engine), three files and `"spool_left": []`. It
  prints `engine`, `model`, `parts` and `timing`. Use `--engine <id>` for a cloud engine whose real key is saved.
- **Proof.** Screenshot the result view (`save: true`), keep the downloaded SRT and the journey folder.

## Gotchas

- The first run with a local model downloads it (shown as `Downloading the speech model`). Run Setup with
  `HF_HOME=<scratch>` so the model lands in a folder you delete after; `$DATA` alone does not isolate it. Measured
  on an Apple silicon Mac: `base` transcribed 4.8 minutes of speech in 85 seconds.
- The picker's engine list is read when the page is shown. After you change `$DATA/.env`, reload the tab.
- `say` audio has no pauses between sentences, so Whisper may join sentences with commas. Judge cue timing,
  not punctuation.
- After a Setup restart, reload the tab; an old tab gets `Setup restarted since this page opened.`
- Windows: an elevated Setup refuses uploads by design (`elevated`). Open Setup normally.
