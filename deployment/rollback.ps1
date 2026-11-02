[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$CurrentDir = "C:\Wuyou28\current",
    [string]$BackupDir = "C:\Wuyou28\backups",
    [switch]$Apply
)
. "$PSScriptRoot\_common.ps1"
$latest = Get-ChildItem -LiteralPath $BackupDir -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like "*_current" } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $latest) { throw "No current-version backup found in $BackupDir" }
Write-Host "ROLLBACK_PLAN source=$($latest.FullName) current=$CurrentDir"
if (-not $Apply) { Write-Host "ROLLBACK = DRY_RUN"; exit 0 }
& "$PSScriptRoot\stop.ps1" -CurrentDir $CurrentDir
if (Test-Path -LiteralPath $CurrentDir) { $failed = "$CurrentDir.failed_$(Get-Date -Format yyyyMMdd_HHmmss)"; Move-Item -LiteralPath $CurrentDir -Destination $failed }
Move-Item -LiteralPath $latest.FullName -Destination $CurrentDir
& "$PSScriptRoot\health_check.ps1" -CurrentDir $CurrentDir
if ($LASTEXITCODE -ne 0) { throw "Rollback health check failed" }
Write-Host "ROLLBACK = PASS"
