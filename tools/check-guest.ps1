# Checks the guest files before they are staged into a VM: every PowerShell script must parse and every XML
# file must load. Exits 1 on any error.
$ErrorActionPreference = "Stop"
$guest = Join-Path (Split-Path -Parent $PSScriptRoot) "src\guest"
$bad = 0
$ps = @(Get-ChildItem -LiteralPath $guest -Recurse -Filter *.ps1)
foreach ($f in $ps) {
    $tokens = $null; $errs = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$tokens, [ref]$errs)
    foreach ($e in $errs) { Write-Output "PARSE $($f.Name):$($e.Extent.StartLineNumber) $($e.Message)"; $bad++ }
}
$xml = @(Get-ChildItem -LiteralPath $guest -Recurse -Filter *.xml)
foreach ($f in $xml) {
    try { $d = New-Object System.Xml.XmlDocument; $d.Load($f.FullName) }
    catch { Write-Output "XML $($f.Name) $($_.Exception.Message)"; $bad++ }
}
Write-Output "ps1=$($ps.Count) xml=$($xml.Count) errors=$bad"
if ($bad -gt 0) { exit 1 }
exit 0
