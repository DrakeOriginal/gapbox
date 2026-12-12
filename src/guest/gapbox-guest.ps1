# Gapbox guest script. Runs hidden at every logon inside the sandbox VM: sets up the display, sound and controller,
# starts the capture and audio helpers, prepares the game, and answers host commands on COM1.
# The VM has no network adapter, so COM1 is the only log channel to the host.
$ErrorActionPreference = "Continue"

$GapboxRoot = "C:\Gapbox"
$ToolsDir   = Join-Path $GapboxRoot "tools"
$DriversDir = Join-Path $GapboxRoot "drivers"
$LogDir     = Join-Path $GapboxRoot "logs"
$LogFile    = Join-Path $LogDir "guest.log"
New-Item -ItemType Directory -Path $ToolsDir, $LogDir -Force -ErrorAction SilentlyContinue | Out-Null

# One copy per session: the Run key and the first-logon command can both start this script.
$LaunchOnly = $args -contains "-Launch"
$script:mutex = New-Object System.Threading.Mutex($false, "Global\GapboxGuestAgent")
if (-not $LaunchOnly -and -not $script:mutex.WaitOne(0)) { exit 0 }

# Windows Terminal ignores hidden window styles, so console apps are pinned to the classic console host.
try {
    $con = 'HKCU:\Console\%%Startup'
    New-Item -Path $con -Force -ErrorAction SilentlyContinue | Out-Null
    Set-ItemProperty -Path $con -Name DelegationConsole -Value '{B23D10C0-E52E-411E-9D5B-C09FDF709C7D}' -Force -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $con -Name DelegationTerminal -Value '{B23D10C0-E52E-411E-9D5B-C09FDF709C7D}' -Force -ErrorAction SilentlyContinue
} catch {}
try {
    Add-Type -Name Win32Hide -Namespace Gapbox -MemberDefinition '[DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow); [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();'
    [Gapbox.Win32Hide]::ShowWindow([Gapbox.Win32Hide]::GetConsoleWindow(), 0) | Out-Null
} catch {}

# The first-logon command in unattend.xml runs only once; the Run key covers later logons.
try {
    $launcher = Join-Path $GapboxRoot "launch-gapbox.vbs"
    if (Test-Path -LiteralPath $launcher) {
        Set-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run' -Name 'GapboxGuest' -Value "wscript.exe `"$launcher`"" -Force -ErrorAction SilentlyContinue
    }
} catch {}

$script:com1 = $null
$script:pollReady = $false
$script:inPoll = $false
function Write-Log([string]$msg) {
    $line = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg"
    try { [System.IO.File]::AppendAllText($LogFile, "$line`r`n") } catch {}
    for ($attempt = 0; $attempt -lt 2; $attempt++) {
        try {
            if ($null -eq $script:com1 -or (-not $script:com1.IsOpen)) {
                Close-Com1
                $sp = New-Object System.IO.Ports.SerialPort "COM1", 115200, ([System.IO.Ports.Parity]::None), 8, ([System.IO.Ports.StopBits]::One)
                $sp.WriteTimeout = 2000
                $sp.ReadTimeout = 50
                $sp.NewLine = "`r`n"
                $sp.Open()
                $script:com1 = $sp
            }
            $script:com1.WriteLine($msg)
            # Long setup blocks still answer a host shutdown within seconds.
            if ($script:pollReady -and -not $script:inPoll) { $script:inPoll = $true; try { Read-HostCommands } finally { $script:inPoll = $false } }
            return
        } catch {
            Close-Com1
            Start-Sleep -Milliseconds 80
        }
    }
}
function Close-Com1 {
    if ($null -ne $script:com1) {
        try { $script:com1.Close() } catch {}
        try { $script:com1.Dispose() } catch {}
        $script:com1 = $null
    }
}

# The host disk holds \game (the game files), \stage (game.json and the dependency packages) and, in its root, the newest
# guest files with the marker gapbox-tools.txt.
$PayloadRoot = $null
$StageRoot = $null
$ToolsDisk = $null
foreach ($drv in [char[]](68..90)) {
    $r = "${drv}:\"
    if (-not (Test-Path -LiteralPath $r)) { continue }
    if (-not $PayloadRoot -and (Test-Path -LiteralPath "${r}game")) { $PayloadRoot = "${r}game" }
    if (-not $StageRoot -and (Test-Path -LiteralPath "${r}stage")) { $StageRoot = "${r}stage" }
    if (-not $ToolsDisk -and (Test-Path -LiteralPath "${r}gapbox-tools.txt")) { $ToolsDisk = $r.TrimEnd('\') }
}
if ($PayloadRoot) {
    try {
        $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "Game Files.lnk"))
        $lnk.TargetPath = $PayloadRoot
        $lnk.Description = "Read-only game files from the host"
        $lnk.Save()
    } catch {}
}

# Version 2: the host never opens this Windows disk. Everything it hands over comes on the drives the VM has:
# the game DVD (above), the settings DVD (gapbox-config.txt), the GPU driver DVD (gapbox-gpu.txt) and the saves disk,
# which this script formats on first sight and which outlives this Windows disk.
$GuestVersion = 3
$ConfigRoot = $null
$GpuRoot = $null
$SavesRoot = $null
$SavedFolders = @("Documents", "Saved Games", "AppData")
# AppData is kept without what Windows and drivers rebuild.
$AppDataSkip = @("Local\Temp", "Local\Packages", "Local\D3DSCache", "Local\Microsoft\Windows", "Local\Microsoft\WindowsApps",
                 "Local\Microsoft\Edge", "Roaming\Microsoft\Windows", "Roaming\Microsoft\Protect")
