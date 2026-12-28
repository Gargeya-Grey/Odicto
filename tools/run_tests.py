"""Single test gate for Odicto, shared by CI, tools/verify.ps1 and tools/verify_clean.py.

Discovers every tests/test_*.py (new files are picked up automatically), runs them
verbosely, then enforces:
  (a) no failures and no errors;
  (b) total tests run >= GATE["floor"];
  (c) every skipped test matches an allow-list pattern for the current platform;
  (d) no test wrote to the places where a real install lives (_user_install_places).

Stdlib only. Usage (from anywhere):  python tools/run_tests.py
"""
import contextlib
import faulthandler
import fnmatch
import os
import sys
import unittest
import unittest.mock
from pathlib import Path

# ---------------------------------------------------------------------------
# The ONE place for the gate numbers.
# FLOORS MAY ONLY RISE. Never lower "floor" to make a run pass: a lower count means
# tests were deleted or are no longer discovered. Raise it when tests are added.
# "allowed_skips" maps a platform to fnmatch patterns over full test ids
# (tests.module.Class.method). Windows allows only tests that skip themselves on a developer
# machine and always run on CI: the real-clipboard round trip and the 8.3 short-path installer tests.
# Off Windows only tests that are decorated skipUnless(win32) may skip. A skipped
# "node not available" JS gate is never allowed anywhere (dead gate).
# ---------------------------------------------------------------------------
GATE = {
    # Prior floor 518, plus the setup page and release tests, the root launchers, the
    # admin switch, resting resource use, the final-review fixes and the idle release of
    # the backup Whisper: 695, the tests that every platform discovers. Plus 6 installer tests
    # that start a process through another spelling of the install folder (3 Windows-only,
    # 3 macOS/Linux-only): 701. Plus 14 HUD tests for the Odicto Mobile look and the
    # per-second motion (brand font and tokens, easing, size spring, waveform), and 3 for
    # the disc cross-fade and the wake from the slow tick: 718. Plus 1 for the cached
    # shadow of a settled pill: 719. Plus 2 for the owner's process settings at lock time: 721.
    # Windows discovers 752 (37 Windows-only: 10 more for OS modifier state and the
    # process settings), macOS/Linux 728. Plus 12 for OS state of side modifiers, F keys,
    # AltGr and is_pressed_exclusive: 733. Windows discovers 764, macOS/Linux 740.
    # Plus 4 for the setup page keeping every API key on Save whatever the AI provider
    # is: 737.
    # Vocabulary, explicit polish, upgrade safety, rootless X11 and managed updates
    # add coverage on every platform; platform-specific definitions still differ.
    # Plus 5 for the private-directory access-list policy (managed homes and migration): 1035.
    # Plus 41 for the leaf HUD: the painter (28), voice bands (6) and the HUD_* keys (7): 1076.
    # Plus 32 for the HUD widget on the leaf painter (test_hud_motion, 54 to 86): 1108.
    # Plus 20 for the setup page Appearance view (15) and its parity with the painter (5): 1128.
    # Plus 3 for the Plain texture's faint grain (painter 2, preview parity 1): 1131.
    # Plus 10 for the F7 failure message on the caption card (9) and its service rule (1): 1141.
    # Plus 22 for HUD_SIZE: painter 6, widget 7, config 2, setup page 6, preview parity 1: 1163.
    # Plus 15 for the setup page look (text contrast from the tokens, no network, one leaf painter, the shell): 1178.
    # Plus 57 for THEME_COLOR: colour maths, palette and HUD painter, config key, page parity and contrast (43),
    # the setup page Colour panel and its save (14): 1235.
    # Plus 4 for the review fixes: a grey custom colour (3) and the page maths run in Node (1): 1239.
    # Plus 4 for the update screen: tool output in update.log, steps and result, up to date, failure: 1243.
    # Plus 3 for its review fixes: an update while Odicto runs, a failed check, the help rows: 1246.
    # Plus 24 for the no-terminal Windows path: the double-click installer (4 on every platform,
    # 14 Windows-only runs of the built file) and the Start Menu shortcuts (6 Windows-only): 1270.
    # Plus 8 for the session keyboard-hook lock: two installs (4), the Linux display key (2), the
    # busy exit code shared with the updater (1), and no rollback when another copy runs (1): 1278.
    # Plus 9 for its second review: the Linux X selection (3) replaces the display key (-2), the
    # macOS path (3), no hook on release (2), busy or error (2), a refused restart (1): 1287.
    # Third review: macOS refuses root, so its sudo path tests (2) go and one root refusal test
    # comes (-1); the lock path ignores the launch environment (1); the Windows mutex outlives
    # the native hook (2, Windows only): 1289.
    # Plus 4 for its fourth review: an owner drops an inherited test scope (2), lockfile busy or
    # error (2, Windows only): 1293.
    # Plus 4 for the installer messages on every platform: rate limit, other HTTP error, no
    # connection, the quoted Setup command (the 2 Wayland tests are macOS/Linux only): 1297.
    # Plus 5 for the CI pull-request path filter (tests/test_ci_paths.py, every platform): 1302.
    # 1.5.1 (microphone buffers, Qt Essentials, release manifest and cleanup, first start): the
    # floor now equals the smallest count on CI, measured on pull request #40 (macOS and Linux
    # 1623, Windows 1635): 1623.
    # 1.6.0 (macOS and Linux from the box: the platform runtime #42, the private uv #43, the
    # one-line installer #44): the smallest count on CI, measured on pull request #44 (macOS and
    # Linux 1778, Windows 1791): 1778.
    # Plus 15 portable checks for recording, encoding, startup, setup and focused-field Polish.
    # Plus 11 portable checks for the macOS main-thread pynput Carbon layout cache, live refresh & fail-fast timeout: 1804.
    # Plus 12 portable checks for the POSIX installer PATH copy-paste hint (plus POSIX live-shell checks): 1816.
    # Plus 18 portable checks for macOS hotkey selection, LIVE_HOTKEY modifiers, exact matching, pynput & HUD fixes: 1834.
    # Guided Setup and managed handoff (+8), idle model release and reload (+12), deferred install speech (-10).
    # Plus 2 for the printed Setup fallback and idle recovery from a partial model cache.
    # 1.9.0 (provider health & failover +49, STT resilience +24, AI/app resilience +24, pipeline/HUD/tray +34, setup free tier +7): 1984.
    # 1.9.1 (Setup update check on open, GET /updates, token & cache guards, and the Updates nav dot +21): 2005.
    # Plus 34 portable checks for Groq speech that keeps each spoken language (tests/test_speech_pieces.py): 2039.
    # Subtitles from a recording (cues and exports +24, the worker +19, the job slot +30, the setup routes +22): +95.
    # Subtitles engines and local models (registries and families +26, engines, parts and adapters +52, the
    # fake family and engine through the whole pipeline +7, model downloads +14, the setup routes +21, the page +14,
    # and +29 in the existing Subtitles suites): +163.
    # Plus 5 for waiting out a short provider limit on the same engine (live Gemini free tier).
    # Plus 42 for the engines review round 1, +45 for round 2, +72 for round 3, +3 for text-matched word alignment,
    # +30 for round 4, +16 for the Subtitle Studio upgrade & review fixes.
    # Smallest CI platform count before kept-speech recovery: Linux discovers 2510 (macOS 2511).
    # Plus 56 portable checks for kept speech, F9 recovery, tray retry, opt-in local backup,
    # paste-error preservation, F7 cloud failover, clear-before-paste, 10-min expiry on claims,
    # and legacy AI_MODIFIER conflict (tests/test_speech_recovery.py, tests/test_words_never_lost.py,
    # and rejected-key / tray cases): 2566.
    # Plus 12 portable checks for preferred microphone control, hijack immunity, live mic health,
    # tray tooltip mic, and Setup F9 editor (tests/test_microphone_control.py): 2578.
    # Plus 12 portable checks that Setup survives the restart its own Save asks for
    # (tests/test_setup_survives_restart.py): 2590.
    # Plus 9 portable checks for Cohere Transcribe 2 Nano (ONNX) and local live captions
    # (tests/test_cohere_transcribe.py): 2599.
    # Plus 12 for setup clarity: all eight shortcuts, the vocabulary chips, Win for Cmd, the mic picker script: 2611.
    # Plus 147 portable checks for v1.14.0: the voice detector, the stop key, listed languages, slow engines,
    # Cohere for dictation, the Speech page, the tray's engine switch and the settings lock: 2758.
    # Plus 339 portable checks for v1.15.0 (357 new, 18 of replaced behaviour gone): the icons, the start at sign-in, the
    # way back after a crash, updates from Setup and the tray, the shortcut rules, Save and Home: 3097.
    # Plus 31 for its second review: the settings file (18), a damaged or failing release and the random walk of
    # updates, starts and repairs (10), the key left of 1, late lists and a stop with Admin mode on: 3128.
    # Plus 83 portable checks for v1.16.0: the six shapes, the living voices and their port on the page, the F7 words
    # on the leaf, the pace of the frames, the pictures of the voices and shapes in Appearance, and the preview's picture
    # beside the HUD's: 3211.
    # Plus 136 portable checks for v1.17.0 (186 new, 50 of the old look gone): the whole page in Node, with its questions, the
    # letter on Home, Subtitles, the keyboard focus after every press, the contrast of the new colours, a key test against
    # real servers, and the end of every download and wait: 3347.
    # Plus 11 for Groq's daily allowance and its stand-in model: 3358.
    "floor": 3358,
    "allowed_skips": {
        # The real-clipboard round trip skips itself when the developer's clipboard
        # is busy or holds data it cannot save; CI's clean clipboard always runs it.
        # The 8.3 short-path installer tests skip themselves when the temp folder's volume has
        # no 8.3 names (a Dev Drive); CI's temp folder has them, and there they fail instead.
        "win32": ["tests.test_clipboard_safety.TestWindowsRoundTrip.*",
                  "tests.test_installer.TestWindowsInstaller.test_move_aside_refuses_a_venv_program_started_through_a_short_path",
                  "tests.test_installer.TestWindowsInstaller.test_move_aside_refuses_python_running_main_py_through_a_short_path",
                  "tests.test_installer.TestWindowsInstaller.test_other_spellings_in_the_process_list_are_recognised",
                  # POSIX permission bits on each private upload folder.
                  "tests.test_transcription_jobs.TestTranscriptionJobs.test_each_upload_gets_a_new_private_folder",
                  # The Hugging Face cache links each snapshot file to a blob, and making a link needs a
                  # privilege on Windows (the model-cache tests in test_local_models and test_engines_round2).
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_complete_model_is_downloaded_and_its_size_counts_each_blob_once",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_file_the_hub_keeps_in_its_shared_store_counts_for_the_model_that_links_to_it",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_model_missing_a_required_file_is_not_downloaded_but_its_bytes_show",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_spec_that_is_a_repository_id_is_found_where_its_repository_lives",
                  "tests.test_local_models.TestFasterWhisperFamily.test_delete_removes_the_files_through_the_hub_and_leaves_other_models",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_file_the_operating_system_will_not_release_is_a_busy_model",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_delete_that_removes_only_some_files_is_reported_as_busy",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_file_the_hub_skips_without_raising_is_reported_as_busy_not_deleted",
                  "tests.test_local_models.TestFasterWhisperFamily.test_a_plan_that_reaches_outside_the_selected_repository_deletes_nothing",
                  "tests.test_local_models.TestFasterWhisperFamily.test_delete_keeps_a_repository_that_shares_the_commit_hash_even_when_it_is_scanned_first",
                  "tests.test_engines_round2.TestDeleteChecksTheModelsOwnFolder.test_a_folder_that_cannot_be_read_back_is_a_failure_not_a_success",
                  "tests.test_engines_round2.TestDeleteChecksTheModelsOwnFolder.test_a_repository_the_scanner_omits_is_not_reported_as_deleted",
                  "tests.test_engines_round2.TestDeleteChecksTheModelsOwnFolder.test_a_scan_that_fails_while_the_folder_exists_is_a_failure_not_a_success",
                  # POSIX chmod 0o000 unreadable directory check.
                  "tests.test_engines_round3.TestAnUnreadableFolderIsNotDeleted.test_a_real_folder_behind_a_directory_that_cannot_be_entered_is_not_reported_deleted",
                  # The app of a Mac and the menu of a Linux desktop run with the programs of their own system.
                  "tests.test_mac_app.*",
                  "tests.test_macos_permissions.*.test_macos_names_a_program_that_exists",
                  "tests.test_managed_open.TestMacCommands.test_another_home_than_the_standard_one_has_no_app",
                  "tests.test_linux_menu.TestARealDesktop.*"],
        "other": [
            "tests.test_managed_admin.TestManagedNativeBoundary.test_powershell_helpers_parse_without_execution",
            "tests.test_managed_admin.TestManagedNativeBoundary.test_powershell_task_ownership_with_fake_objects",
            # Real Windows DACLs and the elevated helper's same-account grant.
            "tests.test_managed_distribution.TestWindowsPrivateDirectoryAcl.*",
            "tests.test_windows_admin.TestHelperDecisions.*",
            "tests.test_windows_admin.TestHelperParses.*",
            "tests.test_windows_admin.TestQuitEventRoundTrip.*",
            "tests.test_launchers.TestBatFilesRun.*",
            "tests.test_easy_install.TestWindowsEasyInstallerRuns.*",
            "tests.test_easy_install.TestWindowsStartMenuShortcuts.*",
            "tests.test_windows_command_files.TestRunsFromAnAccentedFolder.*",
            "tests.test_session_hook_lock.TestWindowsHookMutexOutlivesTheNativeHook.*",
            "tests.test_session_hook_lock.TestWindowsLockfileRefusal.*",
            # The Linux hook lock is an X selection; a headless checkout has no X server.
            # CI runs the suite under Xvfb, so these run there.
            "tests.test_session_hook_lock.TestSessionHookLock.*",
            "tests.test_resource_use.TestBlasThreads.test_importing_main_commits_little_memory_on_windows",
            "tests.test_reliability.*.test_win32_input_union_size_and_partial_input_never_retried",
            "tests.test_process_lifecycle.TestWindowsStop.*",
            "tests.test_units.*.test_side_exclusive_scan_codes_right_ctrl",
            "tests.test_units.*.test_is_pressed_exclusive_right_ctrl",
            "tests.test_clipboard_safety.*Win*",
            # GetAsyncKeyState modifiers and the owner's Win32 process settings.
            "tests.test_responsiveness.TestModifierTruth.*",
            "tests.test_responsiveness.TestStaleShiftKeepsRawChordRaw.*",
            "tests.test_responsiveness.TestExclusiveSideTruth.*",
            "tests.test_responsiveness.TestPasteWaitIgnoresStaleSides.*",
            "tests.test_responsiveness.TestKeepResponsive.*",
            # macOS forces CPU under WHISPER_DEVICE=auto, so the CUDA->CPU fallback
            # path does not exist there (runs on Windows and Linux).
            "tests.test_units.*.test_whisper_transcriber_loading_fallback",
            # A real Windows shortcut in the Startup folder.
            "tests.test_managed_autostart.TestManagedAutostart.test_windows_*",
            # A real app is built on a Mac only, and a real menu entry is opened on Linux only.
            "tests.test_mac_app.TestBuilding.*",
            "tests.test_macos_permissions.*.test_macos_names_a_program_that_exists",
            "tests.test_managed_open.TestMacCommands.test_another_home_than_the_standard_one_has_no_app",
            "tests.test_linux_menu.TestARealDesktop.*",
        ],
    },
}

