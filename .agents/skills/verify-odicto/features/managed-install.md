# Managed installation and updates

Run bootstrap only on a fresh disposable machine or an explicitly designated new
managed home. It installs without starting dictation. Inspect the current source
and managed ownership state before migration; a source checkout may have been
retired and must not be assumed to be the active runtime.
Use migration apply, UAC, `odicto setup` and `odicto start` only with the owner's
hands on their computer. A read-only migration check may be run by the agent.

## Source-to-managed journey

1. Update the source checkout to a version with migration guards. Install through
   root `install-managed.ps1` / `install-managed.sh` into the intended managed home.
2. Run `odicto migrate --source SOURCE --check`. Keep the report free of configuration
   values. Source configuration files are opaque; never inspect API keys or prompt text.
3. The owner quits the source app and closes source Setup, then runs the same
   migration command without `--check`. Unknown startup ownership, configured
   destination conflicts and live leases must block without overwriting them.
4. Verify the reciprocal source/destination receipts and the preserved configuration
   fingerprints. Retained startup/task recovery evidence lives under the managed home.
5. The owner runs the installed `odicto setup` / `odicto start`. Confirm the health
   file names the active managed code root, and one managed owner holds the stable
   data-root lock. Run read-only doctor with active release `-Root` and stable
   `-DataRoot`; run `log_report.py --root` against that data directory.
6. Drive raw dictation and F8 Polish with the owner's hands. Require the owner to
   confirm the text/result card, not just a healthy PID or green synthetic test.

## Startup with an update check due

Use a disposable managed install. Start with a slow or offline network and record
the time from invoking the normal launcher to the first successful raw dictation.
Use the same microphone, provider, and model between runs. The installed version
should start while the automatic update check runs separately. Verify that a
ready update is still applied at a later start and that a failed new runtime
leaves the previous release active.

## Updates in Setup

1. On a disposable managed install with a newer stable release available, open
   Setup, select **Updates**, and select **Check for updates**.
2. The button reads **Install X and restart**, and Home shows "Odicto X is ready." once
   the release is downloaded. Select it. The page shows each step, Setup closes, and the
   page comes back by itself on the new version with the same settings. No second browser
   tab opens and no console window appears.
3. With a release that cannot start, the installed version keeps running, Updates says so
   once and names the log, then offers **Try again**.
4. A source checkout hides the Updates entry. With automatic updates off, **Install X and
   restart** still installs.
5. Leave Odicto running while a newer release is published: within a few hours its icon
   menu shows **Install update X**, and selecting it restarts Odicto on the new version.

A look without an install: serve Setup with `ODICTO_MANAGED_HOME` set to a stand-in home
whose `launcher.py` only answers `check`, with a `pending.json` and its release's
`.odicto-ready.json`. Press no button there.

## Private-directory permissions (Windows)

Elevated writes (admin receipts, launch results, the admin marker, PID, health, logs and
migration backups) are owned by Administrators. The same account reads them only through
an explicit grant on the directory. Prove it with the isolated tests:
`python -m unittest tests.test_managed_distribution.TestPrivateDirectoryPolicy tests.test_managed_distribution.TestWindowsPrivateDirectoryAcl`.
On an owner's managed home, a read-only check is allowed; it changes nothing:

```powershell
$managed = Join-Path $env:LOCALAPPDATA 'Odicto'
foreach ($p in @($managed, (Join-Path $managed 'data'), (Join-Path $managed 'releases'))) {
    [IO.Directory]::GetAccessControl($p, 'Access').GetSecurityDescriptorSddlForm('Access') }
```

Expect each protected `D:P` list to hold `(A;OICI;FA;;;<account SID>)` beside SY, BA and OW,
and no WD, AU or BU entry. A file an elevated process wrote shows an inherited
`(A;ID;FA;;;<account SID>)`. Do not use `$HOME` or `$home` as a variable name; PowerShell
reserves it. The tests make no Administrators-owned file. Only an owner-run elevated
action (UAC) proves a real elevated write is readable afterwards.

