"""Build Install-Odicto.cmd, the double-click installer for Windows.

The file is a cmd header plus PowerShell. The header runs the verified bootstrap, then
hands off to Setup. Usage:
    python tools/distribution/build_easy_installer.py out/Install-Odicto.cmd
"""
from pathlib import Path
import runpy
import sys

MARKER = "#ODICTO-POWERSHELL"
BOOTSTRAP = Path(__file__).resolve().with_name("bootstrap.ps1")
SHORTCUTS = runpy.run_path(str(BOOTSTRAP.with_name("manager.py")))["SHORTCUTS"]

# The marker is split in the command line, so IndexOf finds only the marker line.
HEADER = """@echo off
setlocal DisableDelayedExpansion
title Odicto installer
set "ODICTO_INSTALLER=%~f0"
"%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$t = [IO.File]::ReadAllText($env:ODICTO_INSTALLER); $m = '#' + 'ODICTO-POWERSHELL'; & ([scriptblock]::Create($t.Substring($t.IndexOf($m))))"
set "ODICTO_STATUS=%ERRORLEVEL%"
echo.
echo Press any key to close this window.
pause >nul
exit /b %ODICTO_STATUS%
"""

BEFORE = r"""$ErrorActionPreference = 'Stop'
$managed = Join-Path $env:LOCALAPPDATA 'Odicto'
$odicto = Join-Path $managed 'bin\odicto.cmd'
$installed = Test-Path -LiteralPath $odicto
$migrated = $false
$migratedSource = ''
$receipt = Join-Path $managed 'migration.json'
if (Test-Path -LiteralPath $receipt) {
    try {
        $journal = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
        $migrated = $journal.state -eq 'complete'
        if ($migrated -and $journal.source -is [string]) { $migratedSource = $journal.source }
    } catch { }
}
function Step([int]$Number, [string]$Text) {
    Write-Host ''
    Write-Host ("Step $Number of 2: " + $Text) -ForegroundColor Cyan
    try { $Host.UI.RawUI.WindowTitle = "Odicto installer - step $Number of 2" } catch { }
}
Write-Host ''
Write-Host '  Odicto installer' -ForegroundColor Cyan
Write-Host '  This window installs Odicto, free voice typing for Windows.'
Write-Host '  It takes a few minutes. You do not need to type anything here.'
Write-Host '  Technical text scrolls by while it works. That is normal.'
Step 1 'Downloading and installing Odicto (the longest step)'
try {
& {
"""

AFTER = r"""
}
} catch {
    Write-Host ''
    Write-Host ('Odicto was not installed: ' + $_.Exception.Message)
    if ($installed) { Write-Host 'If Odicto is open, stop it first (Start Menu: Stop Odicto).' }
    Write-Host 'Check the internet connection, then double-click Install-Odicto.cmd again.'
    exit 1
}
if (-not (Test-Path -LiteralPath $odicto)) {
    Write-Host ('Odicto was not installed: ' + $odicto + ' is missing.')
    exit 1
}
$menu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
$shell = New-Object -ComObject WScript.Shell
function Test-OdictoLink([string]$Name, [string]$Command) {
    $path = Join-Path $menu $Name
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    $link = $shell.CreateShortcut($path)
    return ($link.TargetPath -and [string]::Equals([IO.Path]::GetFullPath($link.TargetPath),
        [IO.Path]::GetFullPath($odicto), [StringComparison]::OrdinalIgnoreCase) -and
        (-not $Command -or $link.Arguments -eq $Command))
}
function Test-MigratedSourceLink([string]$Name) {
    if (-not $migratedSource) { return $false }
    $target = [string]$shell.CreateShortcut((Join-Path $menu $Name)).TargetPath
    if (-not $target) { return $false }
    $root = [IO.Path]::GetFullPath($migratedSource).TrimEnd('\') + '\'
    return [IO.Path]::GetFullPath($target).StartsWith($root, [StringComparison]::OrdinalIgnoreCase)
}
# A source checkout's Start Menu item or sign-in shortcut: two copies must never run together.
# After a finished migration the migrated checkout forwards to this install, so an item that runs a
# file of that checkout is fine; an item of any other checkout is another copy.
# The migration retires the source sign-in shortcut, so one found now belongs to another copy.
if (((Test-OdictoLink 'Odicto\Odicto.lnk') -eq $false -and -not (Test-MigratedSourceLink 'Odicto\Odicto.lnk')) -or
        (Test-Path -LiteralPath (Join-Path $menu 'Startup\Odicto.lnk'))) {
    Write-Host ''
    Write-Host 'Odicto is installed, but another copy of Odicto is on this computer.'
    Write-Host 'Move your settings to the new copy before opening Setup.'
    Write-Host '  https://github.com/Gargeya-Grey/Odicto#moving-from-a-source-checkout'
    exit 0
}
Step 2 'Opening Odicto Setup'
Write-Host 'Odicto is installed. Continue in Setup.'
$setupLink = Test-OdictoLink 'Odicto\Odicto Setup.lnk' 'setup'
$items = @MENU-ITEMS@
if ($items) { Write-Host 'Odicto, Odicto Setup and Stop Odicto are in the Start Menu.' }
elseif (-not $migrated) { Write-Host 'Some Odicto Start Menu items are missing or belong to another copy.' }
if ($setupLink) { Write-Host 'To reopen Setup, choose Odicto Setup in the Start Menu.' }
else {
    Write-Host 'To reopen Setup, run this line in PowerShell.'
    Write-Host ("  & '" + $odicto.Replace("'", "''") + "' setup")
}
& $odicto setup
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Odicto Setup could not start. Use the instructions above to reopen it.'
    exit 1
}
if (-not $items -and -not $migrated) { exit 1 }
exit 0
"""


def build(bootstrap: str) -> bytes:
    body = "\n".join(line for line in bootstrap.splitlines() if not line.startswith("#Requires"))
    items = " -and ".join(f"(Test-OdictoLink 'Odicto\\{name}.lnk' '{command}')" for name, command, _ in SHORTCUTS)
    text = HEADER + MARKER + "\n" + BEFORE + body + AFTER.replace("@MENU-ITEMS@", items)
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    Path(argv[0]).write_bytes(build(BOOTSTRAP.read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
