# Your words are never lost; local speech only by choice

9 December 2026 · Design · Status: decided by the owner on 9 Dec ("choose what makes the life of
the user simpler and secure")

## Goal (owner, 9 Dec)

1. **First, never lose what the user said.** A user who spoke for a minute and got no text, or a
   bad AI answer, must get back the raw transcript in the language they spoke, without speaking
   again. Everything else (AI replies, polish, live captions) sits on top of that.
2. Odicto uses a local speech model only when the user chose one. A user who picked a cloud
   provider (Groq, Gemini, OpenRouter) may have little RAM. Odicto must not load or download
   local Whisper behind their back.
3. Offer Cohere Transcribe 2 (Nano 450M, Full 2B) as a local model, following Simon Willison's
   `simonw/cohere-transcribe-ui` (Apache 2.0), including its live mode.
4. The same behaviour on Windows, macOS and Linux, with one code path that stays easy to maintain.

## Decisions

| # | Decision | Why | Rejected |
|---|---|---|---|
| D1 | Cohere is an extra local engine. Whisper stays the default local engine. | Cohere has no Hindi. Replacing Whisper would take local Hindi from every Indian-language user. | Replace Whisper with Cohere. |
| D2 | When every cloud provider fails, Odicto keeps the audio in memory for 10 minutes. One key, F9, retries and pastes it (or brings back your last spoken text); the tray offers "Retry kept speech". | Simplest, zero-race path across all three OSes once late auto-paste was dropped. Audio never touches the disk. | Automatic background retry without auto-paste (still required F9 to paste, added scheduler/thread races). Save audio to disk (personal data at rest). |
| D3 | Cohere runs through one runtime, `transformers` on `torch`, on all three systems. Windows is measured first. No Mac Studio run is needed. | One adapter and one install path to maintain. `mlx-audio` is Apple-only. | A per-OS runtime (`mlx-audio` on macOS, another on Windows). |

## Facts this design rests on

| Fact | Source |
|---|---|
| Cohere Transcribe 2 and Nano support 14 languages: ar, de, el, en, es, fr, it, ja, ko, nl, pl, pt, vi, zh. **No Hindi, Tamil or other Indian language.** | Both Hugging Face model cards; `LANGUAGES` in `simonw/cohere-transcribe-ui/server.py` |
| Nano weights: 912 MB (`model.safetensors`). Full: about 4.3 GB. CPU runs need float32 ("bfloat16 weights are much slower than float32 on CPU"), so Nano needs about 1.8 GB of RAM for weights (calculated: 450M × 4 bytes). | Hugging Face file list; `server.py` comment; calculation |
| Runtime: `torch` plus `transformers` from its **main branch** ("will be in its next release"). No pinned release yet. Other runtimes: vLLM (GPU server), `mlx-audio` (Apple Silicon), CrispASR GGUF builds (CPU and GPU). | Model cards |
| No custom vocabulary or free-form prompt ("free-form text prompts and custom vocabulary lists are not supported"). Odicto's vocabulary feature would not apply. | Model card, Limitations |
| Code-switching within its 14 languages: 7.05 % WER (2B), 14.91 % (Nano) on SwitchLingua. Auto language detection is reliable on clips of 4 s or more. | Model card |
| Speed numbers are for H100, H200 and B200 GPUs only. CPU speed is not stated ("CPU works but is slower"). | Model card; repo README |
| **Not measured here:** three installs of `torch` and `transformers` on this machine stalled on download (40 min, then 9 min, then 9 min). No Cohere CPU timing exists yet. | This session |
| Local Whisper on this CPU (int8, 4 threads), same synthetic clips: `base` 1.4-3.0 s per clip, writes Hindi in Urdu script, garbles Hinglish, translates English→Hindi→English into English. `small` 4.5-6.6 s, acceptable Hindi, Hinglish all in Devanagari, a repetition loop on the mixed clip. | `work/verify/20261209-groq-language/local-engines/whisper_results.txt` |
| Today the pipeline owns one local fallback: `_run_stt` (`app/main.py`) runs `local_fallback` after every cloud failure or timeout, under a second deadline. `WhisperTranscriber(backup=True)` loads, and downloads on first use, the configured `WHISPER_MODEL_SIZE`. | Code |
| The tray's "Recent dictations" keeps the last 10 inserted texts in RAM only (`_remember_dictation`, `RECENT_DICTATIONS_MAX`). In AI mode it keeps the AI reply. The raw transcript is kept only when the AI step fails over a selection. | Code |

## Part 1: your words are never lost

### 1a. The raw transcript is always kept

Every capture keeps its raw transcript (the speech-to-text result, in the spoken language) in the
existing in-memory recent ring, also when AI mode or polish replaces it. The tray lists it as
"Spoken". After a bad AI answer, the user's own words are one key away.

### 1b. One recovery key: F9 brings back what you said

`RECOVER_HOTKEY=f9` (blank disables; an implicit default that conflicts with another shortcut is
disabled, as `POLISH_HOTKEY` does today).

| State of the last capture | F9 does |
|---|---|
| Speech failed, audio still kept | retry the audio now; the text pastes |
| Speech succeeded | paste its raw transcript (the "Spoken" entry) |
| Nothing kept (more than 10 minutes, Odicto restarted) | HUD says "Nothing to bring back" |

### 1c. Local speech only by choice

| User's speech choice | Cloud fails or times out | Today | New |
|---|---|---|---|
| Local (`STT_PROVIDER=whisper`, or a Cohere engine later) | n/a | local | local (unchanged) |
| Cloud, backup off (new default) | another keyed cloud provider (failover, unchanged) | local Whisper loads | **retry the same audio in the cloud** (1d); never load a local model |
| Cloud, backup on (opt-in) | failover, then local | local Whisper | the local engine of the user's choice |

New key `LOCAL_SPEECH_BACKUP=off|on` (default `off`), in `ENV_DEFAULTS` and `.env.example`, shown on
the setup page's Speech view as "Backup when the cloud fails: Off / Local model (downloads about
140 MB, uses about 200 MB of RAM)". The release notes say that a cloud user who wants the old local
backup turns the switch on.

