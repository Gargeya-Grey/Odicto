# Local models

The Speech page's **Local models** section lists every model Odicto can run on this computer (the rows of
`LOCAL_MODELS`, grouped by family), with its size on disk, whether dictation uses it, and an honest memory note.
A user can download a model, cancel a download, and delete a model. Subtitles can use any downloaded model.

## Sub-features

- `lm-list` rows from `POST /local-models` (`#lm_list`): label, family chip, id chip, Downloaded / Not downloaded /
  Partly downloaded, "Used by dictation", size and memory text, and the total (`#lm_total`).
- `lm-download` Download (or Resume) starts one child process (`local_models.py download <id>`); a second download
  waits. The row shows a sweeping bar and "<n> MB saved so far".
- `lm-cancel` Cancel ends that process. A part-way file stays and shows "Partly downloaded".
- `lm-delete` Delete asks first ("Deleting frees <n> MB." plus the dictation warning when it applies), then deletes
  through the family. A model a Subtitles job or a download uses is refused.
- Cohere as the speech engine shows its own section above ("Cohere Transcribe 2 Nano") with the same Download button;
  its engine row says "Not downloaded" until the model is there. A dictation never downloads it.

## How to get to it (user POV)

- Sidebar `Speech`, or `#speech`; the section sits under "Whisper on this computer".

## Driving it with T3 preview tools

Preconditions: Setup running isolated as in the skill's "Setup page" section, started with
`HF_HOME=<scratch dir>` so downloads land in a folder you delete after. Use `tiny` (75 MB); do not download the
large models.

- **List.** `preview_evaluate` `showView('speech')`, open the disclosure (`#lm_details`, closed by default; it opens by
  itself while a download runs), then read `#lm_total` and `#lm_list li` text after 1.5 s. With an
  empty cache every row reads "Not downloaded" and the title says `(0 of 8)`.
- **Download.** Click the Download button of the `tiny` row (`preview_act` click on its `aria-ref`, or in the page
  `[...document.querySelectorAll('#lm_list li:first-child button')].find(b => b.textContent === 'Download').click()`).
  Wait until the row says `Downloaded` and the total reads about `78 MB on this disk` and the disclosure title `(1 of 8)`.
- **Cancel.** Click Download on a bigger model, then Cancel within a second or two. `pgrep -fl local_models.py` shows
  nothing and the row reads `Partly downloaded` with a `Resume` button.
- **Delete.** Click Delete, then Delete again in the row's confirmation. The total returns to about `0 MB` and
  `find $HF_HOME/hub -type f` shows only cache housekeeping files.
- **Subtitles uses it.** On `#subtitles` the Local model picker marks downloaded models; a file run with `tiny` ends
  with "Made with On this computer (Draft · Whisper)".
- **HTTP.** The five routes (`/subtitles/engines`, `/local-models`, `/local-models/download|cancel|delete`) are token
  POSTs; `tests/test_setup_speech_models.py` covers them with a fake family. A delete of the dictation model answers
  `error: confirm` with the warning until `confirm=1` is sent.
- **Screenshots.** `preview_snapshot` `save: true` on the Local models section and on the Subtitles engine list.

## Gotchas

- The hub writes a large file only when it has all of it: the bar sweeps and the byte figure lags, then jumps.
- `$DATA` does not isolate model downloads; without `HF_HOME` they go to `~/.cache/huggingface` and a delete there
  would touch the owner's models. Never delete a model you did not download in this run.
- A cancelled download cannot be deleted from the page (the cache API ignores unfinished repositories); delete the
  scratch `HF_HOME`.
- Windows: a model the dictation app has open cannot be deleted; the page says "Dictation has this model open".