ROOT = Path(__file__).resolve().parent.parent


def _user_install_places() -> list[Path]:
    """Places outside the checkout that a real Odicto install writes. Tests must use temporary roots for
    them. This is detection, not prevention: a run that changed one fails, naming it (it happened once,
    when a stale installer test downloaded uv and wrote Start Menu items). The places hold launchers,
    caches and start entries, which a running Odicto does not change; its data folder is left out."""
    home = Path.home()

    def xdg(name, default):
        """The XDG folder and the default one: a writer that ignores the variable (managed_autostart
        writes ~/.config/autostart) still lands in a watched place."""
        value = os.environ.get(name, "")
        return sorted({Path(value) if value and os.path.isabs(value) else home / default, home / default})

    support = home / "Library" / "Application Support" / "Odicto"
    places = [home / ".local" / "bin" / "odicto", home / ".local" / "bin" / "odicto.cmd",
              support / "bin", support / "tools", support / "launcher.py",
              home / "Library" / "Caches" / "Odicto-bootstrap",
              home / "Applications" / "Odicto.app",
              home / "Library" / "LaunchAgents" / "com.odicto.managed.plist",
              home / "Library" / "LaunchAgents" / "com.odicto.plist"]
    for share in xdg("XDG_DATA_HOME", ".local/share"):
        places += [share / "odicto" / name for name in ("bin", "tools", "launcher.py", "odicto.png")]
        places += [share / "applications" / name for name in
                   ("odicto.desktop", "odicto-setup.desktop", "odicto-stop.desktop", "odicto-remove.desktop")]
    for cache in xdg("XDG_CACHE_HOME", ".cache"):
        places.append(cache / "odicto-bootstrap")
    for config in xdg("XDG_CONFIG_HOME", ".config"):
        places += [config / "autostart" / "odicto-managed.desktop", config / "autostart" / "odicto.desktop"]
    if os.environ.get("LOCALAPPDATA"):
        local = Path(os.environ["LOCALAPPDATA"])
        places += [local / "Odicto-bootstrap", local / "Odicto" / "bin", local / "Odicto" / "tools",
                   local / "Odicto" / "launcher.py"]
    if os.environ.get("APPDATA"):
        programs = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        places += [programs / "Odicto"]
        places += [programs / "Startup" / name for name in ("Odicto managed.lnk", "Odicto managed.cmd", "Odicto.lnk")]
    return places


