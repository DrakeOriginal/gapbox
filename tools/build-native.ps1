<#
.SYNOPSIS
  Builds the native parts of Gapbox with Visual Studio 2022 (MSVC) and the Windows SDK. No WDK needed.

.DESCRIPTION
  Outputs to out/native/ in the repository:
    gapbox_viewer.exe   host window that shows the VM picture, sends input, plays sound
    gapbox_capture.exe  guest frame capture into the shared ring
    gapbox_audio.exe    guest sound capture
    gbshm.sys           guest kernel driver that maps the shared ring (unsigned; see tools/sign-driver.ps1)
  Exits 0 only when all four files exist.
#>
[CmdletBinding()]
param([string]$OutDir)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not $OutDir) { $OutDir = Join-Path $repo 'out\native' }
$obj = Join-Path $OutDir 'obj'
New-Item -ItemType Directory -Force -Path $OutDir, $obj | Out-Null

# Find MSVC through vswhere and load its x64 build environment into this process.
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { Write-Error 'vswhere.exe not found: install Visual Studio 2022 with "Desktop development with C++".' }
# -all: some Build Tools installs are listed as incomplete yet have working C++ tools, so look for vcvars64.bat.
$vcvars = & $vswhere -all -products * -version '[17.0,18.0)' -sort -property installationPath |
    ForEach-Object { Join-Path $_ 'VC\Auxiliary\Build\vcvars64.bat' } | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $vcvars) { Write-Error 'Visual Studio 2022 (or its Build Tools) with the C++ x64 tools was not found.' }
foreach ($line in (& cmd.exe /d /s /c "`"$vcvars`" >nul 2>&1 && set")) {
    if ($line -match '^([^=]+)=(.*)$') { Set-Item -Path "env:$($Matches[1])" -Value $Matches[2] }
}
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) { Write-Error "vcvars64.bat did not provide cl.exe ($vcvars)." }
$sdkInc = Join-Path $env:WindowsSdkDir ("Include\" + $env:WindowsSDKVersion.TrimEnd('\'))
$winrt = Join-Path $sdkInc 'cppwinrt'
if (-not (Test-Path $winrt)) { Write-Error "C++/WinRT headers not found at $winrt." }

$src = Join-Path $repo 'src'
$viewer = Join-Path $src 'viewer'
$guest = Join-Path $src 'guest\native'
$common = Join-Path $src 'common'
$failed = @()

function Invoke-Tool([string]$name, [string]$exe, [string[]]$toolArgs) {
    Write-Host "== $name"
    & $exe @toolArgs
    if ($LASTEXITCODE -ne 0) { Write-Host "!! $name failed (exit $LASTEXITCODE)"; $script:failed += $name }
}

# "/Fo<dir>/" and not "\": a quoted argument that ends in \" loses its closing quote when the path has spaces.
$cxx = @('/nologo', '/O2', '/MT', '/EHsc', '/W3', '/std:c++17', '/DUNICODE', '/D_UNICODE', "/Fo$obj/", "/I$guest", "/I$common")

Invoke-Tool 'viewer.res' 'rc.exe' @('/nologo', "/I$repo\packaging", "/fo$obj\viewer.res", "$viewer\viewer.rc")
Invoke-Tool 'gapbox_viewer.exe' 'cl.exe' ($cxx + @("$viewer\viewer.cpp", "$obj\viewer.res", "/Fe$OutDir\gapbox_viewer.exe", '/link',
    'd3d11.lib', 'dxgi.lib', 'ws2_32.lib', 'user32.lib', 'ole32.lib', 'shell32.lib', 'avrt.lib', 'xinput.lib',
    'hid.lib', 'setupapi.lib', 'winmm.lib', '/SUBSYSTEM:WINDOWS'))

Invoke-Tool 'gapbox_capture.exe' 'cl.exe' ($cxx + @('/await', "/I$winrt", "$guest\capture.cpp", "/Fe$OutDir\gapbox_capture.exe",
    '/link', 'windowsapp.lib', 'd3d11.lib', 'dxgi.lib', 'ws2_32.lib', 'user32.lib', '/SUBSYSTEM:WINDOWS'))

Invoke-Tool 'gapbox_audio.exe' 'cl.exe' ($cxx + @("$guest\audio.cpp", "/Fe$OutDir\gapbox_audio.exe",
    '/link', 'ole32.lib', 'ws2_32.lib', 'winmm.lib', 'user32.lib', '/SUBSYSTEM:WINDOWS'))

# Driver: import library from the .def file, kernel-mode compile, native-subsystem link.
Invoke-Tool 'ntoskrnl.lib' 'lib.exe' @('/nologo', "/def:$guest\ntoskrnl.def", '/machine:x64', "/out:$obj\ntoskrnl.lib")
Invoke-Tool 'gbshm.obj' 'cl.exe' @('/nologo', '/c', '/kernel', '/GS-', '/O2', '/Zl', '/W3', "/Fo$obj\gbshm.obj", "$guest\gbshm.c")
Invoke-Tool 'gbshm.sys' 'link.exe' @('/nologo', '/DRIVER', '/SUBSYSTEM:NATIVE', '/ENTRY:DriverEntry', '/NODEFAULTLIB', '/RELEASE',
    "$obj\gbshm.obj", "$obj\ntoskrnl.lib", "/OUT:$OutDir\gbshm.sys")

$want = 'gapbox_viewer.exe', 'gapbox_capture.exe', 'gapbox_audio.exe', 'gbshm.sys'
$missing = $want | Where-Object { -not (Test-Path (Join-Path $OutDir $_)) }
if ($failed -or $missing) {
    Write-Host ("FAILED: " + ((($failed + $missing) | Select-Object -Unique) -join ', '))
    exit 1
}
Write-Host "OK: $($want -join ', ') in $OutDir"
exit 0
