"""Managed Odicto releases. No code, configuration or dependency is changed in place."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import errno
import hashlib
import importlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import shlex
import stat
import subprocess
import sys
import time
from typing import Callable, Mapping
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile


REPOSITORY = "Gargeya-Grey/Odicto"
RELEASE_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
# The Release workflow publishes this file for a stable release. Unlike the API it has no hourly limit.
RELEASE_MANIFEST = f"https://github.com/{REPOSITORY}/releases/latest/download/odicto-release.json"
MAX_ARCHIVE = 128 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
MAX_ENTRIES = 10000
CHECK_INTERVAL = 8 * 60 * 60
STARTUP_TIMEOUT = 60.0
SETUP_CLOSE_WAIT_S = 30.0  # `update --apply` waits this long for the Setup that started it
CANCEL_TIMEOUT = 10.0
LOW_DISK = 1024 ** 3  # a release and its environment need about this much
CLEANUP_BUDGET = 15.0
# A launch that is not strict accepts an owner that still downloads its speech model after
# this long. The admin launcher gives up at 70 s and Setup Save at 90 s.
DOWNLOAD_ACCEPT_SECONDS = 45.0
# A child that never got the hand-off byte ends itself when its launcher's pipe closes; it polls
# that pipe every 0.05 s. One that still runs this long after the launcher is gone was handed off.
HANDOFF_SETTLE = 1.0
# What a running owner may still wait for (see `odicto.py wait-ready --report-waiting`), with the
# exit code that goes with each state. A state counts only when the code and the marker agree.
_WAITING_CODES = {"mic": 20, "speech": 20, "speech-download": 21, "hotkeys": 22}
_WAITING_MARKER = "ODICTO-WAITING"
# A start right after an update counts these as started: a missing microphone or a model still
# downloading says nothing about the new release. Every other state rolls the update back.
_STARTED_AFTER_UPDATE = ("mic", "speech-download")
# A Mac that refused the microphone also gives "mic". The owner's own words reach only the start that
# launched it, so a later start (the install line pasted again) needs the place of the switch here.
_MAC_MICROPHONE_HINT = (" On a Mac, also open System Settings > Privacy & Security > Microphone and turn "
                        "on Odicto, or the terminal app you used to start it.")
_LAUNCH_NOTICES = {
    "mic": "Odicto is running, but it cannot hear a microphone. Connect one or choose one in "
           "Odicto Setup. Odicto tries again by itself."
           + (_MAC_MICROPHONE_HINT if sys.platform == "darwin" else ""),
    "speech": "Odicto is running, but its speech model did not load. Check the internet "
              "connection. Odicto tries again by itself.",
    "speech-download": "Odicto is running and still downloads its speech model. Dictation works "
                       "when the download ends.",
    "hotkeys": "Odicto is running, but one of its keyboard shortcuts does not work. Open Odicto "
               "Setup to see why. Odicto tries again by itself.",
}
_VERSION = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)\Z")
_RELEASE_DIR = re.compile(r"v\d+\.\d+\.\d+-[a-f0-9]{12}-[a-f0-9]{8}\Z")
_TRASH = ".trash-"
_FILE_LIST = ".odicto-files.json"  # the size and hash of every file a release was staged with
_APPLY_RESULT = "update-result.json"  # what `update --apply` did; app/managed_updates.py reads it
_DOWNLOAD_HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
                   "objects.githubusercontent.com", "github-releases.githubusercontent.com"}


class DistributionError(RuntimeError):
    pass


class BusyError(DistributionError):
    pass


class RefusedError(DistributionError):
    """The person has to do something else first. It says nothing about the release."""


def version_tuple(value: str) -> tuple[int, int, int]:
    match = _VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise DistributionError("Release tag must be vMAJOR.MINOR.PATCH")
    return tuple(int(part) for part in match.groups())


def _trusted_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return (parsed.scheme == "https" and parsed.hostname in _DOWNLOAD_HOSTS
            and parsed.username is None and parsed.password is None
            and parsed.port in (None, 443))


class _TrustedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted_url(newurl):
            raise DistributionError("Release download redirected outside GitHub")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, maximum: int) -> bytes:
    if not _trusted_url(url):
        raise DistributionError("Untrusted release download URL")
    request = urllib.request.Request(url, headers={"User-Agent": "Odicto-managed-installer/1",
                                                  "Accept": "application/vnd.github+json"})
    opener = urllib.request.build_opener(_TrustedRedirect())
    with opener.open(request, timeout=30) as response:
        data = response.read(maximum + 1)
    if len(data) > maximum:
        raise DistributionError("Release download exceeds its size limit")
    return data


@dataclass(frozen=True)
class Release:
    tag: str
    archive_url: str
    checksum_url: str

    def __post_init__(self):
        version_tuple(self.tag)
        name = f"Odicto-{self.tag}.zip"
        prefix = f"https://github.com/{REPOSITORY}/releases/download/{self.tag}/"
        if self.archive_url != prefix + name or self.checksum_url != prefix + name + ".sha256":
            raise DistributionError("Release assets must belong to the configured Odicto repository")

    @classmethod
    def from_metadata(cls, metadata: dict) -> "Release":
        tag = metadata.get("tag_name")
        version_tuple(tag)
        if metadata.get("draft") or metadata.get("prerelease"):
            raise DistributionError("Automatic updates require a stable published release")
        name = f"Odicto-{tag}.zip"
        prefix = f"https://github.com/{REPOSITORY}/releases/download/{tag}/"
        assets = metadata.get("assets")
        if not isinstance(assets, list):
            raise DistributionError("Release assets are missing")
        matches = {}
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") in (name, name + ".sha256"):
                expected = prefix + asset["name"]
                if asset.get("browser_download_url") != expected or asset["name"] in matches:
                    raise DistributionError("Release asset URL or duplicate asset is invalid")
                matches[asset["name"]] = expected
        if set(matches) != {name, name + ".sha256"}:
            raise DistributionError("Release needs its archive and SHA-256 file")
        return cls(tag, matches[name], matches[name + ".sha256"])


_UPDATE_STEPS = {"files": "Checking the installed files", "check": "Checking for updates",
                 "download": "Downloading and verifying", "install": "Installing", "verify": "Checking that it works"}


def _print_setup_address(receipt: dict) -> None:
    port = receipt.get("setup_port")
    if receipt.get("state") in ("setup-owned", "setup-reused") and type(port) is int and 0 < port <= 65535:
        print(f"If your browser did not open, enter http://127.0.0.1:{port} in its address bar.", flush=True)


class _UpdateSteps:
    """Prints one line per update step: the step name, then 'done' when the next one starts."""

    def __init__(self) -> None:
        self.open = False

    last = ""

    def __call__(self, name: str) -> None:
        self.end(" done")
        self.last = name
        print(f"  {_UPDATE_STEPS.get(name, name):<28}...", end="", flush=True)
        self.open = True

    def end(self, word: str) -> None:
        if self.open:
            print(word, flush=True)
            self.open = False


class _StageReport:
    """`update --stage-only` for Setup: one stderr line per step, and one that says why it failed.
    Setup owns the words; stdout stays the JSON answer."""

    def __init__(self) -> None:
        self.last = ""

    def __call__(self, name: str) -> None:
        self.last = name
        print(f"ODICTO-STEP {name}", file=sys.stderr, flush=True)

    def failed(self, error: Exception, releases: Path) -> None:
        full = isinstance(error, OSError) and (error.errno == errno.ENOSPC or getattr(error, "winerror", None) == 112)
        try:
            full = full or shutil.disk_usage(releases).free < LOW_DISK  # uv only says that it failed
        except OSError:
            pass
        if isinstance(error, BusyError):
            reason = "busy"
        elif full:
            reason = "space"
        elif self.last in ("check", "download") and isinstance(error, (OSError, http.client.HTTPException)):
            reason = "offline"
        else:
            reason = "prepare"
        print(f"ODICTO-FAIL {reason}", file=sys.stderr, flush=True)


def _update_result(before: dict | None, after: dict | None) -> str:
    version = (after or {}).get("version", "")
    if before and before.get("version") == version:
        return f"Odicto {version[1:]} is up to date."
    return (f"\nOdicto {version[1:]} is ready.\n"
            f"  What's new: https://github.com/{REPOSITORY}/releases/tag/{version}\n"
            "  Start it:   odicto start")


def _release_from_json(data: bytes) -> Release:
    try:
        metadata = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise DistributionError("Release metadata is invalid") from error
    if not isinstance(metadata, dict):
        raise DistributionError("Release metadata is invalid")
    return Release.from_metadata(metadata)


def latest_release(fetch: Callable = download) -> Release:
    """The manifest first. The rate-limited API is the fallback for an HTTP error or an invalid manifest.

    A connection error is not an HTTP error: offline, the API would only add a second wait."""
    try:
        return _release_from_json(fetch(RELEASE_MANIFEST, 2 * 1024 * 1024))
    except (urllib.error.HTTPError, DistributionError):
        return _release_from_json(fetch(RELEASE_API, 2 * 1024 * 1024))


def verified_archive(release: Release, fetch: Callable = download) -> tuple[bytes, str]:
    checksum = fetch(release.checksum_url, 1024).decode("ascii").strip().split()
    expected_name = f"Odicto-{release.tag}.zip"
    if len(checksum) != 2 or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum[0]) or checksum[1] != expected_name:
        raise DistributionError("Release checksum file is invalid")
    archive = fetch(release.archive_url, MAX_ARCHIVE)
    digest = hashlib.sha256(archive).hexdigest()
    if digest != checksum[0].lower():
        raise DistributionError("Release archive SHA-256 does not match")
    return archive, digest


def _archive_members(archive: zipfile.ZipFile):
    members = archive.infolist()
    if len(members) > MAX_ENTRIES or sum(item.file_size for item in members) > MAX_EXPANDED:
        raise DistributionError("Release archive expands beyond its size limit")
    seen = set()
    for member in members:
        raw_name = member.orig_filename
        path = PurePosixPath(member.filename)
        if ("\\" in raw_name or "\0" in raw_name or path.is_absolute() or any(part in ("..", ".") or ":" in part for part in path.parts)
                or not path.parts or path.parts[0] != "Odicto"):
            raise DistributionError("Unsafe path in release archive")
        mode = member.external_attr >> 16
        if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise DistributionError("Release archive contains a link or special file")
        relative = Path(*path.parts[1:])
        if not path.parts[1:]:
            if member.is_dir():
                continue
            raise DistributionError("Invalid archive root")
        first = path.parts[1].casefold()
        if first in (".env", "prompt.txt", ".venv", ".git", ".odicto-ready.json", ".odicto-managed.json",
                     ".odicto-stage-failed.json", "active.json", "pending.json") or first.startswith("dictation."):
            raise DistributionError("Release archive contains private or runtime files")
        key = relative.as_posix().casefold()
        if key in seen:
            raise DistributionError("Release archive contains duplicate paths")
        seen.add(key)
        yield member, relative


def extract_archive(contents: bytes, destination: Path) -> None:
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(contents)) as archive:
            members = list(_archive_members(archive))
            for member, relative in members:
                target = destination / relative
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(member) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    if member.external_attr >> 16 & 0o111:
                        target.chmod(target.stat().st_mode | 0o111)
    except (zipfile.BadZipFile, RuntimeError) as error:
        raise DistributionError("Release archive cannot be extracted") from error


def _file_stamp(path: Path) -> list:
    if path.is_symlink():
        return ["link", os.readlink(path)]
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return [path.stat().st_size, digest.hexdigest()]


def _release_files(directory: Path) -> dict:
    """Every file of a release folder. Python writes __pycache__ as it runs, so that is left out."""
    files = {}
    for folder, names, leaves in os.walk(directory):
        names[:] = [name for name in names if name != "__pycache__"]
        for name in leaves + [name for name in names if os.path.islink(os.path.join(folder, name))]:
            path = Path(folder, name)
            if name != _FILE_LIST:
                files[path.relative_to(directory).as_posix()] = _file_stamp(path)
    return files


def atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    with temporary.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    if os.name != "nt":
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


@contextmanager
def file_lock(path: Path):
    """Uses the same POSIX flock / Windows first-byte lock as the app."""
    handle = path.open("a+b")
    handle.seek(0)
    acquired = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError as error:
            raise BusyError(f"Another Odicto process owns {path.name}; this command has not completed. Retry when it finishes.") from error
        yield
    finally:
        if acquired:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _sddl_aces(dacl: str) -> tuple[str, list[str]]:
    """Split DACL-only SDDL into its "D:<flags>" prefix and its ACE strings. Unknown text fails closed."""
    start = dacl.find("(")
    prefix = dacl if start < 0 else dacl[:start]
    aces, depth, begin = [], 0, start
    for index in range(max(start, 0), len(dacl) if start >= 0 else 0):
        if dacl[index] == "(":
            begin = index if depth == 0 else begin
            depth += 1
        elif dacl[index] == ")":
            depth -= 1
            if depth < 0:
                break
            if depth == 0:
                aces.append(dacl[begin:index + 1])
    if not re.fullmatch(r"D:(P|AI|AR|NO_ACCESS_CONTROL)*", prefix) or depth or prefix + "".join(aces) != dacl:
        raise DistributionError("A private directory has an unrecognized access list; it was preserved")
    return prefix, aces


def _with_token_user(dacl: str, sid: str, canonical: Callable[[str], str] = lambda value: value) -> str | None:
    """Return the DACL plus one explicit inheritable full-control grant for sid, or None when that
    grant already exists. Every existing entry is kept; no other principal is added. The grant goes
    after the leading explicit denies and before inherited entries (canonical order).

    The grant does not prove effective access: Windows also applies deny entries, including ones that
    change meaning on inheritance (CREATOR OWNER) or match logon and deny-only token groups. Odicto's
    own new directories carry no deny entries (atomic protected creation); a reader that is still
    denied reports a clear access error instead of a misleading success."""
    prefix, aces = _sddl_aces(dacl)
    if "NO_ACCESS_CONTROL" in prefix:
        return None
    position = None
    for index, ace in enumerate(aces):
        fields = ace[1:-1].split(";")
        flags = {fields[1][at:at + 2] for at in range(0, len(fields[1]), 2)} if len(fields) > 1 else set()
        # Only an explicit grant that reaches every descendant counts: an inherited one (ID) can
        # vanish with the parent's list, and NP stops at the first level.
        if (len(fields) >= 6 and fields[0] == "A" and {"OI", "CI"} <= flags and not {"IO", "ID", "NP"} & flags
                and fields[2].upper() in {"FA", "0X1F01FF"} and canonical(fields[5]) == sid):
            return None
        if position is None and not (fields[0].upper() in {"D", "OD", "XD"} and "ID" not in flags):
            position = index
    position = len(aces) if position is None else position
    return prefix + "".join(aces[:position] + [f"(A;OICI;FA;;;{sid})"] + aces[position:])


def _grant_token_user(path: Path, *, create: bool = False, exist_ok: bool = False) -> None:
    """Make a Windows directory private to this account and readable when elevated files are inside.

    Python's mode 0o700 grants only SYSTEM, Administrators and OWNER RIGHTS (and Pythons without the
    CVE-2024-4030 fix inherit the parent's list instead). A file an elevated process writes belongs
    to Administrators, so this account could not read it at medium integrity. With create=True the
    directory is made atomically with an explicit protected list: those three plus this account,
    inheriting nothing. An existing directory gains one explicit inheritable grant for the token user
    (see _with_token_user for what that does not prove). SetFileSecurity writes this directory's DACL
    only: no SACL privilege, no walk over children."""
    import ctypes
    import errno
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.POINTER
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
    kernel.CreateDirectoryW.restype = wintypes.BOOL
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, pointer(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, pointer(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, pointer(ctypes.c_void_p)]
    advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, pointer(ctypes.c_void_p)]
    advapi.GetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, pointer(wintypes.DWORD)]
    advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, pointer(ctypes.c_void_p), ctypes.c_void_p]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, pointer(ctypes.c_void_p), ctypes.c_void_p]
    dacl_information = 0x4

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    def check(succeeded) -> None:
        if not succeeded:
            code = ctypes.get_last_error()
            raise DistributionError(f"This account cannot be given access to private directory {path.name} "
                                    f"(Windows error {code}); it was preserved")

    def owned_text(address: ctypes.c_void_p) -> str:
        try:
            return ctypes.wstring_at(address.value)
        finally:
            kernel.LocalFree(address)

    def sid_text(binary) -> str:
        text = ctypes.c_void_p()
        check(advapi.ConvertSidToStringSidW(binary, ctypes.byref(text)))
        return owned_text(text)

    def canonical(value: str) -> str:
        if value.startswith("S-"):
            return value
        binary = ctypes.c_void_p()
        if not advapi.ConvertStringSidToSidW(value, ctypes.byref(binary)):
            return value
        try:
            return sid_text(binary)
        finally:
            kernel.LocalFree(binary)

    def token_information(token, kind: int):
        needed = wintypes.DWORD()
        advapi.GetTokenInformation(token, kind, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(needed.value)
        check(needed.value and advapi.GetTokenInformation(token, kind, buffer, needed, ctypes.byref(needed)))
        return buffer

    def read_dacl() -> str:
        needed = wintypes.DWORD()
        advapi.GetFileSecurityW(str(path), dacl_information, None, 0, ctypes.byref(needed))
        buffer = ctypes.create_string_buffer(needed.value)
        check(needed.value and advapi.GetFileSecurityW(str(path), dacl_information, buffer, needed, ctypes.byref(needed)))
        text = ctypes.c_void_p()
        check(advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(buffer, 1, dacl_information, ctypes.byref(text), None))
        return owned_text(text)

    def with_descriptor(sddl: str, action):
        descriptor = ctypes.c_void_p()
        check(advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None))
        try:
            return action(descriptor)
        finally:
            kernel.LocalFree(descriptor)

    token = wintypes.HANDLE()
    check(advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)))
    try:
        user = token_information(token, 1)  # TOKEN_USER starts with the SID pointer
        sid = sid_text(ctypes.c_void_p.from_buffer(user).value)
    finally:
        kernel.CloseHandle(token)

    if create:
        def create_directory(descriptor) -> None:
            attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
            if kernel.CreateDirectoryW(str(path), ctypes.byref(attributes)):
                return
            code = ctypes.get_last_error()
            if code == 183 and exist_ok and path.is_dir():  # ERROR_ALREADY_EXISTS: repair it below
                return
            if code == 183:
                raise FileExistsError(errno.EEXIST, "Private directory already exists", str(path))
            raise ctypes.WinError(code)

        with_descriptor(f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)(A;OICI;FA;;;{sid})", create_directory)

    # A junction (or any reparse point) would repair its target's list, not this folder's.
    if getattr(os.lstat(path), "st_file_attributes", 0) & 0x400:
        raise DistributionError(f"Private directory {path.name} is a link; it was preserved")

    updated = _with_token_user(read_dacl(), sid, canonical)
    if updated is None:
        return
    check(with_descriptor(updated, lambda descriptor: advapi.SetFileSecurityW(str(path), dacl_information, descriptor)))
    if _with_token_user(read_dacl(), sid, canonical) is not None:
        raise DistributionError(f"Private directory {path.name} did not keep this account's access; it was preserved")


def private_directory(path: Path, *, exist_ok: bool = False, parents: bool = False) -> Path:
    """Owner-only directory: POSIX mode 0o700; on Windows an explicit protected list, made atomically,
    that also lets this same account read files an elevated process owns. Never grants any other account."""
    if os.name != "nt":
        path.mkdir(mode=0o700, exist_ok=exist_ok, parents=parents)
        return path
    if parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    _grant_token_user(path, create=True, exist_ok=exist_ok)
    return path


# Start Menu items of a managed Windows install: (file name, command, description).
SHORTCUTS = (("Odicto", "open", "Start Odicto dictation"),
             ("Odicto Setup", "setup", "Open the Odicto setup page"),
             ("Stop Odicto", "stop", "Stop Odicto dictation"))

# Values arrive in environment variables, so no path is ever quoted into the script. A refresh changes one thing:
# up to 1.14 the Odicto item ran start. Everything else in an item may be the person's own.
SHORTCUT_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$programs = $env:ODICTO_PROGRAMS
if (-not $programs) { $programs = [Environment]::GetFolderPath('Programs') }
if (-not $programs) { throw 'The Start Menu folder of this user could not be found.' }
$folder = Join-Path $programs 'Odicto'
if (-not $env:ODICTO_REFRESH -and -not (Test-Path -LiteralPath $folder)) {
    New-Item -ItemType Directory -Path $folder | Out-Null
}
$launcher = [IO.Path]::GetFullPath($env:ODICTO_LAUNCHER)
$shell = New-Object -ComObject WScript.Shell
foreach ($entry in ($env:ODICTO_SHORTCUTS | ConvertFrom-Json)) {
    $name, $command, $text = $entry
    $path = Join-Path $folder ($name + '.lnk')
    if (Test-Path -LiteralPath $path) {
        $existing = $shell.CreateShortcut($path)
        $target = [string]$existing.TargetPath
        if (-not $target -or -not [string]::Equals([IO.Path]::GetFullPath($target), $launcher,
                [StringComparison]::OrdinalIgnoreCase)) {
            Write-Output "Kept $name (it runs another program)"
            continue
        }
        if ($env:ODICTO_REFRESH) {
            if ($command -eq 'open' -and $existing.Arguments -eq 'start') {
                $existing.Arguments = $command
                $existing.Save()
                Write-Output "Start Menu: $name"
            }
            continue
        }
    } elseif ($env:ODICTO_REFRESH) { continue }
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $launcher
    $link.Arguments = $command
    $link.WorkingDirectory = $env:ODICTO_HOME
    $link.WindowStyle = 7
    $link.Description = $text
    if ($env:ODICTO_ICON) { $link.IconLocation = $env:ODICTO_ICON + ',0' }
    $link.Save()
    Write-Output "Start Menu: $name"
}
"""
_SHORTCUTS_NOW = hashlib.sha256((SHORTCUT_SCRIPT + json.dumps(SHORTCUTS)).encode()).hexdigest()