def _fingerprint(places: list[Path]) -> dict:
    """Each place: absent, unreadable (with the error), or every file and folder below it with its size and
    modification time, so an edit deep down shows too."""
    seen = {}
    for place in places:
        try:
            info = os.lstat(place)
        except FileNotFoundError:
            seen[str(place)] = "absent"
            continue
        except OSError as error:
            seen[str(place)] = "unreadable: %s" % type(error).__name__
            continue
        state = [("", info.st_size, info.st_mtime_ns)]
        if place.is_dir() and not place.is_symlink():
            for folder, folders, files in os.walk(place, onerror=lambda error: state.append(("!", str(error)))):
                for name in sorted(folders + files):
                    item = os.path.join(folder, name)
                    try:
                        detail = os.lstat(item)
                        state.append((os.path.relpath(item, place), detail.st_size, detail.st_mtime_ns))
                    except OSError as error:
                        state.append((os.path.relpath(item, place), type(error).__name__))
        seen[str(place)] = state
    return seen


@contextlib.contextmanager
def _elevation_probe_boundary():
    """Keep the gate off the real UAC prompt once an install has opted in to always-admin.

    With .odicto-admin-enabled present, windows_admin.run_if_needed() launches the elevated
    helper from an unelevated process, and the older tests that replace only the spawn/kill
    boundaries (start, stop, restart) would reach that launch. On Windows the whole run
    therefore sees "already elevated" from the native probe windows_admin._is_user_an_admin,
    the one native call that decides it. Nothing under test is disabled: run_if_needed and its
    callers still run, and the admin regressions (tests/test_windows_admin.py) patch the probe
    themselves to false / raising / true, which overrides this default for their duration.
    Windows tests always mock native boundaries; the real elevated lifecycle is verified
    separately at runtime, never by this gate. Other platforms are unchanged.
    """
    if sys.platform != "win32":
        yield
        return
    import windows_admin  # tests/__init__ put app/ on sys.path during discovery
    with unittest.mock.patch.object(windows_admin, "_is_user_an_admin", return_value=True):
        yield


