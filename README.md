<p align="center">
  <img src="https://img.shields.io/badge/Windows-voice%20typing-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows voice typing" />
  <img src="https://img.shields.io/badge/macOS-native%20CI-41CD52?style=for-the-badge&logo=apple&logoColor=white" alt="macOS native CI" />
  <img src="https://img.shields.io/badge/Linux-X11%20CI-41CD52?style=for-the-badge&logo=linux&logoColor=white" alt="Linux X11 native CI" />
</p>

<h1 align="center">Odicto</h1>

<p align="center"><b>Tap a hotkey. Speak. Tap again. Your words appear at the cursor.</b></p>

<p align="center"><a href="https://github.com/Gargeya-Grey/Odicto/releases/latest/download/Install-Odicto.cmd"><b>Download for Windows</b></a> · free · no account · <a href="#windows-no-terminal">how to install</a></p>

Odicto is free, open-source voice typing for Windows, macOS and Linux X11. It runs
quietly in the background and works with the editor, browser or chat app you are
already using. Local Whisper is the default; cloud speech and AI features are optional.

## Install

New to this? The [step-by-step install guide](docs/install.md) covers Windows, macOS and
Linux from the download to your first dictation, with a list of fixes for common problems.

### Windows, no terminal

Do you already use Odicto from a source folder (a copy you set up with Git)? Then quit it first
(right-click its icon near the clock, **Quit Odicto**) and turn off its start at sign-in: its Startup shortcut, and the `Odicto` task in Task
Scheduler if you used Admin mode. A source copy
older than 1.5.0 does not check for other copies, so never run it beside the new copy. An Odicto
that this installer or `install-managed.ps1` installed in its default folder is not a second
copy: the installer updates it. If you gave `install-managed.ps1` your own folder (`-HomePath`),
update that copy with its `odicto update` instead, and do not run this installer.

1. Download [Install-Odicto.cmd](https://github.com/Gargeya-Grey/Odicto/releases/latest/download/Install-Odicto.cmd).
   Your browser can ask if you want to keep the file. Choose **Keep**.
2. Double-click the file.
3. Windows can show a blue box, "Windows protected your PC". Click **More info**, then **Run anyway**.
   Windows shows this box for apps from a publisher that has not bought a code-signing certificate.
   Odicto is free and has no certificate yet. Its code is public in this repository.
4. Wait for the installer to open **Odicto Setup** in your browser.
5. In Setup, follow any permission prompts and select **Start Odicto**. When **Try dictation**
   appears, dictate a sentence.

If the installer finds a copy from a source folder, it installs the new copy and asks you to
move your settings before you open Setup. Follow
[Moving from a source checkout](#moving-from-a-source-checkout). The installer finds that copy by
its Start Menu and Startup shortcuts only. If you made it without shortcuts, stop it before you run
the installer. If you run the installer again on a computer that has the new copy, it repairs that
copy and keeps your start-at-sign-in choice.

Open **Odicto Setup** from the Start Menu to resume. The Start Menu also has **Odicto** and
**Stop Odicto**. Open **Odicto** from the Start Menu to start with update checks. If you enable start at sign-in, you can
turn it off in Task Manager under **Startup apps** ("Odicto managed").

If Odicto says **Another copy of Odicto is running**, a different Odicto is already on, usually
a copy that you installed from a source folder. Odicto does not start a second copy, because
two copies would type every letter twice. Right-click the Odicto icon near the clock and choose
**Quit Odicto**. Then start the new copy: press **Windows key + R**, type
`%LOCALAPPDATA%\Odicto\bin\odicto.cmd start` and press **Enter**. The Start Menu item **Odicto** can still
belong to the source copy. To move the source copy's settings into the new copy, stop the new
copy too (the same box, `%LOCALAPPDATA%\Odicto\bin\odicto.cmd stop`) and close every Setup page,
then follow [Moving from a source checkout](#moving-from-a-source-checkout). A source copy older
than 1.5.0 does not do this check, so never run it beside the new copy.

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
ask for your password to install missing system packages. Follow the steps on the **Home** page
in Setup. From then on Odicto is an app: press **Command + Space** and type `Odicto` on a Mac, or
choose it in the applications menu on Linux.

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

```text
odicto setup
```

This opens the settings UI in your browser and starts its local web server.
The usual address is **http://127.0.0.1:8765**. If that port is occupied, Odicto
opens and prints the selected address. No separate server command is needed.

On **Home**, follow the permission prompts and select **Start Odicto**. Local Whisper works
without an API key. For local dictation, Odicto downloads the selected model on first start
if it is missing.
Change the microphone, vocabulary, Polish settings or hotkeys as needed. Add a provider key
for the cloud features you choose. If you speak more than one language, list them on **Speech**
under **Languages** (for example "English, Hindi"), so Odicto has less to guess.

To have Odicto ready after every restart of your computer, turn on **Start Odicto when I sign in**
on **Home**.

Closing Setup shuts down its web server. Dictation is a separate background app.

**Subtitles** in Setup turns a recording into timed text. Drop an audio or video file (up to 2 hours),
pick where it is transcribed (a speech model on this computer, or Groq, Gemini or OpenRouter with your
saved key), and download SRT, VTT or plain text. The page says where the audio goes before anything is
sent, asks once per cloud provider, and never changes engine without asking. Local speech models can be
downloaded and deleted on the Speech page. Keep the Setup tab open until a file finishes.

## Start and dictate

Open **Odicto** as you open any other app, or run:

```text
odicto start
```

Click a text field, tap **Ctrl+\`**, speak, then tap the same chord again. Odicto
shows its status in the small bottom-center indicator and inserts the transcript.
There is no separate activation command. You can change the shortcuts in Setup.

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

In **AI**, leave **Longest answer** blank or enter **0** to use
the provider's limit. Reasoning effort controls how much the model thinks.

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
| `odicto autostart` | Start Odicto when you sign in, like the switch on **Home** |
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
in Task Scheduler before retiring it, then turn on **Start Odicto when I sign in** on
**Home** if you want it.

If the check reports a legacy custom prompt-file reference, save the prompt in
the source Setup first. This normalizes it to `prompt.txt` before migration.

On macOS/Linux, retire the source installation's existing login-startup entry
before migrating. The check reports it when present. Afterward, turn on **Start Odicto
when I sign in** on **Home**.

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
