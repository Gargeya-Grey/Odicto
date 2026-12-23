# Managed Odicto installation

The bootstrap scripts install their own `uv` in a bootstrap folder outside the managed home (see "Private
uv"), obtain its managed Python 3.12,
and verify the stable GitHub release ZIP against its adjacent SHA-256 file before
executing the installer from that archive. No system Python, Git, Node or npm is
required. Both scripts run the same embedded bootstrap verifier.

Run the bootstrap as your desktop user. It does not start a microphone or global
keyboard hook. Installation ends with the command to open Setup; the user chooses
when to start the application. On Ubuntu/Debian, missing native audio, clipboard
and display packages are installed through the user's normal sudo prompt. The
application itself is never started as root. Other Linux distributions receive an
actionable prerequisite message before a managed install is created. A Linux Wayland session stops the bootstrap before `sudo` and before any
download. It says to choose an Xorg session if the login screen offers one, and that Ubuntu 25.10 and newer have none. A GitHub rate limit or a lost
connection stops it with a plain message, and nothing is installed. macOS wheels
are checked for native imports; Homebrew is not installed automatically. OS
permissions remain prerequisites. An import failure leaves the staged version
inactive. Linux Wayland sessions are unsupported. Windows Admin mode uses a stable
managed task, so updating application files does not change the task's target.

## Private uv, and WSL

The bootstrap never touches the managed home. It installs `uv` in its own folder, outside the home:
Linux `${XDG_CACHE_HOME:-~/.cache}/odicto-bootstrap/uv` (an `XDG_CACHE_HOME` that is not absolute is
ignored), macOS `~/Library/Caches/Odicto-bootstrap/uv`, Windows `%LOCALAPPDATA%\Odicto-bootstrap\uv`. It never
uses a `uv` that is already on `PATH`, so the version is the one Odicto installs. A `uv` that already sits in
that folder and answers `--version` is reused, because the folder is the user's own cache. The Astral
installer runs with `UV_INSTALL_DIR` and `UV_UNMANAGED_INSTALL` set to that folder, and with
`UV_NO_MODIFY_PATH`, `INSTALLER_NO_MODIFY_PATH` and `UV_DISABLE_UPDATE` on (`UV_UNMANAGED_INSTALL` alone
also stops the profile edit, the env script and the updater receipt; the others guard against a change in
the installer). So no shell profile, `PATH` entry or `~/.local/bin` file is written for `uv`. For the
install process only, the bootstrap puts that folder first on `PATH` and sets `ODICTO_BOOTSTRAP_UV` to the
absolute path of its `uv`; `bootstrap.ps1` puts `PATH` and the variable back in a `finally` block, also
when the install fails.

The manager makes the home first, with its private-directory policy and its ownership marker. Then
`ensure_private_uv` copies the `uv` it was started with (`ODICTO_BOOTSTRAP_UV`, else the `uv` on `PATH`; on
Windows a `uv.exe` file) into `<home>/tools/uv/` (a private folder; copy under a temporary name, then an
atomic rename; `uvx` too when it sits beside `uv`). It does this when it installs dependencies (install and
update) and when it writes the launchers, only when the copy is missing. `find_uv(home)` looks in
`<home>/tools/uv/` first, then on `PATH`, so an update that starts at sign-in, from a macOS LaunchAgent or a
desktop autostart with a minimal `PATH`, finds `uv`. A home that holds `tools/uv` before Odicto has made its
marker is not empty: the installer refuses it, as it refuses any other file.

Versions work together both ways. An older manager (v1.5.x) knows no `tools/uv`. The new bootstrap leaves
the home alone, so that manager finds an empty or missing home, takes `uv` from `PATH` (the bootstrap
folder is first) and writes that absolute path into its launchers, which stays valid. A newer manager
started by an older bootstrap copies the `uv` on `PATH`. If the user clears the bootstrap folder, an old
manager's launchers need the installer run again; a newer manager's launchers point into the home.

The POSIX launcher `bin/odicto` holds the absolute, quoted paths of `uv` and of `<home>/launcher.py`. It
does not derive them from `$0`, because `~/.local/bin/odicto` is a link to it.

On Windows both files must survive a user name such as José. PowerShell 5.1 reads a script without a byte
order mark in the old code page, and `cmd.exe` reads a batch file in the console's code page. `bin\odicto.ps1`
finds the private `uv` from `$PSScriptRoot` (a `uv` from `PATH` with a letter outside ASCII is written with a
byte order mark). The user-level `odicto.cmd` calls the absolute `<home>\bin\odicto.cmd`; when that path has a
letter outside ASCII, it names it from its own folder (`%~dp0..\..\AppData\Local\Odicto\bin\odicto.cmd`),
and the installer replaces the older text. `%~dp0` and `$PSScriptRoot` then point into the home.

On Linux, `sudo apt-get` and the `uv` installer read no input (`</dev/null`), so the bootstrap works when
the script comes through a pipe.

WSL (`WSL_DISTRO_NAME` or `WSL_INTEROP` is set, the same rule as Odicto's own check) is for testing.
It is checked on its own, before `sudo` and any download: without `DISPLAY` the bootstrap stops, whatever
the Wayland variables say, and names `wsl --update`. WSLg sets `WAYLAND_DISPLAY` but runs an X server, so
with `DISPLAY` set the bootstrap goes on, says that the shortcuts work only while a Linux window has focus
and that Odicto types only into Linux (X11) apps, and adds `libasound2-plugins` (the ALSA `pulse` device
for the WSLg microphone). A test hides WSL by clearing both variables (the test gate clears them).

## Install

Stable releases include a double-click Windows installer (`Install-Odicto.cmd`) and a
one-line macOS and Linux installer (`install-odicto.sh`). Both run the verified bootstrap
and open Setup through the installed command. The installer reports the installed state
and says how to open Odicto later before it calls `odicto setup`. The user starts dictation
from Setup. A new install has no sign-in entry; the switch **Start Odicto when I sign in** on Setup's
System page makes it. Repairs keep the existing sign-in choice.
Setup owns the separate microphone and speech readiness checks.

On Windows, the installer creates **Odicto**, **Odicto Setup**, and **Stop Odicto** shortcuts
to the stable `bin\odicto.cmd`. If **Odicto Setup** is missing or points to another program,
the installer prints a PowerShell command to open the installed Setup. A Start Menu item
that runs another copy or a source `Startup\Odicto.lnk` blocks the handoff to Setup. A Start
Menu link to the checkout named by a complete migration receipt can forward to the managed
copy. The installer detects those two source shortcuts. Stop any other source copy yourself
before installing. Some Windows security policies block the unsigned Windows file. After an update a start
changes one thing in the Start Menu: an **Odicto** item from before 1.15.0 gets the command `open` in place of `start`.

On macOS the install makes the app `~/Applications/Odicto.app` (`mac_app.py`), and on Linux three
entries in the applications menu (`linux_menu.py`). Both exist only for the standard home. With another
`--home` the installer prints the command to reopen Setup. For an install from before 1.15.0 a start makes
them too: the app whenever it is missing, the entries only once. A deleted entry comes back with the installer.

On macOS and Linux, run the command for your system.

```bash
# macOS
curl -fsSL https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash
# Linux
wget -nv -O- https://github.com/Gargeya-Grey/Odicto/releases/latest/download/install-odicto.sh | bash
```

`build_posix_installer.py` embeds `bootstrap.sh` in a function. The final line calls the
installer. A truncated download that omits the call runs nothing. Bootstrap failures retain
their exit code. The installer uses the full path to `bin/odicto` in the default or `--home`
directory. A source `~/Library/LaunchAgents/com.odicto.plist` or
`~/.config/autostart/odicto.desktop` blocks the handoff to Setup. The installer also checks
for a running source owner outside the managed home when `ps` is available. Move the settings
and retire the source startup entry before opening managed Setup.

`tests/test_easy_install.py` and `tests/test_posix_easy_install.py` check the generated files
with synthetic bootstraps and managed commands. These tests check which commands run, the
reopen instructions, and the exits on failure. CI also runs the POSIX file from a Bash pipe
on macOS and Linux.

From 1.5.0 every Odicto takes a session keyboard-hook lock before it hooks the keyboard
(`docs/architecture.md` section 7), so two installs of 1.5.0 or later never run together in one
user session. A copy older than 1.5.0 does not take the lock: stop it and retire its startup
entries before you rely on the lock. When another copy holds the lock, the owner exits 75, and
`odicto start` or `odicto restart` prints "Another copy of Odicto is running. Quit it, then start
Odicto again." The updater keeps the new release in that case. A lock error exits 2, which the
updater handles like any other failed start (see On-disk contract).

A manager command that meets the lock of another command, for example while an update downloads,
changes nothing and exits 76. Only `odicto open`, the click on the icon, then exits 0.

Download the release ZIP from [GitHub Releases](https://github.com/Gargeya-Grey/Odicto/releases/latest)
and extract it. Run the bootstrap from its `Odicto` directory as your desktop user.

Windows PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-managed.ps1
```

macOS, Ubuntu or Debian:

```bash
bash install-managed.sh
```

The bootstrap prints the stable command path. Use it to run `odicto setup`, then
`odicto start`. On macOS turn on the switch for **Odicto** under Accessibility and Input
Monitoring when requested. The app holds the permissions, so an update keeps them.
Both Mac architectures need their own native installation. The installer does not bypass
the operating system's consent.

The bootstrap does not migrate or stop an existing source owner. To transfer an
updated source checkout, run `odicto migrate --source "PATH" --check`, quit its
dictation and Setup yourself, then repeat without `--check`. Migration copies
only known settings as opaque bytes, preserves recovery files, transfers owned
Windows startup/admin preferences, and records reciprocal receipts. An unknown
startup entry or configured destination blocks the operation. It never launches
dictation. Keep the printed recovery path and repeat the same command to resume
an interrupted transaction. Use the managed command afterward. Two installations
must never run together.

Only the verified source task shape can be retired automatically. Older limited
login tasks and changed task settings block preflight, including when no source
shortcut exists. The owner must inspect and retire that task, then turn on the start at
sign-in on Setup's System page if desired.

Legacy `SYSTEM_PROMPT_FILE` references must first be normalized by saving the
prompt in source Setup. Migration checks that reference without displaying
configuration values and refuses a transfer that could silently select a different
prompt. A custom destination prompt blocks migration even when the source has none.

macOS/Linux source login-startup entries require owner retirement before
migration; they are not automatically rewritten. After migration, turn on **Start Odicto
when I sign in** on Setup's System page, or run `odicto autostart`.

## Commands

The installed command is placed in the managed home's `bin` directory, with a
convenience entry in `~/.local/bin` when that name is free. If it is not already on
PATH, use the absolute command printed at installation or add that bin directory
to PATH. Existing unrelated commands and shell profiles are left untouched; the
installer edits no profile, not even through `uv`.

| Command | Behavior |
| --- | --- |
| `odicto setup` | Open Setup using the active release and stable settings |
| `odicto install` | What the installers run: update, prove the files of the active release and install it again when one is missing or changed, then write the launchers. A launcher that Odicto did not write is kept as `<name>.older`, a second one as `<name>.older2` |
| `odicto open` | What the icon does: start, or open Setup when Odicto already runs or cannot start |
| `odicto start` | Apply a ready update if possible, invoke the active lifecycle CLI, leave the watcher behind that starts Odicto again after a crash, and check for updates in the background when due |
| `odicto stop` | Stop through the active lifecycle CLI; never update first |
| `odicto restart` | Stop, then start through the active lifecycle CLI; it does not check for updates |
| `odicto config` / `odicto version` | Show the main resolved settings (keys show only as `<set>`) / the version |
| `odicto status` | Show the managed active and previous release records |
| `odicto run status` | Show the application's runtime status |
| `odicto help [command]` | List every command, or show one command's help. `odicto COMMAND --help` is the same and never runs the command |
| `odicto check` | Read the latest stable release tag without changing an install |
| `odicto stage` | Download, verify, build and check a version without activating it |
| `odicto update` | Check for a newer stable release, then apply the newest ready version |
| `odicto rollback` | Restore the previous ready version and block automatic reactivation of the failed version |
| `odicto auto-updates off` | Stop automatic checks and activation |
| `odicto auto-updates on` | Enable automatic update checks on subsequent launches |
| `odicto autostart` | Make the one startup entry of this managed home (the switch on Setup's System page does the same) |
| `odicto remove-autostart` | Remove that entry |
| `odicto admin on` / `odicto admin off` | Change Windows Admin mode with owner-approved UAC when required; when the mode changes, dictation is left stopped |
| `odicto migrate --source "PATH" --check` | Inspect a source migration without applying it |
| `odicto migrate --source "PATH"` | Apply or resume a stopped source installation's migration |

Automatic checks run in the background after `start`, at most once every eight hours. A running Odicto
looks once an hour of wall-clock time whether a check is due, and offers a downloaded release in its tray
menu as **Install update**. A newer release replaces an older one that still waits; without a connection the
waiting one is used. A waiting release whose folder is damaged or gone does not count, so the latest one is staged again.
The update lease serializes staging with manual updates and release retirement.
An automatic download does not hold the manager lease while it fetches or prepares the release.
Opening Setup uses the active release and keeps it available offline.
Offline checks and staging failures retain the active release. Explicit `update`
can retry a version blocked after rollback. The command does not kill an owner to
activate an update; a busy owner or Setup defers activation and preserves the ready
pending version for the next launch.

Setup and the tray install a waiting release with the hidden `odicto update --apply
[--reopen-setup PORT]`. It waits up to 30 seconds for Setup to close, stops Odicto, activates the release and
starts it as `odicto start` does, with the same rollback. It also installs when automatic updates are off and
when that version was rolled back before. It writes `update-result.json`, which Setup shows once, and with
`--reopen-setup` opens Setup again on that port without a second browser tab.

A release proves its files: staging writes `.odicto-files.json` with the size and SHA-256 of each file.
`odicto install` checks them before it updates, so a damaged release never becomes the way back. It installs the
same version again, in a new folder, when a file is missing or changed, or when the release has no list. A release
from the manager of 1.14 has none. It stays the way back of a newer one, because nobody can tell whether it is
damaged. Settings and keys stay. A release that runs
cannot be replaced: `install` finds that out before it downloads, keeps the newest version when nothing in it
is known to be damaged, and otherwise says what to close.

`odicto update` prints one line per step (check, download and verify, install, health
check) and one result line. The output of `uv` and of the health check goes to
`<data>/update.log`, so a failed step names that file and says the active version still
works.

## On-disk contract

```text
managed-home/
  .odicto-managed.json       ownership and update preferences
  launcher.py               stable entry selecting the active app and updater
  tools/uv/                 the manager's private copy of uv (uv, uvx); the bootstrap never writes it
  bin/odicto[.cmd/.ps1]      shell entry points
  autostart.json            the startup entry that Odicto made: its path and hash
  mac-requests/             commands from a terminal that wait for the Mac app
  odicto.png                the icon of the Linux menu entries; while it is there, a start makes no entry
  active.json               atomically replaced ready-release pointer; `trial` until a newer version has started once
  pending.json              complete staged release awaiting activation
  update-result.json        what the last `update --apply` did: version, ok, one sentence, time
  apply.lock                one `update --apply` at a time
  manager.lock              serializes updater operations
  launch.lock               closes the activation-versus-launch gap
  data/                     private settings, prompt, runtime state and shared locks
    setup.lock
    dictation.lock
    dictation.pid           the running Odicto; a crash leaves it, a quit and a stop remove it
    restarted.json          when Odicto was started again after a crash
  releases/vX.Y.Z-HASH-ID/   immutable final code directory and final-location .venv
    .odicto-files.json      size and SHA-256 of every staged file, without __pycache__
    .odicto-ready.json      written only after installation and hook-free checks
  releases/.trash-vX.Y.Z-HASH-ID/   a retired release, deleted after the lock is released
```

`ODICTO_DATA_ROOT` is the absolute `data` path and `ODICTO_MANAGED_HOME` is the
absolute managed home. All versions must use the same data-root instance lock and
Setup writer lock. The manager uses the app's first-byte Windows file-lock and
POSIX `flock` protocol. An activation takes launch, Setup and instance locks in
that order before atomically replacing the pointer. Private settings are created
from the shipped example only if absent; existing settings are never merged or
overwritten by an archive. Source checkouts and unmanaged directories are not
automatically migrated.

Windows administrator tasks are named per managed home and invoke the stable
`bin/odicto.ps1 admin-task` entry. They have no login trigger. A single owned
shortcut in the Startup folder supplies login startup when enabled. Admin mode changes preserve
that startup preference and leave the app stopped; use `odicto start` afterward.
The supervisor retains the launch reservation until the exact child proves
readiness, and cancels an unconfirmed child if its controlling pipe disappears.
An abandoned elevated reservation uses its recorded release acknowledgement after
the supervisor exits; a medium-integrity caller does not need to inspect the owner's
command line to recognize that handoff. Instance and Setup leases still defer updates.

An explicit migration holds source and destination writer/runtime leases and
requires the source's `source_migration_guard` capability. A pending receipt
blocks legacy source starts before settings or startup changes. Completed,
matching receipts allow supported legacy entry points to forward to the stable
managed launcher. Recovery metadata and owned startup backups stay under
`migrations/<token>` in the managed home. Private source files remain intact.
The transaction records absent configuration files too, and checks that they remain
absent on retry. An existing destination prompt blocks a source-without-prompt
handoff so it cannot override the source's effective instructions. An already owned
managed login-startup preference is preserved during POSIX migration.

The stable launcher reads `active.json` before loading the updater from the active
verified release. This switches the updater and app together. A failed start can
restore the prior pointer only after the failed owner has released its lock. It
does not pretend a failure-returning but still-running owner has exited.

Managed startup keeps its launch lease until the exact child proves it runs, with the
matching launch token and code root. A private pipe cancels unconfirmed children if the
supervising command disappears. An uncertain child keeps activation deferred. Setup hands
off to its writer lease, so an open page blocks version switching while another start or
Setup command can still proceed.

What counts as started depends on the start. The owner publishes `initialized` (its own
ready flag, before the microphone clause) and `init` (`stage` and `reason`) in
`dictation-health.json`; `stage` is `speech-download` while the speech model is not in the
local cache. `odicto.py wait-ready --report-waiting` reads them for a verified owner (same
pid, token, code root, heartbeat age and process checks as a ready owner). It prints
`ODICTO-WAITING <state>` and exits 20 for `mic` and `speech`, 21 for `speech-download`, or
22 for `hotkeys` (a shortcut cannot be bound, for example because another app uses the key).
The manager accepts a state only when the exit code and the marker line agree; a dead probe,
a timeout or any other code is `none`.

- A newer version is on trial until it has started once (`trial` in `active.json`), and its start is
  strict, however long after the activation it comes. A ready owner counts, and so does an
  owner that waits with `mic` or `speech-download`: a microphone that is not plugged in and a model
  that is still downloading say nothing about the new release. Every other end rolls the update
  back: another state, an exit code, or an error on the way, such as a file that a power cut emptied.
  That includes `hotkeys`: the old release held those keys a moment ago, so the new one is
  suspect. A held lock, "Admin mode is off" and another running copy say nothing about the release, so
  its trial goes on. The admin launcher passes `"strict": true` in `admin-request.json`, and the admin task
  reads it. A request without the field is strict.
- While Setup or Odicto runs, no release can be switched, so such a start (Setup's own Start button)
  is not strict. Neither is `restart`, nor a start without an older ready release to go back to. These end
  the trial only when Odicto then is ready or waits with `mic` or `speech-download`.
- `open`, `start`, `setup` and `restart` give up a release on trial whose Python environment cannot be loaded,
  and go on with the release before. `stop` never switches.
- Any other start accepts `mic`, `speech` and `hotkeys` at once, and `speech-download` after 45 seconds
  (`DOWNLOAD_ACCEPT_SECONDS`; the admin launcher gives up at 70 seconds and Setup Save at 90).
  The hand-off is the same as for a ready owner (the `R` byte under `launch-intent.lock`, the
  admin `released` state). The command exits 0 and prints one line on stderr that says what the
  owner waits for. The admin task stores the state as `notice` in its result file, and the
  launcher prints it. The "already running" checks accept the same states. The recovery of a
  launcher killed after the hand-off accepts a waiting owner only with proof of that hand-off:
  the supervising launcher is gone and the child still runs `HANDOFF_SETTLE` (1 second) later.
  A child that never got the `R` byte ends itself when the launcher's pipe closes, so it does
  not pass. So a waiting owner does not block `odicto stop` or an update for ever.
- A child that exits, a crash, any other stage and a missing heartbeat still fail the start.

The launcher deletes `admin-result-<32 hex>.json` files of earlier admin launches when a new
one starts, and deletes its own result file after it reads it. `managed_admin.helper` deletes
its `admin-receipt-<uuid>.json` after it reads it; after a timeout or an unreadable receipt the
file stays as the record of what the elevated helper did. `launch-receipt-*` files go only together
with their intent.

When Odicto first uses Whisper, it gets the selected speech model if it is missing from
the local cache. Setup reports when Odicto is waiting for the speech model or the microphone.
Reopen Setup to check the state without reinstalling.

Known limits:

- On the start that updates from 1.5.0, the old manager supervises the new app. The rules above
  apply from the next start.
- A manager older than 1.15.0 writes no `trial`, so a release that it activated and that never
  started is not rolled back by a later start.
- The download state covers the model constructor (download, then load). A load that hangs
  inside it after the download still shows as `speech-download`.

## Release and integration requirements

- Ship `tools/distribution/capabilities.json` containing schema `1`,
  `stable_data_root: true` and `setup_writer_lock: true` only after integration tests
  establish those behaviors.
- Ship `tools/distribution/requirements.lock`, generated for Python 3.12 with
  universal platform resolution and hashes. The resolution includes Python 3.10+
  compatibility markers for source installs; managed installs use Python 3.12.
  Intel Macs retain an ONNX Runtime version with a native Intel wheel.
  The manager uses `uv pip sync
  --require-hashes`; it refuses an unlocked dependency release.
- Build each virtual environment in its final unique release directory. No venv
  directory is moved after creation. Failed staging evidence is never a ready release.
  It stays in place until a newer folder without `.odicto-ready.json` replaces it as the
  newest one; then the old-release rule below retires it.
- Retire old releases. Odicto keeps the active release, its `previous` one, the `pending`
  one, and the newest folder without `.odicto-ready.json`. Every other
  `releases/vX.Y.Z-HASH-ID` folder that is a real folder (not a link or a junction) is
  renamed to `.trash-<name>` under `manager.lock`; a rename that fails is skipped. After
  the lock is released, `.trash-*` folders are deleted, and what is left goes on the next
  run. The retire and delete steps share one budget of 15 seconds (`CLEANUP_BUDGET`). The
  time is checked before every file operation, so no operation starts after it; one call
  into the file system that blocks is not interrupted. The delete never trusts an earlier
  check: on Windows it holds each folder open while it empties it (a held folder, and every
  folder above it, cannot be renamed or replaced), and on macOS and Linux every step is
  relative to an open folder and never goes through a link. This runs after `odicto start` returned success (not
  after `restart` or `setup`) and after `odicto update` or `install` activated a release.
  A pointer that cannot be read retires nothing. Each retired folder is one line in
  `<data>/update.log`.
- Publish `odicto-release.json` with every stable release (not a pre-release). The
  bootstrap and `odicto update` read it first, from
  `https://github.com/Gargeya-Grey/Odicto/releases/latest/download/odicto-release.json`.
  The GitHub API answers only when that request gets an HTTP error or the file is
  invalid. A lost connection does not try the API. `tools/distribution/build_release_manifest.py`
  builds it.
- An admin-enabled home activates or rolls back only to releases declaring
  `managed_admin_mode: true`. Its stable task and data-root quit event must remain
  usable across a version switch. No update silently downgrades elevation.
- Setup must retain its writer lock for its full lifetime, including draining
  request writers before release. Main must take the stable data-root instance
  lock before installing hooks. Every lifecycle launcher must honor those paths.
- The adjacent checksum detects corruption through the trusted GitHub release
  channel. It is not an independent publisher signature or macOS notarization.

Synthetic tests cover hostile archives, checksum failures, settings preservation,
locking, interrupted activation, rollback and offline starts. They do not prove
real native permissions, microphone capture, global shortcuts or editor insertion.
