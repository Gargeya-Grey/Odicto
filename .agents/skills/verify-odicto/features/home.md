# Home

Home says whether Odicto runs, what is wrong in plain words, and has the button that fixes it.

## Sub-features

- `home-states` the hero shows ready, starting, waiting (microphone, shortcut, permission), stopped, or
  stopped by itself with the time, with at most one main button and a quiet Restart while Odicto runs.
- `home-notices` one row per notice below the hero, with a button to the page that fixes it.
- `home-leaf` the leaf shows the state; off is dim. It moves for 3 s after a change. While Odicto starts, listens or
  transcribes it goes on, until a minute after the last pointer, key or scroll on the page.
- `home-errors` an error message stays until it is closed (× or Esc).

## Driving it (agent alone)

Preconditions: an isolated Setup (see `SKILL.md`), where no Odicto runs.

- **Stopped.** `#overview` reads "Odicto is installed" with "Start Odicto", no Restart, a still, dim leaf.
- **Other states.** Only a running Odicto has them and an agent never starts one. Prove them with
  `tests/test_setup_home.py`, or for a picture call `renderStatus({...})` in the page with `pollStatus`
  replaced by an empty function, using the fields of `runtime_status()`.
- **Errors.** `toast('err', 'A test message.')` in the page: it stays, "×" or Esc closes it.
- **Never press Start or Restart.** `tests/test_setup_lifecycle.py` and `tests/test_setup_home.py` prove them.

## Proof

Pictures in light and dark at 1200 and 390 pixels wide, plus those two test files.
