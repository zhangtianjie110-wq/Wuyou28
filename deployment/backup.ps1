[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$CurrentDir = "",
    [string]$BackupDir = "",
    [switch]$Apply
)
. "$PSScriptRoot\_common.ps1"
$paths = Get-Wuyou28Paths -CurrentDir $CurrentDir -BackupDir $BackupDir
if (-not (Test-Path -LiteralPath $paths.CurrentDir -PathType Container)) { throw "Current directory not found: $($paths.CurrentDir)" }
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$destination = Join-Path $paths.BackupDir $stamp
Write-Host "BACKUP_PLAN source=$($paths.CurrentDir) destination=$destination"
if (-not $Apply) { Write-Host "BACKUP = DRY_RUN"; exit 0 }
New-Item -ItemType Directory -Force -Path $destination | Out-Null
Get-ChildItem -LiteralPath $paths.CurrentDir -Force | Where-Object { $_.Name -notin @("data", "logs", "backup", "config") } |
    ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $destination -Recurse -Force }
Write-Host "BACKUP = PASS"
Write-Host "DESTINATION = $destination"