Admin mode must use a stable, owned elevation task and the same managed launch
reservation/readiness protocol as ordinary startup. Login startup uses one owned
entry. Synthetic adapters and PowerShell parsing cannot establish real UAC,
privileged task launch or elevated-window dictation acceptance.

CI drives `tools/ci_platform_smoke.py` from a committed ZIP. It runs the source
installer twice, checks preservation of fixture settings, imports native libraries,
renders Qt, opens Setup HTTP without opening a browser, and runs the full test gate.
`tools/ci_managed_smoke.py` stages two real virtual environments in final directories,
activates them, holds the actual instance and Setup lock protocols to prove deferral,
rolls back, and checks exact fixture settings bytes. Its future-version ZIP is a
VERSION-only fixture, not a second published release. In the same two releases
`tools/ci_install_restart_check.py` then runs the real commands, Setup and the crash watcher:
Restart, Install and restart, a crash, a stop. The dictation is a stand-in without shortcuts
and microphone.

Evidence is uploaded per OS as `platform.json`, installer/test logs and
`managed-update.json`. Linux additionally drives real key events against an isolated
Xvfb editor with `tools/x11_integration_check.py`. The Ubuntu VM records its actual
kernel and OS release. Publication requires all five jobs at the exact main commit. The release workflow
uses the test results from that commit. On Mac, managed smoke also checks the
installed launcher through a symlink and a path with spaces.

These checks do not grant macOS permissions, record physical microphone audio,
establish Wayland support, or replace an owner-confirmed real dictation journey.

## Double-click installer and Start Menu (Windows)

`tests/test_easy_install.py` runs the built `Install-Odicto.cmd` with a fake bootstrap
and a fake `odicto.cmd`. The installer calls `setup` once. The fixture checks the exits
and the resume instructions, including when Start Menu shortcuts are missing or point
elsewhere. The fixture writes real shortcuts only in a temporary Programs folder.

### Owner checklist: a fresh Windows user

Use a new local Windows account or a Windows Sandbox with a working microphone.
Use an account separate from the one used for everyday dictation.

1. Open the README's **Download for Windows** link. Open the downloaded file. If
   SmartScreen offers **Run anyway**, use it only for the official download you chose.
2. Expect two steps and the installed message. Confirm that Setup opens in the browser
   and Task Manager has no new Odicto startup entry. At this point no Odicto icon
   should appear next to the clock.
3. Close Setup. Open **Odicto Setup** from the Start Menu. Confirm that the same first page appears
   ("Talk instead of typing."). Press **Get started**, choose the languages, then **On this computer**
   and the button below it. Expect "Odicto learns to listen." during the first model download. If the
   microphone is unavailable, expect "Odicto finds no microphone." in Setup.
4. When Home shows the two keys, dictate into its field and in Notepad. Expect the HUD
   during capture and your words at the cursor.
5. Use **Stop Odicto** from the Start Menu. The icon goes away. Open **Odicto Setup**
   and select **Start Odicto** again. Confirm that the cached model is used.
6. After the first sentence press **Start Odicto with my computer** on Home, sign out, and sign in. Expect no
   black window, one Odicto owner and working dictation. Turn Odicto off in Task Manager under
   Startup apps and reload Home. Expect "Start Odicto only when I open it" there, and the switch on System off.
7. Open `Install-Odicto.cmd` again. Expect it to open Setup. Confirm that settings and
   the sign-in entry stay and that dictation still types one copy of each letter.
8. Optional, needs a fresh clone of 1.5.0 or later in the same account that was never migrated
   (a migrated checkout forwards its launchers to the managed copy), installed with
   `install.ps1 -NoShortcuts` (without the flag it takes over the Start Menu items). Call the
   managed launcher by its path, never through a shortcut: `M` = `%LOCALAPPDATA%\Odicto\bin\odicto.cmd`.
   First prove that the checkout starts by itself: `M stop`, run the checkout's
   `start_dictation.bat`, and confirm in Task Manager (Details, Command line column) that a
   `pythonw.exe` runs the checkout's `main.py`, not one under `%LOCALAPPDATA%\Odicto`. Dictate
   once, then run its `stop_dictation.bat`. Then run `M start` and
   `M run status`, and confirm the managed owner runs. Run `start_dictation.bat` again. Expect a
   start failure, the line `Could not acquire Odicto single-instance lock` at the end of the
   checkout's `dictation.log`, and no letter twice while you type. A failure without that line,
   or with no managed owner running, does not prove the lock.