# <home>/launcher.py, the one entry point of every command, icon and sign-in entry.
LOADER = '''"""Stable entry point; the active pointer selects both app and updater."""
import json, os, re, runpy, sys
from pathlib import Path
home = Path(__file__).resolve().parent
marker = json.loads((home / '.odicto-managed.json').read_text(encoding='utf-8'))
if marker.get('schema') != 1 or marker.get('home') != str(home):
    raise SystemExit('Odicto managed-install marker is invalid')
active = json.loads((home / 'active.json').read_text(encoding='utf-8'))
name = active.get('directory', '')
if not isinstance(name, str) or not re.fullmatch(r'v[0-9]+\\.[0-9]+\\.[0-9]+-[a-f0-9]{12}-[a-f0-9]{8}', name):
    raise SystemExit('Odicto active release path is invalid')
release = home / 'releases' / name
if release.is_symlink() or release.resolve().parent != (home / 'releases').resolve():
    raise SystemExit('Odicto active release escaped its managed directory')
ready = json.loads((release / '.odicto-ready.json').read_text(encoding='utf-8'))
if ready.get('version') != active.get('version') or ready.get('directory') != name or ready.get('archive_sha256') != active.get('archive_sha256'):
    raise SystemExit('Odicto active release is not ready')
args = sys.argv[1:]
if args == ['open'] and tuple(map(int, re.findall('[0-9]+', name)[:3])) < (1, 15):
    args = ['start']  # after a rollback: the icons run a command that this release does not know
if not args or args[0] in ('start', 'setup', 'stop', 'restart', 'config', 'version', 'wait-ready', 'autostart', 'remove-autostart'):
    args = ['run', *(args or ['start'])]
script = release / 'tools' / 'distribution' / 'manager.py'
sys.argv = [str(script), '--home', str(home), *args]
runpy.run_path(str(script), run_name='__main__')
'''

# The owner's exit code when another Odicto holds the lock (app/main.py). The release is fine.
EXIT_ANOTHER_OWNER = 75
EXIT_BUSY = 76  # another command holds a lock, so nothing was tried; watch.py and Setup know it


def setup_command(home: Path) -> str:
    """The Setup command line as the user can paste it; a macOS home has a space in its path."""
    if os.name == "nt":
        return subprocess.list2cmdline([str(home / "bin" / "odicto.cmd"), "setup"])
    return shlex.join([str(home / "bin" / "odicto"), "setup"])


def _posix_norm_dir(path: str, home: str | None = None) -> str:
    """Normalize a POSIX directory path, expanding a leading ~ against home when provided."""
    if home and (path == "~" or path.startswith("~/")):
        path = home.rstrip("/") + path[1:]
    return posixpath.normpath(path)


def _macos_bash_profile(home: str | None, profile_exists: Callable[[str], bool]) -> str:
    """Return the login profile Bash already reads on macOS so we never shadow ~/.bash_login or ~/.profile."""
    if home:
        for name in (".bash_profile", ".bash_login", ".profile"):
            if profile_exists(posixpath.join(home, name)):
                return f"~/{name}"
    return "~/.bash_profile"


def path_hint(
    command_path: Path | PurePosixPath,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    profile_exists: Callable[[str], bool] | None = None,
) -> str | None:
    """Return a copy-paste PATH instruction for POSIX shells when command_path's folder is not on PATH.

    Never edits any shell profile. Preserves existing Bash login profile precedence on macOS,
    honors ZDOTDIR for zsh, and starts appended lines on a new line even when a profile lacks
    a trailing newline. Returns None on Windows, for relative paths, or when already on PATH.
    """
    target_platform = sys.platform if platform is None else platform
    if target_platform == "win32":
        return None
    target_dir = _posix_norm_dir(command_path.parent.as_posix())
    if not target_dir.startswith("/"):
        return None
    environ = os.environ if env is None else env
    home = environ.get("HOME", "").strip() or None
    if home is not None:
        home = posixpath.normpath(home)
    entries = {
        _posix_norm_dir(entry, home)
        for entry in environ.get("PATH", "").split(":")
        if entry
    }
    if target_dir in entries:
        return None
    shell_name = posixpath.basename(environ.get("SHELL", "").strip())
    default_local_bin = posixpath.normpath(f"{home}/.local/bin") if home else None
    is_default_local_bin = default_local_bin is not None and target_dir == default_local_bin
    display_dir = "~/.local/bin" if is_default_local_bin else target_dir
    if shell_name == "fish":
        add_cmd = (
            'fish_add_path "$HOME/.local/bin"'
            if is_default_local_bin
            else f"fish_add_path {shlex.quote(target_dir)}"
        )
        return f"To run 'odicto' from any terminal, add {display_dir} to PATH:\n  {add_cmd}"
    exists = os.path.exists if profile_exists is None else profile_exists
    if shell_name == "zsh":
        rc_name = ".zprofile" if target_platform == "darwin" else ".zshrc"
        zdotdir = environ.get("ZDOTDIR", "").strip()
        if zdotdir:
            zdotdir_norm = _posix_norm_dir(zdotdir, home)
            if home is not None and zdotdir_norm == home:
                profile = f"~/{rc_name}"
            else:
                profile = shlex.quote(posixpath.join(zdotdir_norm, rc_name))
        else:
            profile = f"~/{rc_name}"
    elif shell_name == "bash":
        profile = (
            _macos_bash_profile(home, exists)
            if target_platform == "darwin"
            else "~/.bashrc"
        )
    else:
        profile = "~/.profile"
    if is_default_local_bin:
        export_line = 'export PATH="$HOME/.local/bin:$PATH"'
    else:
        export_line = f'export PATH={shlex.quote(target_dir)}:"$PATH"'
    add_cmd = f"printf '\\n%s\\n' {shlex.quote(export_line)} >> {profile}"
    return f"To run 'odicto' from any terminal, add {display_dir} to PATH:\n  {add_cmd}"


def _command_from_here(home: Path, directory: Path) -> bytes:
    """odicto.cmd in directory, naming bin/odicto.cmd by the way there from its own folder (%~dp0).

    cmd.exe reads a batch file in the console's code page, so a letter outside ASCII would arrive wrong.
    The way from ~/.local/bin to the managed home leaves out the user's name, the usual place of one."""
    try:
        way = os.path.relpath(home / "bin" / "odicto.cmd", directory).replace("/", "\\")
    except ValueError:  # another drive
        way = None
    if way is None or not way.isascii():
        raise DistributionError("This folder has a letter that the Windows command line cannot read, "
                                "so the odicto command was not added")
    return f'@"%~dp0{way.replace("%", "%%")}" %*\r\n'.encode("ascii")


def default_home() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Odicto"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Odicto"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "odicto"


# The files of the private uv in <home>/tools/uv: uv itself, then uvx (optional).
PRIVATE_UV_NAMES = ("uv.exe", "uvx.exe") if os.name == "nt" else ("uv", "uvx")


def _posix_host() -> bool:
    """macOS and Linux run bin/odicto; Windows runs bin/odicto.cmd. Tests patch this to reach both."""
    return os.name != "nt"


def _runnable(candidate) -> Path | None:
    """An absolute path to a file that can run, else None."""
    path = Path(candidate) if candidate else None
    if path is not None and path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
        return path
    return None


