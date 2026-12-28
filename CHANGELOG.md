# Changelog

Odicto's version is the one line in `VERSION` (MAJOR.MINOR.PATCH). Each version has a
section here; the Release workflow (`.github/workflows/release.yml`) publishes that
section as the release notes and refuses a version that has no section.

## [1.17.2] - 2026-12-28

- **Groq stays fast for longer each day.** Groq allows each account a number of requests a day, and some accounts get only 100. One dictation with pauses used up to 5 of them, to keep two languages apart. When few are left, Odicto now sends one request for each dictation. If you change language after a pause, that part can then come back translated or missing. To avoid that on a small account, choose Gemini as the speech engine for such dictations.
- **Groq Turbo helps when Whisper Large v3 reaches its limit.** Turbo has its own allowance at Groq, so your text still comes quickly. Odicto returns to your model by itself.
- **The log names the service that made your text,** and says when one is skipped after a failure. It still holds no word of what you said.

## [1.17.1] - 2026-12-23

- **The pill moves smoothly on Windows.** With **Water** it fell to 30 or 40 pictures a second when your computer had other work to do. On the same computer it now keeps 60.
- **Light mode is easier on the eyes.** The white is softer everywhere in Setup.
- **A key you press lights up.** On Home's keyboard, a key now takes colour the moment you press it.
- **No more black window on Windows.** After Odicto was restarted from Setup, installed an update or came back after a crash, an empty black window stayed open.
- **Deleting a speech model no longer closes Setup.** This happened when Setup had been started from an administrator window. Setup now opens with your normal rights, whoever starts it.
- **Downloading a speech model works on Windows.** The download could stay at zero, and Subtitles could hang in the same way.

## [1.17.0] - 2026-12-23