@contextlib.contextmanager
def _microphone_consent_boundary():
    """Keep start-up off the host's macOS microphone consent.

    Start-up waits while macOS refuses the microphone (main.macos_microphone_problem). The older
    start-up tests (tests/test_units.py, hash-frozen) do not replace that query, so on a Mac that
    refused the test runner's microphone they would wait instead of starting. The whole run
    therefore sees "not refused"; the waiting tests (tests/test_startup_waiting.py) patch the query
    themselves, which overrides this default. preflight's own tests call preflight and are unchanged.
    """
    import main  # tests/__init__ put app/ on sys.path; the start-up tests already imported it
    with unittest.mock.patch.object(main, "macos_microphone_problem", return_value=None):
        yield


@contextlib.contextmanager
def _source_migration_boundary():
    """A migrated checkout must never forward a test into the real installed owner."""
    import migration_guard
    original_forward = migration_guard.forward
    original_check = migration_guard.check_source
    def bounded(operation):
        def invoke(root, *args, **kwargs):
            if Path(root).resolve() == ROOT.resolve():
                raise AssertionError("Test reached the real source migration boundary; isolate the fixture's routing")
            return operation(root, *args, **kwargs)
        return invoke
    with unittest.mock.patch.object(migration_guard, "forward", side_effect=bounded(original_forward)), \
            unittest.mock.patch.object(migration_guard, "check_source", side_effect=bounded(original_check)):
        yield


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    # An inherited managed launch token would make importing main attach the real data-root log.
    os.environ.pop("ODICTO_LAUNCH_TOKEN", None)
    # The keyboard-hook lock is per user session. A gate run must never meet the owner's real
    # one (it would refuse) or hold it (the owner could not start); child processes inherit this.
    os.environ["ODICTO_HOOK_LOCK_SCOPE"] = "gate-%d" % os.getpid()
    # A gate run inside WSL or a Wayland desktop must not make every test see that session, as
    # CI never does: the bootstrap and Odicto read only these variables to find WSL and Wayland,
    # and a test that models WSL or Wayland sets them itself.
    for name in ("WSL_DISTRO_NAME", "WSL_INTEROP", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE"):
        os.environ.pop(name, None)
    for stream in (sys.stdout, sys.stderr):
        try:  # a cp1252 console must not crash on non-ASCII text in a traceback
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    # A native crash, also after GATE OK during most of interpreter teardown, prints every
    # thread's stack. A crash in late DLL teardown prints nothing; the exit code still shows it.
    try:
        faulthandler.enable(all_threads=True)
    except (AttributeError, ValueError, RuntimeError, OSError):
        pass
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.discover(
        str(ROOT / "tests"), pattern="test_*.py", top_level_dir=str(ROOT))
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stdout)
    places = _user_install_places()
    before = _fingerprint(places)
    # Capture thread stacks once, shortly before the parent deadline (tools/ci_platform_smoke.py
    # gives the gate 1200 s). A dump reads every thread's frames while they run, and on Windows it
    # crashed the run once (access violation) when an earlier, repeating dump met a normal run.
    faulthandler.dump_traceback_later(1140, repeat=False)
    try:
        with _elevation_probe_boundary(), _microphone_consent_boundary(), _source_migration_boundary():
            result = runner.run(suite)
    finally:
        faulthandler.cancel_dump_traceback_later()
        if sys.platform == "darwin":  # the run's own hook-lock file (Linux uses an X selection)
            try:
                from platforms import base
                os.remove(base.hook_lock_path())
            except (ImportError, OSError):
                pass

    problems = []
    after = _fingerprint(places)
    touched = [place for place in before if before[place] != after[place]]
    if touched:
        problems.append("%d place(s) of a real install changed during the run (a test escaped its temporary root):"
                        % len(touched))
        problems += ["  - " + place for place in touched]
    if result.failures or result.errors:
        problems.append("%d failure(s), %d error(s):" % (len(result.failures), len(result.errors)))
        problems += ["  - " + test.id() for test, _ in result.failures + result.errors]

    if result.testsRun < GATE["floor"]:
        problems.append("only %d tests ran, floor is %d (tests deleted or not discovered?)"
                        % (result.testsRun, GATE["floor"]))

    key = "win32" if sys.platform == "win32" else "other"
    allowed = GATE["allowed_skips"][key]
    bad_skips = [(test.id(), reason) for test, reason in result.skipped
                 if not any(fnmatch.fnmatchcase(test.id(), pattern) for pattern in allowed)]
    if bad_skips:
        problems.append("%d unexpected skip(s) on %s (a skipped gate is not a passing gate):"
                        % (len(bad_skips), sys.platform))
        problems += ["  - %s (%s)" % item for item in bad_skips]

    print("\nGATE: ran %d, skipped %d (floor %d)" % (result.testsRun, len(result.skipped), GATE["floor"]))
    if problems:
        print("GATE FAILED:")
        print("\n".join(problems))
        return 1
    print("GATE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