def _private_uv(home) -> Path | None:
    """<home>/tools/uv/uv, when it is a plain file that can run and both folders above it are real folders.

    A link or a junction anywhere below the home is refused, so a stale link never runs another program.
    The home itself is the user's private folder (private_directory): a program that can change a folder
    in it between this check and the run can also change launcher.py, so this is no guard against that."""
    tools = Path(home) / "tools"
    private = tools / "uv" / PRIVATE_UV_NAMES[0]
    if not (_real_folder(tools) and _real_folder(tools / "uv")):
        return None
    try:
        info = os.lstat(private)
    except OSError:
        return None
    if stat.S_ISREG(info.st_mode) and os.access(private, os.X_OK):
        return private
    return None


def find_uv(home) -> str | None:
    """The uv that the manager keeps in the managed home, else a uv on PATH.

    The private copy comes first, so an update that a LaunchAgent or a desktop autostart starts with a
    minimal PATH still finds it. A home that has none (an older install) uses PATH.
    """
    private = _private_uv(home)
    return str(private) if private else shutil.which("uv")


def bootstrap_uv() -> Path | None:
    """The uv that this install was started with, to copy into the managed home.

    The bootstrap passes its absolute path in ODICTO_BOOTSTRAP_UV and puts its folder first on PATH. An
    older bootstrap passes nothing, and then the uv on PATH is the one. Under a launcher, uv itself sets UV
    to its own path for the processes it starts (uv releases since February 2025), so a start at sign-in without uv on PATH
    still finds it. Only an absolute path to a file that can run is used; a uv found on PATH must also be a
    real uv.exe on Windows, not a .cmd shim."""
    given = os.environ.get("ODICTO_BOOTSTRAP_UV") or ""
    running = os.environ.get("UV") or ""
    found = shutil.which("uv") or ""
    for candidate, from_path in ((given, False), (running, False), (found, True)):
        path = _runnable(candidate)
        if path is not None and not (from_path and os.name == "nt" and path.name.lower() != "uv.exe"):
            return path
    return None


def _real_folder(path) -> bool:
    """A folder that is not a symlink, a junction or another reparse point."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return (stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & 0x400)


class _BudgetEnded(Exception):
    pass


def _within(deadline: float, clock: Callable[[], float]) -> None:
    if clock() >= deadline:
        raise _BudgetEnded


# The delete code below never trusts a path it checked earlier. A folder is deleted through an
# open handle to it, so another program cannot put a link in its place between the check and the
# delete (measured on Windows: a held folder and every folder above it refuse a rename).

@contextmanager
def _held_folder(path: str):
    """Windows: hold path open and yield whether it is a real folder.

    The handle shares read and write, not delete: until it closes, nobody can rename or replace
    this folder or a folder above it, so what is listed is what was checked. A link is opened
    itself, never its target, and yields False."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # FILE_LIST_DIRECTORY; FILE_SHARE_READ | FILE_SHARE_WRITE; OPEN_EXISTING;
    # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = kernel32.CreateFileW(path, 0x0001, 0x0003, None, 3, 0x02000000 | 0x00200000, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY)
    except OSError:
        kernel32.CloseHandle(handle)
        raise
    try:
        attributes = os.fstat(descriptor).st_file_attributes
        yield bool(attributes & 0x10) and not attributes & 0x400
    finally:
        os.close(descriptor)