$CacheNames = @("Cache", "Caches", "Code Cache", "GPUCache", "ShaderCache", "DXCache", "GLCache", "CrashDumps", "INetCache")
$SavesMarker = Join-Path $GapboxRoot "saves-restored.txt"
foreach ($drv in [char[]](68..90)) {
    $r = "${drv}:\"
    if (-not (Test-Path -LiteralPath $r)) { continue }
    if (-not $ConfigRoot -and (Test-Path -LiteralPath "${r}gapbox-config.txt")) { $ConfigRoot = $r.TrimEnd('\') }
    if (-not $GpuRoot -and (Test-Path -LiteralPath "${r}gapbox-gpu.txt")) { $GpuRoot = $r.TrimEnd('\') }
}

function Copy-Tree([string]$from, [string]$to, [string[]]$more) {
    # /B: backup rights, so files Windows locks to the user are copied too. /XJ: profile links are not followed.
    $a = @($from, $to, "/E", "/B", "/XJ", "/COPY:DAT", "/R:1", "/W:1", "/MT:8", "/NFL", "/NDL", "/NP", "/NJH", "/NJS") + $more
    & robocopy.exe @a | Out-Null
    return $LASTEXITCODE
}

# The saves disk: the one disk that is neither this Windows nor a DVD.
function Open-SavesDisk {
    try {
        $d = Get-Disk -ErrorAction Stop | Where-Object { -not $_.IsBoot -and -not $_.IsSystem -and $_.BusType -ne 'File Backed Virtual' } | Select-Object -First 1
        if (-not $d) { Write-Log "[SAVES] no saves disk"; return }
        if ($d.IsOffline) { Set-Disk -Number $d.Number -IsOffline $false -ErrorAction Stop }
        if ($d.IsReadOnly) { Set-Disk -Number $d.Number -IsReadOnly $false -ErrorAction Stop }
        $d = Get-Disk -Number $d.Number
        if ($d.PartitionStyle -eq 'RAW') {
            Initialize-Disk -Number $d.Number -PartitionStyle GPT -ErrorAction Stop
            $p = New-Partition -DiskNumber $d.Number -UseMaximumSize -ErrorAction Stop
            Format-Volume -Partition $p -FileSystem NTFS -NewFileSystemLabel "GAPBOXSAVES" -Confirm:$false -ErrorAction Stop | Out-Null
            Write-Log "[SAVES] formatted the new saves disk"
        }
        $p = Get-Partition -DiskNumber $d.Number -ErrorAction Stop | Where-Object { $_.Type -eq 'Basic' } | Select-Object -First 1
        if (-not $p) { Write-Log "[SAVES] the saves disk has no data partition"; return }
        if (-not $p.DriveLetter -or $p.DriveLetter -eq [char]0) {
            $used = @(Get-Volume | ForEach-Object { "$($_.DriveLetter)" })
            $free = [char[]](83..90) + [char[]](72..82) | Where-Object { $used -notcontains "$_" -and -not (Test-Path "${_}:\") } | Select-Object -First 1
            Set-Partition -DiskNumber $d.Number -PartitionNumber $p.PartitionNumber -NewDriveLetter $free -ErrorAction Stop
            $p = Get-Partition -DiskNumber $d.Number -PartitionNumber $p.PartitionNumber
        }
        $script:SavesRoot = "$($p.DriveLetter):"
        New-Item -ItemType Directory -Force -Path "$($script:SavesRoot)\profile" | Out-Null
    } catch { Write-Log "[SAVES] ERR=$_" }
}

# Saves go back into a new Windows once: first what the saves disk holds, then saves that waited on the host
# (taken out of an older Windows disk). /XO keeps a newer file that is already here.
function Restore-Saves {
    if (Test-Path -LiteralPath $SavesMarker) { return }
    $rcs = @()
    $srcs = @()
    if ($SavesRoot) { $srcs += "$SavesRoot\profile" }
    if ($ConfigRoot) { $srcs += "$ConfigRoot\saves" }
    foreach ($src in $srcs) {
        foreach ($n in $SavedFolders) {
            if (Test-Path -LiteralPath "$src\$n") { $rcs += (Copy-Tree "$src\$n" "$env:USERPROFILE\$n" @("/XO")) }
        }
    }
    if (@($rcs | Where-Object { $_ -ge 8 }).Count) { Write-Log "[SAVES] restore incomplete rc=$($rcs -join ',')"; return }
    Set-Content -LiteralPath $SavesMarker -Value (Get-Date -Format o) -Encoding ascii
    $have = 0
    $tops = @()
    foreach ($src in $srcs) {
        $have += @(Get-ChildItem -LiteralPath $src -Recurse -File -Force -ErrorAction SilentlyContinue).Count
        foreach ($n in $SavedFolders) { $tops += @(Get-ChildItem -LiteralPath "$src\$n" -Directory -Force -ErrorAction SilentlyContinue | ForEach-Object { "$n\$($_.Name)" }) }
    }
    Write-Log "[SAVES] restored copies=$($rcs.Count) rc=$($rcs -join ',') files=$have from=$(($tops | Select-Object -Unique | Select-Object -First 12) -join ';')"
}

# The profile's save folders go to the saves disk at every stop and after the game ends. Only once the saves are
# back in this Windows, so an empty profile never replaces them.
function Save-Profile([string]$why) {
    if (-not $SavesRoot -or -not (Test-Path -LiteralPath $SavesMarker)) { Write-Log "[SAVES] not saved ($why): no saves disk or not restored"; return }
    $rcs = @()
    foreach ($n in $SavedFolders) {
        $from = "$env:USERPROFILE\$n"
        if (-not (Test-Path -LiteralPath $from)) { continue }
        $more = @("/PURGE")
        if ($n -eq "AppData") { $more += @("/XD") + @($AppDataSkip | ForEach-Object { "$from\$_" }) + $CacheNames }
        $rcs += (Copy-Tree $from "$SavesRoot\profile\$n" $more)
    }
    Write-Log "[SAVES] saved ($why) rc=$($rcs -join ',')"
}

# This start's display mode and text size. The virtual display driver offers the modes in its settings file; the
# guest picks the highest rate on offer, so a fixed rate takes the faster ones off. Each start begins from the
# original list.
function Set-StartSettings {
    $c = $null
    try { $c = Get-Content -LiteralPath "$ConfigRoot\config.json" -Raw | ConvertFrom-Json } catch { Write-Log "[CONFIG] ERR=$_"; return }
    $w = [int]$c.width; $h = [int]$c.height; $hz = [int]$c.hz
    Set-Content -LiteralPath (Join-Path $GapboxRoot "display.txt") -Value "${w}x${h}" -Encoding ASCII
    Set-Content -LiteralPath (Join-Path $GapboxRoot "dpi.txt") -Value "$([int]$c.dpi)" -Encoding ASCII
    $changed = $false
    try {
        $vxml = "C:\VirtualDisplayDriver\vdd_settings.xml"
        $keep = Join-Path $GapboxRoot "vdd_settings.base.xml"
        if (-not (Test-Path -LiteralPath $vxml) -and (Test-Path -LiteralPath "$DriversDir\vdd\vdd_settings.xml")) {
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $vxml) | Out-Null
            Copy-Item -LiteralPath "$DriversDir\vdd\vdd_settings.xml" -Destination $vxml
        }
        if (-not (Test-Path -LiteralPath $keep) -and (Test-Path -LiteralPath $vxml)) { Copy-Item -LiteralPath $vxml -Destination $keep }
        if (Test-Path -LiteralPath $keep) {
            $x = New-Object Xml.XmlDocument
            $x.XmlResolver = $null
            $x.Load($keep)
            if ($c.fixed_hz) {
                foreach ($n in @($x.SelectNodes('/vdd_settings/global/g_refresh_rate'))) { if ([int]$n.InnerText -gt $hz) { [void]$n.ParentNode.RemoveChild($n) } }
                foreach ($n in @($x.SelectNodes("/vdd_settings/resolutions/resolution[refresh_rate > $hz]"))) { [void]$n.ParentNode.RemoveChild($n) }
            }
            $g = $x.SelectSingleNode('/vdd_settings/global')
            if ($g -and -not $g.SelectSingleNode("g_refresh_rate[number(.) = $hz]")) {
                $n = $x.CreateElement('g_refresh_rate'); $n.InnerText = "$hz"; [void]$g.AppendChild($n)
            }
            $r = $x.SelectSingleNode('/vdd_settings/resolutions')
            if ($r -and -not $r.SelectSingleNode("resolution[width = $w and height = $h and refresh_rate = $hz]")) {
                $n = $x.CreateElement('resolution')
                $n.InnerXml = "<width>$w</width><height>$h</height><refresh_rate>$hz</refresh_rate>"
                [void]$r.AppendChild($n)
            }
            foreach ($n in @($x.SelectNodes('//max_refresh_rate'))) { if ([int]$n.InnerText -lt $hz) { $n.InnerText = "$hz" } }
            $old = if (Test-Path -LiteralPath $vxml) { [System.IO.File]::ReadAllText($vxml) } else { "" }
            $sw = New-Object System.IO.StringWriter
            $x.Save($sw)
            if ($sw.ToString() -ne $old) { $x.Save($vxml); $changed = $true }
        }
    } catch { Write-Log "[CONFIG] display list ERR=$_" }
    if ($changed) {
        # The driver reads its list when it starts.
        foreach ($dev in @(Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match 'MttVDD' -or $_.FriendlyName -match 'Virtual Display' })) {
            & pnputil.exe /restart-device "$($dev.InstanceId)" 2>&1 | Out-Null
        }
    }
    if (Test-Path -LiteralPath "$ConfigRoot\drop") {
        $rc = Copy-Tree "$ConfigRoot\drop" "C:\Users\Public\Desktop\From Host" @()
        if ($rc -ge 8) { Write-Log "[CONFIG] drop folder not copied rc=$rc" }
    }
    Write-Log "[CONFIG] display=${w}x${h}@$hz fixed=$($c.fixed_hz) dpi=$($c.dpi) vddChanged=$changed"
}

# No hypervisor inside the VM: virtualization-based security would turn every guest timer into a nested exit and use
# host CPU while the game is idle. Defender and Smart App Control would make every installer wait. Windows guards
# some of these values; what it refuses is logged.
function Set-QuietWindows {
    $bad = @()
    $adds = @(
        @("HKLM\SYSTEM\CurrentControlSet\Control\DeviceGuard", "EnableVirtualizationBasedSecurity", 0),
        @("HKLM\SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity", "Enabled", 0),
        @("HKLM\SYSTEM\CurrentControlSet\Control\Lsa", "LsaCfgFlags", 0),
        @("HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy", "VerifiedAndReputablePolicyState", 0),
        @("HKLM\SOFTWARE\Policies\Microsoft\Windows Defender", "DisableAntiSpyware", 1),
        @("HKLM\SOFTWARE\Policies\Microsoft\Windows Defender\Real-Time Protection", "DisableRealtimeMonitoring", 1))
    foreach ($s in "WinDefend", "WdNisSvc", "WdFilter", "WdNisDrv", "WdBoot") { $adds += ,@("HKLM\SYSTEM\CurrentControlSet\Services\$s", "Start", 4) }
    foreach ($a in $adds) {
        & reg.exe add $a[0] /v $a[1] /t REG_DWORD /d $a[2] /f 2>&1 | Out-Null
        if ($LASTEXITCODE) { $bad += "$(Split-Path -Leaf $a[0])\$($a[1])" }
    }
    # A VM restarts as a new one: no resume from hibernation, no fast startup, no boot menu or recovery screen
    # waiting for a key before Windows starts.
    & powercfg.exe /h off 2>&1 | Out-Null
    & reg.exe add "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Power" /v HiberbootEnabled /t REG_DWORD /d 0 /f 2>&1 | Out-Null
    foreach ($b in @(@("/timeout", "0"), @("/set", "{default}", "bootstatuspolicy", "IgnoreAllFailures"),
                     @("/set", "{default}", "recoveryenabled", "No"), @("/set", "{bootmgr}", "displaybootmenu", "No"))) {
        & bcdedit.exe @b 2>&1 | Out-Null
        if ($LASTEXITCODE) { $bad += "bcdedit $($b[-2])" }
    }
    Write-Log "[QUIET] refused=$(if ($bad) { $bad -join ',' } else { 'none' })"
}

# The host's GPU drivers, copied into HostDriverStore when they differ from the last copy. Folders of an older
# driver stay; Windows only loads the folder the host names.
function Update-GpuDrivers {
    try {
        $want = (Get-Content -LiteralPath "$GpuRoot\gapbox-gpu.txt" -Raw).Trim()
        $have = try { (Get-Content -LiteralPath (Join-Path $GapboxRoot "gpu.txt") -Raw -ErrorAction Stop).Trim() } catch { "" }
        if ($want -eq $have) { Write-Log "[GPU] drivers current"; return }
        $repo = "$env:SystemRoot\System32\HostDriverStore\FileRepository"
        New-Item -ItemType Directory -Force -Path $repo | Out-Null
        $new = @(Get-ChildItem -LiteralPath "$GpuRoot\FileRepository" -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.Name })
        $rcs = @()
        foreach ($n in $new) { $rcs += (Copy-Tree "$GpuRoot\FileRepository\$n" "$repo\$n" @()) }
        foreach ($sd in "System32", "SysWOW64") {
            if (Test-Path -LiteralPath "$GpuRoot\$sd") { $rcs += (Copy-Tree "$GpuRoot\$sd" "$env:SystemRoot\$sd" @()) }
        }
        foreach ($dev in @(Get-PnpDevice -Class Display -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -notmatch 'MttVDD' -and $_.FriendlyName -notmatch 'Virtual Display|Hyper-V Video|Basic Display' })) {
            & pnputil.exe /restart-device "$($dev.InstanceId)" 2>&1 | Out-Null
        }
        if (@($rcs | Where-Object { $_ -ge 8 }).Count) { Write-Log "[GPU] driver copy incomplete rc=$($rcs -join ',')"; return }
        Set-Content -LiteralPath (Join-Path $GapboxRoot "gpu.txt") -Value $want -Encoding UTF8
        Write-Log "[GPU] drivers copied folders=$($new -join ',')"
    } catch { Write-Log "[GPU] ERR=$_" }
}

if (-not $LaunchOnly -and -not (Test-Path -LiteralPath (Join-Path $GapboxRoot "firstboot.txt"))) {
    Set-QuietWindows
    Open-SavesDisk
    if ($ConfigRoot) { Set-StartSettings }
    if ($GpuRoot) { Update-GpuDrivers }
    if ($SavesRoot -or $ConfigRoot) { Restore-Saves }
}

# The VM is offline and disposable: no UAC prompts over the game, no SmartScreen, no firewall, and a crash stays
# on screen instead of rebooting.
$env:SEE_MASK_NOZONECHECKS = "1"
try {
    $as = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Policies\Associations"
    New-Item -Path $as -Force -ErrorAction SilentlyContinue | Out-Null
    Set-ItemProperty -Path $as -Name "LowRiskFileTypes" -Type String -Value ".exe;.dll;.bat;.cmd;.ps1;.msi" -ErrorAction SilentlyContinue
    $uac = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
    Set-ItemProperty -Path $uac -Name "PromptOnSecureDesktop" -Type DWord -Value 0 -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $uac -Name "ConsentPromptBehaviorAdmin" -Type DWord -Value 0 -ErrorAction SilentlyContinue
    Set-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer" -Name "SmartScreenEnabled" -Type String -Value "Off" -ErrorAction SilentlyContinue
    $cc = "HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl"
    Set-ItemProperty -Path $cc -Name "AutoReboot" -Type DWord -Value 0 -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $cc -Name "CrashDumpEnabled" -Type DWord -Value 3 -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $cc -Name "LogEvent" -Type DWord -Value 1 -ErrorAction SilentlyContinue
    & netsh.exe advfirewall set allprofiles state off 2>&1 | Out-Null
    # Leave TDR (GPU hang recovery) at the Windows default. Raising it to 60 s meant a hung GPU-PV
    # frame pinned the shared physical GPU - and the host desktop with it - for up to a minute; at the
    # default a hang clears in ~2 s, so a slow guest frame can never lock the host display.
    # Disks made before 1.0.2 still carry the 60 s values; Windows reads them only at boot, so remove them and restart once.
    $gd = "HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
    $tdr = @((Get-ItemProperty -Path $gd -ErrorAction SilentlyContinue).PSObject.Properties.Name | Where-Object { $_ -in "TdrDelay", "TdrDdiDelay" })
    if ($tdr.Count -and -not $LaunchOnly) {
        Remove-ItemProperty -Path $gd -Name $tdr -ErrorAction SilentlyContinue
        $left = @((Get-ItemProperty -Path $gd -ErrorAction SilentlyContinue).PSObject.Properties.Name | Where-Object { $_ -in "TdrDelay", "TdrDdiDelay" })
        if (-not $left.Count) {
            Write-Log "[GPU] removed old GPU hang timeout ($($tdr -join ',')), restarting so Windows uses the default"
            Start-Process -FilePath "shutdown.exe" -ArgumentList "/r","/f","/t","0" -WindowStyle Hidden
            exit 0
        }
        Write-Log "[GPU] could not remove old GPU hang timeout ($($left -join ','))"
    }
    # Keep a small dump of any program that crashes.
    $ld = "HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"
    New-Item -Path $ld -Force -ErrorAction SilentlyContinue | Out-Null
    Set-ItemProperty -Path $ld -Name "DumpFolder" -Type ExpandString -Value (Join-Path $LogDir "dumps") -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $ld -Name "DumpType" -Type DWord -Value 1 -ErrorAction SilentlyContinue
    Set-ItemProperty -Path $ld -Name "DumpCount" -Type DWord -Value 4 -ErrorAction SilentlyContinue
    # This Windows has no Game Bar, so a controller would open an "open this link with" box over the game.
    foreach ($proto in "ms-gamebar", "ms-gamebarservices", "ms-gamingoverlay") {
        $pk = "HKLM:\SOFTWARE\Classes\$proto"
        New-Item -Path "$pk\shell\open\command" -Force -Value "$env:windir\System32\systray.exe" -ErrorAction SilentlyContinue | Out-Null
        Set-ItemProperty -Path $pk -Name "URL Protocol" -Value "" -ErrorAction SilentlyContinue
        Set-ItemProperty -Path $pk -Name "NoOpenWith" -Value "" -ErrorAction SilentlyContinue
    }
    & reg.exe add "HKCU\System\GameConfigStore" /v GameDVR_Enabled /t REG_DWORD /d 0 /f 2>&1 | Out-Null
    & reg.exe add "HKLM\SOFTWARE\Policies\Microsoft\Windows\GameDVR" /v AllowGameDVR /t REG_DWORD /d 0 /f 2>&1 | Out-Null
    # The NVIDIA driver keeps no shader cache when these folders are missing.
    New-Item -ItemType Directory -Force -Path (Join-Path $LogDir "dumps"), "$env:LOCALAPPDATA\NVIDIA\DXCache", "C:\ProgramData\NVIDIA Corporation\NV_Cache" -ErrorAction SilentlyContinue | Out-Null
} catch {}

# Stop background services that only use CPU in an offline VM. Processor idle stays on, so an idle virtual CPU
# halts instead of spinning on the host.
try {
    foreach ($sv in "WSearch","SysMain","DiagTrack","wuauserv","MapsBroker","dmwappushservice","WerSvc","WinDefend","vmickvpexchange","vmicguestinterface") {
        Stop-Service -Name $sv -Force -ErrorAction SilentlyContinue
        Set-Service -Name $sv -StartupType Disabled -ErrorAction SilentlyContinue
    }
    & powercfg.exe /setactive SCHEME_BALANCED 2>&1 | Out-Null
    & powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR IDLEDISABLE 0 2>&1 | Out-Null
    & powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_PROCESSOR PROCTHROTTLEMAX 100 2>&1 | Out-Null
    & powercfg.exe /setactive SCHEME_CURRENT 2>&1 | Out-Null
} catch {}

$nics = @(Get-NetAdapter -ErrorAction SilentlyContinue).Count
Write-Log "[GAPBOX] READY v=$GuestVersion payload=$PayloadRoot stage=$StageRoot tools=$ToolsDisk config=$ConfigRoot saves=$SavesRoot gpu=$GpuRoot netAdapters=$nics"
if ($nics -gt 0) { Write-Log "[GAPBOX] WARNING: a network adapter is present; the sandbox is meant to have none" }

# Guest files are compared by hash because a rebuilt disk can carry the same size and date. A file in use
# (a loaded driver) is renamed aside, and the new copy loads at the next boot.
if ($ToolsDisk -and -not $LaunchOnly) {
    try {
        $syncMap = @(
            @{ Src = "$ToolsDisk\gapbox_capture.exe"; Dst = Join-Path $ToolsDir "gapbox_capture.exe" },
            @{ Src = "$ToolsDisk\gapbox_audio.exe";   Dst = Join-Path $ToolsDir "gapbox_audio.exe" },
            @{ Src = "$ToolsDisk\gbshm.sys";          Dst = Join-Path $ToolsDir "gbshm.sys" },
            @{ Src = "$ToolsDisk\gapbox-guest.ps1";   Dst = Join-Path $GapboxRoot "gapbox-guest.ps1" },
            @{ Src = "$ToolsDisk\deps-install.ps1";   Dst = Join-Path $GapboxRoot "deps-install.ps1" },
            @{ Src = "$ToolsDisk\launch-gapbox.vbs";  Dst = Join-Path $GapboxRoot "launch-gapbox.vbs" }
        )
        $synced = @()
        foreach ($m in $syncMap) {
            if (-not (Test-Path -LiteralPath $m.Src)) { continue }
            if ((Test-Path -LiteralPath $m.Dst) -and (Get-FileHash -LiteralPath $m.Dst).Hash -eq (Get-FileHash -LiteralPath $m.Src).Hash) { continue }
            try { Copy-Item -LiteralPath $m.Src -Destination $m.Dst -Force -ErrorAction Stop; $synced += (Split-Path -Leaf $m.Dst) }
            catch {
                try {
                    Move-Item -LiteralPath $m.Dst -Destination "$($m.Dst).old-$(Get-Date -Format yyyyMMddHHmmss)" -Force -ErrorAction Stop
                    Copy-Item -LiteralPath $m.Src -Destination $m.Dst -Force -ErrorAction Stop
                    $synced += "$(Split-Path -Leaf $m.Dst)(renamed)"
                } catch { Write-Log "[TOOLS] skip $(Split-Path -Leaf $m.Dst): $_" }
            }
        }
        if (Test-Path -LiteralPath "$ToolsDisk\drivers") { Copy-Item -Path "$ToolsDisk\drivers" -Destination $GapboxRoot -Recurse -Force -ErrorAction SilentlyContinue }
        Write-Log "[TOOLS] synced=$($synced -join ',')"
    } catch { Write-Log "[TOOLS] ERR=$_" }
}

# CMD:shutdown       stop everything running from the game folder and power off
# CMD:run <exe> [a]  start a program from the tools folder or the game disk only
# CMD:launch         install staged dependencies and start the game; during start-up it waits for the main loop
$script:rxBuf = ""
$script:launchAsked = $false
$script:stopping = $false
# Stop sends CMD:shutdown and a Windows shutdown at once; Windows may end the game before COM1 is read.
Add-Type -Name Win32Session -Namespace Gapbox -MemberDefinition '[DllImport("user32.dll")] public static extern int GetSystemMetrics(int nIndex);' -ErrorAction SilentlyContinue
function Test-ShuttingDown { try { [Gapbox.Win32Session]::GetSystemMetrics(0x2000) -ne 0 } catch { $false } }   # SM_SHUTTINGDOWN
$script:gamePid = $null
$script:gameSince = $null
function Get-GameProcesses {
    if (-not $PayloadRoot) { return }
    Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith("$PayloadRoot\", [System.StringComparison]::OrdinalIgnoreCase) }
}
# gb_game.txt tells the capture helper which program is the game.
function Write-GameName([string]$exe) {
    Set-Content -LiteralPath (Join-Path $ToolsDir "gb_game.txt") -Value (Split-Path -Leaf $exe) -Encoding ASCII -ErrorAction SilentlyContinue
}
function Read-HostCommands {
    try {
        if ($null -eq $script:com1 -or (-not $script:com1.IsOpen)) { return }
        if ($script:com1.BytesToRead -le 0) { return }
        $chunk = $script:com1.ReadExisting()
        if (-not $chunk) { return }
        $script:rxBuf += $chunk
        while ($script:rxBuf -match "([^\r\n]*)[\r\n]+([\s\S]*)") {
            $line = $Matches[1].Trim()
            $script:rxBuf = $Matches[2]
            if (-not $line) { continue }
            if ($line -match '^CMD:shutdown\b') {
                # Stop the game first and force the shutdown, so no program holds it past the host's grace time.
                Write-Log "[CMD] shutdown"
                $script:stopping = $true
                if ($script:gamePid) { Stop-Process -Id $script:gamePid -Force -ErrorAction SilentlyContinue }
                Get-GameProcesses | Stop-Process -Force -ErrorAction SilentlyContinue
                Save-Profile "stop"
                Start-Process -FilePath "shutdown.exe" -ArgumentList "/s","/f","/t","0" -WindowStyle Hidden
            } elseif ($line -match '^CMD:launch\b') {
                $script:launchAsked = $true
            } elseif ($line -match '^CMD:run\s+(.+)$') {
                $rest = $Matches[1].Trim()
                $exeTok = $rest; $argTok = ""
                if ($rest -match '^"([^"]+)"(?:\s+(.*))?$' -or $rest -match '^(\S+)(?:\s+(.*))?$') {
                    $exeTok = $Matches[1]
                    $argTok = if ($Matches[2]) { $Matches[2].Trim() } else { "" }
                }
                $target = if ([System.IO.Path]::IsPathRooted($exeTok)) { $exeTok } else { Join-Path $ToolsDir $exeTok }
                $full = [System.IO.Path]::GetFullPath($target)
                $roots = @("$ToolsDir\")
                if ($PayloadRoot) { $roots += "$PayloadRoot\" }
                $inGame = $PayloadRoot -and $full.StartsWith("$PayloadRoot\", [System.StringComparison]::OrdinalIgnoreCase)
                $allowed = @($roots | Where-Object { $full.StartsWith($_, [System.StringComparison]::OrdinalIgnoreCase) }).Count -gt 0
                if ($allowed -and (Test-Path -LiteralPath $full)) {
                    Write-Log "[CMD] run $full $argTok"
                    $spArgs = @{ FilePath = $full; PassThru = $true }
                    if ($inGame) { $spArgs["WorkingDirectory"] = (Split-Path -Parent $full) } else { $spArgs["WindowStyle"] = "Hidden" }
                    if ($argTok) { $spArgs["ArgumentList"] = $argTok }
                    $p = Start-Process @spArgs
                    if ($inGame -and $p) { $script:gamePid = $p.Id; $script:gameProc = $p; $script:gameSince = Get-Date; Write-GameName $full }
                } else {
                    Write-Log "[CMD] refused or missing: $full"
                }
            }
        }
    } catch { Write-Log "[CMD] ERR=$_" }
}
# From here Write-Log also polls COM1, so a shutdown works during the long steps below.
if (-not $LaunchOnly) { $script:pollReady = $true; Read-HostCommands }

# Root-enumerated drivers (virtual display, virtual speaker) have no hardware to attach to, so the device node
# is created with SetupAPI and the staged driver is bound to it.
$installerCs = @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class GapboxDevInstall {
    [StructLayout(LayoutKind.Sequential)]
    struct SP_DEVINFO_DATA { public uint cbSize; public Guid ClassGuid; public uint DevInst; public IntPtr Reserved; }
    [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetupDiGetINFClassW(string InfName, out Guid ClassGuid, StringBuilder ClassName, uint ClassNameSize, IntPtr RequiredSize);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern IntPtr SetupDiCreateDeviceInfoList(ref Guid ClassGuid, IntPtr hwndParent);
    [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetupDiCreateDeviceInfoW(IntPtr DeviceInfoSet, string DeviceName, ref Guid ClassGuid, string DeviceDescription, IntPtr hwndParent, uint CreationFlags, ref SP_DEVINFO_DATA DeviceInfoData);
    [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetupDiSetDeviceRegistryPropertyW(IntPtr DeviceInfoSet, ref SP_DEVINFO_DATA DeviceInfoData, uint Property, byte[] PropertyBuffer, uint PropertyBufferSize);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiCallClassInstaller(uint InstallFunction, IntPtr DeviceInfoSet, ref SP_DEVINFO_DATA DeviceInfoData);
    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiDestroyDeviceInfoList(IntPtr DeviceInfoSet);
    [DllImport("newdev.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool UpdateDriverForPlugAndPlayDevicesW(IntPtr hwndParent, string HardwareId, string FullInfPath, uint InstallFlags, out bool bRebootRequired);

    public static string Install(string infPath, string hwId) {
        Guid cls;
        var clsName = new StringBuilder(64);
        if (!SetupDiGetINFClassW(infPath, out cls, clsName, 64, IntPtr.Zero)) return "ERR_INFCLASS=" + Marshal.GetLastWin32Error();
        IntPtr dis = SetupDiCreateDeviceInfoList(ref cls, IntPtr.Zero);
        if (dis == IntPtr.Zero || dis == new IntPtr(-1)) return "ERR_LIST=" + Marshal.GetLastWin32Error();
        try {
            var did = new SP_DEVINFO_DATA();
            did.cbSize = (uint)Marshal.SizeOf(did);
            // DICD_GENERATE_ID = 1
            if (!SetupDiCreateDeviceInfoW(dis, clsName.ToString(), ref cls, null, IntPtr.Zero, 1, ref did)) return "ERR_CREATE=" + Marshal.GetLastWin32Error();
            byte[] hw = Encoding.Unicode.GetBytes(hwId + "\0\0");
            // SPDRP_HARDWAREID = 1
            if (!SetupDiSetDeviceRegistryPropertyW(dis, ref did, 1, hw, (uint)hw.Length)) return "ERR_PROP=" + Marshal.GetLastWin32Error();
            // DIF_REGISTERDEVICE = 0x19
            if (!SetupDiCallClassInstaller(0x19, dis, ref did)) return "ERR_REG=" + Marshal.GetLastWin32Error();
        } finally { SetupDiDestroyDeviceInfoList(dis); }
        bool reboot;
        // INSTALLFLAG_FORCE = 1
        if (!UpdateDriverForPlugAndPlayDevicesW(IntPtr.Zero, hwId, infPath, 1, out reboot)) return "ERR_UPDATE=" + Marshal.GetLastWin32Error();
        return "OK reboot=" + reboot;
    }
}
'@
function Initialize-DevInstaller {
    if (-not ('GapboxDevInstall' -as [type])) { Add-Type -TypeDefinition $installerCs -Language CSharp -ErrorAction Stop }
}
# The first Root\... id in the INF's model section is the id the device node needs.
function Get-InfHardwareId([string]$inf, [string]$fallback) {
    try {
        $m = Select-String -LiteralPath $inf -Pattern '(?i)\b(root\\[A-Za-z0-9_&\-]+)' | Select-Object -First 1
        if ($m) { return $m.Matches[0].Groups[1].Value }
    } catch {}
    return $fallback
}
# Trust the driver package's signer so Windows installs it without a prompt.
function Add-DriverSignerTrust([string]$cat) {
    try {
        $sig = Get-AuthenticodeSignature -LiteralPath $cat -ErrorAction SilentlyContinue
        if (-not ($sig -and $sig.SignerCertificate)) { return }
        $cer = Join-Path $env:TEMP ("gapbox-signer-" + $sig.SignerCertificate.Thumbprint + ".cer")
        [System.IO.File]::WriteAllBytes($cer, $sig.SignerCertificate.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Cert))
        Import-Certificate -FilePath $cer -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null
        # A self-signed test certificate also has to be a trusted root (test signing is on in this VM only).
        if ($sig.SignerCertificate.Subject -eq $sig.SignerCertificate.Issuer) { Import-Certificate -FilePath $cer -CertStoreLocation Cert:\LocalMachine\Root | Out-Null }
    } catch { Write-Log "[DRIVER] trust ERR=$_" }
}

# The virtual display gives the game a flip-model swap chain on GPU-PV and the size and rate the host asks for.
# The Hyper-V video adapter is turned off so there is only one screen.
$vddDir = Join-Path $DriversDir "vdd"
function Install-VirtualDisplay {
    $vddInf = Get-ChildItem -LiteralPath $vddDir -Filter *.inf -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $vddInf) { return }
    try {
        $cat = [System.IO.Path]::ChangeExtension($vddInf.FullName, ".cat")
        if (Test-Path -LiteralPath $cat) { Add-DriverSignerTrust $cat }
        & pnputil.exe /add-driver $vddInf.FullName 2>&1 | Out-Null
        Initialize-DevInstaller
        $hw = Get-InfHardwareId $vddInf.FullName 'Root\MttVDD'
        $isVdd = { $_.InstanceId -match 'MttVDD' -or $_.FriendlyName -match 'Virtual Display' }
        $existing = Get-PnpDevice -Class Display -ErrorAction SilentlyContinue | Where-Object $isVdd
        $inst = if ($existing) { "ALREADY_PRESENT" } else { [GapboxDevInstall]::Install($vddInf.FullName, $hw) }
        if (-not $existing) { Start-Sleep -Seconds 2 }
        $disp = Get-PnpDevice -Class Display -ErrorAction SilentlyContinue
        $vddOk = $disp | Where-Object $isVdd | Where-Object { $_.Status -eq 'OK' }
        $hvOff = "none"
        if ($vddOk) {
            foreach ($d in ($disp | Where-Object { $_.FriendlyName -match 'Hyper-V Video|Basic Display' -and $_.Status -eq 'OK' })) {
                Disable-PnpDevice -InstanceId $d.InstanceId -Confirm:$false -ErrorAction SilentlyContinue
                $hvOff = $d.FriendlyName
            }
            if ($hvOff -ne "none") { Start-Sleep -Seconds 2 }
            Set-SingleDisplay
            Set-DisplayMode
            Set-GuestDpi
        }
        $summary = (($disp | ForEach-Object { "$($_.FriendlyName)[$($_.Status)]" }) -join "; ")
        Write-Log "[DISPLAY] install=$inst hwid=$hw disabled=$hvOff displays=$summary"
    } catch { Write-Log "[DISPLAY] ERR=$_" }
}

function Set-SingleDisplay {
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue
        if ([System.Windows.Forms.Screen]::AllScreens.Length -le 1) { return }
        if (-not ('GapboxSingleDisplay' -as [type])) {
            Add-Type -Language CSharp -ErrorAction Stop -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class GapboxSingleDisplay {
    [DllImport("user32.dll")] static extern int GetDisplayConfigBufferSizes(uint flags, out uint numPaths, out uint numModes);
    [DllImport("user32.dll")] static extern int QueryDisplayConfig(uint flags, ref uint numPaths, byte[] paths, ref uint numModes, byte[] modes, IntPtr curTopology);
    [DllImport("user32.dll")] static extern int SetDisplayConfig(uint numPaths, byte[] paths, uint numModes, byte[] modes, uint flags);
    public static string ForceOne() {
        uint np = 0, nm = 0;
        // QDC_ONLY_ACTIVE_PATHS = 2
        int rc = GetDisplayConfigBufferSizes(2, out np, out nm);
        if (rc != 0 || np <= 1) return "skip paths=" + np;
        byte[] paths = new byte[np * 72];
        byte[] modes = new byte[nm * 64];
        rc = QueryDisplayConfig(2, ref np, paths, ref nm, modes, IntPtr.Zero);
        if (rc != 0 || np <= 1) return "query rc=" + rc;
        // Keep only the first active path.
        byte[] one = new byte[72];
        Array.Copy(paths, 0, one, 0, 72);
        // SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | SDC_SAVE_TO_DATABASE
        return "set rc=" + SetDisplayConfig(1, one, nm, modes, 0x80 | 0x20 | 0x400 | 0x200);
    }
}
'@
        }
        Write-Log "[DISPLAY] single $([GapboxSingleDisplay]::ForceOne())"
    } catch { Write-Log "[DISPLAY] single ERR=$_" }
}

# display.txt holds WIDTHxHEIGHT from the host (default 1920x1080). The refresh rate is the highest the virtual
# display offers at that size.
function Set-DisplayMode {
    try {
        $w = 1920; $h = 1080
        $f = Join-Path $GapboxRoot "display.txt"
        if (Test-Path -LiteralPath $f) {
            $t = (Get-Content -LiteralPath $f -TotalCount 1 -ErrorAction SilentlyContinue)
            if ($t -match '^\s*(\d{3,5})\s*x\s*(\d{3,5})\s*$') { $w = [int]$Matches[1]; $h = [int]$Matches[2] }
        }
        if (-not ('GapboxDisplayMode' -as [type])) {
            Add-Type -Language CSharp -ErrorAction Stop -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class GapboxDisplayMode {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct DEVMODE {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
        public ushort dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra;
        public uint dmFields;
        public int dmPositionX, dmPositionY;
        public uint dmDisplayOrientation, dmDisplayFixedOutput;
        public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
        public ushort dmLogPixels;
        public uint dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency;
        public uint dmICMMethod, dmICMIntent, dmMediaType, dmDitherType, dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight;
    }
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int ChangeDisplaySettingsEx(string dev, ref DEVMODE dm, IntPtr hwnd, uint flags, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
    public static string Set(uint w, uint h, uint hz) {
        var dm = new DEVMODE();
        dm.dmSize = (ushort)Marshal.SizeOf(typeof(DEVMODE));
        dm.dmPelsWidth = w; dm.dmPelsHeight = h; dm.dmDisplayFrequency = hz;
        // DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
        dm.dmFields = 0x80000 | 0x100000 | 0x400000;
        // CDS_UPDATEREGISTRY = 1
        return w + "x" + h + "@" + hz + " rc=" + ChangeDisplaySettingsEx(null, ref dm, IntPtr.Zero, 1, IntPtr.Zero);
    }
    public static uint MaxHz(uint w, uint h) {
        var dm = new DEVMODE();
        dm.dmSize = (ushort)Marshal.SizeOf(typeof(DEVMODE));
        uint best = 60;
        for (int i = 0; EnumDisplaySettings(null, i, ref dm); ++i)
            if (dm.dmPelsWidth == w && dm.dmPelsHeight == h && dm.dmDisplayFrequency > best) best = dm.dmDisplayFrequency;
        return best;
    }
}
'@
        }
        $r = [GapboxDisplayMode]::Set($w, $h, [GapboxDisplayMode]::MaxHz($w, $h))
        if ($r -notmatch 'rc=0$') { $r += " fallback=" + [GapboxDisplayMode]::Set($w, $h, 60) }
        Write-Log "[DISPLAY] mode $r"
    } catch { Write-Log "[DISPLAY] mode ERR=$_" }
}

# Match the host's UI scale so text is sharp in the viewer. dpi.txt holds the host DPI (96 = 100%, default 120).
# Applies to programs started after this.
function Set-GuestDpi {
    try {
        $dpi = 120
        $f = Join-Path $GapboxRoot "dpi.txt"
        if (Test-Path -LiteralPath $f) { $t = Get-Content -LiteralPath $f -TotalCount 1 -ErrorAction SilentlyContinue; if ($t -match '^\s*(\d+)\s*$') { $dpi = [int]$Matches[1] } }
        if ($dpi -lt 96 -or $dpi -gt 288) { $dpi = 120 }
        Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name LogPixels -Value $dpi -Type DWord -Force
        Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name Win8DpiScaling -Value 1 -Type DWord -Force
        Write-Log "[DISPLAY] dpi=$dpi"
    } catch { Write-Log "[DISPLAY] dpi ERR=$_" }
}

# gbshm.sys maps the shared-memory ring the host viewer reads. gapbox_capture.exe writes the desktop frames into
# it and plugs a virtual Xbox pad through ViGEmBus.
$captureExe = Join-Path $ToolsDir "gapbox_capture.exe"
$ringSys    = Join-Path $ToolsDir "gbshm.sys"
function Install-PadDriver {
    try {
        $vg = Get-ChildItem -LiteralPath (Join-Path $DriversDir "vigembus") -Filter *.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($vg -and -not (Get-Service -Name "ViGEmBus" -ErrorAction SilentlyContinue)) {
            $v = Start-Process -FilePath $vg.FullName -ArgumentList "/exenoui","/qn","/norestart" -WindowStyle Hidden -Wait -PassThru
            Write-Log "[PAD] ViGEmBus install exit=$($v.ExitCode) service=$((Get-Service -Name ViGEmBus -ErrorAction SilentlyContinue).Status)"
        }
    } catch { Write-Log "[PAD] ERR=$_" }
}
function Start-Capture {
    if (-not (Test-Path -LiteralPath $captureExe)) { return }
    if (Get-Process -Name "gapbox_capture" -ErrorAction SilentlyContinue) { return }
    try {
        # Flip-model presentation for windowed games, so the game's frame rate is not tied to the display.
        Get-ChildItem "Registry::HKEY_USERS" -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^S-1-5-21-[\d-]+$' } | ForEach-Object {
            $k = "Registry::HKEY_USERS\$($_.PSChildName)\Software\Microsoft\DirectX\UserGpuPreferences"
            if (-not (Test-Path $k)) { New-Item -Path $k -Force | Out-Null }
            Set-ItemProperty -Path $k -Name "DirectXUserGlobalSettings" -Value "SwapEffectUpgrade=1;VRROptimizeEnable=0;" -Force
        }
        if ((Test-Path -LiteralPath $ringSys) -and -not (Get-Service -Name "gbshm" -ErrorAction SilentlyContinue)) {
            Write-Log "[CAPTURE] service create $(& sc.exe create gbshm type= kernel start= system binPath= "$ringSys" 2>&1)"
        }
        $s = Get-Service -Name "gbshm" -ErrorAction SilentlyContinue
        if ($s -and $s.Status -ne "Running") { Write-Log "[CAPTURE] service start $(& sc.exe start gbshm 2>&1)" }
        # ViGEmBus must exist before the capture helper starts, or it cannot plug the pad.
        Install-PadDriver
        $p = Start-Process -FilePath $captureExe -WorkingDirectory $ToolsDir -WindowStyle Hidden -PassThru
        Write-Log "[CAPTURE] started pid=$($p.Id)"
    } catch { Write-Log "[CAPTURE] ERR=$_" }
}

# The VM has no sound card: a virtual speaker becomes the default output, and gapbox_audio.exe streams what plays
# on it to the host viewer.
$audioExe = Join-Path $ToolsDir "gapbox_audio.exe"
function Install-SoundDriver {
    try {
        foreach ($n in "AudioEndpointBuilder", "Audiosrv") {
            Set-Service -Name $n -StartupType Automatic -ErrorAction SilentlyContinue
            Start-Service -Name $n -ErrorAction SilentlyContinue
        }
        $inf = Get-ChildItem -LiteralPath (Join-Path $DriversDir "vad") -Filter *.inf -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($inf) {
            $hw = Get-InfHardwareId $inf.FullName 'Root\VirtualAudioDriver'
            if (-not (Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.HardwareID -contains $hw })) {
                $cat = [System.IO.Path]::ChangeExtension($inf.FullName, ".cat")
                if (Test-Path -LiteralPath $cat) { Add-DriverSignerTrust $cat }
                Initialize-DevInstaller
                Write-Log "[AUDIO] driver install hwid=$hw $([GapboxDevInstall]::Install($inf.FullName, $hw))"
                Restart-Service -Name "Audiosrv" -Force -ErrorAction SilentlyContinue
                Start-Sleep -Seconds 3
            }
        }
    } catch { Write-Log "[AUDIO] driver ERR=$_" }
}
function Start-Audio {
    if (-not (Test-Path -LiteralPath $audioExe)) { return }
    if (Get-Process -Name "gapbox_audio" -ErrorAction SilentlyContinue) { return }
    try {
        Install-SoundDriver
        # Show every render endpoint and make the first active one the default for all roles.
        try {
            if (-not ('GapboxAudioPolicy' -as [type])) {
                Add-Type -Language CSharp -ErrorAction Stop -TypeDefinition @'
using System; using System.Runtime.InteropServices;
[ComImport, Guid("f8679f50-850a-41cf-9c72-430f290290c8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IPolicyConfig { void a(); void b(); void c(); void d(); void e(); void f(); void g(); void h(); void i(); void j();
  [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role);
  [PreserveSig] int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string id, int visible); }
[ComImport, Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")] class CPolicyConfigClient {}
public static class GapboxAudioPolicy {
  public static int Show(string id) { return ((IPolicyConfig)new CPolicyConfigClient()).SetEndpointVisibility(id, 1); }
  public static int Default(string id) { var p = (IPolicyConfig)new CPolicyConfigClient(); int r = 0; for (int k = 0; k < 3; k++) r |= p.SetDefaultEndpoint(id, k); return r; } }
'@
            }
            $rk = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render'
            $eps = foreach ($k in Get-ChildItem $rk -ErrorAction SilentlyContinue) {
                $nm = (Get-ItemProperty "$($k.PSPath)\Properties" -ErrorAction SilentlyContinue).'{a45c254e-df1c-4efd-8020-67d146a850e0},2'
                [pscustomobject]@{ Id = "{0.0.0.00000000}.$($k.PSChildName)"; Name = $nm; State = (Get-ItemProperty $k.PSPath).DeviceState }
            }
            foreach ($e in $eps) { if ($e.State -ne 1) { [void][GapboxAudioPolicy]::Show($e.Id) } }
            $def = $eps | Select-Object -First 1
            $hr = if ($def) { [GapboxAudioPolicy]::Default($def.Id) } else { 'none' }
            Write-Log "[AUDIO] endpoints=$(@($eps).Count) default=$($def.Name) hr=$hr"
        } catch { Write-Log "[AUDIO] endpoint ERR=$_" }
        $p = Start-Process -FilePath $audioExe -WorkingDirectory $ToolsDir -WindowStyle Hidden -PassThru
        Write-Log "[AUDIO] started pid=$($p.Id)"
    } catch { Write-Log "[AUDIO] ERR=$_" }
}

# stage\game.json: { "name": "...", "exe": "relative\\path.exe", "args": "..." }, exe relative to the game folder.
$script:game = $null
if ($StageRoot -and $PayloadRoot -and (Test-Path -LiteralPath "$StageRoot\game.json")) {
    try {
        $g = Get-Content -LiteralPath "$StageRoot\game.json" -Raw | ConvertFrom-Json
        $exe = [System.IO.Path]::GetFullPath((Join-Path $PayloadRoot $g.exe))
        if ($exe.StartsWith("$PayloadRoot\", [System.StringComparison]::OrdinalIgnoreCase)) {
            $name = if ($g.name) { "$($g.name)" -replace '[\\/:*?"<>|]', '' } else { [System.IO.Path]::GetFileNameWithoutExtension($exe) }
            $script:game = @{ Name = $name; Exe = $exe; Args = "$($g.args)" }
        } else { Write-Log "[GAME] refused exe outside the game folder: $exe" }
    } catch { Write-Log "[GAME] game.json ERR=$_" }
}

function Install-Dependencies {
    $manifest = if ($StageRoot) { Join-Path $StageRoot "deps\manifest.json" } else { $null }
    if (-not ($manifest -and (Test-Path -LiteralPath $manifest))) { return }
    $installer = Join-Path $GapboxRoot "deps-install.ps1"
    if (-not (Test-Path -LiteralPath $installer)) { Write-Log "[DEPS] deps-install.ps1 missing"; return }
    $mark = Join-Path $GapboxRoot "deps-done.txt"
    $hash = (Get-FileHash -LiteralPath $manifest).Hash
    if ((Test-Path -LiteralPath $mark) -and (Get-Content -LiteralPath $mark -Raw).Trim() -eq $hash) { return }
    Write-Log "[DEPS] installing from $manifest"
    $p = Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-WindowStyle","Hidden","-File","`"$installer`"","`"$manifest`"" -WindowStyle Hidden -PassThru
    $null = $p.Handle  # without it ExitCode stays empty
    while (-not $p.WaitForExit(1000)) { if ($script:pollReady) { Read-HostCommands } }
    Write-Log "[DEPS] exit=$($p.ExitCode)"
    if ($p.ExitCode -eq 0) { Set-Content -LiteralPath $mark -Value $hash -Encoding ASCII }
}

function Start-Game {
    if (-not $script:game) { Write-Log "[GAME] no game.json"; return }
    if ($script:gamePid -and (Get-Process -Id $script:gamePid -ErrorAction SilentlyContinue)) { return }
    Install-Dependencies
    if (-not (Test-Path -LiteralPath $script:game.Exe)) { Write-Log "[GAME] missing $($script:game.Exe)"; return }
    $spArgs = @{ FilePath = $script:game.Exe; WorkingDirectory = (Split-Path -Parent $script:game.Exe); PassThru = $true }
    if ($script:game.Args) { $spArgs["ArgumentList"] = $script:game.Args }
    Write-GameName $script:game.Exe
    $p = Start-Process @spArgs
    $script:gamePid = $p.Id
    $script:gameSince = Get-Date
    $script:gameProc = $p
    Write-Log "[GAME] started $($script:game.Name) pid=$($p.Id)"
}

# Blank the "Test Mode" and build lines Windows draws in the desktop corner. They sit next to each other in the
# string table of shell32.dll.mui, each with its length in front.
function Hide-Watermark {
    try {
        Get-ChildItem "Registry::HKEY_USERS" | Where-Object { $_.Name -match 'S-1-5-21-[\d-]+$|\.DEFAULT$' } | ForEach-Object {
            Set-ItemProperty -Path "Registry::$($_.Name)\Control Panel\Desktop" -Name PaintDesktopVersion -Value 0 -ErrorAction SilentlyContinue
        }
        $f = "$env:windir\System32\en-US\shell32.dll.mui"
        $b = [IO.File]::ReadAllBytes($f)
        $latin = [Text.Encoding]::GetEncoding(28591)
        $str = $latin.GetString($b)
        $n = 0
        foreach ($s in @(@(9, "Test Mode", 7), @(13, "%ws Build %ws", 12))) {  # length, first string, strings to blank
            $p = $str.IndexOf($latin.GetString([byte[]](@([byte]$s[0], 0) + [Text.Encoding]::Unicode.GetBytes($s[1]))), [StringComparison]::Ordinal)
            if ($p -lt 0) { continue }
            for ($k = 0; $k -lt $s[2]; $k++) {
                $len = [BitConverter]::ToUInt16($b, $p)
                for ($c = 0; $c -lt $len; $c++) { $b[$p + 2 + 2 * $c] = 0x20; $b[$p + 3 + 2 * $c] = 0 }
                $p += 2 + 2 * $len
                $n++
            }
        }
        if (-not $n) { Write-Log "[WATERMARK] already hidden"; return }
        & takeown.exe /f $f /a 2>&1 | Out-Null
        & icacls.exe $f /grant "*S-1-5-32-544:F" "*S-1-5-18:F" 2>&1 | Out-Null
        [IO.File]::WriteAllBytes("$f.new", $b)
        Move-Item -LiteralPath $f -Destination "$f.orig-$(Get-Date -Format yyyyMMddHHmmss)" -Force -ErrorAction Stop
        Move-Item -LiteralPath "$f.new" -Destination $f -Force
        Write-Log "[WATERMARK] hidden strings=$n"
    } catch { Write-Log "[WATERMARK] ERR=$_" }
}

# First boot of the base image (setup/firstboot.py): install the drivers and runtimes into the base once, then
# power off so the host can mark it sealed.
$FirstBootMarker = Join-Path $GapboxRoot "firstboot.txt"
if (-not $LaunchOnly -and (Test-Path -LiteralPath $FirstBootMarker)) {
    Write-Log "[FIRSTBOOT] start"
    $redists = Join-Path $GapboxRoot "install-redists.ps1"
    $redistLog = Join-Path $GapboxRoot "redists-install.log"
    if ((Test-Path -LiteralPath $redists) -and -not (Test-Path -LiteralPath $redistLog)) {
        Write-Log "[FIRSTBOOT] installing runtimes"
        Start-Process powershell.exe -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-File",$redists -WindowStyle Hidden -Wait
    }
    if (Test-Path -LiteralPath $redistLog) { Write-Log ("[FIRSTBOOT] runtimes: " + ((Get-Content -LiteralPath $redistLog) -join "; ")) }
    Write-Log "[FIRSTBOOT] installing drivers"
    foreach ($inf in (Get-ChildItem -LiteralPath $DriversDir -Filter *.inf -Recurse -ErrorAction SilentlyContinue)) {
        $cat = [System.IO.Path]::ChangeExtension($inf.FullName, ".cat")
        if (Test-Path -LiteralPath $cat) { Add-DriverSignerTrust $cat }
        & pnputil.exe /add-driver $inf.FullName 2>&1 | Out-Null
    }
    Install-VirtualDisplay
    Install-PadDriver
    Install-SoundDriver
    Hide-Watermark
    Remove-Item -LiteralPath (Join-Path $GapboxRoot "redists") -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $FirstBootMarker -Force -ErrorAction SilentlyContinue
    Set-Content -LiteralPath (Join-Path $GapboxRoot "sealed.txt") -Value (Get-Date -Format o) -Encoding ascii
    Write-Log "[GAPBOX] FIRSTBOOT DONE"
    Start-Process shutdown.exe -ArgumentList "/s","/f","/t","0" -WindowStyle Hidden
    exit 0
}

# The desktop shortcut runs this script with -Launch, so dependencies are in place before the game opens.
if ($LaunchOnly) {
    Start-Game
    exit 0
}

Install-VirtualDisplay
Start-Capture
Start-Audio
if ($script:game) {
    Install-Dependencies
    try {
        $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) "$($script:game.Name).lnk"))
        $lnk.TargetPath = "wscript.exe"
        $lnk.Arguments = "`"$(Join-Path $GapboxRoot 'launch-gapbox.vbs')`" -Launch"
        $lnk.IconLocation = "$($script:game.Exe),0"
        $lnk.WorkingDirectory = Split-Path -Parent $script:game.Exe
        $lnk.Save()
        Write-Log "[GAME] desktop shortcut $($script:game.Name) -> $($script:game.Exe)"
    } catch { Write-Log "[GAME] shortcut ERR=$_" }
}

# What Windows wrote in its Application log about a crash or hang since the game started.
function Write-CrashEvents {
    $since = if ($script:gameSince) { $script:gameSince } else { (Get-Date).AddMinutes(-5) }
    Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Application Error', 'Application Hang'; StartTime = $since } -MaxEvents 4 -ErrorAction SilentlyContinue |
        ForEach-Object { Write-Log "[GAME] event $($_.Id) $($_.TimeCreated.ToString('HH:mm:ss')) $(($_.Message -split '\r?\n' | Select-Object -First 6) -join '; ')" }
}

# Every 2 s: answer host commands, restart a helper that died, and report when the game ends or stalls.
$boosted = $null
$crashed = $null
$stall = $null
$tick = 0
while ($true) {
    Start-Sleep -Seconds 2
    $tick++
    Read-HostCommands
    if ($script:stopping) { continue }   # a game ended by the shutdown is not a crash
    Start-Capture
    Start-Audio
    if ($script:launchAsked) { $script:launchAsked = $false; Start-Game }
    if ($tick -eq 2) { Write-Log "[PAD] service=$((Get-Service -Name ViGEmBus -ErrorAction SilentlyContinue).Status) pad=$((Get-PnpDevice -PresentOnly -FriendlyName 'Xbox 360 Controller*' -ErrorAction SilentlyContinue | Select-Object -First 1).Status)" }
    $gp = if ($script:gamePid) { Get-Process -Id $script:gamePid -ErrorAction SilentlyContinue }
    if ($script:gamePid -and -not $gp) {
        Read-HostCommands   # a Stop that came with the shutdown may still wait on COM1
        if ($script:stopping -or (Test-ShuttingDown)) {
            $script:stopping = $true
            Write-Log "[GAME] ended by Stop pid=$($script:gamePid)"
            continue
        }
        $code = try { $script:gameProc.ExitCode } catch { "unknown" }
        $wer = if (Get-Process -Name "WerFault" -ErrorAction SilentlyContinue) { " crash-report=yes" } else { "" }
        Write-Log "[GAME] exited pid=$($script:gamePid) code=$code$wer"
        if ("$code" -ne "0" -or $wer) { Write-CrashEvents }
        Save-Profile "game exit"
        $script:gamePid = $null
    }
    if (-not $gp) {
        # The shortcut starts the game from another process, and a launcher ends once the real game runs.
        $gp = Get-GameProcesses | Sort-Object WorkingSet64 -Descending | Select-Object -First 1
        if (-not $gp) { $stall = $null; continue }
        $script:gamePid = $gp.Id
        $script:gameProc = $gp
        $script:gameSince = Get-Date
        $null = $gp.Handle   # without the handle ExitCode stays empty after the exit
        Write-GameName $gp.Path
        Write-Log "[GAME] running $($gp.ProcessName) pid=$($gp.Id)"
    }
    if ($boosted -ne $gp.Id) { try { $gp.PriorityClass = 'High'; $boosted = $gp.Id } catch {} }
    if ($crashed -ne $gp.Id -and (Get-Process -Name "WerFault" -ErrorAction SilentlyContinue)) {
        $crashed = $gp.Id
        Write-Log "[GAME] crashed pid=$($gp.Id) werfault=1"
        Write-CrashEvents
    }
    if ($tick % 5 -eq 0) {
        # A game or capture helper that used almost no CPU for 10 s is not making frames.
        $cap = Get-Process -Name "gapbox_capture" -ErrorAction SilentlyContinue | Select-Object -First 1
        $now = @{ Id = $gp.Id; Game = $gp.TotalProcessorTime.TotalMilliseconds; CapId = $cap.Id; Cap = if ($cap) { $cap.TotalProcessorTime.TotalMilliseconds } }
        if ($stall -and $stall.Id -eq $now.Id) {
            $gameMs = [int]($now.Game - $stall.Game)
            $capMs = if (-not $cap) { "dead" } elseif ($stall.CapId -eq $now.CapId) { [int]($now.Cap - $stall.Cap) } else { "new" }
            if (-not $gp.Responding -or $gameMs -lt 50 -or $capMs -eq "dead" -or ($capMs -is [int] -and $capMs -lt 20)) {
                $age = try { [int]((Get-Date) - (Get-Item -LiteralPath (Join-Path $ToolsDir "gapbox_capture.log") -ErrorAction Stop).LastWriteTime).TotalSeconds } catch { -1 }
                Write-Log "[STALL] responding=$($gp.Responding) gameCpuMs=$gameMs captureCpuMs=$capMs captureLogAge=${age}s"
            }
        }
        $stall = $now
    }
}
