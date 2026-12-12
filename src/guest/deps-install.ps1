<#
.SYNOPSIS
  Installs the runtime packages staged for a game, inside the sandbox, before the game starts.

.DESCRIPTION
  Reads manifest.json written by src/deps/stage.py on the host, installs each package silently in
  order, remembers finished packages so the next game start skips them, and writes deps-result.json
  beside its log (the staged disk is read-only). Exit code 0 = every package is installed, 1 = at least one failed.
#>
param(
    [string]$Manifest = $(if ($env:GAPBOX_DEPS) { Join-Path $env:GAPBOX_DEPS 'manifest.json' } else { Join-Path $PSScriptRoot 'manifest.json' }),
    [string]$StateDir = (Join-Path $env:ProgramData 'Gapbox\deps'),
    [string]$Result = ''
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$null = New-Item -ItemType Directory -Force -Path $StateDir, (Join-Path $StateDir 'logs')
$doneFile = Join-Path $StateDir 'done.json'
$log = Join-Path $StateDir 'logs\deps-install.log'
if (-not $Result) { $Result = Join-Path $StateDir 'deps-result.json' }

function Write-Log([string]$msg) {
    $line = '{0} {1}' -f (Get-Date -Format 's'), $msg
    Add-Content -LiteralPath $log -Value $line
    Write-Output $line
}

function Save-Json($obj, [string]$path) {
    $tmp = "$path.tmp"
    $obj | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $path -Force
}

function Test-Detect($rule) {
    if (-not $rule) { return $false }
    $v = Get-ItemProperty -LiteralPath $rule.key -Name $rule.value -ErrorAction SilentlyContinue
    return ($v -and [int64]$v.($rule.value) -ge [int64]$rule.min)
}

function Invoke-Quiet([string]$exe, [string]$argLine, [string]$cwd) {
    $p = Start-Process -FilePath $exe -ArgumentList $argLine -WorkingDirectory $cwd -WindowStyle Hidden -Wait -PassThru
    return $p.ExitCode
}

function Install-Package($pkg, [string]$dir) {
    $file = Join-Path $dir $pkg.file
    $tmp = Join-Path $env:TEMP ("gapbox-" + $pkg.id)
    switch ($pkg.kind) {
        'feature' {
            $a = $pkg.silent_args.Replace('{sxs}', '"' + $file + '"')
            return Invoke-Quiet "$env:WINDIR\System32\dism.exe" $a $dir
        }
        'msi' {
            $msiLog = Join-Path $StateDir ("logs\" + $pkg.id + ".msi.log")
            return Invoke-Quiet "$env:WINDIR\System32\msiexec.exe" ('/i "{0}" {1} /l*v "{2}"' -f $file, $pkg.silent_args, $msiLog) $dir
        }
        'dx' {
            # The June 2010 package is a self-extractor: unpack, then run DXSETUP from the unpacked folder.
            $null = New-Item -ItemType Directory -Force -Path $tmp
            $code = Invoke-Quiet $file ('/Q /T:"{0}"' -f $tmp) $dir
            if ($code -ne 0) { return $code }
            return Invoke-Quiet (Join-Path $tmp 'DXSETUP.exe') '/silent' $tmp
        }
        'zip' {
            $null = New-Item -ItemType Directory -Force -Path $tmp
            Expand-Archive -LiteralPath $file -DestinationPath $tmp -Force
            $exeName, $rest = $pkg.silent_args -split ' ', 2
            $exe = Get-ChildItem -LiteralPath $tmp -Recurse -Filter $exeName | Select-Object -First 1
            if (-not $exe) { throw "$exeName not found in $($pkg.file)" }
            return Invoke-Quiet $exe.FullName ([string]$rest) $exe.DirectoryName
        }
        default { return Invoke-Quiet $file $pkg.silent_args $dir }
    }
}

$started = Get-Date
$results = @()
$reboot = $false
$allOk = $true
try {
    $man = Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
} catch {
    Save-Json ([ordered]@{ ok = $false; error = "manifest unreadable: $Manifest"; packages = @() }) $Result
    Write-Log "manifest unreadable: $Manifest"
    exit 1
}
$done = @{}
if (Test-Path -LiteralPath $doneFile) {
    (Get-Content -LiteralPath $doneFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $done[$_.Name] = $_.Value }
}
$stageRoot = Split-Path -Parent $Manifest

foreach ($pkg in ($man.packages | Sort-Object { [int]$_.order })) {
    $t0 = Get-Date
    $row = [ordered]@{ id = $pkg.id; status = ''; code = $null; seconds = 0; message = '' }
    try {
        $dir = Join-Path $stageRoot $pkg.dir
        if ($done.ContainsKey($pkg.id) -and $done[$pkg.id].sha256 -eq $pkg.sha256) {
            $row.status = 'already-installed'
        } elseif (Test-Detect $pkg.detect) {
            $row.status = 'present-in-windows'
        } else {
            if ($pkg.kind -ne 'feature') {
                $hash = (Get-FileHash -LiteralPath (Join-Path $dir $pkg.file) -Algorithm SHA256).Hash.ToLower()
                if ($hash -ne $pkg.sha256) { throw "hash mismatch ($hash)" }
            }
            Write-Log "installing $($pkg.id)"
            $code = [int](Install-Package $pkg $dir)
            $row.code = $code
            if ($pkg.ok_codes -contains $code) {
                $row.status = 'installed'
                if ($code -in 1641, 3010) { $reboot = $true }
                $done[$pkg.id] = [ordered]@{ sha256 = $pkg.sha256; at = (Get-Date -Format 's') }
                Save-Json $done $doneFile
            } else {
                $row.status = 'failed'
                $row.message = "exit code $code"
            }
        }
    } catch {
        $row.status = 'failed'
        $row.message = $_.Exception.Message
    }
    if ($row.status -eq 'failed') { $allOk = $false }
    $row.seconds = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
    Write-Log ("{0}: {1} {2}" -f $pkg.id, $row.status, $row.message)
    $results += [pscustomobject]$row
}

Save-Json ([ordered]@{
    ok = $allOk
    reboot_needed = $reboot
    started = $started.ToString('s')
    finished = (Get-Date).ToString('s')
    game = $man.game
    packages = $results
}) $Result
if ($allOk) { exit 0 } else { exit 1 }
