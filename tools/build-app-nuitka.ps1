<#
.SYNOPSIS
  Builds the bundled Gapbox app folder with Nuitka (compiles Python to native code, no .pyc to decompile).

.DESCRIPTION
  Replaces the PyInstaller step. Output layout matches what the installer and the portable zip expect:
    <DistDir>\Gapbox\Gapbox.exe + the Python/Qt runtime (compiled, native)
    <DistDir>\Gapbox\bin\gapbox_viewer.exe, bin\guest\..., guest\...
    <DistDir>\Gapbox\LICENSE, README.md, THIRD-PARTY-NOTICES.md
  Needs: .venv python with nuitka + PySide6 (or set GAPBOX_PYTHON), MSVC (vswhere) for the C compiler and mt.exe,
  and the native files already built in -NativeDir (tools/build-native.ps1 + sign-driver.ps1).
  Exits 0 only when Gapbox.exe exists and no .py/.pyc of our own code remain in the output.
#>
[CmdletBinding()]
param([string]$DistDir, [string]$NativeDir, [string]$WorkDir)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$src = Join-Path $repo 'src'
if (-not $DistDir)   { $DistDir = Join-Path $repo 'out\build\dist' }
if (-not $NativeDir) { $NativeDir = Join-Path $repo 'out\native' }
if (-not $WorkDir)   { $WorkDir = Join-Path $repo 'out\build\nuitka' }
$version = (Get-Content (Join-Path $repo 'VERSION') -Raw).Trim()
$dotver = (($version -split '-')[0] -split '\.' | ForEach-Object { [int]$_ }) -join '.'
while (($dotver -split '\.').Count -lt 4) { $dotver = "$dotver.0" }

# Delete a build directory, but never follow a junction/symlink out of it (safety).
function Remove-Tree([string]$p) {
    if (-not (Test-Path -LiteralPath $p)) { return }
    $item = Get-Item -LiteralPath $p -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "refusing to delete a reparse point: $p" }
    [IO.Directory]::Delete($p, $true)
}

$python = if ($env:GAPBOX_PYTHON) { $env:GAPBOX_PYTHON } else { Join-Path $repo '.venv\Scripts\python.exe' }
if (-not (Test-Path $python)) { throw "Python not found at $python (set GAPBOX_PYTHON)." }
& $python -c "import nuitka, PySide6" 2>$null
if ($LASTEXITCODE -ne 0) { throw "nuitka or PySide6 missing: $python -m pip install nuitka" }

# Native inputs the bundle cannot work without.
$VIEWER = @('gapbox_viewer.exe')
$GUEST_NATIVE = @('gapbox_capture.exe', 'gapbox_audio.exe', 'gbshm.sys', 'gapbox-test.cer')
$missing = @($VIEWER + $GUEST_NATIVE | Where-Object { -not (Test-Path (Join-Path $NativeDir $_)) })
if ($missing) { throw "Missing native files in ${NativeDir}: $($missing -join ', ') (run build-native.ps1 + sign-driver.ps1)." }

# MSVC env (the C backend Nuitka uses, and mt.exe to embed the manifest).
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { throw 'vswhere.exe not found: install Visual Studio 2022 with C++ tools.' }
$vcvars = & $vswhere -all -products * -version '[17.0,18.0)' -sort -property installationPath |
    ForEach-Object { Join-Path $_ 'VC\Auxiliary\Build\vcvars64.bat' } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $vcvars) { throw 'Visual Studio 2022 C++ x64 tools not found.' }
