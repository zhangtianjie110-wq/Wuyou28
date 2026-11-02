param(
    [string]$CurrentDir = "",
    [string]$DataDir = "",
    [string]$ReleaseDir = "",
    [string]$BackupDir = "",
    [string]$PythonPath = "",
    [switch]$Json
)
. "$PSScriptRoot\_common.ps1"
$paths = Get-Wuyou28Paths -CurrentDir $CurrentDir -DataDir $DataDir -ReleaseDir $ReleaseDir -BackupDir $BackupDir
$processes = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
    try { [string]::Equals($_.Path, $paths.Exe, [StringComparison]::OrdinalIgnoreCase) } catch { $false }
})
$stats = Get-Vip100HistoryStats -Path $paths.VipHistory -PythonPath $PythonPath
$status = [pscustomobject]@{
    CURRENT_VERSION = Get-Wuyou28ExeVersion $paths.Exe
    CURRENT_PROCESS = @($processes | ForEach-Object { $_.Id })
    APP_MODE = if ($env:WUYOU28_APP_MODE) { $env:WUYOU28_APP_MODE } else { "STRATEGY" }
    DATA_DIR = $paths.DataDir
    VIP100_HISTORY = $paths.VipHistory
    VIP100_HISTORY_COUNT = $stats.PeriodCount
    VIP100_HISTORY_SHA256 = $stats.SHA256
    SQLITE_INTEGRITY = $stats.Integrity
    RELEASE_DIR = $paths.ReleaseDir
    BACKUP_DIR = $paths.BackupDir
    LOG_DIR = $paths.LogDir
    EXECUTABLE_EXISTS = Test-Path -LiteralPath $paths.Exe -PathType Leaf
    PROCESS_RUNNING = ($processes.Count -gt 0)
    CHECKED_AT = (Get-Date).ToString("o")
}
Write-Wuyou28JsonOrList $status -Json:$Json
exit 0
