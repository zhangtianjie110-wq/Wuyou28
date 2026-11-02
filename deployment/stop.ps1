param([string]$CurrentDir = "", [int]$TimeoutSeconds = 30)
. "$PSScriptRoot\_common.ps1"
$paths = Get-Wuyou28Paths -CurrentDir $CurrentDir
$targets = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
    try { [string]::Equals($_.Path, $paths.Exe, [StringComparison]::OrdinalIgnoreCase) } catch { $false }
})
foreach ($target in $targets) { Stop-Process -Id $target.Id -ErrorAction Stop }
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
do { $remaining = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { try { [string]::Equals($_.Path, $paths.Exe, [StringComparison]::OrdinalIgnoreCase) } catch { $false } }); if ($remaining.Count -eq 0) { break }; Start-Sleep -Milliseconds 250 } while ((Get-Date) -lt $deadline)
if ($remaining.Count -gt 0) { throw "Process did not stop within $TimeoutSeconds seconds" }
Write-Host "STOP = PASS"