foreach ($line in (& cmd.exe /d /s /c "`"$vcvars`" >nul 2>&1 && set")) {
    if ($line -match '^([^=]+)=(.*)$') { Set-Item -Path "env:$($Matches[1])" -Value $Matches[2] }
}
$mt = (Get-Command mt.exe -ErrorAction SilentlyContinue | ForEach-Object Source | Select-Object -First 1)
if (-not $mt) { throw 'mt.exe not found after vcvars64 (Windows SDK missing?).' }

Remove-Tree $WorkDir
New-Item -ItemType Directory -Force -Path $WorkDir, $DistDir | Out-Null

# Imports resolve from src, and deps modules import each other by bare name ("from common import ...").
$env:PYTHONPATH = "$src;$(Join-Path $src 'deps')"
$deps = 'common', 'fetch', 'pe', 'pin', 'resolve', 'scan', 'stage'
$nuitka = @(
    '-m', 'nuitka', '--standalone', '--assume-yes-for-downloads', '--enable-plugin=pyside6',
    '--include-package=gapbox', '--include-package=setup', '--include-package=deps', '--include-module=_gbxdata'
) + ($deps | ForEach-Object { "--include-module=$_" }) + @(
    "--include-data-dir=$(Join-Path $src 'gapbox\ui\fonts')=gapbox/ui/fonts",
    "--include-data-dir=$(Join-Path $src 'gapbox\ui\assets')=gapbox/ui/assets",
    "--include-data-files=$(Join-Path $src 'setup\drivers.json')=setup/drivers.json",
    "--include-data-files=$(Join-Path $src 'deps\catalog.json')=deps/catalog.json",
    "--include-data-files=$(Join-Path $src 'deps\catalog.json')=catalog.json",
    '--windows-console-mode=disable',
    "--windows-icon-from-ico=$(Join-Path $repo 'packaging\gapbox.ico')",
    '--company-name=Gapbox contributors', '--product-name=Gapbox',
    "--file-version=$dotver", "--product-version=$dotver",
    '--file-description=Gapbox - air-gapped game sandbox',
    '--copyright=Copyright (c) 2026 drakeoriginal. MIT License.',
    '--output-filename=Gapbox.exe', "--output-dir=$WorkDir",
    '--lto=yes', '--python-flag=no_asserts,no_docstrings', '--no-progressbar', '--remove-output',
    (Join-Path $repo 'packaging\gapbox_main.py')
)
Write-Host "== Nuitka compile (this takes several minutes)"
& $python @nuitka
if ($LASTEXITCODE -ne 0) { throw "Nuitka failed (exit $LASTEXITCODE)." }

$built = Join-Path $WorkDir 'gapbox_main.dist'
if (-not (Test-Path (Join-Path $built 'Gapbox.exe'))) { throw "Nuitka made no Gapbox.exe in $built." }

# Embed the app manifest (asInvoker + PerMonitorV2 DPI + long paths); Nuitka has no custom-manifest flag.
& $mt -nologo -manifest (Join-Path $repo 'packaging\gapbox.manifest') -outputresource:"$(Join-Path $built 'Gapbox.exe');1"
if ($LASTEXITCODE -ne 0) { throw "mt.exe could not embed the manifest (exit $LASTEXITCODE)." }

# Move into place as <DistDir>\Gapbox and add the native + guest files the app looks up next to itself.
$app = Join-Path $DistDir 'Gapbox'
Remove-Tree $app
Move-Item $built $app

$GUEST_SCRIPTS = @('gapbox-guest.ps1', 'deps-install.ps1', 'launch-gapbox.vbs')
$guestSrc = Join-Path $src 'guest'
$copies = @()
$copies += $VIEWER | ForEach-Object { @{ From = Join-Path $NativeDir $_; To = Join-Path $app "bin\$_" } }
$copies += $GUEST_NATIVE | ForEach-Object { @{ From = Join-Path $NativeDir $_; To = Join-Path $app "bin\guest\$_" } }
$copies += ($GUEST_SCRIPTS + 'unattend.template.xml' + 'README.md') | ForEach-Object { @{ From = Join-Path $guestSrc $_; To = Join-Path $app "guest\$_" } }
$copies += $GUEST_SCRIPTS | ForEach-Object { @{ From = Join-Path $guestSrc $_; To = Join-Path $app "bin\$_" } }
$copies += @('LICENSE', 'README.md', 'THIRD-PARTY-NOTICES.md') | ForEach-Object { @{ From = Join-Path $repo $_; To = Join-Path $app $_ } }
foreach ($c in $copies) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $c.To) | Out-Null
    Copy-Item -Force $c.From $c.To
}

# Encrypt the shipped data files in place so the build has no human-readable/hand-editable JSON (the app reads
# both forms via src/_gbxdata.py; the dev tree keeps plaintext). Fails loudly if any file is missing or not JSON.
$enc = @("$app\deps\catalog.json", "$app\catalog.json", "$app\setup\drivers.json")
& $python (Join-Path $repo 'tools\encrypt_data.py') @enc
if ($LASTEXITCODE -ne 0) { throw "Encrypting the shipped data files failed (exit $LASTEXITCODE)." }

# Hardening check: none of our own Python source or bytecode may remain in the shipped folder.
$leak = Get-ChildItem -Recurse -File $app -Include '*.py', '*.pyc' |
    Where-Object { $_.FullName -notmatch '\\PySide6\\' -and $_.FullName -notmatch '\\shiboken6\\' }
if ($leak) {
    $leak | ForEach-Object { Write-Host "   LEAK $($_.FullName)" }
    throw "Found $($leak.Count) .py/.pyc file(s) of bundled code; the build must ship only compiled code."
}
# Qt's Windows platform plugin must be present or the GUI will not open on a real desktop.
if (-not (Get-ChildItem -Recurse -File $app -Filter 'qwindows.dll' | Select-Object -First 1)) {
    throw 'qwindows.dll (Qt windows platform plugin) is missing from the bundle.'
}

$mb = [math]::Round(((Get-ChildItem -Recurse -File $app | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ("== Nuitka app built: {0} ({1} MB, 0 .py/.pyc of our code)" -f $app, $mb)
exit 0
