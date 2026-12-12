<#
.SYNOPSIS
  Builds a Gapbox release: native parts, the bundled app, the installer and a portable zip.

.DESCRIPTION
  Steps: tools/build-native.ps1, tools/sign-driver.ps1, tools/build-app-nuitka.ps1 (compiles the app to native code
  with Nuitka so there is no decompilable Python in the build), a quick check that the bundled app starts and renders
  its pages, Inno Setup (packaging/installer.iss), portable zip, SHA256SUMS.txt.
  Writes to -Out (default out\release):
    GapboxSetup-<version>.exe
    Gapbox-<version>-portable.zip
    SHA256SUMS.txt
  Exits 0 only when the installer and the zip exist.
  -Check only checks that the packaging inputs exist and that the installer script compiles; it builds nothing.

  Needs: Python with the packages from requirements.txt plus Nuitka (default .venv\Scripts\python.exe,
  or set GAPBOX_PYTHON), Visual Studio 2022 C++ tools, and Inno Setup 6 (found in Program Files, in a
  "gapbox-tools\InnoSetup6" folder beside the repository, on PATH, or set ISCC to ISCC.exe).
#>
[CmdletBinding()]
param([string]$Out, [switch]$SkipNative, [switch]$Check)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not $Out) { $Out = Join-Path $repo 'out\release' }
$Out = [IO.Path]::GetFullPath($Out)
$version = (Get-Content (Join-Path $repo 'VERSION') -Raw).Trim()
$native = Join-Path $repo 'out\native'
$work = Join-Path $repo 'out\build'
$app = Join-Path $work 'dist\Gapbox'
New-Item -ItemType Directory -Force -Path $Out, $work | Out-Null
$clock = [Diagnostics.Stopwatch]::StartNew()
function Step([string]$name) { Write-Host ("== {0} ({1:n0} s)" -f $name, $clock.Elapsed.TotalSeconds) }

function Invoke-Script([string]$name, [string[]]$scriptArgs) {
    Step $name
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot $name) @scriptArgs
    if ($LASTEXITCODE -ne 0) { throw "$name failed (exit $LASTEXITCODE)" }
}

$python = if ($env:GAPBOX_PYTHON) { $env:GAPBOX_PYTHON } else { Join-Path $repo '.venv\Scripts\python.exe' }
if (-not (Test-Path $python)) { throw "Python not found at $python (make the .venv, see docs/Build.md, or set GAPBOX_PYTHON)." }
& $python -c "import nuitka, PySide6" 2>$null
if ($LASTEXITCODE -ne 0) { throw "Nuitka or PySide6 missing: $python -m pip install -r requirements.txt nuitka" }

$iscc = @($env:ISCC,
    (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
    (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
    (Join-Path (Split-Path -Parent $repo) 'gapbox-tools\InnoSetup6\ISCC.exe'),
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue | ForEach-Object Source)) |
    Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) { throw 'Inno Setup 6 not found: install it from https://jrsoftware.org/isinfo.php or set ISCC.' }

# -Check: a quick dry check of the packaging inputs. It builds nothing; Inno Setup only parses the script.
if ($Check) {
    Step 'Check'
    $inputs = 'VERSION', 'LICENSE', 'THIRD-PARTY-NOTICES.md', 'packaging\gapbox_main.py', 'packaging\installer.iss',
        'packaging\datafolder.iss', 'packaging\gapbox.ico', 'packaging\gapbox.manifest',
        'assets\branding\gapbox_icon-256.png'
    $missing = @($inputs | Where-Object { -not (Test-Path (Join-Path $repo $_)) })
    if ($missing) { throw "Missing packaging inputs: $($missing -join ', ')" }
    $stub = Join-Path $work 'check-app'
    New-Item -ItemType Directory -Force -Path $stub | Out-Null
    Set-Content -Path (Join-Path $stub 'Gapbox.exe') -Value 'stub'
    & $iscc /Q /O- "/DAppVersion=$version" "/DAppDir=$stub" "/DOutDir=$Out" (Join-Path $repo 'packaging\installer.iss')
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup could not compile packaging\installer.iss (exit $LASTEXITCODE)" }
    Step 'Check passed'
    exit 0
}

