<#
.SYNOPSIS
  Test-signs gbshm.sys, gapbox_capture.exe and gapbox_audio.exe in out/native/ with a local self-signed certificate.

.DESCRIPTION
  The guest runs in test-signing mode, so a self-signed certificate is enough for the driver to load.
  The certificate and its private key stay in your personal Windows certificate store, marked non-exportable.
  The sign folder ($env:GAPBOX_SIGN_DIR, default a "gapbox-private"
  folder beside the repository, never inside it) only remembers which certificate to reuse.
  Next to the binaries goes gapbox-test.cer: the public half, which the guest setup trusts.
#>
[CmdletBinding()]
param([string]$OutDir, [string]$SignDir = $env:GAPBOX_SIGN_DIR)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not $OutDir) { $OutDir = Join-Path $repo 'out\native' }
if (-not $SignDir) { $SignDir = Join-Path (Split-Path -Parent $repo) 'gapbox-private' }
$full = [IO.Path]::GetFullPath($SignDir).TrimEnd('\') + '\'
if ($full.StartsWith([IO.Path]::GetFullPath($repo).TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    Write-Error "The sign folder must be outside the repository: $SignDir"
}
New-Item -ItemType Directory -Force -Path $SignDir | Out-Null

# signtool.exe from the newest installed Windows SDK.
$kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
$signtool = Get-ChildItem -Path $kits -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
    Where-Object { $_.DirectoryName -like '*\x64' } | Sort-Object FullName -Descending | Select-Object -First 1
if (-not $signtool) { Write-Error "signtool.exe not found under ${kits}: install the Windows 10/11 SDK." }

# Reuse the certificate from earlier runs, else make one.
$thumbFile = Join-Path $SignDir 'cert-thumbprint.txt'
$cert = $null
if (Test-Path $thumbFile) {
    $thumb = (Get-Content $thumbFile -Raw).Trim()
    $cert = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Thumbprint -eq $thumb -and $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) }
}
if (-not $cert) {
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=Gapbox Test Signing' `
        -CertStoreLocation Cert:\CurrentUser\My -KeyExportPolicy NonExportable -KeyAlgorithm RSA -KeyLength 3072 `
        -HashAlgorithm SHA256 -NotAfter (Get-Date).AddYears(5)
    Set-Content -Path $thumbFile -Value $cert.Thumbprint -Encoding ascii
    Write-Host "Made a new test certificate ($($cert.Thumbprint))."
}

$files = 'gbshm.sys', 'gapbox_capture.exe', 'gapbox_audio.exe' | ForEach-Object { Join-Path $OutDir $_ }
$missing = $files | Where-Object { -not (Test-Path $_) }
if ($missing) { Write-Error "Build first (tools/build-native.ps1); missing: $($missing -join ', ')" }

& $signtool.FullName sign /q /fd SHA256 /s My /sha1 $cert.Thumbprint @files
if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: signtool exit $LASTEXITCODE"; exit 1 }

# Public certificate only (no private key) for the guest's trust stores.
Export-Certificate -Cert $cert -FilePath (Join-Path $OutDir 'gapbox-test.cer') -Type CERT | Out-Null
Write-Host "OK: signed $($files.Count) files; public certificate at $(Join-Path $OutDir 'gapbox-test.cer')"
exit 0
