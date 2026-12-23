<h1 align="center">Odicto</h1>

<p align="center"><b>Press two keys. Speak. Press them again. Your words are written where your cursor is.</b></p>

<p align="center"><a href="https://github.com/Gargeya-Grey/Odicto/releases/latest/download/Install-Odicto.cmd"><b>Download for Windows</b></a> · <a href="#macos-and-linux-one-line"><b>Mac and Linux</b></a> · free · no account · <a href="#windows-no-terminal">how to install</a></p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/home-dark.webp">
    <img src="docs/images/home-light.webp" width="720" alt="The Home page of Odicto. It says: Press Ctrl and backtick and speak. The two keys are lit on a drawn keyboard." />
  </picture>
</p>

Odicto writes what you say, in the app you are already using: an email, a chat, a document, a search box.
It is free, and its code is open. Your voice can stay on your computer, or you can use a free account at
Google Gemini or Groq. You choose when you open Odicto for the first time.

## Install

New to this? The [step-by-step install guide](docs/install.md) covers Windows, macOS and
Linux from the download to your first dictation, with a list of fixes for common problems.

### Windows, no terminal

1. Download [Install-Odicto.cmd](https://github.com/Gargeya-Grey/Odicto/releases/latest/download/Install-Odicto.cmd).
   Your browser can ask if you want to keep the file. Choose **Keep**.
2. Double-click the file.
3. Windows can show a blue box, "Windows protected your PC". Click **More info**, then **Run anyway**.
   Windows shows this box for apps from a publisher that has not bought a code-signing certificate.
   Odicto is free and has no certificate yet. Its code is public in this repository.
4. Wait until **Odicto Setup** opens in your browser. Press **Get started** and answer two questions: which
   languages you speak, and where Odicto listens.
5. Odicto starts, and the page shows which keys to press. Click the field there, press the keys, say a sentence,
   and press them again.

Later, open **Odicto** from the Start Menu like any other app. **Odicto Setup** and **Stop Odicto** are there too.
To have Odicto ready whenever you turn on your computer, press **Start Odicto with my computer**, which appears after
your first sentence. You can turn that off again in Setup, or in Task Manager under **Startup apps** ("Odicto managed").

Did something go wrong? Open the installer again. It repairs Odicto and keeps your settings.

#### If you already use Odicto from a source folder

This is only for a copy that you set up with Git. Quit it first (right-click its icon near the clock, **Quit
Odicto**) and turn off its start at sign-in: its Startup shortcut, and the `Odicto` task in Task
Scheduler if you used Admin mode. A source copy
older than 1.5.0 does not check for other copies, so never run it beside the new copy. An Odicto
that this installer or `install-managed.ps1` installed in its default folder is not a second
copy: the installer updates it. If you gave `install-managed.ps1` your own folder (`-HomePath`),
update that copy with its `odicto update` instead, and do not run this installer.

If the installer finds a copy from a source folder, it installs the new copy and asks you to
move your settings before you open Setup. Follow
[Moving from a source checkout](#moving-from-a-source-checkout). The installer finds that copy by
its Start Menu and Startup shortcuts only. If you made it without shortcuts, stop it before you run
the installer.

If Odicto says **Another copy of Odicto is running**, a different Odicto is already on, usually
a copy that you installed from a source folder. Odicto does not start a second copy, because
two copies would type every letter twice. Right-click the Odicto icon near the clock and choose
**Quit Odicto**. Then start the new copy: press **Windows key + R**, type
`%LOCALAPPDATA%\Odicto\bin\odicto.cmd start` and press **Enter**. The Start Menu item **Odicto** can still
belong to the source copy. To move the source copy's settings into the new copy, stop the new
copy too (the same box, `%LOCALAPPDATA%\Odicto\bin\odicto.cmd stop`) and close every Setup page,
then follow [Moving from a source checkout](#moving-from-a-source-checkout).

### macOS and Linux, one line

On a Mac, open Terminal: press **Command + Space**, type `Terminal` and press **Return**. Paste this
line and press **Return**:

```bash
curl -fsSL https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash
```

On Ubuntu, Debian or Linux Mint, press **Ctrl + Alt + T** to open a terminal. Paste this line and press
**Enter** (it uses `wget`, because Ubuntu has no `curl` until the installer adds it):

```bash
wget -nv -O- https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash
```

The installer takes a few minutes and opens Setup in your browser. On Ubuntu or Debian it can
ask for your password to install missing system packages. In Setup, press **Get started** and answer two
questions. A Mac then asks for its permissions, and Setup shows you where to turn them on. From then on Odicto
is an app: press **Command + Space** and type `Odicto` on a Mac, or choose it in the applications menu on Linux.

Linux needs an X11 (Xorg) session. Ubuntu 25.10 and newer have no Xorg session, so Odicto does not run
on them yet. If a copy of Odicto that you installed from a source folder is on the computer, the
installer installs the new copy and asks you to move your settings before opening Setup.
Follow [Moving from a source checkout](#moving-from-a-source-checkout). The installer finds that copy by
its start-at-login entry and by a running process. If you run the line again on a computer that has the
new copy, it repairs that copy and keeps your start-at-login choice.

### Any platform, from a terminal

Download `Odicto-v<version>.zip` from the [latest release](https://github.com/Gargeya-Grey/Odicto/releases/latest),
extract it, and open a terminal in the extracted `Odicto` folder.

**Windows PowerShell**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-managed.ps1
```

**macOS / Ubuntu / Debian**

```bash
bash install-managed.sh
```

Follow the [install guide](docs/install.md) for Setup and the first dictation.

The installer supplies Python, verifies the release and installs the `odicto`
command. You do not need Git, Node, npm or a preinstalled Python. It does not start
dictation. If the command is not on PATH, use the full command path printed by the
installer. Existing unrelated commands are preserved.

The application is installed in your user account, outside the extracted folder
and outside any development checkout. Updates retain the same command and settings.

## Setup

Open **Odicto Setup** in the Start Menu or the applications menu. On a Mac, open **Odicto** while it runs. From
a terminal, run `odicto setup`. Setup opens in your browser. It runs on your own computer, at
**http://127.0.0.1:8765** or the next free port, and ends when you close its tab. Odicto itself goes on.

- **Home** says whether Odicto runs, which keys to press, and what to do when something is missing. Below that stand a
  few sentences: your keys, your languages, where Odicto listens, whether an AI helps, the start with your computer, and
  the colour. Press a word to change it.
- **Subtitles** turns a recording into words. Drop an audio or video file (up to 2 hours), correct what you want, and
  save it as subtitles (SRT, VTT) or as text. The page says where the audio goes before anything is sent, asks once
  for each online service, and never changes the engine without asking. Keep the tab open until a file is done.
- **Settings** holds the rest, such as the microphone, every shortcut, the AI and the look of the small leaf that
  shows when Odicto listens.

Dictation on your own computer needs no account. Odicto downloads what it needs for that once. For Google Gemini or
Groq you need a free account, and Setup leads you through it step by step.
If you speak more than one language, list them all, so Odicto has less to guess.

## Start and dictate

Open **Odicto** as you open any other app, or run `odicto start` in a terminal.

Click where you want to write, press **Ctrl+\`**, speak, and press the same keys again. The small leaf at the bottom
of the screen shows that Odicto listens, and then your words appear. Many keyboards outside the US have no
**\`** key. Setup's Home page then offers other keys, and you can choose your own at any time.

| Action | Default shortcut |
| --- | --- |
| Dictate | Tap **Ctrl+\`**, speak, tap again |
| Ask AI for a fresh reply | Tap **Ctrl+Shift+\`**, speak, tap again |
| Live dictation | Tap **F7** to start and again to finish |
| Polish text | Press **F8** on a selection or in a supported text field |
| Continue AI memory | Hold **F6** while using the AI or dictation chord |
| Clear AI memory | **F5** |
| Cancel processing | **Esc** |

On the **Polish** page, choose a model, set the shortcut, and optionally describe
how you want your text edited. Press **F8** to replace the selection. In supported
editable fields, place the caret without selecting text to polish the whole field.
Raw and live dictation keep their original wording until you explicitly request Polish.

On **AI**, **More choices** holds what few people need. Leave **Longest answer** blank or enter **0** to use
the limit of the service. Reasoning effort controls how much the model thinks.

To change the speech engine without opening Setup, click the Odicto icon near the clock (on a
Mac, in the menu bar) and open **Speech engine**. It lists the engines that can run now: each cloud
service with a saved key, and each speech model on this computer. The next dictation uses your choice.

If Odicto ever stops by itself, it starts again, and **Home** in Setup says when that was. After three
times in an hour it stays off until you start it.

Add names, brands and technical terms to your personal vocabulary on **Speech**
to supply spelling hints to transcription and Polish.

On **Appearance**, choose how the indicator looks: how it shows your voice (water,
fire, silk, ripples or bars), its shape (one of six), texture, edge and size (1x, 1.3x
or 1.5x), and its theme colour (five presets or your own colour, which also colours
Setup). A live preview shows each choice. The indicator changes when Save restarts Odicto.

## Everyday commands

| Command | What it does |
| --- | --- |
| `odicto setup` | Open settings / localhost UI |
| `odicto open` | What the icon does: start dictation, or open Setup when Odicto already runs |
| `odicto start` | Start background dictation |
| `odicto stop` | Stop dictation |
| `odicto restart` | Stop, then start again (it does not check for updates) |
| `odicto config` | Show the main settings and where each value came from (keys show only as `<set>`) |
| `odicto version` | Show the Odicto version |
| `odicto run status` | Show the application's runtime status |
| `odicto status` | Show the installed and previous release records |
| `odicto help` | List every command. `odicto help stop` or `odicto stop --help` shows one command. Help never runs the command. |
| `odicto update` | Check for and activate a ready update when the app is inactive |
| `odicto rollback` | Restore the previous compatible ready version |
| `odicto autostart` | Start Odicto when you sign in, like the switch on Setup's **System** page |
| `odicto remove-autostart` | Stop starting Odicto when you sign in |

## Updates and settings

Odicto looks for a new version by itself, at most once every eight hours, and downloads it
in the background. Offline checks keep the installed version available.

To install a waiting version, choose **Install update** in the menu of the Odicto icon, or the
**Install ... and restart** button on Setup's Home or Updates view. Odicto closes, installs it
and starts again. The next start of Odicto installs it too. If the new version does not start,
the installed one keeps working and Setup says so.

Settings, provider keys and your private prompt live in a stable data directory,
separate from versioned application files. Updates preserve them. Use
`odicto auto-updates off` or `odicto auto-updates on` to control automatic checks.

See the [managed installation reference](tools/distribution/README.md) for paths,
update controls and recovery details.

## Moving from a source checkout

Install the managed application using the command above. Then inspect the migration:

```powershell
odicto migrate --source "W:\AI-Projects\Odicto" --check
```

Replace that example path with the source checkout you currently use. The checkout
must be updated to a version that includes migration guards. Quit its running
Odicto instance and close its Setup page before applying the migration:

```powershell
odicto migrate --source "W:\AI-Projects\Odicto"
```

Migration preserves the source settings and imports the known configuration files
without displaying keys. A configured destination or unknown startup entry blocks
the operation instead of being overwritten. Windows admin/startup changes may
require an owner-approved UAC prompt.

An older or unrecognized Windows login task blocks migration. Inspect its action
in Task Scheduler before retiring it, then turn on **Start Odicto when I sign in** on Setup's
**System** page if you want it.

If the check reports a legacy custom prompt-file reference, save the prompt in
the source Setup first. This normalizes it to `prompt.txt` before migration.

On macOS/Linux, retire the source installation's existing login-startup entry
before migrating. The check reports it when present. Afterward, turn on **Start Odicto
when I sign in** on Setup's **System** page.

Keep the recovery path printed by migration. After an interruption, run the same
migration command again to resume the recorded transaction.

After migration, use the same `odicto setup`, `odicto start` and `odicto update`
commands as a new installation. Keep the source checkout for development. Run one
installation at a time.

The old checkout's supported launch commands now forward to the installed app.
You can edit code and run tests there. A deliberate source runtime needs a separate
unmigrated checkout, after stopping the installed app.

## Supported platforms

| Platform | Requirements and verification |
| --- | --- |
| Windows | A working microphone. Enable Admin mode in Setup if you dictate into elevated windows. |
| macOS | Turn on the switch for **Odicto** under Accessibility and Input Monitoring when Setup asks. Whisper runs on CPU. Native CI covers macOS 15 ARM on every release, plus macOS 26 ARM/Intel nightly. |
| Linux | Use a desktop X11 session as your normal user. Ubuntu/Debian native dependencies are handled by the installer; other distributions receive prerequisite instructions. Native CI covers Ubuntu 26.04 on every release, plus a real Ubuntu 26.10 QEMU guest nightly. |

Wayland is unsupported. Native CI checks installation, local speech decoding, Qt,
Setup HTTP, automated behavior and updates/rollback. It does not establish physical
microphone, permission-grant or genuine-editor acceptance on macOS/Linux, or testing
on every vendor-latest patch.

Changing Windows Admin mode preserves your login-startup setting and leaves
dictation stopped. Run `odicto start` after the change. You can also use
`odicto admin on` or `odicto admin off` from a terminal; Windows requests approval
when required.

Terminal detection is best-effort. Odicto types into recognized terminals rather
than assuming a paste shortcut. Multi-line shell text can execute commands. Linux
terminal text outside printable ASCII is offered in a Copy/Dismiss card before any
input is sent; normal browser/editor clipboard insertion preserves Unicode.

## Privacy

Odicto has no telemetry. Local Whisper runs on your computer; its weights download
from Hugging Face. Cloud speech and AI requests go to the providers you select. When a cloud speech
service fails or is slow, Odicto sends the recording to another cloud service whose key you saved.
Keys stay in your local settings. Raw dictation does not require a cloud key.
Subtitles on this computer keep the recording and its text on your computer. With a cloud engine, only
the audio track is sent, to the provider you chose. Odicto deletes its temporary copy when the job ends.

## Development

The repository holds application code in `app/`, UI assets in `assets/`, tests in
`tests/`, OS helpers in `scripts/`, distribution tooling in `tools/distribution/`,
and documentation in `docs/`. Daily use goes through the installed `odicto` command.

- [Step-by-step install guide](docs/install.md)
- [Development and advanced configuration](docs/development.md)
- [Architecture and invariants](docs/architecture.md)
- [Engineering notes](docs/engineering-notes.md)
- [Agent setup and safety rules](AGENTS.md)
- [Changelog](CHANGELOG.md)

## License

Odicto is licensed under [Apache-2.0](LICENSE). Preserve the [LICENSE](LICENSE) and
[NOTICE](NOTICE) when distributing copies or derivative work. See the license for
the complete terms.
