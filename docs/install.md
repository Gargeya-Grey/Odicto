# Install Odicto

Install Odicto, open Setup, and dictate your first sentence. You need a microphone, about 2 GB of
free disk space, and an internet connection for the first download.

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

3. Wait for **Odicto Setup** to open in your browser. Odicto is now an app on your Mac. To open it
   later, press **Command + Space**, type `Odicto`, and press **Return**.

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
4. Wait for **Odicto Setup** to open in your browser. **Odicto**, **Odicto Setup** and
   **Stop Odicto** are now in your applications menu.

Continue with [Your first dictation](#your-first-dictation).

For the installation command from a release ZIP, see
[Any platform, from a terminal](../README.md#any-platform-from-a-terminal).

## Your first dictation

1. Setup opens on **Home**. Press **Get started** and answer two questions: which languages you speak, and where
   Odicto listens. **Best for you** marks the answer that fits your languages. On your computer, Odicto downloads
   what it needs once and then works without internet. For Google Gemini or Groq you need a free account, and
   Setup leads you through it.
2. On a Mac, Home now asks for permissions. Turn on the switch for **Odicto** under Accessibility, then under
   Input Monitoring, and allow the microphone. If macOS asks, choose **Quit & Reopen**. Odicto then opens
   again by itself.
3. Home shows which keys to press on a picture of the keyboard. Click the field below it, press the keys, say a
   sentence, and press them again. Your words appear in the field. From now on that works in every app: click where
   you want to write first.

To have Odicto ready whenever you turn on your computer, press **Start Odicto with my computer**, which appears after your
first sentence. The switch for it is in Setup under **Settings**, **System**.

## If something does not work

Reopen Setup to see the current step. If you chose another folder for the install, use the command
that the installer printed.

| System | How to reopen Setup |
| --- | --- |
| Windows | Open **Odicto Setup** from the Start Menu. If it is missing, use the PowerShell command the installer printed. |
| macOS | Press **Command + Space**, type `Odicto`, and press **Return**. When Odicto already runs, this opens Setup. |
| Linux | Open **Odicto Setup** in your applications menu. |

| What you see | What to do |
| --- | --- |
| Windows blocks the file and offers no **Run anyway**. | Your device policy may block this installer. |
| The installer says another copy is present. | Follow [Moving from a source checkout](../README.md#moving-from-a-source-checkout). |
| Setup does not open in the browser. | Enter the address printed by the installer in your browser. |
| Home says "Odicto finds no microphone." | Connect a microphone, and allow it when your computer asks. Press **Choose a microphone** to use another one. |
| Home says "Odicto learns to listen." | Odicto downloads what it needs, once. Stay connected to the internet until the title changes. |
| Home says "These keys do not work." or "Choose your keys." | Another app uses these keys, or your keyboard does not have them. Press the button below the title and choose others. |
| Your words are wrong, or in the wrong language. | On **Home**, press the word after "I speak" and choose every language that you use. The word after "Listen" changes what listens. |
| The installer stops before Odicto is installed. | Check the error it reports. Fix that issue and run the installer again. |

If you still need help, [open an issue](https://github.com/Gargeya-Grey/Odicto/issues/new). Include
your operating system version and the error message. Keep API keys private.

## Updates

Odicto looks for a new version by itself. To install one, choose **Install update** in the
menu of the Odicto icon, or **Install ... and restart** in Setup. See
[Updates and settings](../README.md#updates-and-settings).
