# Speech engine: the tray switch and the languages

The tray menu changes the engine that writes the text, without a restart. Setup's Speech page has the same choice
and the list of languages the user speaks.

## Sub-features

- Tray → **Speech engine**: one row for each engine that can run now, a mark at the running one, and
  "Add an engine in Setup…". Grey while Odicto starts.
- The pill: "Loading Cohere" (a local engine only), then "Speech · Cohere"; "Cohere did not start" when it fails.
- The choice is saved: it is still there after a restart, and an open Setup page follows it.
- `F7` follows the choice while the live engine is `auto`.
- A cloud engine with no answer after 3 to 10 s gets help: the pill says "Gemini slow · used Groq".
- Setup → **Speech** → **Languages**: "English, Hindi" keeps the text in those languages.

## How to get to it (user POV)

Click the Odicto icon near the clock (Windows, Linux) or in the menu bar (macOS) and open **Speech engine**.

## Driving it with the owner and log_report.py

1. Note the time. Ask the owner: "Click the Odicto icon once. Does its menu open? Open **Speech engine** and pick the
   engine without the mark. What does the pill say?" Expect the menu on a normal click, and "Speech · <engine>".
2. Ask for one dictation in Notepad. The log has `Speech engine: <id> (chosen in the tray)`, and the capture after it
   ran on that engine.
3. Ask the owner to pick an engine while the pill says Transcribing. That dictation ends on the old engine; the pill
   names the new one after it.
4. Languages: with "English, Hindi" listed, ask for one Hindi and one English sentence with a pause between them.
   The Hindi arrives in Devanagari, the English in English.

## Agent alone

- `python -m unittest tests.test_engine_switch tests.test_spoken_languages tests.test_setup_speech_page`. They click the
  real menu offscreen, with stand-in engines and a scratch `.env`.
- The page: `#speech` in an isolated Setup (skill, "Setup page"). Look at the engine rows, **Languages** and the Cohere
  section. Type a wrong word such as "Hindu", leave the field, and read the note under it.

## Gotchas

- Windows can hide the icon behind the small arrow near the clock.
- An engine without a saved key, or Cohere without its model, is not in the menu. That is by design.
- Offscreen tests prove the menu's rules, not that Windows opens it on a left click. Step 1 does.
