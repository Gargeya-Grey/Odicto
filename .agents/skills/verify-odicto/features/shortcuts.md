# Shortcuts and Save

Setup takes only shortcuts that leave typing alone, says why in plain words, and keeps what was typed when
it refuses a Save. A saved shortcut that cannot be used never stops Odicto.

## Sub-features

- One rule module (`app/shortcuts.py`) for the recorder, Save and the start.
- The recorder stops on a click elsewhere, a change of view, Save, lost focus, and after 8 s.
- Save answers with JSON; a refused one writes nothing.

## How to get to it (user POV)

Setup, then Shortcuts. Press **Change** on a row and press keys.

## Driving it (agent alone)

- Serve Setup on a private data root with `scripts/serve_setup.py`. **Never press Save** on it: an accepted
  Save restarts Odicto. Recording and the check are safe.
- On `#controls` press Change on Polish and type `g`: the old keys come back and the reason stands under the row.
- The proof for Save, the start and the recorder is `tests/test_shortcuts.py` and
  `tests/test_restart_sentence.py`.

## Gotchas

- A real start with a bad shortcut needs the owner's machine; the tests drive `main.use_usable_shortcuts`.