def _is_link(info) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _unlink(path: str) -> None:
    """Windows: remove one file or one link. A read-only file is made writable, once."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except PermissionError:
        info = os.lstat(path)
        if _is_link(info):
            os.rmdir(path)  # a folder link: this removes the link, never what it points at
        else:
            os.chmod(path, stat.S_IMODE(info.st_mode) | stat.S_IWRITE)
            os.unlink(path)


def _rmdir(path: str) -> None:
    """Windows: remove one empty folder. A read-only folder is made writable, once."""
    try:
        os.rmdir(path)
    except FileNotFoundError:
        pass
    except PermissionError:
        info = os.lstat(path)
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            raise
        os.chmod(path, stat.S_IMODE(info.st_mode) | stat.S_IWRITE)
        os.rmdir(path)


def _delete_held(path: str, deadline: float, clock: Callable[[], float], top: bool = False) -> None:
    """Windows: delete the folder at path and everything in it, while a handle holds each level."""
    _within(deadline, clock)
    with _held_folder(path) as real:
        if real:
            with os.scandir(path) as entries:
                children = []
                for entry in entries:
                    _within(deadline, clock)
                    children.append((entry.path, entry.is_dir(follow_symlinks=False)))
            for child, folder in children:
                _within(deadline, clock)
                if folder:
                    _delete_held(child, deadline, clock)
                else:
                    _unlink(child)
    _within(deadline, clock)
    if real:
        _rmdir(path)  # the handle is closed; a link put here now is removed itself by a later run
    elif top:
        raise OSError(errno.ENOTDIR, "not a real folder", path)
    else:
        _unlink(path)


def _in_folder(action, name: str, folder: int) -> None:
    """POSIX: action(name) inside the open folder. A folder that is not writable is made so, once."""
    try:
        action(name, dir_fd=folder)
    except FileNotFoundError:
        pass
    except PermissionError:
        os.fchmod(folder, stat.S_IMODE(os.fstat(folder).st_mode) | stat.S_IRWXU)
        action(name, dir_fd=folder)


def _delete_in(parent: int, name: str, deadline: float, clock: Callable[[], float], top: bool = False) -> None:
    """POSIX: delete the folder `name` inside the open folder `parent`, and everything in it.

    Every step is relative to an open folder and never goes through a link (O_NOFOLLOW)."""
    _within(deadline, clock)
    try:
        folder = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        return
    except OSError as error:
        if top or error.errno not in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
            raise
        _in_folder(os.unlink, name, parent)  # it is a link or a file now: remove that entry itself
        return
    try:
        with os.scandir(folder) as entries:
            children = []
            for entry in entries:
                _within(deadline, clock)
                children.append((entry.name, entry.is_dir(follow_symlinks=False)))
        for child, is_folder in children:
            _within(deadline, clock)
            if is_folder:
                _delete_in(folder, child, deadline, clock)
            else:
                _in_folder(os.unlink, child, folder)
    finally:
        os.close(folder)
    _within(deadline, clock)
    _in_folder(os.rmdir, name, parent)


def _delete_trash_folder(releases: str, name: str, deadline: float, clock: Callable[[], float]) -> None:
    """Delete releases/name and everything in it. Raises OSError when it is not a real folder,
    and _BudgetEnded at the first check after the deadline."""
    if os.name == "nt":
        _delete_held(os.path.join(releases, name), deadline, clock, top=True)
        return
    parent = os.open(releases, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _delete_in(parent, name, deadline, clock, top=True)
    finally:
        os.close(parent)


def _release_module(name: str, root: Path | None = None):
    """A module beside this file. The bootstrap runs this file from memory, so there it names the release folder."""
    root = root if root is not None else Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return importlib.import_module("tools.distribution." + name)


class Manager:
    def __init__(self, home: Path, *, fetch: Callable = download, installer: Callable | None = None):
        self.home = Path(home).expanduser().resolve()
        self.data = self.home / "data"
        self.releases = self.home / "releases"
        self.pointer = self.home / "active.json"
        self.marker = self.home / ".odicto-managed.json"
        self.fetch = fetch
        self.installer = installer or self._install_dependencies
        # The state a start accepted while the owner still waited ("" when it was ready); run()
        # prints the matching line. Reset at the start of every run and every launch.
        self.launch_notice = ""
        self.already_running = False  # the last start found an Odicto that ran before it
        self._waiting = "none"
        # Called with the name of a step (_UPDATE_STEPS); the CLI prints it.
        self.progress: Callable[[str], None] = lambda step: None
        self.update_log = self.data / "update.log"

    # Migration runs where only the manager is known to be importable (see bootstrap).
    private_directory = staticmethod(private_directory)

    @staticmethod
    def support(root: Path | None = None):
        return _release_module("managed_admin", root)

    @staticmethod
    def _mac_app(root: Path | None = None):
        """The module of the Odicto app, on a Mac only."""
        return _release_module("mac_app", root) if sys.platform == "darwin" else None

    def admin_enabled(self) -> bool:
        return sys.platform == "win32" and self.support().enabled(self.home)

    def bind_dependencies(self) -> None:
        """Keep supervisor identity while loading ABI-matched release dependencies."""
        directory = self.release_path(self.active())
        environment = directory / ".venv"
        configuration = environment / "pyvenv.cfg"
        if environment.resolve() != environment or environment.is_symlink() or configuration.is_symlink():
            raise DistributionError("The active Python environment has unknown ownership")
        text = configuration.read_text(encoding="utf-8")
        match = re.search(r"(?m)^(?:version_info|version)\s*=\s*(\d+)\.(\d+)", text)
        if match is None or tuple(map(int, match.groups())) != sys.version_info[:2]:
            raise DistributionError("Use the installed odicto command with the active environment's Python version")
        packages = environment / ("Lib/site-packages" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
        if not packages.is_dir() or packages.is_symlink() or packages.resolve() != packages:
            raise DistributionError("The active Python dependency directory is unavailable or unowned")
        if str(packages) not in sys.path:
            sys.path.insert(0, str(packages))

    def _migration_guard(self):
        path = self.home / "migration.json"
        if path.exists() or path.is_symlink():
            if self._read_json(path).get("state") != "complete":
                raise DistributionError("Migration is unfinished. Resume odicto migrate with the same --source before starting or changing versions")

    def initialize(self) -> None:
        if self.home.exists() and not self.marker.exists() and any(self.home.iterdir()):
            raise DistributionError("Destination is not an empty managed installation; existing files were preserved")
        private_directory(self.home, parents=True, exist_ok=True)
        if self.marker.exists():
            marker = self._read_json(self.marker)
            if marker.get("schema") != 1 or marker.get("home") != str(self.home):
                raise DistributionError("Managed-install ownership marker is invalid")
        else:
            atomic_json(self.marker, {"schema": 1, "home": str(self.home), "automatic_updates": True})
        for directory in (self.data, self.releases):
            if directory.is_symlink():
                raise DistributionError("Managed installation directories cannot be symlinks")
            private_directory(directory, exist_ok=True)

    @staticmethod
    def _read_json(path: Path) -> dict:
        try:
            if path.is_symlink():
                raise DistributionError("Managed-install metadata cannot be a symlink")
            if path.stat().st_size > 64 * 1024:
                raise DistributionError("Managed-install metadata is too large")
            value = json.loads(path.read_text(encoding="utf-8"))
        except PermissionError as error:
            raise DistributionError(
                f"This account cannot read managed-install metadata {path.name} (access denied). An elevated "
                f"step may have written it; check that {path.parent} grants this account access and has no "
                f"deny entry for it") from error
        except (OSError, ValueError) as error:
            raise DistributionError(f"Invalid managed-install metadata: {path.name}") from error
        if not isinstance(value, dict):
            raise DistributionError(f"Invalid managed-install metadata: {path.name}")
        return value

    def active(self) -> dict | None:
        if not self.pointer.exists():
            return None
        pointer = self._read_json(self.pointer)
        self.release_path(pointer)
        return pointer

    def release_path(self, record: dict) -> Path:
        version_tuple(record.get("version"))
        name = record.get("directory")
        if not isinstance(name, str) or not _RELEASE_DIR.fullmatch(name):
            raise DistributionError("Active release directory is invalid")
        directory = self.releases / name
        if directory.is_symlink() or directory.resolve().parent != self.releases.resolve():
            raise DistributionError("Active release escaped its managed directory")
        ready = self._read_json(directory / ".odicto-ready.json")
        if (ready.get("version") != record["version"] or ready.get("directory") != name
                or ready.get("archive_sha256") != record.get("archive_sha256")
                or not re.fullmatch(r"[0-9a-f]{64}", str(record.get("archive_sha256", "")))):
            raise DistributionError("Active release is not a verified ready version")
        return directory

    def environment(self) -> dict:
        environment = dict(os.environ)
        environment["ODICTO_DATA_ROOT"] = str(self.data)
        environment["ODICTO_MANAGED_HOME"] = str(self.home)
        return environment

    def ensure_private_uv(self, source: Path | None = None) -> Path | None:
        """Keep a copy of a uv in <home>/tools/uv, unless one is there: source, else the uv this install
        started with (bootstrap_uv).

        Call it with the home initialized: the home, its marker and its private-directory policy come
        first, and this makes only the two folders below it, with the same policy. The copy is made under
        a temporary name and renamed, so a stop in the middle leaves no half file that find_uv accepts.
        Returns the private uv, or None when there is no uv to copy or the copy failed (find_uv then
        falls back to PATH). A folder that is a link is refused and left as it is."""
        folder = self.home / "tools" / "uv"
        private = folder / PRIVATE_UV_NAMES[0]
        existing = _private_uv(self.home)
        if existing is not None:
            return existing
        source = source or bootstrap_uv()
        if source is None:
            return None
        for directory in (self.home / "tools", folder):
            if os.path.lexists(directory):
                if not _real_folder(directory):
                    raise DistributionError(f"{directory} is not a real folder; it was preserved")
            else:
                private_directory(directory)
        if private.is_dir() and not private.is_symlink():
            raise DistributionError(f"{private} is a folder; it was preserved")
        # uvx first and uv last: uv is the file that find_uv looks for.
        extra = source.parent / PRIVATE_UV_NAMES[1]
        pairs = ([(extra, folder / PRIVATE_UV_NAMES[1])] if extra.is_file() else []) + [(source, private)]
        try:
            for origin, destination in pairs:
                temporary = destination.with_name(destination.name + ".new-" + uuid.uuid4().hex)
                try:
                    shutil.copyfile(origin, temporary)
                    if os.name != "nt":
                        temporary.chmod(0o755)
                    os.replace(temporary, destination)
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError as error:
            self._log(f"uv was not copied into the managed home: {error}")
            return None
        self._log(f"uv copied into the managed home from {source}")
        return private

    def _install_dependencies(self, directory: Path, environment: dict) -> None:
        self.ensure_private_uv()
        uv = find_uv(self.home)
        if not uv:
            raise DistributionError("uv was not found; rerun the bootstrap installer")
        lock = directory / "tools" / "distribution" / "requirements.lock"
        if not lock.is_file():
            raise DistributionError("This release has no hash-locked dependency file")
        python = directory / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.update_log.parent.mkdir(parents=True, exist_ok=True)
        # Tool output goes to the log: a user sees steps, not package lists or Qt warnings.
        log = self.update_log.open("a", encoding="utf-8", errors="replace")
        quiet = {"stdout": log, "stderr": subprocess.STDOUT}
        try:
            log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} install {directory.name}\n")
            log.flush()
            self._install_steps(uv, lock, python, directory, environment, quiet)
        finally:
            log.close()

    def _install_steps(self, uv: str, lock: Path, python: Path, directory: Path, environment: dict,
                       quiet: dict) -> None:
        python_selection = ["--managed-python"] if sys.platform == "win32" else []
        subprocess.run([uv, "venv", *python_selection, "--python", "3.12", str(directory / ".venv")], check=True,
                       cwd=directory, env=environment, timeout=600, **quiet)
        subprocess.run([uv, "pip", "sync", "--python", str(python), "--require-hashes", str(lock)],
                       check=True, cwd=directory, env=environment, timeout=1200, **quiet)
        self.progress("verify")
        smoke_environment = dict(environment, QT_QPA_PLATFORM="offscreen")
        subprocess.run([str(python), "-I", "-c",
                        "import sys; sys.path.insert(0, sys.argv[1]); "
                        "import sounddevice, soundfile, faster_whisper, openai, platforms; "
                        "from google import genai; from config import Config; Config.validate(); "
                        "from PySide6.QtWidgets import QApplication, QLabel; "
                        "app=QApplication([]); label=QLabel('Odicto staged health check'); "
                        "label.resize(240,48); assert not label.grab().isNull()",
                        str(directory / "app")],
                       check=True, cwd=directory, env=smoke_environment, timeout=120, **quiet)
        result = subprocess.run([str(python), str(directory / "odicto.py"), "version"],
                                check=True, cwd=directory, env=environment, timeout=30,
                                capture_output=True, text=True)
        if (directory / "VERSION").read_text(encoding="utf-8").strip() not in result.stdout:
            raise DistributionError("Staged release did not report its expected version")

    def stage(self, release: Release) -> dict:
        self.progress("download")
        contents, digest = verified_archive(release, self.fetch)
        directory = self.releases / f"{release.tag}-{digest[:12]}-{uuid.uuid4().hex[:8]}"
        private_directory(directory)
        record = {"version": release.tag, "directory": directory.name, "archive_sha256": digest}
        try:
            extract_archive(contents, directory)
            actual = (directory / "VERSION").read_text(encoding="utf-8").strip()
            if actual != release.tag[1:]:
                raise DistributionError("Archive version and release tag disagree")
            capabilities = self._read_json(directory / "tools" / "distribution" / "capabilities.json")
            if (capabilities.get("schema") != 1 or capabilities.get("stable_data_root") is not True
                    or capabilities.get("setup_writer_lock") is not True):
                raise DistributionError("Release does not support coordinated managed updates")
            self.progress("install")
            self.installer(directory, self.environment())
            atomic_json(directory / _FILE_LIST, _release_files(directory))
            atomic_json(directory / ".odicto-ready.json", record)
            atomic_json(self.home / "pending.json", record)
            return record
        except Exception as error:
            atomic_json(directory / ".odicto-stage-failed.json", {"error": type(error).__name__})
            raise

    @contextmanager
    def _activation_locks(self):
        with ExitStack() as stack:
            stack.enter_context(file_lock(self.home / "launch.lock"))
            self._recover_launch_intent()
            stack.enter_context(file_lock(self.data / "setup.lock"))
            stack.enter_context(file_lock(self.data / "dictation.lock"))
            yield

    def proven(self, record: dict) -> bool | None:
        """True when every file the release was staged with is there, unchanged, and False when one is not.
        None when nobody can tell: the manager of 1.14 made no list of the files."""
        try:
            directory = self.release_path(record)
            if not os.path.lexists(directory / _FILE_LIST):
                return None
            listed = json.loads((directory / _FILE_LIST).read_bytes())
            # A link must also lead somewhere: the environment's Python lives outside the release.
            return all(_file_stamp(directory / name) == stamp and (directory / name).exists()
                       for name, stamp in listed.items())
        except (DistributionError, OSError, ValueError, AttributeError):
            return False

    def install(self) -> dict:
        """`odicto install`: the latest release with all its files. One with a missing or changed file, or
        staged before Odicto listed its files, is installed again in a new folder.
        A release that runs cannot be replaced, so that is found out before the download."""
        current = sound = None
        try:
            current = self.active()
            if current:
                self.progress("files")
                sound = self.proven(current)
        except DistributionError:
            sound = False
        try:
            with self._activation_locks():
                pass
        except BusyError:
            if current and sound is not False and (
                    version_tuple(current["version"]) >= version_tuple(latest_release(self.fetch).tag)):
                return current
            raise
        if current or sound is None:
            record = self.update(repair=sound is False)
            if record != current:
                sound = self.proven(record)  # it may have waited for days since its download
            if sound:
                return record
        self.progress("check")
        self.activate(self.stage(latest_release(self.fetch)), repair=True)
        return self.active()

    def _raw_pointer(self) -> dict:
        """active.json as it is, also when the release that it names cannot be used. Empty without one."""
        try:
            pointer = self._read_json(self.pointer)
            version_tuple(pointer.get("version"))
            return pointer
        except DistributionError:
            return {}

    def _way_back(self) -> dict | None:
        """The older release that the active one replaced, when it is still ready. After a rollback the pointer
        names the newer one instead, which may never have started."""
        pointer = self._raw_pointer()
        previous = pointer.get("previous")
        try:
            if isinstance(previous, dict) and (
                    version_tuple(previous.get("version")) < version_tuple(pointer["version"])):
                self.release_path(previous)
                return previous
        except DistributionError:
            pass
        return None

    def activate(self, record: dict, *, repair: bool = False) -> None:
        """Point the install at record. A newer version is on trial until it has started once (run). A repair
        replaces a release that is damaged, or may be, and does not end its trial. Neither such a release nor one
        that never started is kept as the way back."""
        self.release_path(record)
        with self._activation_locks():
            self._migration_guard()
            pointer = self._raw_pointer()
            try:
                old = self.active()
            except DistributionError:
                if not repair:
                    raise
                old = None
            admin_markers = [self.data / ".odicto-admin-enabled"]
            if old:
                admin_markers.append(self.release_path(old) / ".odicto-admin-enabled")
            if any(path.exists() for path in admin_markers):
                capabilities = self._read_json(self.release_path(record) / "tools/distribution/capabilities.json")
                if capabilities.get("managed_admin_mode") is not True:
                    raise DistributionError("This release cannot preserve managed administrator mode; disable Admin mode before switching")
                if any(path.exists() for path in admin_markers[1:]):
                    raise DistributionError("A release-local administrator marker has unknown managed ownership")
                if sys.platform == "win32":
                    self.support(self.release_path(record)).enabled(self.home)
            new = {key: record[key] for key in ("version", "directory", "archive_sha256")}
            newer = bool(pointer) and version_tuple(new["version"]) > version_tuple(pointer["version"])
            untried = pointer.get("trial") is True
            previous = self._way_back() if repair or (newer and untried) else old
            if previous:
                new["previous"] = {key: previous[key] for key in ("version", "directory", "archive_sha256")}
                if newer or (repair and untried):
                    new["trial"] = True
            atomic_json(self.pointer, new)

    def _in_use(self) -> bool:
        """True while Odicto or its Setup runs from this install: then no release can be switched."""
        try:
            with file_lock(self.data / "setup.lock"), file_lock(self.data / "dictation.lock"):
                return False
        except (BusyError, OSError):
            return True

    def _end_trial(self, current: dict) -> None:
        """The active release started well, so a later start does not undo it. The caller holds launch.lock,
        as activate() does."""
        try:
            atomic_json(self.pointer, {key: value for key, value in current.items() if key != "trial"})
        except OSError as error:
            self._log(f"The next start decides about the new release ({type(error).__name__})")

    def rollback(self) -> dict:
        current = self.active()
        previous = current.get("previous") if current else None
        if not isinstance(previous, dict):
            raise DistributionError("No previous ready release is available")
        self.activate(previous)
        marker = self._read_json(self.marker)
        marker["blocked_version"] = current["version"]
        atomic_json(self.marker, marker)
        return previous

    def _pending_update(self, current: dict | None, *, blocked_version=None) -> dict | None:
        """The release that waits: staged, newer than current, and still ready. One that was damaged or deleted
        does not wait, so the caller asks for the latest and stages it again."""
        try:
            pending = self._read_json(self.home / "pending.json")
            self.release_path(pending)
        except DistributionError:
            return None
        version = pending["version"]
        if version != blocked_version and (current is None or version_tuple(version) > version_tuple(current["version"])):
            return pending
        return None

    def _automatic_check_due(self, marker: dict) -> bool:
        if marker.get("automatic_updates") is False:
            return False
        last_check = marker.get("last_check", 0)
        if isinstance(last_check, (int, float)) and 0 <= time.time() - last_check < CHECK_INTERVAL:
            return False
        try:
            last_check = self._read_json(self.home / "automatic-check.json").get("checked_at", 0)
        except DistributionError:
            return True
        return not (isinstance(last_check, (int, float)) and 0 <= time.time() - last_check < CHECK_INTERVAL)

    def _start_automatic_update(self) -> None:
        launcher = self.home / "launcher.py"
        if not launcher.is_file():
            return
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        try:
            subprocess.Popen([sys.executable, str(launcher), "update", "--automatic-stage"], cwd=self.home,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
        except OSError as error:
            self._log(f"Automatic update could not start ({type(error).__name__})")

    def _watch(self, directory: Path) -> None:
        """Leave the small process behind that starts Odicto again after a crash (watch.py)."""
        script = directory / "tools" / "distribution" / "watch.py"
        # Never DETACHED_PROCESS: a venv's python.exe is a launcher that starts the real one, and Windows opens a
        # black window for a console program whose parent has no console. This gives both a console nobody sees.
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        try:
            pid = int((self.data / "dictation.pid").read_text(encoding="ascii"))
            if script.is_file():
                subprocess.Popen([sys.executable, str(script), str(self.home), str(pid)], cwd=self.home,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 **options)
        except (OSError, ValueError) as error:
            self._log(f"Odicto would not come back after a crash ({type(error).__name__})")

    def _auto_stage(self) -> None:
        """Stage off the startup path. The update lease protects in-progress release files."""
        try:
            with file_lock(self.home / "update.lock"):
                self._migration_guard()
                marker = self._read_json(self.marker)
                current = self.active()
                if current is None or not self._automatic_check_due(marker):
                    return
                release = latest_release(self.fetch)
                self._migration_guard()
                marker = self._read_json(self.marker)
                current = self.active()
                if current is None or marker.get("automatic_updates") is False:
                    return
                waiting = self._pending_update(current, blocked_version=marker.get("blocked_version"))
                if (release.tag != marker.get("blocked_version")
                        and version_tuple(release.tag) > version_tuple((waiting or current)["version"])):
                    self.stage(release)
                # Keep the automatic check timestamp separate from preferences so a download
                # never takes manager.lock or suppresses a retry after a transient failure.
                atomic_json(self.home / "automatic-check.json", {"checked_at": time.time()})
        except BusyError:
            pass
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
            self._log(f"Automatic update deferred ({type(error).__name__})")

    def update(self, *, force_check: bool = True, stage_only: bool = False, repair: bool = False) -> dict:
        """Stage and activate the latest release. A release that already waits is used when none is
        newer, when the newer one cannot be had, and by an automatic call, which asks nothing.
        repair: the active release is known to be damaged (activate)."""
        current = self.active()
        marker = self._read_json(self.marker)
        if not force_check and marker.get("automatic_updates") is False:
            return current
        waiting = self._pending_update(current, blocked_version=None if force_check else marker.get("blocked_version"))
        target = waiting
        if force_check or (waiting is None and (current is None or self._automatic_check_due(marker))):
            try:
                now = time.time()
                self.progress("check")
                release = latest_release(self.fetch)
                marker["last_check"] = now
                atomic_json(self.marker, marker)
                have = waiting or current
                if ((have is None or version_tuple(release.tag) > version_tuple(have["version"]))
                        and (force_check or release.tag != marker.get("blocked_version"))):
                    target = self.stage(release)
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as error:
                if waiting is None:
                    raise
                self._log(f"A release newer than {waiting['version']} could not be had ({type(error).__name__})")
        if target is None:
            return current
        if stage_only:
            self.release_path(target)
            return target
        self.activate(target, repair=repair)
        return self.active()

    def _referenced_releases(self) -> set[str] | None:
        """The folders the pointers name, or None when one cannot be read: then nothing is retired."""
        try:
            active = self._read_json(self.pointer)
            records = [active]
            if active.get("previous") is not None:
                records.append(active["previous"])
            pending = self.home / "pending.json"
            if os.path.lexists(pending):
                records.append(self._read_json(pending))
        except DistributionError:
            return None
        names = set()
        for record in records:
            name = record.get("directory") if isinstance(record, dict) else None
            if not isinstance(name, str) or not _RELEASE_DIR.fullmatch(name):
                return None
            names.add(name)
        return names

    def _log_size(self) -> int:
        try:
            return (self.data / "dictation.log").stat().st_size
        except OSError:
            return 0

    def _startup_lines(self, start: int, marker: str) -> list[str]:
        """The lines with marker that the owner wrote to dictation.log after offset start, from the marker on.

        A managed owner writes its output to the log, so its reason (a missing permission, a Wayland
        session) would reach the terminal only as a path. A log that shrank (a trim) is read from its
        last 64 KiB. Best effort: an unreadable log gives no lines."""
        try:
            with open(self.data / "dictation.log", "rb") as log:
                size = log.seek(0, 2)
                log.seek(start if start <= size else max(0, size - 65536))
                text = log.read(65536).decode("utf-8", "replace")
        except OSError:
            return []
        return [line[line.index(marker):] for line in text.splitlines() if marker in line]

    def _startup_refusals(self, start: int) -> list[str]:
        return self._startup_lines(start, "Cannot start Odicto [")

    def _startup_warnings(self, start: int) -> list[str]:
        """The preflight warnings of this start (a Mac microphone that macOS refuses), for the terminal."""
        marker = "Preflight warning: "
        return ["Warning: " + line[len(marker):] for line in self._startup_lines(start, marker)]

    def _log(self, text: str) -> None:
        try:
            self.update_log.parent.mkdir(parents=True, exist_ok=True)
            with self.update_log.open("a", encoding="utf-8", errors="replace") as log:
                log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
        except OSError:
            pass

    def retire_old_releases(self, *, deadline: float | None = None,
                            clock: Callable[[], float] = time.monotonic) -> list[str]:
        """Rename each release folder that nothing needs to .trash-<name>. Call it with manager.lock held.

        Kept: the active release, its previous one, the pending one, and the newest folder that is not
        ready (the evidence of a failed stage). A rename that fails is skipped: on Windows a file in use
        blocks it. Nothing is deleted here. It stops at the deadline, when one is given. It never raises."""
        retired: list[str] = []
        try:
            keep = self._referenced_releases()
            if keep is None or not _real_folder(self.releases):
                return retired
            found, unready = [], []
            for name in sorted(os.listdir(self.releases)):
                path = self.releases / name
                if not _RELEASE_DIR.fullmatch(name) or not _real_folder(path):
                    continue
                try:
                    modified = os.lstat(path).st_mtime
                except OSError:
                    continue
                found.append(name)
                if not os.path.lexists(path / ".odicto-ready.json"):
                    unready.append((modified, name))
            if unready:
                keep.add(max(unready)[1])
            for name in found:
                target = self.releases / (_TRASH + name)
                if name in keep or os.path.lexists(target):
                    continue
                if deadline is not None and clock() >= deadline:
                    break
                try:
                    os.rename(self.releases / name, target)
                except OSError:
                    continue
                retired.append(name)
                self._log(f"retired old release {name}")
        except Exception:
            pass
        return retired

    def delete_trash(self, budget: float = CLEANUP_BUDGET, *, deadline: float | None = None,
                     clock: Callable[[], float] = time.monotonic) -> int:
        """Delete the .trash-<release> folders until the budget (seconds) ends; a later run does the rest.

        Call it with manager.lock released. The time is checked before every file operation; one
        call into the file system that blocks is not interrupted. `deadline` replaces the budget
        when the retire step already used part of it. A link is removed itself, never followed.
        It never raises. Returns how many folders are gone."""
        deleted = 0
        try:
            if deadline is None:
                deadline = clock() + budget
            if not _real_folder(self.releases):
                return deleted
            for name in sorted(os.listdir(self.releases)):
                if (not name.startswith(_TRASH) or not _RELEASE_DIR.fullmatch(name[len(_TRASH):])
                        or not _real_folder(self.releases / name)):
                    continue
                if clock() >= deadline:
                    break
                try:
                    _delete_trash_folder(str(self.releases), name, deadline, clock)
                    deleted += 1
                except _BudgetEnded:
                    break
                except OSError:
                    continue
        except Exception:
            pass
        return deleted

    def _tidy_releases(self) -> None:
        """After a successful start: retire under manager.lock (skipped while another command holds it),
        then delete with the lock released. Both steps share one deadline."""
        deadline = time.monotonic() + CLEANUP_BUDGET
        try:
            with file_lock(self.home / "manager.lock"), file_lock(self.home / "update.lock"):
                self.retire_old_releases(deadline=deadline)
        except Exception:
            pass
        self.delete_trash(deadline=deadline)

    def initialize_settings(self, record: dict) -> None:
        example = self.release_path(record) / ".env.example"
        destination = self.data / ".env"
        if not destination.exists():
            contents = example.read_bytes()
            temporary = self.data / (".env.new-" + uuid.uuid4().hex)
            with temporary.open("xb") as output:
                output.write(contents)
                output.flush()
                os.fsync(output.fileno())
            try:
                os.link(temporary, destination)
            except FileExistsError:
                pass
            finally:
                temporary.unlink()

    def install_launchers(self, repair: bool = False) -> None:
        self.ensure_private_uv()
        uv = find_uv(self.home)
        if not uv:
            raise DistributionError("uv was not found; launcher creation was deferred")
        if (self.home / "bin").is_symlink():
            raise DistributionError("Launcher directory cannot be a symlink")
        # Windows PowerShell 5.1 reads a script without a byte order mark in the old code page, so a user
        # name such as José would arrive as another one: the private uv is found from the script's folder.
        private = Path(uv) == self.home / "tools" / "uv" / PRIVATE_UV_NAMES[0]
        powershell_uv = (f"(Join-Path $root 'tools\\uv\\{PRIVATE_UV_NAMES[0]}')" if private
                         else "'" + uv.replace("'", "''") + "'")
        powershell = ("$ErrorActionPreference = 'Stop'\n"
                      "$root = Split-Path -Parent $PSScriptRoot\n"
                      "$launcher = Join-Path $root 'launcher.py'\n"
                      f"& {powershell_uv} run --managed-python --python 3.12 --no-project --no-config $launcher @args\n"
                      "exit $LASTEXITCODE\n")
        shell = self._posix_launcher(uv)
        command = ('@"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" '
                   '-NoProfile -ExecutionPolicy Bypass -File "%~dp0odicto.ps1" %*\r\n')
        self._write_launchers({"launcher.py": LOADER.encode(), "bin/odicto": shell.encode(),
                               "bin/odicto.ps1": powershell.encode("utf-8" if powershell.isascii() else "utf-8-sig"),
                               "bin/odicto.cmd": command.encode()}, repair)

    def _write_launchers(self, files: dict[str, bytes], repair: bool = False) -> None:
        """Write the files that differ. One that Odicto did not write stops this. A repair moves it aside instead."""
        marker = self._read_json(self.marker)
        known = marker.get("launchers", {})
        both = dict(known)  # the older and the newer hash, for a stop in the middle
        for relative, contents in files.items():
            path = self.home / relative
            accepted = known.get(relative, [])
            accepted = [accepted] if isinstance(accepted, str) else accepted
            both[relative] = list(dict.fromkeys([*accepted, hashlib.sha256(contents).hexdigest()]))
            if path.exists() and (path.is_symlink()
                                  or hashlib.sha256(path.read_bytes()).hexdigest() not in both[relative]):
                if not repair:
                    raise DistributionError(f"Existing launcher {relative} has unknown ownership; it was preserved")
                aside, copies = f"{relative}.older", 1
                while os.path.lexists(self.home / aside):  # an earlier repair kept a file there
                    copies += 1
                    aside = f"{relative}.older{copies}"
                os.replace(path, self.home / aside)
                print(f"Odicto did not write {relative}. It is now {aside}.")
        marker["launchers"] = both
        atomic_json(self.marker, marker)
        for relative, contents in files.items():
            path = self.home / relative
            if path.exists() and path.read_bytes() == contents:
                continue  # Windows does not replace a file that a running command reads
            path.parent.mkdir(exist_ok=True)
            temporary = path.with_name(path.name + ".new-" + uuid.uuid4().hex)
            temporary.write_bytes(contents)
            if relative == "bin/odicto":
                temporary.chmod(0o755)
            os.replace(temporary, path)
        marker["launchers"] = {**known, **{relative: hashlib.sha256(contents).hexdigest()
                                           for relative, contents in files.items()}}
        atomic_json(self.marker, marker)

    def _posix_launcher(self, uv: str) -> str:
        """The text of bin/odicto. Both paths are absolute: expose_command links ~/.local/bin/odicto to this
        file, and a path taken from $0 would then point into ~/.local."""
        return ("#!/bin/sh\nset -eu\n"
                f'exec {shlex.quote(uv)} run --python 3.12 --no-project --no-config '
                f'{shlex.quote(str(self.home / "launcher.py"))} "$@"\n')

    def _owned_launcher(self) -> bytes | None:
        """The bytes of bin/odicto when Odicto wrote it (its hash is in the marker), else None."""
        path = self.home / "bin" / "odicto"
        if path.is_symlink():
            return None
        contents = path.read_bytes()
        accepted = self._read_json(self.marker).get("launchers", {}).get("bin/odicto", [])
        if isinstance(accepted, str):
            accepted = [accepted]
        return contents if hashlib.sha256(contents).hexdigest() in accepted else None

    @staticmethod
    def _launcher_uv(contents: bytes) -> Path | None:
        """The uv that a launcher runs: the word after exec, in the line `exec <uv> run ...`."""
        try:
            for line in contents.decode("utf-8").splitlines():
                if line.startswith("exec "):
                    words = shlex.split(line)
                    if len(words) > 2 and words[2] == "run":
                        return _runnable(words[1])
        except ValueError:  # not UTF-8, or not shell words
            pass
        return None

    def expose_command(self) -> Path:
        """Create a user-level convenience entry, preserving unrelated commands."""
        directory = Path.home() / ".local" / "bin"
        directory.mkdir(parents=True, exist_ok=True)
        if not _posix_host():
            command = directory / "odicto.cmd"
            target = str(self.home / "bin" / "odicto.cmd")
            whole = f'@"{target.replace("%", "%%")}" %*\r\n'.encode()  # releases up to 1.14 wrote this
            contents = whole if target.isascii() else _command_from_here(self.home, directory)
            if command.exists():
                if command.is_symlink() or command.read_bytes() not in (contents, whole):
                    raise DistributionError("An unrelated odicto command already exists; it was preserved")
                if command.read_bytes() != contents:
                    command.write_bytes(contents)
            else:
                with command.open("xb") as handle:
                    handle.write(contents)
        else:
            command = directory / "odicto"
            target = self.home / "bin" / "odicto"
            if command.exists() or command.is_symlink():
                if not command.is_symlink() or command.resolve() != target.resolve():
                    raise DistributionError("An unrelated odicto command already exists; it was preserved")
            else:
                command.symlink_to(target)
        return command

    def install_shortcuts(self, programs: Path | None = None, refresh: bool = False) -> list[str]:
        """Windows: Start Menu items that run the stable command, so no terminal is needed.

        A shortcut that already exists and runs something else (a source checkout's
        shortcut, a user's own) is preserved. A refresh only gives the Odicto item of a release
        up to 1.14 its command of today, and makes no item, because the person deleted a missing one.
        Returns one line per shortcut that it made, changed or kept.
        """
        launcher = self.home / "bin" / "odicto.cmd"
        if not launcher.is_file():
            raise DistributionError("The stable launcher is missing; shortcuts were not created")
        # A copy in the home, because a release directory goes away after later updates.
        icon = self.home / "odicto.ico"
        current = self.active()
        source_icon = self.release_path(current) / "assets" / "odicto.ico" if current else None
        marker = self._read_json(self.marker) if self.marker.exists() else {}
        present = icon.exists() or icon.is_symlink()
        owned = (present and icon.is_file() and not icon.is_symlink()
                 and hashlib.sha256(icon.read_bytes()).hexdigest() == marker.get("shortcut_icon"))
        if (owned or not present) and source_icon and source_icon.is_file():
            contents = source_icon.read_bytes()
            temporary = icon.with_name(icon.name + ".new-" + uuid.uuid4().hex)
            temporary.write_bytes(contents)
            os.replace(temporary, icon)
            owned = True
            if self.marker.exists():
                marker["shortcut_icon"] = hashlib.sha256(contents).hexdigest()
                atomic_json(self.marker, marker)
        environment = dict(os.environ, ODICTO_LAUNCHER=str(launcher), ODICTO_HOME=str(self.home),
                           ODICTO_ICON=str(icon) if owned else "",
                           ODICTO_PROGRAMS=str(programs) if programs else "",
                           ODICTO_REFRESH="1" if refresh else "",
                           ODICTO_SHORTCUTS=json.dumps(SHORTCUTS))
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                               "-Command", SHORTCUT_SCRIPT], env=environment, capture_output=True,
                              text=True, timeout=60)
        if done.returncode:
            raise DistributionError("Start Menu shortcuts were not created: "
                                    + (done.stderr.strip().splitlines() or ["unknown error"])[-1])
        if self.marker.exists():
            marker["shortcuts"] = _SHORTCUTS_NOW
            atomic_json(self.marker, marker)
        return [line for line in done.stdout.splitlines() if line.strip()]

    def make_icons(self, directory: Path, again: bool = False) -> list[str]:
        """What people click: the Odicto app of a Mac, the menu entries of a Linux desktop. One line for what was
        made, none when it was there. A deleted menu entry comes back only when asked again. On Windows the
        installer makes the Start Menu items, and here those of an older release become the ones of today."""
        if sys.platform == "win32" and self._read_json(self.marker).get("shortcuts") != _SHORTCUTS_NOW:
            with file_lock(self.home / "manager.lock"):
                self.install_shortcuts(refresh=True)
        app = self._mac_app(directory)
        if app is not None and app.ensure(self.home, directory / "assets" / "odicto.icns"):
            return ["Odicto is now an app on this Mac. Press Command + Space and type Odicto."]
        if sys.platform.startswith("linux") and self.home == default_home().resolve():
            menu = _release_module("linux_menu", directory)
            if menu.ensure(self.home, directory / "assets" / "odicto-icon-256.png", SHORTCUTS, again):
                return ["Odicto is now in the applications menu of this computer."]
        return []

    def _refresh_icons(self, directory: Path, again: bool = False) -> None:
        """After a start: an install from before the icons gets them. The start has succeeded, so nothing here fails it."""
        try:
            for line in self.make_icons(directory, again):
                print(line)
        except Exception as error:
            self._log(f"Icons were not made: {error}")

    def _refresh_sign_in(self, directory: Path) -> None:
        """After a start on Windows: the startup file of a release up to 1.14 opens a black window at every
        sign-in, and a shortcut takes its place. Like the icons, it never fails the start."""
        if sys.platform != "win32":
            return
        try:
            self.support()._autostart(directory).refresh(self.home)
        except Exception as error:
            self._log(f"The startup entry was not changed: {error}")

    def open(self) -> int:
        """A click on the Odicto icon: start Odicto. When it runs already, or cannot start, open Setup."""
        app, command = self._mac_app(), "start"
        if app is not None:
            if app.inside() and app.serve(self.home):
                return 0  # a command from a terminal opened the app
            if app.click(self.home):
                return 0  # the app runs this command again, with its own permissions
            command = "setup" if not app.permitted() else "restart" if app.orphaned(self.data) else "start"
        code = self._attempt([command], automatic_updates=True)
        if command != "setup" and code != EXIT_BUSY and (code or self.already_running):
            code = self._attempt(["setup"], automatic_updates=True)
        return 0 if code == EXIT_BUSY else code  # another click, or another command, is on its way

    def _crashed(self) -> bool:
        """The number of the last Odicto is still there and no program has it: a stop removes the file."""
        try:
            return not self._pid_alive(int((self.data / "dictation.pid").read_text(encoding="ascii")))
        except (OSError, ValueError):
            return False

    def run(self, command: list[str], *, automatic_updates: bool = True, install_waiting: bool = False,
            after_crash: bool = False) -> int:
        if not command or command[0] not in {"start", "setup", "stop", "restart", "status", "config", "version", "wait-ready", "autostart", "remove-autostart", "--help", "-h"}:
            raise DistributionError("Unsupported managed Odicto command")
        app = self._mac_app()
        if app is not None and command[0] in app.COMMANDS:
            flags = [flag for flag, on in (("--no-auto-updates", not automatic_updates),
                                           ("--install-waiting", install_waiting),
                                           ("--after-crash", after_crash)) if on]
            code = app.forward(self.home, command, flags)
            if code is not None:
                return code
        self.launch_notice = ""
        self.already_running = False
        check_after_start = False
        self.rolled_back = ""  # the version that did not start
        self.initialize()
        if command[0] not in {"status", "version", "stop", "wait-ready", "--help", "-h"}:
            self._migration_guard()
        with ExitStack() as launch:
            with file_lock(self.home / "manager.lock"):
                if command[0] not in {"status", "version", "stop", "wait-ready", "--help", "-h"}:
                    self._migration_guard()
                before = self.active()
                if (automatic_updates or install_waiting) and command[0] == "start" and before is not None:
                    try:
                        marker = self._read_json(self.marker)
                        # install_waiting: the user asked, so neither the switch nor a rollback holds it back.
                        if install_waiting or marker.get("automatic_updates") is not False:
                            blocked = None if install_waiting else marker.get("blocked_version")
                            pending = self._pending_update(before, blocked_version=blocked)
                            if pending:
                                self.activate(pending)
                            elif automatic_updates:
                                check_after_start = self._automatic_check_due(marker)
                    except (RuntimeError, OSError, ValueError) as error:
                        print(f"Update deferred ({type(error).__name__}); keeping {before['version']}.",
                              file=sys.stderr)
                current = self.active()
                if current is None:
                    raise DistributionError("No active release; run install first")
                directory = self.release_path(current)
                if command[0] in {"start", "setup", "restart", "stop"}:
                    launch.enter_context(file_lock(self.home / "launch.lock"))
                    if after_crash and not self._crashed():
                        return EXIT_BUSY  # a person stopped or started Odicto since watch.py looked
                    if command[0] == "stop" and not self.admin_enabled():
                        self._recover_launch_intent()
                # The start of a release on trial must show that it works, or the rollback below applies
                # (_STARTED_AFTER_UPDATE). Any other start accepts every waiting state, and so does one
                # that no rollback could follow.
                strict = (command[0] == "start" and current.get("trial") is True and not self._in_use()
                          and self._way_back() is not None)
            try:
                result = self._carry_out(command, directory, strict)
            except Exception as error:
                if not strict or isinstance(error, (BusyError, RefusedError)):
                    raise
                print(f"Odicto: {error}", file=sys.stderr)
                result = 1
            if (result == 0 and command[0] in {"start", "restart"} and current.get("trial")
                    and self.launch_notice in ("", *_STARTED_AFTER_UPDATE)):
                self._end_trial(current)
        if result == 0 and command[0] in {"start", "restart"} and not self.already_running:
            self._watch(directory)
        if result == 0 and self.launch_notice in _LAUNCH_NOTICES:
            print(_LAUNCH_NOTICES[self.launch_notice], file=sys.stderr)
        if result == EXIT_ANOTHER_OWNER and command[0] in {"start", "restart"}:
            print("Another copy of Odicto is running. Quit it, then start Odicto again.", file=sys.stderr)
        elif result and strict:
            self._give_up_trial(current)
        elif result == 0 and command[0] == "start":
            self._tidy_releases()
            self._refresh_launchers()
            self._refresh_icons(directory)
            self._refresh_sign_in(directory)
            if check_after_start:
                self._start_automatic_update()
        return result

    def _carry_out(self, command: list[str], directory: Path, strict: bool) -> int:
        """Run one command of the release that run() has chosen."""
        python = self._python(directory)
        admin = self.admin_enabled()
        if (not admin and sys.platform == "win32" and command[0] in {"start", "restart"}
                and self.support().elevated(directory)):
            raise RefusedError("Admin mode is off. Run odicto start from a normal terminal")
        if admin and command[0] in {"stop", "restart"}:
            result = self.support().stop(self, directory)
            if not result:
                try:
                    self._recover_launch_intent()
                except BusyError:
                    if command[0] != "stop":
                        raise
                    print("Odicto stopped; startup supervisor cleanup still defers another launch.", file=sys.stderr)
            if result or command[0] == "stop":
                return result
            command = ["start", *command[1:]]
        if admin and command[0] == "start" and not self.support().elevated(directory):
            return self._launch_admin(directory, python, strict)
        if command[0] in {"start", "setup", "restart"}:
            return self._launch(directory, python, command[0], strict=strict)
        return subprocess.run([str(python), str(directory / "odicto.py"), *command],
                              cwd=directory, env=self.environment()).returncode

    def _give_up_trial(self, current: dict) -> bool:
        """The release on trial cannot start: the one before it is active again. False when that was not possible."""
        if current.get("trial") is not True or self._way_back() is None:
            return False
        try:
            with file_lock(self.home / "manager.lock"):
                if self.active()["directory"] != current["directory"]:
                    return False  # another command has switched
                self.rollback()
        except BusyError:
            print("The new runtime still owns its lock; rollback was deferred.", file=sys.stderr)
            return False
        except (RuntimeError, OSError, ValueError) as error:
            print(f"Odicto could not go back to the previous version: {error}", file=sys.stderr)
            return False
        self.rolled_back = current["version"][1:]
        print("The new release did not start; the previous version is active again.", file=sys.stderr)
        return True

    def apply_update(self, *, reopen_port: int | None = None) -> int:
        """`update --apply`, for Setup and the tray: close Odicto, install the release that waits, start
        it, and leave one sentence about it in update-result.json. Setup starts this and closes itself;
        with reopen_port it is opened again there."""
        self.initialize()
        with ExitStack() as one:
            try:
                one.enter_context(file_lock(self.home / "apply.lock"))
            except BusyError:
                return 0  # the other one reports
            self.update_log.parent.mkdir(parents=True, exist_ok=True)
            with self.update_log.open("a", encoding="utf-8", errors="replace") as log, \
                    redirect_stdout(log), redirect_stderr(log):
                print(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} install the waiting release", flush=True)
                closed = self._setup_closed()
                outcome = self._apply(closed)
                if outcome:
                    version, ok, message = outcome
                    print(message)
                    atomic_json(self.home / _APPLY_RESULT,
                                {"version": version, "ok": ok, "message": message, "time": time.time()})
                if reopen_port and closed:
                    os.environ["ODICTO_SETUP_REOPEN"] = str(reopen_port)  # same port, no new browser tab
                    self._attempt(["setup"])
        return 0 if outcome is None or outcome[1] else 1

    def _setup_closed(self) -> bool:
        deadline = time.monotonic() + SETUP_CLOSE_WAIT_S
        while True:
            try:
                with file_lock(self.data / "setup.lock"):
                    return True
            except BusyError:
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.25)

    def _attempt(self, command: list[str], **options) -> int:
        """run() for a caller that has more to do whatever happens."""
        try:
            return self.run(command, **{"automatic_updates": False, **options})
        except Exception as error:
            print(f"Odicto: {error}", file=sys.stderr)
            return EXIT_BUSY if isinstance(error, BusyError) else 1

    def _apply(self, setup_closed: bool) -> tuple[str, bool, str] | None:
        """(version, installed and running, sentence for the user), or None when nothing waits."""
        try:
            current = self.active()
            waiting = self._pending_update(current)
        except (DistributionError, ValueError) as error:
            print(f"Odicto: {error}")
            return None
        if current is None or waiting is None:
            return None
        old, new = current["version"][1:], waiting["version"][1:]
        kept = f"Odicto {new} was not installed. Odicto {old} still works."
        if not setup_closed:
            return new, False, (f"Odicto {new} was not installed, because Setup stayed open. "
                                "Close every Setup tab, then try again.")
        try:
            self.bind_dependencies()
            directory = self.release_path(current)
            if sys.platform == "win32" and not self.admin_enabled() and self.support().elevated(directory):
                return new, False, (f"Odicto {new} was not installed. Open Odicto Setup from the Start "
                                    "menu, then try again.")
            if self.run(["stop"]):
                return new, False, (f"Odicto {new} was not installed, because Odicto did not close. "
                                    "Quit Odicto, then try again.")
        except (RuntimeError, OSError, ValueError, ImportError, subprocess.SubprocessError) as error:
            print(f"Odicto: {error}")
            return new, False, kept
        code = self._attempt(["start"], install_waiting=True)
        failed, active = self.rolled_back, self.active()
        # A check may have brought a newer release than the one that waited: name what was really tried.
        new = failed or (new if active["directory"] == current["directory"] else active["version"][1:])
        if active["directory"] == current["directory"]:
            if code:  # a rollback, or a start that raised: bring the old release back up
                code = self._attempt(["start"])
            if code and code != EXIT_ANOTHER_OWNER:
                return new, False, (f"Odicto {new} was not installed. Odicto {old} is still here, but it "
                                    "did not start. Open Setup and press Start.")
            return new, False, f"Odicto {new} did not start. Odicto {old} still works." if failed else kept
        if code == EXIT_ANOTHER_OWNER:
            return new, False, (f"Odicto {new} is installed. Another copy of Odicto is running. "
                                "Quit it, then start Odicto.")
        if code:
            return new, False, f"Odicto {new} did not start. Restart your computer, then open Setup."
        try:
            with file_lock(self.home / "manager.lock"):
                marker = self._read_json(self.marker)
                if marker.pop("blocked_version", None) is not None:
                    atomic_json(self.marker, marker)
        except (DistributionError, OSError) as error:
            print(f"Odicto: {error}")
        return new, True, f"Odicto {new} is installed."

    def _refresh_launchers(self) -> None:
        """After a successful start: a home that an older manager set up gets the launcher.py of today. On
        macOS and Linux it also gets its private uv copy and launchers that work through the
        ~/.local/bin/odicto link (the old text took its folder from $0).

        The source is the uv that ran this start: UV, which uv sets for the processes it starts, else the
        uv named in the launcher, which Odicto wrote (its hash is in the marker). ODICTO_BOOTSTRAP_UV is
        not read here: it belongs to the bootstrap's process, and a copy of it in a shell would be stale.
        A launcher that Odicto did not write is kept. The launcher is rewritten only after the private copy
        exists, so a failed copy leaves a launcher that works. Best effort: the start has already
        succeeded, nothing here may change its result, and a later start tries again."""
        try:
            script = self.home / "launcher.py"
            if script.is_file() and script.read_bytes() != LOADER.encode():
                with file_lock(self.home / "manager.lock"):
                    self._write_launchers({"launcher.py": LOADER.encode()})
            if not _posix_host():
                return
            owned = self._owned_launcher()
            if owned is None:
                return
            private = _private_uv(self.home)
            if private is not None and owned == self._posix_launcher(str(private)).encode():
                return
            source = _runnable(os.environ.get("UV") or "") or self._launcher_uv(owned)
            if source is None and private is None:
                return
            with file_lock(self.home / "manager.lock"), file_lock(self.home / "update.lock"):
                if self.ensure_private_uv(source) is None:
                    return
                self.install_launchers()
            self._log("Launchers refreshed after the start")
        except Exception as error:
            self._log(f"Launchers were not refreshed: {error}")

    def configure_admin(self, enabled: bool) -> None:
        if sys.platform != "win32":
            raise DistributionError("Admin mode is available only on Windows")
        self.initialize()
        self._migration_guard()
        with file_lock(self.home / "manager.lock"), file_lock(self.home / "launch.lock"):
            self._migration_guard()
            self._recover_launch_intent()
            directory = self.release_path(self.active())
            support = self.support()
            if support.enabled(self.home) == enabled:
                return
            if support.stop(self, directory):
                raise DistributionError("Odicto did not stop; administrator mode was preserved")
            with file_lock(self.data / "dictation.lock"):
                support.assert_inactive(self.data, directory, allow_setup=True)
                support.helper(self, "Enable" if enabled else "Disable")
                if support.enabled(self.home) != enabled:
                    raise DistributionError("Administrator mode did not read back correctly")

    def _sweep_admin_results(self) -> None:
        """Delete result files that earlier admin launches left behind. The caller holds launch.lock,
        so no launch of this home is in flight; a result file only matters to the launch that made it."""
        try:
            for path in self.home.glob("admin-result-*.json"):
                if (re.fullmatch(r"admin-result-[a-f0-9]{32}\.json", path.name)
                        and path.is_file() and not path.is_symlink()):
                    path.unlink(missing_ok=True)
        except OSError:
            pass

    def _launch_admin(self, directory: Path, python: Path, strict: bool = True) -> int:
        self._sweep_admin_results()
        self._recover_launch_intent()
        state = self._started_state(directory, python, strict=strict)
        if state != "none":
            self.launch_notice = state if state in _WAITING_CODES else ""
            self.already_running = True
            return 0
        token = uuid.uuid4().hex
        intent = self.home / "launch-intent.json"
        request = self.home / "admin-request.json"
        result_path = self.home / ("admin-result-" + token + ".json")
        if request.exists() or request.is_symlink():
            previous = self._read_json(request)
            previous_token = previous.get("token", "")
            if (previous.get("schema") != 1 or previous.get("home") != str(self.home)
                    or not isinstance(previous_token, str) or not re.fullmatch(r"[a-f0-9]{32}", previous_token)
                    or previous.get("state") not in {"pending", "claimed", "released", "cancelled"}):
                raise DistributionError("Administrator startup request has unknown ownership; it was preserved")
        reservation = {"token": token, "directory": directory.name, "supervisor_pid": os.getpid(),
                       "child_pid": None, "receipt": "launch-receipt-" + token + ".json"}
        with file_lock(self.home / "launch-intent.lock"):
            atomic_json(intent, reservation)
            atomic_json(request, {"schema": 1, "home": str(self.home), "token": token, "directory": directory.name,
                                  "launcher_pid": os.getpid(), "state": "pending", "strict": bool(strict)})
        try:
            self.support().start_task(self.home, directory)
            deadline = time.monotonic() + STARTUP_TIMEOUT + CANCEL_TIMEOUT
            while time.monotonic() < deadline:
                if result_path.exists():
                    try:
                        result = self._read_json(result_path)
                    finally:
                        try:
                            result_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                    if result.get("token") != token or type(result.get("code")) is not int:
                        raise DistributionError("Administrator startup result is invalid")
                    notice = result.get("notice")
                    self.launch_notice = notice if isinstance(notice, str) and notice in _WAITING_CODES else ""
                    if result["code"]:
                        print(f"Odicto did not start through admin mode (code {result['code']}); "
                              f"see {self.data / 'dictation.log'}.", file=sys.stderr)
                    return result["code"]
                time.sleep(0.1)
            raise DistributionError("Windows did not start Odicto in time. Try again in a minute")
        except Exception:
            with file_lock(self.home / "launch-intent.lock"):
                state = self._read_json(request)
                if state.get("state") != "released":
                    state["state"] = "cancelled"
                atomic_json(request, state)
                if state.get("supervisor_pid") is None:
                    intent.unlink(missing_ok=True)
            raise

    def admin_task(self) -> int:
        """Task Scheduler entry. Claim only the medium launcher's current reservation."""
        active = self.active()
        directory = self.release_path(active)
        support = self.support()
        if not self.admin_enabled() or not support.elevated(directory):
            raise DistributionError("The managed administrator task requires its enabled elevated owner")
        with file_lock(self.home / "admin-task.lock"):
            request = self.home / "admin-request.json"
            with file_lock(self.home / "launch-intent.lock"):
                value = self._read_json(request)
                token = value.get("token", "")
                if (value.get("schema") != 1 or value.get("state") != "pending"
                        or value.get("home") != str(self.home)
                        or value.get("directory") != directory.name or not re.fullmatch(r"[a-f0-9]{32}", token)):
                    raise DistributionError("Administrator startup reservation is invalid or cancelled")
                reservation = self._read_json(self.home / "launch-intent.json")
                if (reservation.get("token") != token or reservation.get("directory") != directory.name
                        or not self._pid_alive(reservation.get("supervisor_pid"))):
                    raise DistributionError("Administrator startup supervisor no longer owns its reservation")
                value.update(state="claimed", supervisor_pid=os.getpid())
                atomic_json(request, value)
                reservation["supervisor_pid"] = os.getpid()
                atomic_json(self.home / "launch-intent.json", reservation)
            # A request without the field comes from a launcher that predates it: it stays strict.
            strict = value.get("strict") is not False
            self.launch_notice = ""
            state = self._started_state(directory, self._python(directory), strict=strict)
            if state != "none":
                with file_lock(self.home / "launch-intent.lock"):
                    current = self._read_json(request)
                    if (current.get("token") != token or current.get("state") != "claimed"
                            or not self._pid_alive(current.get("launcher_pid"))):
                        raise DistributionError("Administrator startup was cancelled")
                    current["state"] = "released"
                    atomic_json(request, current)
                    (self.home / "launch-intent.json").unlink()
                result = 0
                self.launch_notice = state if state in _WAITING_CODES else ""
            else:
                result = self._launch(directory, self._python(directory), "start", reservation=reservation,
                                      strict=strict)
            payload = {"token": token, "code": result}
            if result == 0 and self.launch_notice in _WAITING_CODES:
                payload["notice"] = self.launch_notice
            atomic_json(self.home / ("admin-result-" + token + ".json"), payload)
            return result

    @staticmethod
    def _python(directory: Path) -> Path:
        return directory / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    @staticmethod
    def _pid_alive(pid) -> bool:
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            return True
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return ctypes.get_last_error() != 87
            try:
                code = ctypes.c_uint32()
                return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
            finally:
                kernel.CloseHandle(handle)
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return True

    def _recover_launch_intent(self) -> None:
        intent = self.home / "launch-intent.json"
        if not intent.exists():
            return
        with file_lock(self.home / "launch-intent.lock"):
            record = self._read_json(intent)
            token = record.get("token", "")
            if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
                raise DistributionError("The pending startup reservation is invalid; it was preserved")
            receipt = self.home / ("launch-receipt-" + token + ".json")
            if record.get("receipt") != receipt.name:
                raise DistributionError("The pending startup receipt is invalid; it was preserved")
            request_path = self.home / "admin-request.json"
            if request_path.exists():
                request_owner = self._read_json(request_path)
                if (request_owner.get("token") == token
                        and self._pid_alive(record.get("supervisor_pid"))):
                    raise BusyError("The administrator startup supervisor still owns its reservation")
            if receipt.exists():
                child = self._read_json(receipt)
                safe = child.get("token") == token and (
                    child.get("state") == "setup-owned" or not self._pid_alive(child.get("pid")))
                if not safe and child.get("token") == token and child.get("state") == "owner-starting":
                    active = self.active()
                    if active and active["directory"] == record.get("directory"):
                        directory = self.release_path(active)
                        request = request_path
                        admin_release = None
                        if request.exists():
                            state = self._read_json(request)
                            if state.get("token") == token:
                                admin_release = (
                                    state.get("schema") == 1 and state.get("home") == str(self.home)
                                    and state.get("directory") == record.get("directory")
                                    and state.get("supervisor_pid") == record.get("supervisor_pid")
                                    and state.get("state") == "released"
                                )
                        if admin_release is not None:
                            safe = admin_release
                        else:
                            # A launcher killed after it handed off may have left an owner that
                            # still waits for a microphone or its speech model. It must not block
                            # `odicto stop` and updates for ever, but a waiting owner counts only
                            # with proof of the hand-off; a ready owner is the rule from before.
                            state = self._started_state(directory, self._python(directory), token, strict=False)
                            safe = state == "ready" or (state != "none" and self._outlived_its_launcher(record, child))
            else:
                safe = not self._pid_alive(record.get("supervisor_pid")) and (
                    record.get("child_pid") is None or not self._pid_alive(record.get("child_pid")))
            if not safe:
                raise BusyError("A managed startup has not confirmed exit; activation and rollback remain deferred")
            intent.unlink()
            receipt.unlink(missing_ok=True)

    def _outlived_its_launcher(self, record: dict, child: dict) -> bool:
        """True when the child still runs a moment after its supervising launcher is gone.

        Without the hand-off byte the child exits when the launcher's pipe closes
        (`odicto.py`, `_managed_startup_guard`), so a survivor was handed off."""
        if self._pid_alive(record.get("supervisor_pid")):
            return False
        time.sleep(HANDOFF_SETTLE)
        return self._pid_alive(child.get("pid"))

    def _startup_state(self, directory: Path, python: Path, token: str = "") -> str:
        """`ready`, `mic`, `speech`, `speech-download` or `none`, from one `wait-ready` probe.

        A waiting state counts only when the exit code and the `ODICTO-WAITING` line agree. A probe
        that cannot run, times out, or ends with any other code is `none`."""
        if token:
            # Wait for this launch to publish its first heartbeat before
            # spawning a verifier. A matching heartbeat may report waiting or ready.
            try:
                health = self._read_json(self.data / "dictation-health.json")
            except DistributionError:
                return "none"
            if health.get("launch_token") != token:
                return "none"
        command = [str(python), str(directory / "odicto.py"), "wait-ready", "--timeout", "0",
                   "--report-waiting", "--expected-root", str(directory)]
        if token:
            command += ["--launch-token", token]
        try:
            done = subprocess.run(command, cwd=directory, env=self.environment(), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=15, encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError):
            return "none"
        if done.returncode == 0:
            return "ready"
        text = getattr(done, "stdout", None)
        if done.returncode not in _WAITING_CODES.values() or not isinstance(text, str):
            return "none"
        marks = [words for words in (line.split() for line in text.splitlines())
                 if words[:1] == [_WAITING_MARKER]]
        if len(marks) == 1 and len(marks[0]) == 2 and _WAITING_CODES.get(marks[0][1]) == done.returncode:
            return marks[0][1]
        return "none"

    def _ready(self, directory: Path, python: Path, token: str = "") -> bool:
        """The strict question: is the owner fully ready. A waiting owner is kept in `_waiting`
        for `_started_state`, so one probe answers both questions."""
        state = self._startup_state(directory, python, token)
        self._waiting = state if state in _WAITING_CODES else "none"
        return state == "ready"

    def _started_state(self, directory: Path, python: Path, token: str = "", *, strict: bool = True) -> str:
        """What counts as started: `ready`, or a waiting state (only some when strict); else `none`."""
        self._waiting = "none"
        if self._ready(directory, python, token):
            return "ready"
        return "none" if strict and self._waiting not in _STARTED_AFTER_UPDATE else self._waiting

    def _launch(self, directory: Path, python: Path, command: str, *, reservation: dict | None = None,
                strict: bool = True) -> int:
        intent = self.home / "launch-intent.json"
        if reservation is None:
            self._recover_launch_intent()
        if command == "restart":
            result = subprocess.run([str(python), str(directory / "odicto.py"), "stop"],
                                    cwd=directory, env=self.environment()).returncode
            if result:
                return result
            command = "start"
        if reservation is None and command == "start":
            state = self._started_state(directory, python, strict=strict)
            if state != "none":
                self.launch_notice = state if state in _WAITING_CODES else ""
                self.already_running = True
                return 0
        token = reservation["token"] if reservation else uuid.uuid4().hex
        receipt = self.home / ("launch-receipt-" + token + ".json")
        if reservation is None:
            atomic_json(intent, {"token": token, "directory": directory.name,
                                 "supervisor_pid": os.getpid(), "child_pid": None, "receipt": receipt.name})
        self.launch_notice = ""
        environment = self.environment()
        environment["ODICTO_LAUNCH_TOKEN"] = token
        environment["ODICTO_LAUNCH_RECEIPT"] = str(receipt)
        process = None
        confirmed = False
        log_start = self._log_size()
        try:
            options = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
            process = subprocess.Popen([str(python), str(directory / "odicto.py"),
                                        "_managed-owner" if command == "start" else "_managed-setup"],
                                       cwd=directory, env=environment, stdin=subprocess.PIPE, **options)
            child_reservation = self._read_json(intent)
            child_reservation["child_pid"] = process.pid
            atomic_json(intent, child_reservation)
            with file_lock(self.home / "launch-intent.lock"):
                if reservation is not None and self._read_json(self.home / "admin-request.json").get("state") != "claimed":
                    raise OSError("Administrator startup was cancelled")
                process.stdin.write(b"S")
                process.stdin.flush()
            began = time.monotonic()
            deadline = began + STARTUP_TIMEOUT
            while time.monotonic() < deadline:
                if reservation is not None:
                    state = self._read_json(self.home / "admin-request.json")
                    if state.get("state") != "claimed" or not self._pid_alive(state.get("launcher_pid")):
                        return 1
                status = process.poll()
                setup = {}
                if command == "setup" and receipt.exists():
                    state = self._read_json(receipt)
                    if state.get("token") == token:
                        setup = state
                if status is not None:
                    confirmed = True
                    if command == "setup" and status == 0:
                        _print_setup_address(setup)
                    if command == "start" and status != EXIT_ANOTHER_OWNER:
                        for line in self._startup_refusals(log_start):
                            print(line, file=sys.stderr)
                        print(f"Odicto exited during startup (code {status}); see {self.data / 'dictation.log'}.",
                              file=sys.stderr)
                    return status if status else (0 if command == "setup" else 1)
                owned_setup = setup.get("state") == "setup-owned"
                accepted = "none"
                if command == "start":
                    accepted = self._started_state(directory, python, token, strict=strict)
                    if accepted == "speech-download" and time.monotonic() - began < DOWNLOAD_ACCEPT_SECONDS:
                        accepted = "none"
                if owned_setup or accepted != "none":
                    with file_lock(self.home / "launch-intent.lock"):
                        if reservation is not None:
                            state = self._read_json(self.home / "admin-request.json")
                            if state.get("state") != "claimed" or not self._pid_alive(state.get("launcher_pid")):
                                return 1
                        process.stdin.write(b"R")
                        process.stdin.flush()
                        if reservation is not None:
                            state["state"] = "released"
                            atomic_json(self.home / "admin-request.json", state)
                    process.stdin.close()
                    confirmed = True
                    self.launch_notice = accepted if accepted in _WAITING_CODES else ""
                    if owned_setup:
                        _print_setup_address(setup)
                    if command == "start":
                        for line in self._startup_warnings(log_start):
                            print(line, file=sys.stderr)
                    return 0
                time.sleep(0.1)
            print("Odicto did not complete startup; cancelling the unconfirmed child.", file=sys.stderr)
            return 1
        except (OSError, subprocess.SubprocessError) as error:
            print(f"Odicto startup failed ({type(error).__name__}).", file=sys.stderr)
            return 1
        finally:
            if process is None:
                confirmed = True
            elif not confirmed:
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
                try:
                    process.wait(timeout=CANCEL_TIMEOUT)
                    confirmed = True
                except subprocess.TimeoutExpired:
                    print("The startup child has not confirmed exit; activation and rollback remain deferred.", file=sys.stderr)
            if confirmed:
                intent.unlink(missing_ok=True)
                receipt.unlink(missing_ok=True)


class _Parser(argparse.ArgumentParser):
    """Errors name the way to the full command list instead of a bare usage line."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f"odicto: error: {message}\nRun 'odicto --help' to see every command.\n")


class _HelpShown(Exception):
    """Help was printed. The caller must not run the command."""


class _HelpAction(argparse.Action):
    """-h / --help, and every prefix argparse accepts (--h, --he, --hel).

    It raises instead of exiting, so a caller can tell "help was shown" from "the
    arguments are valid" without comparing strings with the spellings it knows.
    """

    def __init__(self, option_strings, dest=argparse.SUPPRESS, default=argparse.SUPPRESS, help=None):
        super().__init__(option_strings=option_strings, dest=dest, default=default, nargs=0, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        parser.print_help()
        raise _HelpShown


class _AppParser(_Parser):
    """The parser of the application commands. Its subcommands are built from this class too."""

    def __init__(self, **kwargs):
        kwargs["add_help"] = False
        super().__init__(**kwargs)
        self.add_argument("-h", "--help", action=_HelpAction, help="show this help message and exit")


def _guide(home: Path) -> str:
    """The text of `odicto --help`: every command, grouped by what you want to do."""
    command = home / "bin" / ("odicto.cmd" if os.name == "nt" else "odicto")
    return f"""\
Odicto - voice dictation for your desktop.

Everyday commands:
  odicto setup             Open the settings page in your browser
  odicto open              Start dictation, or open the settings page when it runs
  odicto start             Start dictation in the background
  odicto stop              Stop dictation
  odicto restart           Stop, then start again (no update check)
  odicto config            Show the main settings and where each value came from
  odicto version           Show the Odicto version
  odicto run status        Show runtime status: running, microphone, problems

Updates:
  odicto update            Apply a ready update, or check for a newer one
  odicto check             Print the latest release tag; change nothing
  odicto stage             Download and verify a version without switching to it
  odicto rollback          Go back to the previous version
  odicto auto-updates on|off
                           Turn the automatic update check on or off
  odicto status            Show the installed and the previous release

Start at sign-in (also a switch on the Home page of 'odicto setup'):
  odicto autostart         Start Odicto when you sign in
  odicto remove-autostart  Stop starting Odicto when you sign in

Windows only:
  odicto admin on|off      Let Odicto type into windows that run as administrator.
                           When the mode changes, Windows asks you to approve it and
                           dictation is left stopped: run 'odicto start' afterwards.

Moving from a source checkout:
  odicto migrate --source PATH --check    Look first; changes nothing
  odicto migrate --source PATH            Apply, or resume, the move

Other:
  odicto help [command]    Show this guide, or the help for one command
  odicto <command> --help  Show the help for one command. It never runs the command.
  odicto install           Installs or repairs the managed release (the installer runs it)
  odicto run <command>     The same as 'odicto <command>' for setup, start, stop, ...
                           Add --no-auto-updates before the command to skip the
                           update check:  odicto run --no-auto-updates start

Default shortcuts (change them in 'odicto setup'):
  Ctrl+`        dictate: tap, speak, tap again
  Ctrl+Shift+`  ask the AI: tap, speak, tap again
  F7            live dictation: tap to start, tap to finish
  F8            polish the selected text
  Esc           cancel while processing

Good to know:
  'odicto' with no command is the same as 'odicto start'.
  Change the indicator's size, colour and look on the Appearance page of 'odicto setup'.
  Settings and keys are kept when Odicto updates.
  If your shell says 'odicto' is not found, run it by its full path:
    {command}
  or add that folder to your PATH.
"""


def _app_parser() -> argparse.ArgumentParser:
    """Checks arguments of the commands the application runs (`odicto start`, ...).

    This runs before anything starts or stops, so `odicto stop --help` shows help
    and `odicto stop now` is refused. It must accept every form the manager itself
    passes to the application (for example the hidden wait-ready options).
    """
    parser = _AppParser(prog="odicto", usage="odicto <command> [options]",
                        description="Commands that run Odicto itself.",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>", prog="odicto")

    def add(name: str, summary: str, detail: str = "") -> argparse.ArgumentParser:
        return sub.add_parser(name, help=summary, description=f"{summary}.\n\n{detail}".strip(),
                              formatter_class=argparse.RawDescriptionHelpFormatter)

    add("setup", "Open the settings page in your browser",
        "The page runs on this computer only, usually at http://127.0.0.1:8765. If that\n"
        "port is busy, Odicto opens and prints another address. Choose the speech engine,\n"
        "microphone, keys, vocabulary, Polish and shortcuts. Closing the page stops its\n"
        "server. Dictation is a separate background app.")
    add("start", "Start dictation in the background",
        "Odicto runs in the background and shows a small indicator at the bottom of the\n"
        "screen. This command returns when Odicto is ready. It also returns when Odicto\n"
        "runs but still waits for a microphone or its speech model, and says which. If\n"
        "Odicto already runs, nothing changes. If enabled, a due update check runs in\n"
        "the background after startup. A ready update can apply at launch.\n"
        "Run only one Odicto install at a time: two installs would each hook the keyboard.")
    add("restart", "Stop Odicto, then start it again",
        "Like 'odicto stop' followed by 'odicto start', except that it does not check for\n"
        "an update. A ready update is applied by 'odicto start' or 'odicto update'.")
    add("stop", "Stop dictation",
        "Stops every Odicto process of this install. It never updates first.")
    add("status", "Show runtime status",
        "Shows whether Odicto runs, whether the microphone is ready, and any problem.\n"
        "Use it as 'odicto run status'. Plain 'odicto status' shows the installed release.")
    ready = add("wait-ready", "Wait until Odicto and the microphone are ready",
                "Exits 0 when ready, or 1 when the time runs out.")
    ready.add_argument("--timeout", type=float, default=30.0,
                       help="seconds to wait (default 30)")
    ready.add_argument("--launch-token", help=argparse.SUPPRESS)
    ready.add_argument("--expected-root", help=argparse.SUPPRESS)
    ready.add_argument("--report-waiting", action="store_true", help=argparse.SUPPRESS)
    add("config", "Show the main settings and where each value came from",
        "Shows the main settings, their values, and whether each value is a default or\n"
        "comes from your settings file. It is not a full list: some values are only\n"
        "summarized. A key shows only as <set>. It changes nothing. Use 'odicto setup'\n"
        "to change a setting.")
    add("version", "Show the Odicto version")
    add("autostart", "Start Odicto when you sign in",
        "Adds one startup entry for this install, like the switch on the Home page of\n"
        "'odicto setup'. Undo it with 'odicto remove-autostart'.")
    add("remove-autostart", "Stop starting Odicto when you sign in",
        "Removes the startup entry of this install.")
    return parser


def _show_help(parser: argparse.ArgumentParser, argv: list[str]) -> int:
    """Print help (or the argument error) for ``argv``. Nothing is run."""
    try:
        parser.parse_args(argv)
    except _HelpShown:
        return 0
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else 1
    return 0


def _app_args_refused(argv: list[str]) -> int | None:
    """None when ``argv`` is a valid application command that may run.

    Otherwise the exit code: help or the argument error was already printed, and
    nothing may start, stop or change. Help is recognised by the parser itself, so
    every spelling it accepts (``-h``, ``--help``, ``--h``, ``--hel``) counts.
    """
    try:
        _app_parser().parse_args(argv)
    except _HelpShown:
        return 0
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) and stop.code else 2
    return None


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # The guide names this install's command path, so it needs --home before the real parse.
    early = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    early.add_argument("--home", type=Path, default=default_home())
    try:
        guide_home = early.parse_known_args(argv)[0].home
    except SystemExit:
        guide_home = default_home()  # a broken --home is reported by the real parse below
    # No abbreviations here: `odicto stop --h` would otherwise be an ambiguous --help/--home
    # before the application parser sees it. Each command's own parser keeps its own rules.
    # The guide lists everything a user needs; the -h and --home rows would only add noise.
    parser = _Parser(prog="odicto", usage="odicto <command> [options]",
                     description=_guide(guide_home), allow_abbrev=False, add_help=False,
                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-h", "--help", action="help", help=argparse.SUPPRESS)
    parser.add_argument("--home", type=Path, default=default_home(), help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>", prog="odicto",
                                help=argparse.SUPPRESS)
    summaries = {
        "install": "Install or repair the managed release (the installer runs it)",
        "check": "Print the latest release tag; change nothing",
        "stage": "Download and verify a version without switching to it",
        "update": "Apply a ready update, or check for a newer one",
        "rollback": "Go back to the previous version",
        "status": "Show the installed and the previous release",
    }
    for command, summary in summaries.items():
        sub.add_parser(command, help=summary, description=f"{summary}.")
    update_options = sub.choices["update"].add_mutually_exclusive_group()
    update_options.add_argument("--automatic-stage", action="store_true", help=argparse.SUPPRESS)
    update_options.add_argument(
        "--stage-only", action="store_true", help="Prepare an update without activating it and report the result as JSON.")
    update_options.add_argument("--apply", action="store_true", help=argparse.SUPPRESS)
    sub.choices["update"].add_argument("--reopen-setup", type=int, metavar="PORT", help=argparse.SUPPRESS)
    automatic = sub.add_parser("auto-updates", help="Turn the automatic update check on or off",
                               description="Turn the automatic update check on or off.")
    automatic.add_argument("setting", choices=("on", "off"))
    admin = sub.add_parser("admin", help="Windows: type into administrator windows",
                           description="Windows only. 'on' lets Odicto type into windows that "
                                       "run as administrator. If the mode changes, Windows asks "
                                       "you to approve it and dictation is left stopped; run "
                                       "'odicto start' afterwards. If it already has that "
                                       "setting, nothing happens.")
    admin.add_argument("setting", choices=("on", "off"))
    sub.add_parser("open", help="Start dictation, or open the settings page when it runs",
                   description="What the Odicto icon does: start dictation. When Odicto already runs, or "
                               "cannot start, the settings page opens.")
    sub.add_parser("admin-task", help=argparse.SUPPRESS)
    migration = sub.add_parser("migrate", help="Move a source checkout to this install",
                               description="Move a source checkout to this install. Run with "
                                           "--check first. Quit Odicto and close its setup "
                                           "page before you apply it.")
    migration.add_argument("--source", type=Path, required=True,
                           help="the folder of the source checkout")
    migration.add_argument("--check", action="store_true", help="look only; change nothing")
    run = sub.add_parser("run", help="Run an application command (setup, start, stop, ...)",
                         description="Run an application command. 'odicto start' is the same as "
                                     "'odicto run start'. Use --no-auto-updates before the "
                                     "command to skip the update check.")
    run.add_argument("--no-auto-updates", action="store_true")
    run.add_argument("--install-waiting", action="store_true", help=argparse.SUPPRESS)
    run.add_argument("--after-crash", action="store_true", help=argparse.SUPPRESS)
    run.add_argument("app_args", nargs=argparse.REMAINDER, metavar="<command> ...")
    helper = sub.add_parser("help", help="Show this guide, or the help for one command",
                            description="Show this guide, or the help for one command.")
    helper.add_argument("topic", nargs="?", metavar="command")
    args = parser.parse_args(argv)
    if args.command == "help":
        if not args.topic:
            parser.print_help()
            return 0
        known = parser if args.topic in sub.choices else _app_parser()
        return _show_help(known, [args.topic, "--help"])
    asked = [args.command]
    if args.command == "run":
        # Check first: a help flag or a stray word must not start or stop anything.
        asked = args.app_args[1:] if args.app_args[:1] == ["--"] else args.app_args
        if asked and (code := _app_args_refused(asked)) is not None:
            return code
        asked = asked or ["start"]
    manager = Manager(args.home)
    report = None
    if args.command == "update" and args.stage_only:
        report = manager.progress = _StageReport()
    try:
        if args.command in {"run", "open", "migrate", "admin", "admin-task"}:
            current = manager.active()
            if current is None:
                raise DistributionError("Install a verified managed release first")
            try:
                manager.bind_dependencies()
            except (RuntimeError, OSError, ValueError):
                # Nothing of this release can run. A stop or a move to another install is no reason to switch.
                if asked[0] not in {"open", "start", "setup", "restart"} or not manager._give_up_trial(current):
                    raise
                manager.bind_dependencies()
        if args.command == "check":
            print(latest_release().tag)
            return 0
        if args.command == "run":
            return manager.run(asked, automatic_updates=not args.no_auto_updates,
                               install_waiting=args.install_waiting, after_crash=args.after_crash)
        if args.command == "open":
            return manager.open()
        if args.command == "admin-task":
            return manager.admin_task()
        if args.command == "admin":
            manager.configure_admin(args.setting == "on")
            print("Admin mode changed. Start Odicto with odicto start.")
            return 0
        if args.command == "migrate":
            support = manager.support()
            from tools.distribution.migration import migrate
            result = migrate(manager, args.source, check=args.check, adapter=support.MigrationAdapter(), lock_factory=file_lock)
            print(json.dumps(result.as_dict() if hasattr(result, "as_dict") else result, indent=2))
            return 0
        if args.command == "update" and args.apply:
            return manager.apply_update(reopen_port=args.reopen_setup)
        manager.initialize()
        if args.command == "update" and args.automatic_stage:
            manager._auto_stage()
            return 0
        cleanup_deadline = None
        with ExitStack() as locks:
            locks.enter_context(file_lock(manager.home / "manager.lock"))
            if args.command in {"install", "stage", "update", "rollback"}:
                locks.enter_context(file_lock(manager.home / "update.lock"))
            if args.command == "status":
                print(json.dumps(manager.active(), indent=2))
            elif args.command == "auto-updates":
                marker = manager._read_json(manager.marker)
                marker["automatic_updates"] = args.setting == "on"
                atomic_json(manager.marker, marker)
                print(f"Automatic updates are {args.setting}.")
            elif args.command == "rollback":
                print(json.dumps(manager.rollback(), indent=2))
            elif args.command == "stage":
                print(json.dumps(manager.stage(latest_release(manager.fetch)), indent=2))
            elif args.command == "update" and args.stage_only:
                before = manager.active()
                staged = manager.update(stage_only=True)
                marker = manager._read_json(manager.marker)
                print(json.dumps({"version": staged["version"][1:],
                                  "ready": before is None or before["version"] != staged["version"],
                                  "automatic": marker.get("automatic_updates") is not False,
                                  "blocked": marker.get("blocked_version") == staged["version"]}))
            else:
                try:
                    before = manager.active()
                except DistributionError:
                    if args.command != "install":
                        raise
                    before = None  # install repairs what cannot be read
                steps = _UpdateSteps()
                manager.progress = steps
                try:
                    record = manager.install() if args.command == "install" else manager.update()
                except BusyError as error:
                    pending = manager.home / "pending.json"
                    if args.command == "install":
                        steps.end(" failed")
                        raise BusyError("Quit Odicto and close Setup, then run the installer again. "
                                        "Nothing was changed.") from error
                    if not pending.exists():
                        steps.end(" failed")
                        raise
                    # Staged and checked. Activation still needs both Odicto and Setup to close.
                    steps.end(" done")
                    version = manager._read_json(pending).get("version", "")
                    print(f"\nOdicto {version[1:]} is ready to install. Close Setup and stop Odicto. "
                          "Then run:\n  odicto update")
                    return 0
                except Exception:
                    failed_step = steps.last
                    steps.end(" failed")
                    kept = f"Odicto {before['version'][1:]} still works. " if before else ""
                    where = (f" Details: {manager.update_log}"
                             if failed_step in ("install", "verify") else "")
                    if args.command == "update":
                        print(f"The update did not finish. {kept}{where}".rstrip(), file=sys.stderr)
                    elif where:
                        print(f"Installation did not finish.{where}", file=sys.stderr)
                    raise
                steps.end(" done")
                if args.command == "update":
                    print(_update_result(before, record))
                if args.command == "install":
                    manager.initialize_settings(record)
                    manager.install_launchers(repair=True)
                    try:
                        command_path = manager.expose_command()
                        print(f"Command installed at {command_path}")
                        hint = path_hint(command_path)
                        if hint:
                            print(hint)
                    except DistributionError as error:
                        print(f"Command alias unchanged: {error}", file=sys.stderr)
                    if sys.platform == "win32":
                        try:
                            for line in manager.install_shortcuts():
                                print(line)
                        except (DistributionError, OSError, subprocess.SubprocessError) as error:
                            print(f"Start Menu unchanged: {error}", file=sys.stderr)
                    else:
                        manager._refresh_icons(manager.release_path(manager.active()), again=True)
                    print(f"Configure with: {setup_command(manager.home)}")
                    print(f"Odicto {record['version']} is active.")
                if before is None or record.get("directory") != before.get("directory"):
                    cleanup_deadline = time.monotonic() + CLEANUP_BUDGET
                    manager.retire_old_releases(deadline=cleanup_deadline)
        if cleanup_deadline is not None:
            manager.delete_trash(deadline=cleanup_deadline)
        return 0
    except (RuntimeError, OSError, ValueError, ImportError, subprocess.SubprocessError,
            http.client.HTTPException) as error:
        print(f"Odicto: {error}", file=sys.stderr)
        if report:
            manager._log(f"Preparing an update failed: {error}")  # Setup names this file
            report.failed(error, manager.releases)
        return EXIT_BUSY if isinstance(error, BusyError) else 1


if __name__ == "__main__":
    raise SystemExit(main())
