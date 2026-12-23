# Local models

The Speech page's **Local models** section lists every model Odicto can run on this computer (the rows of
`LOCAL_MODELS`, grouped by family), with its size on disk, whether dictation uses it, and an honest memory note.
A user can download a model, cancel a download, and delete a model. Subtitles can use any downloaded model.

## Sub-features

- `lm-list` rows from `POST /local-models` (`#lm_list`): label, family chip, id chip, Downloaded / Not downloaded,
  "Used by dictation", size and memory text, and the total (`#lm_total`).
- `lm-download` Download starts one child process (`local_models.py download <id>`); a second download
  waits. The row shows a bar and "<n> MB of about <m> MB.", and both follow the bytes on the disk.
- `lm-cancel` Cancel ends that process and deletes everything of that unfinished model,
  unless another process loads the same model at this moment.
- `lm-unfinished` A download that failed keeps its complete files. The row says how much is on the disk "from a download that
  has not finished" and offers Delete, which asks nothing, beside Download.
- `lm-delete` Delete of a finished model asks first ("Deleting frees <n> MB." plus the dictation warning when it applies), then deletes
  through the family. A model a Subtitles job or a download uses is refused.
- Cohere as the speech engine shows its own section above ("Cohere Transcribe 2 Nano") with the same Download button;
  its engine row says "Not downloaded" until the model is there. A dictation never downloads it.

## How to get to it (user POV)

- Settings, `Speech`, or `#speech`; the section is the last one.

## Driving it with T3 preview tools

Preconditions: Setup running isolated as in the skill's "Setup page" section, started with
`HF_HOME=<scratch dir>` so downloads land in a folder you delete after. Use `tiny` (75 MB); do not download the
large models.

- **List.** `preview_evaluate` `showView('speech')`, open the disclosure (`#lm_details`, closed by default; it opens by
  itself while a download runs), then read `#lm_total` and `#lm_list li` text after 1.5 s. With an
  empty cache every row reads "Not downloaded" and the title says `(0 of 6)`.
- **Download.** Click the Download button of the `tiny` row (`preview_act` click on its `aria-ref`, or in the page
  `[...document.querySelectorAll('#lm_list li:first-child button')].find(b => b.textContent === 'Download').click()`).
  Wait until the row says `Downloaded` and the total reads about `78 MB on this disk` and the disclosure title `(1 of 6)`.
- **Cancel.** Click Download on a bigger model, wait until the row says some MB, then click Cancel. `pgrep -fl local_models.py`
  shows nothing, the row reads `Not downloaded` with a `Download` button, and `$HF_HOME/hub` has no `models--*` folder of it.
- **A failed download.** Start Cohere's download, wait until one file is complete (152 MB), then kill the process that
  `pgrep -f "local_models.py download"` names. The row names the size that stays. Its Delete brings it to 0 MB.
- **Delete.** Click Delete, then Delete again in the row's confirmation. The total returns to about `0 MB` and
  `find $HF_HOME/hub -type f` shows only cache housekeeping files.
- **Subtitles uses it.** On `#subtitles` the Local model picker marks downloaded models; a file run with `tiny` ends
  with "Made with On this computer (Draft · Whisper)".
- **HTTP.** The five routes (`/subtitles/engines`, `/local-models`, `/local-models/download|cancel|delete`) are token
  POSTs; `tests/test_setup_speech_models.py` covers them with a fake family. A delete of the dictation model answers
  `error: confirm` with the warning until `confirm=1` is sent.
- **Screenshots.** `preview_snapshot` `save: true` on the Local models section and on the Subtitles engine list.

## Gotchas

- The hub library writes in steps of 10 MB here (`HF_HUB_DISABLE_XET`), so a slow connection moves the bar in jumps.
- `$DATA` does not isolate model downloads; without `HF_HOME` they go to `~/.cache/huggingface` and a delete there
  would touch the owner's models. Never delete a model you did not download in this run.
- A part of a download that another process runs now is kept, because the hub library holds a lock on it.
- Windows: a model the dictation app has open cannot be deleted; the page says "Dictation has this model open".
