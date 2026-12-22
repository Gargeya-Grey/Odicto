# Your words are never lost (F9)

When no speech engine makes text, in the cloud or on this computer, the audio stays in RAM for
10 minutes; F9 brings back what you said.

## Sub-features

- `LOCAL_SPEECH_BACKUP=false` (default): no local Whisper load on a cloud failure. The log says
  `No text from <engine> (<reason>).` and `Speech failed; the audio is kept in memory for a retry.`, and the HUD says
  "Speech failed · F9 to retry" (or "Speech failed · see tray" if no recovery key bound).
- An engine that answers without a word though somebody spoke counts as a failure too. The log says
  `No words came back, but a voice is in the recording.` Silence, typing and breathing still end with "No speech".
- F9 (`RECOVER_HOTKEY`): acts on the newest capture — retries kept audio now and pastes it
  (Esc cancels), or pastes the last spoken text of the last 10 minutes. Raw dictation, F7, and
  AI mode preserve spoken words in RAM before paste; AI mode lists them in the tray as "Spoken".
- A retry uses the engine that runs now, so a new choice in the tray's **Speech engine** counts, a local one too.
- Tray "Retry kept speech": transcribes the newest kept audio into Recent dictations as "Spoken"
  without pasting (for users without a bound recovery key).
- `LOCAL_SPEECH_BACKUP=true`: the old local Whisper fallback.

## How to get to it (user POV)

A cloud speech provider is selected on the setup page's Speech view. The "Use Whisper when the
cloud fails" switch is off.

## Driving it with the owner and log_report.py

1. Note the time. Ask the owner: "Turn Wi-Fi off. Focus Notepad, dictate one sentence in Hindi
   and one in English. Tell me what the HUD says."
   Expect "Speech failed · F9 to retry" and no `Whisper` line in the log after the failure.
2. Ask the owner: "Turn Wi-Fi on, focus Notepad, and press F9."
   Expect "Speech recovered" in the HUD and the sentences pasted in their spoken scripts.
3. Tray: repeat step 1, turn Wi-Fi on, open the tray's Recent dictations and pick
   "Retry kept speech". Expect "Text ready · F9 to paste" (or "see tray"), `Recovered Transcript`
   in the log, the text listed in Recent dictations as "Spoken", and no paste until F9.
4. AI chord: ask a question, then press F9. Expect the spoken question, not the reply.
5. With nothing kept and no dictation in 10 minutes, F9 shows "Nothing to bring back".

## Gotchas

- Kept audio dies with the process: a restart between steps 1 and 2 loses it (by design).
- Kept audio expires after 10 minutes (at most 5 captures in RAM).
