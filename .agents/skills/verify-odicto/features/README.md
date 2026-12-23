# Odicto feature map

One file per user-facing feature. Each says how a user reaches it, how to drive it with
the owner's hands plus `log_report.py`, and what proves it.

| Feature | File | Proof in short |
|---|---|---|
| Raw dictation chord | [raw-dictation.md](raw-dictation.md) | spoken text lands once, room tone inserts nothing |
| AI chord | [ai-chord.md](ai-chord.md) | row `mode=AI`, LLM reply pasted |
| Hotkey responsiveness | [responsiveness.md](responsiveness.md) | `hud_lag` ≤ 1 s after idle; doctor working set stays high |
| F7 live dictation | [live-f7.md](live-f7.md) | interim words on the leaf; one insert at stop |
| Vocabulary and Polish | [vocabulary-polish.md](vocabulary-polish.md) | spelling hints reach STT, F8 applies editing guidance to a selection or supported field |
| Managed installation, icons, start at sign-in, way back after a crash, migration and updates | [managed-install.md](managed-install.md) | an icon opens Odicto on all three systems, macOS names Odicto for each permission, the switch on System (and its word on Home) starts it at sign-in, a crash brings it back; due update checks leave startup available, a ready update applies on the next start |
| Speech engine switch and languages | [speech-engine.md](speech-engine.md) | a tray click changes the engine for the next dictation, no restart; text stays in the listed languages |
| Words never lost (F9) | [words-never-lost.md](words-never-lost.md) | Wi-Fi off: audio kept, no Whisper; Wi-Fi on: text arrives in its scripts; F9 brings it back |
| Shortcuts and Save (agent alone) | [shortcuts.md](shortcuts.md) | a refused shortcut shows its reason under its row and nothing is written; a saved bad one never stops the start |
| Cancel (Esc) | [cancel.md](cancel.md) | `Cancelled. Nothing inserted.`; nothing pasted |
| The leaf HUD | [hud-leaf.md](hud-leaf.md) | offscreen renders of every state, voice and shape at 100 % and 200 %; owner accepts the look; `hud_lag` ≤ 1 s |
| Home (agent alone) | [home.md](home.md) | each state, its one button, notices and errors; the leaf is still when nothing happens |
| Questions, and the first minute (agent alone) | [questions.md](questions.md) | a new install asks two questions; closing one changes nothing |
| Setup shell (agent alone) | [setup-shell.md](setup-shell.md) | isolated Setup loads, views switch, the status reads "Off"; the sweep of every page ends with `ok`; System, Light and Dark switch at once, persist, and never show the save bar |
| Subtitles from a recording (agent alone) | [subtitles.md](subtitles.md) | engine and model picked on the page; timed lines and SRT / VTT / text from a real file; cancel leaves no worker or upload |
| Local models (agent alone) | [local-models.md](local-models.md) | a model downloads, cancels and deletes from the Speech page, and the disk total follows |

The chords come from the owner's `.env` (`HOTKEY`, `AI_HOTKEY`). Read them from the log's
`Hotkeys bound:` and `Tap '...'` lines, never from `.env`. On this machine (2026-10):
raw = Ctrl+Win, AI = Shift+Win, live = F7, cancel = Esc.
