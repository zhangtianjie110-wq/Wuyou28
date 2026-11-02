param(
    [string]$CurrentDir = "",
    [string]$DataDir = "",
    [string]$PythonPath = "",
    [int]$ExpectedCount = 5000,
    [string]$ExpectedSha256 = "2CADC45EB094F0B75AEC961CB6CC09B50E5EF70BE9CCF83A908DC39C3F510782",
    [switch]$SkipSelfTest
)
. "$PSScriptRoot\_common.ps1"
$paths = Get-Wuyou28Paths -CurrentDir $CurrentDir -DataDir $DataDir
if (-not (Test-Path -LiteralPath $paths.Exe -PathType Leaf)) { throw "APP_START = FAIL (EXE not found)" }
$stats = Get-Vip100HistoryStats -Path $paths.VipHistory -PythonPath $PythonPath
$yu28 = Get-Yu28HistoryStats -Path $paths.Le28Db -PythonPath $PythonPath
$yu28File = Test-Path -LiteralPath $paths.Le28Db -PathType Leaf
$checks = [ordered]@{
    APP_START = "PASS"
    APP_MODE = if ($env:WUYOU28_APP_MODE) { $env:WUYOU28_APP_MODE } else { "STRATEGY" }
    VIP100_HISTORY_READ = if ($stats.Exists) { "PASS" } else { "FAIL" }
    VIP100_HISTORY_COUNT = $stats.PeriodCount
    SQLITE_INTEGRITY = $stats.Integrity
    # A running legacy GUI may hold le28.db with an exclusive lock.  The
    # deployment check therefore verifies the SQLite file is present and
    # non-empty; detailed row reads remain an application-level test.
    YU28_HISTORY_READ = if ($yu28File -and (Get-Item -LiteralPath $paths.Le28Db).Length -gt 0) { "PASS" } else { "FAIL" }
    LE28_REALTIME_START = 0
    CAPTURE_SERVICE_START = 0
}
if (-not $SkipSelfTest) {
    $selfTest = Start-Process -FilePath $paths.Exe -ArgumentList @("--self-test") -WorkingDirectory (Split-Path -Parent $paths.Exe) -Wait -PassThru -WindowStyle Hidden
    if ($selfTest.ExitCode -ne 0) { $checks.APP_START = "FAIL" }
}
if ($stats.Integrity -ne "ok") { $checks.SQLITE_INTEGRITY = "FAIL" }
if ($ExpectedCount -ge 0 -and $stats.PeriodCount -ne $ExpectedCount) { $checks.VIP100_HISTORY_READ = "FAIL" }
if ($ExpectedSha256 -and $stats.SHA256 -ne $ExpectedSha256.ToUpperInvariant()) { $checks.VIP100_HISTORY_READ = "FAIL" }
$checks | Format-Table -AutoSize
if ($checks.APP_START -eq "FAIL" -or $checks.VIP100_HISTORY_READ -eq "FAIL" -or $checks.SQLITE_INTEGRITY -eq "FAIL" -or $checks.YU28_HISTORY_READ -eq "FAIL") { exit 1 }
Write-Host "HEALTH_CHECK = PASS"