### 1d. Kept audio when every provider fails

The audio stays in memory only (never on disk: personal data), up to 5 captures for 10 minutes
each. The HUD shows "Speech failed · F9 to retry" (or "Speech failed · see tray" if no recovery
key bound). Pressing F9 retries the newest capture through the normal pipeline (Esc cancels) and
pastes it once at your cursor. The tray's "Retry kept speech" transcribes into Recent dictations
without pasting, for users without a bound recovery key. After 10 minutes or on "Clear history",
the audio is dropped.

### Failure cases (designed before code, as the owner's rules require)

| Case | Result |
|---|---|
| Groq rate limit, Gemini key rejected | failover skips Gemini; if all cloud providers fail, audio stays in RAM for F9 |
| No network for 5 minutes | audio stays in RAM for 10 minutes; F9 retries when online |
| AI mode gives a bad or no answer | the raw transcript is in the ring as "Spoken"; F9 pastes it |
| Raw or F7 paste fails | the raw transcript is already in the ring before paste; F9 pastes it |
| Odicto quits while audio is kept | audio dropped (memory only); the HUD showed the failure |
| User dictates again after a failure | the capture runs at once; F9 takes the newer spoken text |
| Backup on, model not downloaded yet | Whisper downloads on first backup use (unchanged from before) |
| F9 after a newer dictation succeeded | F9 pastes the newer spoken text; the older kept capture stays |
| A retry answers with empty or punctuation-only text | the audio stays for another try |
| User clears history during a retry | the retry is cancelled and its text goes nowhere |
| A retry call stalls or passes 10 minutes | bounded by the speech deadline and remaining lifetime; expired results are dropped |
| Gemini key rejected, no other provider | words kept; fixing the key in Setup restarts Odicto and drops them (the card says so) |

### Privacy

Audio and raw text live in RAM only, never in `dictation.log` (`LOG_TRANSCRIPTS=false` stays the
default) and never on disk. Audio is dropped after 10 minutes or at exit; the text ring keeps its
current limit of 10 entries. "Clear recent dictations" in the tray clears both.

### Platforms

Part 1 is pipeline, config and HUD code. It uses the existing platform layer for paste, focus and
clipboard, so Windows, macOS and Linux get it in one change. Tests run in the existing gate on all
three systems.

## Part 2: a local engine choice

`LOCAL_SPEECH_ENGINE=whisper|cohere-nano|cohere` (default `whisper`). Whisper stays the default and
the only engine that covers Hindi and the other 80+ Whisper languages.

- **Packaging.** Cohere needs `torch` and a `transformers` build that has no release yet. The managed
  installer installs hash-pinned packages, so Cohere waits for the `transformers` release that
  contains it. Then it is an optional extra, installed when the user picks the engine (like the
  Ollama model today), never in the base install. Download sizes on the setup page: Nano 0.9 GB +
  torch, Full 4.3 GB + torch.
- **One runtime (D3).** `transformers` on `torch` CPU (CUDA when present) on Windows, macOS and
  Linux. No per-OS runtime.
- **Setup page.** The engine picker lists each engine's languages. Picking Cohere with a Hindi
  vocabulary or a Hindi language hint shows "Cohere does not support Hindi".
- **Adapter.** A `CohereTranscriber` beside `WhisperTranscriber` with the same `transcribe(audio)`
  contract, lazy load, idle release and one-decode-at-a-time lock. `transcript_mode` maps to
  `GEMINI_TRANSCRIBE_MODE` (smart → clean, verbatim → verbatim).
- **Prove first (go/no-go), on Windows.** Nano load time, RAM, and decode time for 5 s, 15 s and
  60 s clips. Go if Nano decodes 15 s of speech in under 2 s on CPU and uses under 2.5 GB of RAM.
  Use a resumable download (`hf download`) on a drive with more than 10 GB free, since plain
  installs stalled here.

## Part 3: live mode from `cohere-transcribe-ui`

Its `LiveSession` (Apache 2.0, adapt with attribution) is a good fit for a local engine, where a
request costs nothing:

- energy voice detection on 30 ms frames (noise floor = 10th percentile of the last 100 frames);
- the open utterance is re-transcribed after every 0.3 s of new audio ("partial");
- 1.0 s of silence commits it, once more, with word timestamps ("final");
- an utterance over 20 s commits up to a word boundary 2 s before its end.

For Groq the same loop would send about 200 requests a minute, against a free limit of 20, so the
Groq live plan (`groq-pseudo-live-transcription.md`) keeps one request per pause instead. One
`LiveSession` class can serve both, with a per-engine policy: partials on (local) or off (Groq).

## Order of work

1. Open PR: Groq keeps each spoken language (branch `fix/groq-keep-spoken-language`), with the
   fixed wait limits (option A).
2. Part 1: your words are never lost (1a to 1d). Risk words: settings, privacy (Tier 2).
3. Part 3 for Whisper and Groq: live captions.
4. Part 2: Cohere engine, after the `transformers` release and the go/no-go measurement.
