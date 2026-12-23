# F7 live dictation

Tap F7 to start live dictation (Gemini Live); the words show on the leaf itself while you speak; tap F7
again to finalize and insert once.

## Sub-features

- Interim words on the leaf while speaking: the newest line stays at one height, at most one older line above it.
- Before the first word the leaf says "Speak, then tap F7 to insert". After the second tap a light runs over the words
  until the text is inserted.
- No letter is cut at the end of a line, in any language. Hindi, and Hindi mixed with English, are the hard cases.
- Stop waits up to ~2.5 s for the authoritative final; a final or draft skips batch STT.
- Outside terminals the final text stays on the clipboard.
- With Cohere as the engine, captions come from this computer. They are captions only: at stop the
  whole recording makes the text, so the inserted text can differ from the last caption.

## How to get to it (user POV)

Focus Notepad, tap F7, speak, watch the words on the pill, tap F7 again.

## Driving it with the owner and log_report.py

1. Note the time; ask the owner to run the steps above.
2. Read the log since that time for the live session lines and one paste. `log_report.py` lists
   it only when the log uses the `>>> Recording` line; otherwise read the raw log lines.

## Gotchas

- Needs a Gemini key in the owner's config; without it the log names the missing key.
