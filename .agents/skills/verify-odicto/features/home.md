# Home

Home says whether Odicto runs, what is wrong in plain words, and has the button that fixes it. While Odicto runs it shows
which keys to press and lets the person try them.

## Sub-features

- `home-states` the title says it: ready, starting, waiting (microphone, internet, a first download, keys, a permission),
  off, or off by itself with the time. At most one button is lit, and a quiet Restart stands at the foot while Odicto runs.
- `home-notices` one row per notice above the title, with a button that fixes it.
- `home-keyboard` a drawn keyboard with the keys to press lit; a key that is pressed goes down on it. When the keyboard has
  no such key, the title says "Choose your keys." (only in a browser that tells the layout: Chrome, Edge).
- `home-paper` the field to try it in, with the pill on it. The pill shows the state; off is dim. It moves for 3 s after a
  change. While Odicto starts, listens or transcribes it goes on, until a minute after the last pointer, key or scroll.
- `home-letter` "How Odicto works for you": a sentence for each main setting. A word opens its question
  ([questions.md](questions.md)).
- `home-more` "More you can do" lists the other shortcuts. Without an AI that can answer it has one line with "Turn on"
  instead of Ask the AI and Fix my text.
- `home-errors` an error message stays until it is closed (× or Esc).

## How to get to it (user POV)

Open Setup. Home is the first page, and the logo leads back to it.

## Driving it (agent alone)

Preconditions: an isolated Setup (see `SKILL.md`), where no Odicto runs. A fresh data root opens the first minute: press
`Skip` first.

- **Off.** Home (`#view-overview`) reads "Odicto is off." (on a Mac that has its permissions "Ready to start.") with "Start Odicto" lit, no Restart, and a still, dim pill.
- **Other states.** Only a running Odicto has them and an agent never starts one. The sweep (`SKILL.md`) opens ten of them
  and takes a picture of each. For one state, call `renderStatus({...})` in the page with `pollStatus` replaced by an empty
  function, using the fields of `runtime_status()`. `tests/test_setup_home.py` holds the words of all.
- **Errors.** `toast('err', 'A test message.')` in the page: it stays, "×" or Esc closes it.
- **Never press Start or Restart.** `tests/test_setup_lifecycle.py` and `tests/test_setup_home.py` prove them.

## Gotchas

- The page asks for the status every few seconds, so a state that you draw by hand is gone soon, unless `pollStatus` is
  replaced.
- Proof is pictures in light and dark at 1200 and 390 pixels wide, plus those two test files.