9. Clean up: open Stop Odicto, then delete the test account. Its files go with it.

## One-line installer (macOS and Linux)

`tests/test_posix_easy_install.py` runs the generated `install-odicto.sh` from a Bash
pipe with fake platform commands and a fake managed launcher. Check that installation
opens Setup with the absolute managed path and does not start dictation or enable
sign-in startup. The tests replay the printed command after a Setup failure. CI runs
the same Bash-pipe route with fakes on macOS and Linux.

The agent alone can prove these parts, without a person's install or permission:

- **The Mac app:** `python tools/ci_mac_app_check.py` on a Mac builds the real app in a throw-away home,
  opens it with a stand-in Odicto and expects `macOS names Odicto`. CI runs it too.
- **The Linux menu:** `tests/test_linux_menu.py` checks the real entries with `desktop-file-validate` and
  opens one with `gio launch`, on Linux only.
- **The way back after a crash:** `tests/test_comes_back.py` runs the watcher against a stand-in computer
  (processes, clock, launcher), and once against a real program that it kills.

Only a real new user or clean machine can prove the download, permission, microphone,
and text-insertion path. An owner drives that check on a test account.

### Owner checklist: a Mac

1. Create a new macOS user with a microphone. Paste the README command into Terminal.
   Expect the installed message, the words about **Command + Space**, `Odicto.app` in the
   user's own Applications folder, and Setup in the browser.
2. Press **Get started** and answer the two questions. Then follow **Home** and turn on the switch for
   **Odicto** under Accessibility. macOS must name Odicto,
   not Terminal. Return to the same Setup tab. Expect "Accessibility allowed." and the next
   permission, or "Ready to start." if no permission is left. The Accessibility action
   and instructions should clear without reloading the tab.
   If macOS asks, choose **Quit & Reopen**. Expect Setup to open again without a terminal.
3. Press **Start Odicto** if it is there. Allow microphone access if macOS prompts you. On a fresh
   user, expect "Odicto learns to listen." while a model downloads.
4. Dictate into the field on Home and TextEdit. Confirm that the words land
   at the cursor. Record the running version and health state with the verify-odicto
   doctor and log report.
5. Close Setup and open **Odicto** with Command + Space. Expect Setup, because Odicto runs.
   Turn on **Start Odicto when I sign in** (Settings, System), sign out and back in, and repeat the TextEdit test.
   Expect no new permission question.
6. Force Quit Odicto in Activity Monitor (that is how a crash looks). Expect the icon in the menu
   bar again within about half a minute, and the time on Home.
7. Stop Odicto in the test account. Remove that account only if you created it for this test.

### Owner checklist: Linux (Ubuntu 24.04 or Linux Mint, Xorg session)

1. Paste the README command in an Xorg session. When system packages are missing,
   expect a password prompt. Expect the installed message and Setup in the browser.
2. Press **Get started** and answer the two questions. Confirm a sentence appears in an editor. Open **Odicto Setup** in
   the applications menu, then **Stop Odicto** and **Odicto**.
3. Turn on **Start Odicto when I sign in** (Settings, System). Sign out and back in. Confirm that dictation
   works and that there is one managed desktop startup entry.
4. On a Wayland-only desktop, expect the installer to explain the session requirement
   before downloading or asking for a password.

### WSL (testing only)

WSLg runs an X server beside its Wayland one, so Odicto runs in WSL with `DISPLAY` set. It types
only into Linux X11 apps, and its keys work only while a Linux window has focus. The installer
adds `libasound2-plugins`, without which PortAudio has no microphone. Measured on Ubuntu 24.04 in
WSL (16 Nov 2026): install, start, `wait-ready` ("microphone receiving audio"), stop, and an update
from 1.5.0 to 1.5.1.
