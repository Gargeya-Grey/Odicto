# Install Odicto

Install Odicto, open Setup, and dictate your first sentence. You need an internet connection
for the first download and a microphone.

| Your computer | Install |
| --- | --- |
| [Windows 10 or 11](#windows) | Double-click one file. |
| [macOS](#macos) | Paste one command in Terminal. |
| [Ubuntu, Debian, or Linux Mint](#ubuntu-or-debian) | Paste one command in a terminal. Use an X11 session. |

If you run Odicto from a source folder, quit it and turn off its sign-in entry first. Use the
[source migration guide](../README.md#moving-from-a-source-checkout) to keep your settings.

## Windows

1. Download [Install-Odicto.cmd](https://github.com/Gargeya-Grey/Odicto/releases/latest/download/Install-Odicto.cmd).
   If the browser asks, choose **Keep**.
2. Open the downloaded file. If Windows shows **Windows protected your PC**, select **More info**.
   If you trust the download and Windows offers **Run anyway**, select it.
3. Wait for **Odicto Setup** to open in your browser. Open **Odicto Setup** from the Start Menu
   if you need to resume.

Continue with [Your first dictation](#your-first-dictation).

## macOS

1. Press **Command + Space**, type `Terminal`, and press **Return**.
2. Paste this command and press **Return**.

   ```bash
   curl -fsSL https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash
   ```

3. Wait for **Odicto Setup** to open in your browser. Keep the command the installer prints
   under **To reopen Setup**.

Continue with [Your first dictation](#your-first-dictation).

## Ubuntu or Debian

Odicto needs an **X11** session. If your login screen offers **Xorg**, select it before you install.
If it offers only Wayland, this installer cannot run Odicto on your current desktop.

1. Press **Ctrl + Alt + T** to open a terminal.
2. Paste this command and press **Enter**.

   ```bash
   wget -nv -O- https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash
   ```

3. If prompted, enter your password to install missing system packages.
4. Wait for **Odicto Setup** to open in your browser. Keep the command the installer prints
   under **To reopen Setup**.

Continue with [Your first dictation](#your-first-dictation).

For the installation command from a release ZIP, see
[Any platform, from a terminal](../README.md#any-platform-from-a-terminal).

## Your first dictation

1. On **Home** in Setup, follow the permission steps that appear. On macOS, grant
   Accessibility, Input Monitoring, and Microphone access when requested. If macOS asks
   you to quit and reopen Terminal, close all Setup tabs first. Run the printed Setup command
   in the new Terminal window.
2. Select **Start Odicto**. Odicto uses your default microphone. Local dictation may download
   a speech model on first start. This model works offline once it is ready.
3. When **Try dictation** appears, click the field, press the shown shortcut, speak, and
   press it again. Your words should appear in the field.

To start Odicto at sign-in, run `odicto autostart` after your test. If `odicto` is missing
from your terminal's PATH, use the installed command path in the table below and replace
`setup` with `autostart`.

## If something does not work

Reopen Setup to see the current step. Use the command the installer printed for a custom
install location.

| System | How to reopen Setup |
| --- | --- |
| Windows | Open **Odicto Setup** from the Start Menu. If it is missing, use the PowerShell command the installer printed. |
| macOS | `"$HOME/Library/Application Support/Odicto/bin/odicto" setup` |
| Linux | `~/.local/share/odicto/bin/odicto setup` |

| What you see | What to do |
| --- | --- |
| Windows blocks the file and offers no **Run anyway**. | Your device policy may block this installer. |
| The installer says another copy is present. | Follow [Moving from a source checkout](../README.md#moving-from-a-source-checkout). |
| Setup does not open in the browser. | Enter the address printed by the installer in your browser. |
| Setup waits for a microphone. | Check the microphone permission and connect a microphone. Choose a different device under **Speech** if needed. |
| Setup waits for the speech model. | Connect to the internet and keep Odicto open while it downloads the model. |
| The installer stops before Odicto is installed. | Check the error it reports. Fix that issue and run the installer again. |

If you still need help, [open an issue](https://github.com/Gargeya-Grey/Odicto/issues/new). Include
your operating system version and the error message. Keep API keys private.

## Updates

The Start Menu item **Odicto** and the command `odicto start` check for updates,
at most once every eight hours. Setup always uses the currently installed version. See
[Updates and settings](../README.md#updates-and-settings).