if (-not $SkipNative) {
    Invoke-Script 'build-native.ps1' @('-OutDir', $native)
    Invoke-Script 'sign-driver.ps1' @('-OutDir', $native)
}

Step 'Nuitka compile'
$env:GAPBOX_PYTHON = $python
$env:GAPBOX_NATIVE_DIR = $native
Invoke-Script 'build-app-nuitka.ps1' @('-DistDir', (Join-Path $work 'dist'), '-NativeDir', $native,
    '-WorkDir', (Join-Path $work 'nuitka'))
if (-not (Test-Path (Join-Path $app 'Gapbox.exe'))) { throw "The Nuitka build made no Gapbox.exe in $app" }

# The bundled app must start. A dry run loads the app and prints the VM document; it starts nothing.
Step 'Bundle check'
$dry = Join-Path $work 'dry-run'
$p = Start-Process -FilePath (Join-Path $app 'Gapbox.exe') -ArgumentList @('--runner', '--dry-run', '--data-dir', "`"$dry`"") `
    -WindowStyle Hidden -PassThru
$null = $p.Handle   # keeps the handle so ExitCode is readable after the exit
if (-not $p.WaitForExit(180000)) { $p.Kill(); throw 'The bundled app did not finish its dry run within 180 s.' }
if ($p.ExitCode -ne 0) { throw "The bundled app failed its dry run (exit $($p.ExitCode))." }

Step 'Wizard image'
Add-Type -AssemblyName System.Drawing
$wizard = Join-Path $work 'wizard.png'
$bmp = New-Object Drawing.Bitmap 328, 628          # 164x314 at 200%; Inno scales it down for smaller DPI
$g = [Drawing.Graphics]::FromImage($bmp)
$g.InterpolationMode = 'HighQualityBicubic'; $g.SmoothingMode = 'AntiAlias'
$g.Clear([Drawing.ColorTranslator]::FromHtml('#070608'))
$icon = [Drawing.Image]::FromFile((Join-Path $repo 'assets\branding\gapbox_icon-256.png'))
$g.DrawImage($icon, [int]((328 - 176) / 2), 190, 176, 176)
$icon.Dispose(); $g.Dispose()
$bmp.Save($wizard, [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()

Step 'Inno Setup'
$setup = Join-Path $Out "GapboxSetup-$version.exe"
& $iscc /Q "/DAppVersion=$version" "/DAppDir=$app" "/DOutDir=$Out" "/DWizardImage=$wizard" (Join-Path $repo 'packaging\installer.iss')
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed (exit $LASTEXITCODE)" }

Step 'Portable zip'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = Join-Path $Out "Gapbox-$version-portable.zip"
$tmp = "$zip.tmp"
if (Test-Path $tmp) { Remove-Item $tmp -Force }
[IO.Compression.ZipFile]::CreateFromDirectory($app, $tmp, [IO.Compression.CompressionLevel]::Optimal, $true)
Move-Item -Force $tmp $zip

Step 'Checksums'
$sums = foreach ($f in $setup, $zip) {
    '{0} *{1}' -f (Get-FileHash -Algorithm SHA256 $f).Hash.ToLowerInvariant(), (Split-Path -Leaf $f)
}
[IO.File]::WriteAllText((Join-Path $Out 'SHA256SUMS.txt'), (($sums -join "`n") + "`n"))

if (-not ((Test-Path $setup) -and (Test-Path $zip))) { throw 'The installer or the portable zip is missing.' }
Step 'Done'
Get-ChildItem $Out -File | Where-Object { $_.Name -in (Split-Path -Leaf $setup), (Split-Path -Leaf $zip), 'SHA256SUMS.txt' } |
    ForEach-Object { Write-Host ("   {0}  {1:n1} MB" -f $_.Name, ($_.Length / 1MB)) }
exit 0
