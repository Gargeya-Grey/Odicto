# Questions, and the first minute

A person who never used Odicto answers two questions, and Odicto starts. Later a word of the letter on Home opens one
question to change one thing.

## Sub-features

- `ask-first-minute` a new install opens with "Talk instead of typing.", "Get started" and "Skip". It asks which languages
  the person speaks, then where Odicto listens, with a recommendation that fits the languages.
- `ask-download` an answer that needs Cohere shows its download with the size and the time left, and saves by itself when
  it is complete. (A Whisper model downloads at the start of Odicto, and Home says so.)
- `ask-account` "Connect Groq" (or Gemini, OpenRouter) leads through the page of the service in three steps, tries the key,
  and saves it only when it works. A service without a page for keys (Meta) shows only the step to paste the key.
- `ask-word` the words of the letter open one question each: keys, languages, where Odicto listens, AI. The word for the
  start at sign-in switches it at once, and the word for the colour opens Appearance.
- `ask-close` × and Esc close a question and save nothing. They stop a download that it started.

## How to get to it (user POV)

Open Setup after a new install, or press a word under "How Odicto works for you" on Home.

## Driving it with T3 preview tools

Preconditions: an isolated Setup (see `SKILL.md`) with an empty data root and `HF_HOME=<scratch>`.

- **The two questions.** Press `Get started`. "Which languages do you speak?" shows with "Question 1 of 2". Choose `Hindi`
  too, press `Next`: "Where should Odicto listen?" says "Best for you" at Google Gemini. With English alone it says so at
  "On this computer". `Back` keeps the languages.
- **Closing costs nothing.** Press `Esc`. Home is as before, the save bar is not there, and `$DATA/.env` has not changed.
- **Skip.** Press `Skip`, reload: Home says "Odicto is off." (on a Mac that has its permissions "Ready to start.") and asks
  nothing.
- **A word.** Press the word after "I speak". The question opens with what is set now.
- **Never press the last button** (`Use these keys`, `Use these`, `Use this`, `Download and use it`, `Use this key`): it
  saves, and Save starts Odicto. `tests/test_setup_sheet.py` presses them on the whole page.

## Gotchas

- The server decides who gets the two questions (`data-fresh`): no saved key, and the engine, its model and the languages as
  built in. "Skip" is remembered in the browser only, so another browser profile asks again.
- With an empty `HF_HOME` the button for "On this computer" says "Download and use it". It is a last button too.