- **Setup has a new look.** The outlined buttons, the hard lines and the movement under the pointer are gone. The page is now a keyboard in soft light: what you can press is a key, and what you chose stays down. Light and dark are made with the same care, and both take the colour you choose.
- **You start with two questions.** After a new install, Setup asks which languages you speak and where Odicto should listen, and marks the answer that is best for you. Then you can talk. If you use Odicto already and never changed these two, Setup asks you once as well. Press **Skip** to leave everything as it is.
- **Home shows which keys to press.** They are lit on a drawn keyboard, with a field below it to try them. When Odicto is off or something is missing, the title says so, and one button helps. In Chrome and Edge, Home also notices a keyboard without the `` ` `` key and offers you other keys.
- **Home says how Odicto works for you, in a few sentences.** "I speak English and Hindi. Listen on this computer." Press a word to change it. Below that you find what else Odicto can do.
- **Connect Google Gemini or Groq step by step.** Setup opens the right page, says what to press there, and tries your key before it saves it.
- **Settings is one list, and each line says what is set.** A page begins with what most people need. The technical choices are under **More choices**.
- **A download shows how far it is** and how long it still takes. When you stop it, nothing of it stays on your disk.
- **Subtitles shows one thing at a time:** first the place for your file, then how far it is, then your text.
- **Easier with the keyboard and with contrast themes.** Your place on the page stays when you press something, and a contrast theme shows what you chose and which keys to press.

Nothing changes in how you dictate. Your settings, your shortcuts and your pill stay as they are.

Coming from a version before 1.16.0? There is also a new pill that moves like water when you speak. Open **Appearance**, choose **Water** under **Voice**, and press Save.

## [1.16.0] - 2026-12-22

- **Your voice now stirs water.** Instead of bars, the pill holds 280 tiny drops of water. Every syllable throws them up, and when you stop they settle.
- **Or fire, silk or ripples.** Open Setup, go to **Appearance** and choose under **Voice**. **Fire** grows with your voice. **Silk** is three fine threads, the calm and clean one. **Ripple** sends a ring through a field of dots with every word. **Reach** and **Stream**, the bars you know, are still there. Point at a picture and it moves.
- **Six shapes for the pill.** Next to **Leaf** and **Capsule** there are now **Drop**, **Sprout**, **Split** and **Slate**. The preview plays your choice with real speech, so you see it before you save it.
- **Read along in the pill while you speak.** With `F7`, your words used to stand in a card above the pill. Now they are in the pill itself. The newest line stays in its place, and each word is written from left to right. Languages without spaces between the words, such as Chinese and Japanese, now fill two lines as well, and lines in Hindi show every word.
- **You choose once.** If you already use Odicto, your pill keeps the look it has now. To see the water, choose **Water** under **Voice** and press Save.
- **Light on your computer.** Odicto measures what its animation costs. On a slower computer it draws fewer pictures a second, to keep the pill at about a fifth of one processor core or less. While the pill is hidden, it draws nothing. The preview in Setup rests when you scroll away from it, or leave the page alone for a minute.
- **The preview shows what you get.** With **Texture** on **Plain**, the preview in Setup still looked textured. Now it looks like the pill on your screen.
- **Easier with the keyboard and with contrast themes.** When you go through Setup with the keyboard, the choice you are on no longer hides behind the preview or the save bar. The line you write in a text box stays in view too. With a Windows contrast theme, you now see what you chose, which switches are on, and where the keyboard is.

## [1.15.0] - 2026-12-22

- **Updates install with one button.** Odicto now looks for a new version while it runs and downloads it in the background. You then find it in the menu of the Odicto icon and on Setup's **Home** and **Updates** pages. Press **Install … and restart**: Odicto closes, installs it and opens again, and the Setup page comes back by itself. If the new version does not start, you keep the one you have, and Setup says so. The update to 1.15.0 itself still comes the old way, at the next start of Odicto with Setup closed.
- **On a Mac, Odicto is now an app.** Press Command + Space, type `Odicto` and press Return. You need the Terminal only once, to install it. The first time you open the app, macOS asks for its permissions again, this time for Odicto itself.
- **On Linux, Odicto is in your applications menu**, together with **Odicto Setup** and **Stop Odicto**.
- **The Odicto icon always answers.** Click it, and Odicto starts. When Odicto already runs or cannot start, Setup opens.
- **Start Odicto when you sign in.** Turn on **Start Odicto when I sign in** on Setup's **Home** page. On Windows, no black window opens any more when you sign in.
- **Odicto comes back by itself.** When it stops on its own, it starts again within seconds, at most three times in an hour, and Home says when that was. Quit still means quit.
- **Home says what is wrong and how to go on.** It names a shortcut that another app already uses, and Odicto keeps trying until that shortcut is free. You can dictate without an AI key, and also while the AI service cannot start. A wrong line in the settings file no longer stops Odicto, Setup or an update. Restart has its own button. When Odicto cannot start, you read the reason in plain words, and the message stays until you close it.
- **Setup checks a shortcut while you choose it.** It refuses one that would get in the way of typing, copying or pasting, and says why. A saved shortcut that cannot work no longer keeps Odicto from starting: Odicto uses the built-in one for now, or none, and Home names it. The recorder stops when you click somewhere else, change the page or press Save. In Chrome and Edge it also records the right key on a keyboard that is not American.
- **Save keeps what you typed.** When something cannot be saved, Setup says what, and everything you typed stays on the page. **Discard** and **Reset** also work after a Save. Save changes only what you changed on that page, so a Setup tab that was open for a while can no longer put older settings back. If you never changed the AI prompt, you now get every new version of it.
- **Running the installer again repairs Odicto** and keeps your settings. The `odicto` command also works when your Windows user name has an accent, such as José.
- **A graphics card is used only when it works.** Otherwise Odicto uses the processor, and Setup offers the card only when it finds one.

If you already use Odicto, the Mac app, the new menu entries and the restart by itself begin with the second start of this version.

## [1.14.0] - 2026-12-22

- **Your text ends where you stop.** When a speech engine hears a few seconds of room noise, it can write a phrase that nobody said, such as "thank you for watching", even in another language. Odicto now ends a recording shortly after your last word, so that noise is gone before the engine hears it. When it is not sure that you have finished, for example when you whisper, it keeps everything. Whisper on your computer also writes much more of a long dictation that you whisper.
- **Your last word stays whole.** If you press stop while you are still speaking, Odicto waits for the word to end, half a second at most.
- **Change the speech engine from the tray.** Click the Odicto icon near the clock (on a Mac, in the menu bar) and open **Speech engine**. It lists the engines that can run now: Groq, Gemini or OpenRouter with a saved key, and Whisper or Cohere when the model is on your computer. Your next dictation uses the one you pick. No restart.
- **Gemini writes every word you say.** Word for word is now the default. **Smart transcription** tidies your text, and can leave words out. If you have saved Setup before, Odicto keeps your saved choice: to change it, turn Smart transcription off on the **Speech** page and press Save.
- **Tell Odicto which languages you speak.** On the **Speech** page, under **Languages**, write for example "English, Hindi". Groq, Gemini and Whisper then have less to guess, and your Hindi stays in Hindi letters.
- **A slow service no longer holds you up.** When a cloud speech service has no answer after about 3 seconds, Odicto also asks the next one whose key you saved, and uses the first answer. The pill tells you when that happened.
- **`F9` works with every speech engine.** When Whisper or Cohere on your computer is too slow or fails, Odicto now keeps your recording for 10 minutes too. The same happens when any engine answers with nothing although you spoke. Press `F9` to try again.
- **Cohere now works for dictation.** Until now, choosing Cohere in Setup still used Whisper. Download the model once on the **Speech** page (722 MB) and choose Cohere: your voice stays on your computer, and `F7` shows captions while you speak. It knows 14 languages, not Hindi or Tamil, and uses about 2 GB of memory while it runs.

## [1.13.0] - 2026-12-10

- **Setup has a light mode.** Open Setup, go to **Appearance**, and choose **System**, **Light** or **Dark** under **This page**. It changes at once, needs no Save and does not restart Odicto, and Setup opens in your choice next time. **System** follows your computer's setting. The dictation pill stays dark in every mode, so it stays readable over any app.
- **Setup tells the truth about what will happen.** The "Unsaved changes" bar goes away when you put a value back. When Odicto is stopped, Save says it will start Odicto. Subtitles says where the audio goes before you drop a file, and names your own API address when you set one. Polish warns when no AI provider is chosen.
- **Setup fits a narrow window.** The save bar, the AI model fields, the pill preview, the colour swatches and the model list no longer spill out or get cut off on a small or narrow window.
- **Easier to use with a keyboard or a screen reader.** A "Skip to settings" link, a page title for each view, names on every Show, Download and Change button, spoken progress and errors in Subtitles, arrow keys on the colour swatches, and a Reset question inside the page. Field borders are easier to see.
- **One name for each thing, and calmer pages.** The AI page is **AI**, the gesture is **Ask AI**, and the prompt page is **AI prompt**. Speech, Subtitles, Appearance, Shortcuts, Polish and System are in a clearer order, with plainer words and fewer repeated notes. The Whisper model sizes use the same names as the Local models list.

## [1.12.2] - 2026-12-10

- **Gemini speech uses Google's newest models.** When Gemini is your speech engine, dictation, AI mode and Subtitles now use **Gemini Transcribe 1** (`gemini-transcribe-1`), and live dictation (`F7`) uses **Gemini Transcribe Live 1** (`gemini-transcribe-live-1`). Google released both on 10 December 2026: more accurate than Gemini 3.5 Transcribe, faster, and about 37% cheaper on the paid tier. Nothing to do: a saved setting that still names a 3.5 model is read as its new model. A different model you chose yourself is kept.

## [1.12.1] - 2026-12-10

- **Setup from the tray can manage models again in admin mode.** With admin mode on, Setup opened from the tray icon ran as administrator, so deleting or downloading a local model and Subtitles said "Setup is running as administrator". Setup now opens with your normal rights. If that ever fails, Setup says why and closes, and the Start menu's **Odicto Setup** opens a fresh one.
- **Every shortcut in one place.** The **Shortcuts** page lists all eight keys in three groups: Speak (Dictate, Ask AI, Live `F7`), Edit and recover (Polish `F8`, Bring back speech `F9`, Cancel `Esc`) and AI memory (Keep `F6`, Clear `F5`). The Polish key moved here from the Polish page. **Home → How to use** adds Polish and Bring back speech cards and a line for `Esc`, `F6` and `F5`.
- **Personal vocabulary as chips.** Each word is a chip with an ×, sorted A to Z. Enter, a comma or a pasted list adds words. Odicto still uses them in the order you added them, and a word past the Groq and Whisper limit is tagged "not for Groq or Whisper".
- **Easier to read.** Try dictation is numbered steps with key caps (Click the box → press the keys → speak → press again). Long notes start with a bold phrase and short bullets. On Windows the Windows key shows as **Win**, not Cmd. The default microphone reads "· system default".

## [1.12.0] - 2026-12-10

- **Cohere Transcribe 2 Nano (fast offline ONNX speech engine):**
  - Run **Cohere Transcribe 2 Nano** locally on CPU via ONNX Runtime (`AugmentedHearing/cohere-transcribe-2.0-nano-onnx`, Apache 2.0, ~722 MB) with zero new dependencies. Select it under Setup → **Speech** → **Speech engine** (Whisper stays the default; Cohere Nano supports 14 languages, excluding Hindi and Tamil).
  - Lazy-loads on first use and unloads automatically after 10 minutes idle to keep resting RAM low.
  - Managed directly in Setup's **Local models** section (download, cancel, delete, disk meter) and available in **Subtitle Studio**.
- **Offline real-time live captions (`F7`):**
  - Set **Live engine** to `cohere` (or `auto` with Cohere selected) to get real-time local captions in the Odicto pill while you speak, powered by built-in energy VAD and rolling partial transcription, with final text inserted once on release.

## [1.11.1] - 2026-12-09

- **Setup stays open after Save.** When you opened Setup from the tray icon's **Setup…** item, saving (for example a new API key) closed the Setup page, and Odicto could stay stopped. Your settings were saved. Now Setup stays open, and Odicto restarts with the new settings. This works even when the Odicto that opened Setup is an older version.

## [1.11.0] - 2026-12-09

- **Your words are never lost (`F9` recovery & opt-in local backup):**
  - Cloud speech users no longer download or load local Whisper behind their back. `LOCAL_SPEECH_BACKUP=false` is now the default, with a **"Use Whisper when the cloud fails"** toggle on Setup's Speech page for users who want local fallback.
  - When every cloud speech service fails (after automatic cloud failover on both ordinary and F7 captures), Odicto keeps up to 5 recordings in RAM for 10 minutes (never written to disk or logged) and shows `"Speech failed · F9 to retry"`.
  - Press **F9** (`RECOVER_HOTKEY`, now configurable on Setup's Shortcuts page) to retry kept audio on demand and paste at your cursor (`Esc` cancels), or paste your last spoken words from the last 10 minutes. Raw dictation, F7, and AI mode all preserve your spoken words in RAM before paste, so a paste failure or a bad AI answer never wastes what you said. The tray also offers **Retry kept speech** without pasting.
- **Preferred microphone control & hijack protection:**
  - Setup's Speech page now includes a **Microphone** selector (`AUDIO_INPUT_DEVICE`) populated from your connected input devices (deduplicated on your OS default audio host API), so plugging in a camera or headset can never silently hijack dictation.
  - Shows which microphone Odicto is actively listening on and surfaces a live warning if the active microphone's signal is near silent or if Odicto fell back to the system default while your preferred microphone is unplugged.
  - Hovering over the Odicto tray icon now shows the active microphone alongside your speech and AI providers.

## [1.10.0] - 2026-12-09

- **Subtitle Studio from a recording:** Setup has a new **Subtitles** page. Drop an audio or video file (up to 2 hours and 2 GB), or choose one. Watch live 4-step progress, preview and play your recording right in the browser with a synced audio/video player and live video caption overlay, click any timestamp to jump straight to that moment, edit any line inline, search and replace across all lines with undo, nudge timing globally, and download **SRT**, **VTT**, **Text**, or **Timed** (`[00:04]`) files or copy them in one click. Choose the spoken language, or let Odicto detect it.
- **You pick the engine for Subtitles:** Transcribe **on this computer** with any local model, or with a cloud engine whose key you saved (Groq, Gemini, or OpenRouter). Saved **Personal vocabulary** terms automatically guide local Whisper, Groq, and Gemini for better accuracy on names and brands. Before it starts, the page shows where the audio goes and who bills it, uses HTTPS only with no redirects, and asks once per cloud engine and address before its first upload. It starts on your dictation engine and never changes engine unless you click. Long cloud recordings are split at quiet moments, partial results survive mid-file failures, and an engine without timings produces a text file with SRT, VTT, and Timed off.
- **Local models, managed in Setup:** The Speech page has a **Local models** section with a disk usage meter: download a model, cancel a download, or delete one to free disk space. It shows each model's disk and memory footprint, marks the model dictation uses, and warns before deleting it. Odicto deletes its temporary copy of a recording when the job ends.

## [1.9.1] - 2026-12-06

- On managed installs, Setup checks for updates by itself when it opens. The Updates view shows whether a newer version is available or already downloaded, and a dot on the Updates item marks it. You no longer need to press **Check for updates** first. When you are offline, the view stays quiet.

## [1.9.0] - 2026-12-06

- **Automatic free-tier failover and cooldowns:** Odicto now classifies provider rate limits (`429`), out-of-credit (`402`), invalid key (`401`/`403`), and transient server errors, honors `Retry-After` headers, and automatically fails over across your other saved API keys (Groq, Gemini, OpenRouter, Meta) for speech, AI answers, and F8 Polish before falling back to local Whisper.
- **Actionable HUD notices:** Instead of silent fallbacks or generic failures, the leaf HUD now explains what happened (for example `Groq limit · used Gemini`, `Groq limit · local speech`, `AI limit hit · raw text`, `AI limit hit · text kept`, or `AI key rejected · Setup`).
- **Selection protection on AI failure:** When AI mode fails while text is highlighted, Odicto no longer overwrites your selected text with your spoken instruction. It keeps your selection intact and saves the spoken text to recent history.
- **Recent dictations in the tray (RAM-only):** The tray menu now includes **Copy last dictation**, a **Recent dictations** list (last 10 items in memory only, never logged or saved to disk, cleared on quit), **Open log**, and a live status tooltip showing active speech and AI providers.
- **App-aware AI answers and faster F8 Polish:** AI mode and F8 Polish now receive a privacy-safe active app hint (app category and name only, never window titles) to match tone across chat, email, IDE, docs, and terminals. F8 Polish now pre-warms the AI connection and uses the fastest thinking/effort tier on Gemini and Meta as well as OpenRouter.
- **Smarter, lighter speech:** Added a Whisper hallucination guard for silent clips, enabled 10-minute idle Whisper memory release on macOS and Linux in addition to Windows, scaled speech deadlines automatically for long recordings, passed language hints to multilingual Whisper models and vocabulary hints to OpenRouter speech, and stopped F7 Live from retrying Gemini batch after a Live rate limit.
- **Multi-monitor HUD and free-tier Setup:** The leaf HUD now opens on the monitor under your cursor instead of always on the primary display. Setup now labels free-tier providers on Connections, explains multi-key failover, and adds a **Free models only** filter and `Free` badges to the OpenRouter model picker.

## [1.8.4] - 2026-12-03

- On Mac, Setup shows short permission steps and confirms Accessibility when macOS grants it. The Terminal restart command is in a separate section.
- Keep Unix line endings in the release ZIP so the Mac and Linux shell installers run.

## [1.8.3] - 2026-12-02

- On Mac, Setup guides you back after granting Accessibility or Input Monitoring and provides the exact command to reopen Setup if macOS asks you to reopen your terminal.

## [1.8.2] - 2026-12-02

- Managed installs check and prepare updates in the background so a slow connection does not delay startup. Verified updates can apply on a later launch.
- Prepare the Groq and OpenRouter AI clients after dictation initialization. Report startup readiness without waiting for the next periodic heartbeat.

## [1.8.1] - 2026-12-02

- Check for updates in Setup on managed installs. Odicto downloads and verifies the new version while you work and applies it on the next normal start when automatic updates are enabled.
- The Windows managed installer uses managed Python to avoid Microsoft Store Python redirecting the install to another folder.

## [1.8.0] - 2026-11-29

- The Windows, macOS and Linux quick installers open Setup before starting dictation. Setup shows permission and microphone steps, speech model progress, and a practice field. Reopen Setup to pick up where you left off.
- The installer leaves sign-in startup up to you and preserves the existing choice during a repair. Odicto downloads the local speech model on first use and reuses cached weights.
- On Windows, small CPU Whisper models release their weights after ten idle minutes and reload during the next recording. The first dictation after a long pause can take longer.
- Use PyAV 18.1.1 on Python 3.11 and later to pick up an audio decoder crash fix.
- On macOS, fix a keyboard layout lookup that could crash when the dictation indicator was active, improve hotkey matching and focus handling, and print a PATH command when the shell cannot find `odicto`.

## [1.7.0] - 2026-11-22

- AI answers remembers the fastest reasoning choice. Blank or zero output tokens uses the provider limit. OpenRouter retries respect an explicit cap.
- Add editing instructions in Setup for F8 Polish. Use a selection or, in supported editors, the whole focused field. Odicto checks the target and text again before replacement.
- Batch dictation filters calibrated room noise and the start cue, and trims long quiet tails. Audio encoding uses less temporary memory on long recordings.
- Managed startup avoids launching a readiness checker before the new owner publishes its first heartbeat.

## [1.6.0] - 2026-11-16

### Added

- Install on macOS and Linux with one line. Open a terminal and paste one line: on a Mac `curl -fsSL https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash`, on Ubuntu, Debian or Linux Mint `wget -nv -O- https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash` (Ubuntu has `wget`, not `curl`). You need nothing installed first. It installs Odicto and what it needs, turns on start at sign-in, starts Odicto and opens Setup. It says "Odicto is ready." only when Odicto confirmed it. If a copy installed from a source checkout is on the computer, it starts nothing and links to the migration steps.

### Fixed

- macOS: when Odicto does not have Accessibility or Input Monitoring, it now asks macOS to show the permission prompt, opens the matching System Settings pane and says what to turn on. Before, a start at sign-in stopped without a word. When the microphone is turned off for Odicto, Odicto waits for it and says where to turn it on, and the installer does not say "ready".
- Updates on macOS and Linux no longer need `uv` on `PATH`. Odicto keeps its own copy of uv. Before, an update from a start at sign-in failed with "uv was not found".
- The `~/.local/bin/odicto` command works. Before, the link to the launcher failed.
- Linux: when the sound system names no default microphone, Odicto uses the `pulse` input, then `pipewire`, then `default`, then the first microphone.
- Linux in WSL: Odicto starts with WSLg (it uses the WSLg X server). WSL is for testing: the shortcuts work only while a Linux window has focus, and Odicto types only into Linux apps.
- When Odicto stops during startup, the installer and `odicto start` now show the reason that Odicto wrote to its log.

### Upgrade from 1.5.x on macOS or Linux

- A 1.5.x copy runs its own old update code, which needs `uv` on `PATH`, and its `odicto` command in `~/.local/bin` does not work. The easiest way to 1.6.0: paste the install line again. Or run the full command in a terminal: `~/.local/share/odicto/bin/odicto update` on Linux, `"$HOME/Library/Application Support/Odicto/bin/odicto" update` on a Mac. The next start after that (at sign-in, or the same command with `start`) repairs the launchers, and later updates need nothing.

## [1.5.1] - 2026-11-16

### Fixed

- Fewer lost words with a USB microphone on Windows. When a busy computer could not read the microphone in time, Windows dropped up to two seconds of audio, and the indicator said "Mic gap · check text". Odicto now gives microphones that use the Windows MME audio driver one second of buffer. In a test with a busy computer this lost no audio, and the end of a dictation is not cut.
- The first start no longer fails because Odicto waits for something. Before, Odicto stopped itself after 60 seconds when no microphone answered or the speech model was still downloading, and said that another copy may be running. Now it keeps running and says what it waits for, for example "Odicto is running, but it cannot hear a microphone. Connect one or choose one in Odicto Setup. Odicto tries again by itself." The start right after an update still checks that everything works, and goes back to the previous version when it does not.
- The installer downloads the speech model (about 75 MB), so the first dictation does not wait for it. If that download fails, the install continues and Odicto downloads the model at its first start.
- The Windows installer and Odicto Setup say "ready" only when Odicto confirmed it.
- Install and update no longer depend on the GitHub API, which refuses too many requests from one network. They read a small file that each release publishes, and use the API only when that file is missing.

### Changed

- Updates delete old versions. Odicto keeps the current version, the one before it (for a rollback), and a version that failed to install. It deletes the others after a start, in at most 15 seconds, so each update no longer leaves about 1 GB behind. The first cleanup happens at the second start after the update to 1.5.1.
- The install is smaller: Odicto now uses only the parts of Qt that it needs (about 440 MB less).

## [1.5.0] - 2026-11-07

### Added

- Install on Windows without a terminal. Download `Install-Odicto.cmd` from the release and double-click it. It installs Odicto, turns on start at sign-in, starts Odicto and opens Setup. If a copy installed from a source checkout is on the computer, it starts nothing and links to the migration steps. The file is not signed, so Windows asks once: click "More info", then "Run anyway".
- Two different Odicto installs can no longer run at the same time in one Windows or macOS/Linux session (for example a copy from a source folder and the installed copy). The second one stops before it hooks the keyboard, so letters are never typed twice. Copies older than 1.5.0 do not have this lock.
- The Windows install adds three Start Menu items: Odicto, Odicto Setup and Stop Odicto. A Start Menu item of the same name that runs another program (for example a source checkout's) stays as it is.

## [1.4.3] - 2026-11-04

### Changed

- Polish (F8) now replaces the selected text in place. No review window opens. Press Ctrl+Z to get the original back. Polish replaces the text only when the same window and the same selection are still there when the result arrives; otherwise your text stays as it was and the pill says "Selection changed - text kept". The pill says "Polished" when it is done.
- Live captions (F7) are easier to read: slightly larger, medium weight, the newest line at full strength and the older line stronger than before.

## [1.4.2] - 2026-11-04

### Fixed

- Polish (F8) works again with cloud models. It waited only 2 seconds, and a normal request takes 1 to 3 seconds, so it often showed "Polish unavailable". It now waits at least 10 seconds (longer for text over 600 characters) and never longer than the AI time limit. Esc still cancels it; a new polish can start when the cancelled request has ended.
- Polish on OpenRouter is faster. It now asks the model not to think first (the lowest effort the model allows), even when your AI answers use a high effort. In a test with Claude Haiku, one polish took 1.1 seconds instead of 3.0 seconds.

## [1.4.1] - 2026-11-04

### Changed

- `odicto update` shows a short list of steps and one result line, like an application update: "Odicto 1.4.1 is ready", with a link to what is new. The package and tool output goes to `update.log` in the data folder. If an update fails, it says that your current version still works and where the details are. You see this from the first update after 1.4.1, because an update runs the update code of the version you have.
- `odicto help` no longer ends with an "options" block for advanced flags, and it says where to change the indicator's look.

### Fixed

- The setup page shows the original Odicto logo again. 1.4.0 replaced it with a small leaf by mistake. The logo keeps its own green in every theme colour.

## [1.4.0] - 2026-11-04

### Added

- Setup has an **Appearance** page with a live preview of the pill. Choose its waveform (Reach or Stream, `HUD_WAVEFORM`), texture (Veins, or Plain: no veins and a faint grain, `HUD_TEXTURE`), edge (Light rim or Soft, `HUD_EDGE`) and shape (Leaf or Capsule, `HUD_SHAPE`).
- Pill size on Appearance: 1x, 1.3x or 1.5x (`HUD_SIZE`). The whole pill grows; its place on the screen stays.
- Theme colour on Appearance: Forest, Ocean, Plum, Ember, Graphite or any custom colour (`THEME_COLOR`). It colours the pill and the setup page. Brightness stays the same, so text stays readable. Warning and error colours do not change.

### Changed

- The pill is now a small leaf. A glowing stem shows the state, and five rows of pixels show your voice.
- The setup page has a new look: glass panels, a glowing stem that marks the selected item, and a warning mark that is a ring, not only a colour.

### Fixed

- When F7 live captions fail, the pill says "Captions off". Before any captions appear, the card above it says why and that your text still arrives. For a rejected Gemini key, the card names the service that still makes your text (Groq, OpenRouter or local Whisper). The old label, "Live off · Gemini key rejected", did not say that the text still arrives.

## [1.3.0] - 2026-11-04

### Added

- `odicto help` and `odicto --help` list every command with examples. `odicto help COMMAND` and `odicto COMMAND --help` show the help of one command, and never run it.

### Changed

- F7 live dictation returns its text as soon as the final arrives: about 0.5 s after the second tap, not 2.6 s.
- The F7 pill shows the live words on two larger lines. The words appear smoothly, the older line is dimmer, and a new line slides up.

### Fixed

- When Google rejects the Gemini API key, the F7 pill shows "Live off · Gemini key rejected" while you speak, and the stop does not send the audio to Gemini again with the same key.
- The "Transcribing" pill after an F7 stop no longer cuts off its label.
- A command with an unknown word, for example `odicto stop now`, is refused before anything runs.

## [1.2.6] - 2026-11-04

### Documentation

- The engineering notes state the one case where, with transcript logging off, an uncaught error's message still reaches the log: a main-thread exit with a text message. The app's only such message holds no user text.

## [1.2.5] - 2026-11-04

### Fixed

- With transcript logging off, a crash report in the log shows where it happened and the error type, not the error message.
- Gemini Live errors and OpenRouter empty-reply notices in the log no longer include provider text.
- Many log lines at once no longer wait long when another Odicto process holds the log lock.

## [1.2.4] - 2026-11-04

### Fixed

- Starts that overlap no longer lose log lines. Every process writes `dictation.log` under one lock, and the running app trims the log only while it holds that lock.
- A managed start that fails before the app loads now writes one line to `dictation.log`, so the launcher's pointer to the log has a record.
- When a cloud transcription fails and local fallback is off, the log keeps the HTTP status of the cause.
- With transcript logging off, Meta response lines in the log show only known status values and token counts, and AI errors keep their HTTP status.
- Only the running app writes the installed app's log; a test or helper process that inherits its settings no longer can.

## [1.2.3] - 2026-11-04

### Fixed

- The installed app keeps its log again. Started through admin mode, it wrote no `dictation.log` because its output went to a console nobody sees; it now always logs to the data folder, so startup problems and the verification report have a record.
- With transcript logging off, provider errors in the log name only the error type and HTTP status, so a provider that echoes your words cannot put them in the log.

## [1.2.2] - 2026-11-04

### Fixed

- The installed Windows app no longer stalls at startup. The startup lease waited on the launcher's pipe in a way that blocked other reads of standard input, so loading the audio libraries hung until the 60-second startup timeout and the app exited without a log.
- Private installation folders stay readable when an elevated helper writes into them. Migration and admin mode no longer fail with "access denied" on files the administrator step created.
- Setup and admin mode name an "access denied" error and the folder to check, instead of a generic failure or a false success.

## [1.2.1] - 2026-11-03

### Added

- Top-level `install-managed.ps1` and `install-managed.sh` entrypoints for the standard installed-app journey. Daily operation uses the same `odicto` command outside the development checkout.
- An explicit source-to-managed migration with a read-only check, opaque settings import, ownership checks, recoverable receipts and no automatic application launch.
- Managed Windows admin mode with stable task, launcher and data-root ownership across compatible release updates. Existing source admin/startup preferences can be carried through an owner-approved migration.

### Changed

- The README now focuses on installation, Setup and daily use. Source setup, manual dependencies and advanced configuration moved to `docs/development.md`.
- Migration guards protect against accidentally launching a retired source checkout alongside the installed application. Unknown files and startup entries remain preserved.

### Fixed

- Windows installation selects the first `uv` executable on PATH even when several are installed.
- Re-running the verified installer can repair an administrator-enabled installation during an update without importing helpers from the extracted checkout.
- Migration recognizes source processes launched through filesystem aliases or relative script paths.
- Migration/admin commands use the installed release's dependencies. Startup receipt recovery, legacy prompt checks and launcher ownership checks prevent incomplete or misleading transfers.
- The elevated task recognizes an existing owner before spawning a child. Closing a normal source debug session no longer falls through into a background restart.

## [1.2.0] - 2026-11-03

### Added

- Personal vocabulary on Speech for exact names, brands and technical terms. Gemini receives up to 100 terms; Groq and local Whisper receive whole spelling hints within a conservative UTF-8 budget. Polish also receives the preferred spellings.
- On-demand selection polish. Select text in an editor and press F8, or configure a different shortcut. Minimal editing instructions preserve meaning, emotion, voice, deliberate emphasis, language and paragraph breaks.
- A dedicated Polish page with the shared key recorder, keycap display and Disable control. Its searchable model picker supports an independent model choice or a custom model ID using the AI provider's saved key.
- A managed installer with bundled Python provisioning, hash-locked dependencies, checksum-verified releases, preserved settings, staged automatic updates and rollback. No Node or system Python is required.
- Fresh-install and update CI on native Windows and macOS ARM/Intel runners, plus Ubuntu and a separate Ubuntu 26.10 QEMU guest. Publication requires every platform job at the exact main commit.

### Changed

- Raw and live transcription no longer run an automatic polish call, including installations with the legacy `POLISH_DICTATION=true` setting. Polish runs only when explicitly requested.
- Selection polish leaves the original document untouched and shows the original and polished text in a review window with explicit Copy and Dismiss controls. Cancellation and failed requests never insert text. Terminal targets are skipped.
- Linux X11 hotkeys use a rootless server-grab backend. Unusable desktop sessions are rejected before claiming the instance lock.
- X11 grabs only the configured modifier combinations, leaving desktop window shortcuts available. Terminal text is sent through a private pipe; text that cannot be typed safely is offered for explicit copying before any input is sent.
- Managed startup confirms the exact child is ready before releasing its launch lease. Failed or uncertain starts cannot silently activate a broken update.

### Verification limits

- Window and copy-based selection checks cannot establish field identity in every editor. Real microphone, global-hook and editor journeys require device verification; automated and offline UI checks do not establish that acceptance.
- Wayland remains unsupported. Managed Windows admin mode is unavailable. Exact hosted macOS builds can lag Apple's latest patch; runner metadata is retained with each test result.

## [1.1.1] - 2026-10-14

### Fixed

- The hotkey answers at once again after Odicto sat idle while other apps used the memory. Windows had moved almost all of Odicto out of memory (14 MB of 94 MB stayed) and ran it on the slow cores, so the first tap waited seconds for the pill, the microphone dropped audio and speech-to-text took up to 7 s. The admin-mode logon task also started Odicto at below-normal priority. On Windows, Odicto now keeps 192 MB in memory, runs at above-normal priority with normal memory and disk priority, and opts out of power throttling. The log shows a `Responsiveness:` line at start.
- The raw chord no longer starts AI mode. A late keyboard hook could lose a Shift release, and Odicto then counted Shift as held. On Windows, Ctrl, Shift, Alt and Win now come from Windows' own key state.

## [1.1.0] - 2026-10-13

### Changed

- The dictation pill now looks like Odicto Mobile and the setup page. It uses the same graphite surface, pale jade accent and Instrument Sans font.
  - A status disc at the left end, the same as the phone's voice bubble: green with a microphone while listening (a soft halo grows with your voice), a turning jade arc while starting or working, pale jade with a check for Done, amber for Done with a notice, soft red with a cross for an error.
  - The waveform is jade and stronger in the middle. It rises fast with your voice and falls slowly; in a pause it shows a row of dots that breathe.
  - The AI and Live chips are jade.
- Smoother motion. A size change follows a smooth spring with no bounce, and a change in mid-move carries on from the current speed. The pill opens in about 0.38 s and closes in about 0.34 s (before: 0.64 s and 0.74 s). The disc pops a little when it changes. All animation runs on real time, so it looks the same when the computer is busy.
- A softer shadow that reads well on light windows.
- Lighter to draw: a pill that holds still draws its shadow once and reuses it, so each frame costs about 40 % less.

## [1.0.1] - 2026-10-12

### Fixed

- The installers (`install.ps1`, `install.sh`) no longer move a broken `.venv` aside while a program still runs from it. Before, they missed a program that was started through another spelling of the install folder: a Windows short path such as `C:\Users\RUNNER~1\...`, a symlinked folder, or a command relative to the folder, such as `.venv/bin/python main.py` (the macOS and Linux launchers start Odicto this way). Now the installer stops and shows the PID of that program.

## [1.0.0] - 2026-10-12

First versioned release.

### Added

- A new setup page in the design of the Odicto mobile app, made for the desktop:
  - A side rail with the Odicto logo, the version and a live "Running" card.
  - Home: what each shortcut does, and a summary of your setup.
  - One page each for Connections (all API keys), AI answers, Speech, Shortcuts, Prompt and System.
  - The save bar shows only when you change something. Its own font ships with Odicto, so the page makes no network request for fonts.
- A Start button on the setup page when Odicto is not running.
- The Odicto logo from the mobile app: the setup page, its tab icon, and `assets/odicto.ico`.
- `VERSION`, this changelog, `odicto.py version`, and GitHub Releases: a zip of the app and its SHA-256.
- Windows: Start Menu entries **Odicto**, **Odicto Setup** and **Stop Odicto**, with the Odicto icon. `install.ps1 -NoShortcuts` skips them.
- Admin mode (Windows) is a switch on the setup page, off by default. With it on, Odicto can type into windows that run as administrator. Windows asks for permission once when you change the switch, not at each start or stop.

### Changed

- Three launchers at the install root: `start_dictation`, `setup` and `stop_dictation` (`.bat` on Windows, `.sh` on macOS and Linux). A double-click on `start_dictation.bat` starts Odicto; it no longer restarts a running Odicto.
- The setup page server stops when you close the last setup tab, or after 30 minutes with no request. It no longer runs as long as Odicto runs. A second launch opens the setup page that is already open.
- Lighter at rest: Odicto commits about 480 MB less memory and runs about 15 fewer threads (numpy's math library now uses one thread). Speech recognition speed is the same.
- With a cloud speech engine, the backup Whisper model (loaded after a cloud failure) is released after 10 idle minutes. That frees about 700 MB. The next cloud failure loads it again in 1 to 5 seconds. Whisper as your main engine stays loaded.
- A standing HUD message (for example "Mic unavailable") no longer redraws 60 times a second. It looks the same.
- The tray icon is the Odicto logo.

### Removed

- The second, administrator start file. Use the admin mode switch on the setup page.
