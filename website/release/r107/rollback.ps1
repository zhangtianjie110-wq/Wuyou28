param([Parameter(Mandatory=$true)][string]$Backup,[ValidateRange(0,86400)][int]$WaitSeconds = 86400)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:COMPUTERNAME -ne 'EV-CHQG3L42MMQ') { throw 'Run on the existing VPS.' }
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Open VPS PowerShell as Administrator.' }
$root = 'C:\Wuyou28Web'
$python = Join-Path $root '.venv-web\Scripts\python.exe'
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = Join-Path $PSScriptRoot 'payload'
$checksums = @{
    'release.json' = 'f856f3fdc8f31c4529198372ba139637c5352b451edf09db2f69c089f0b39a39'
    'engine_release.py' = 'fcda5fbf8299235601ea5e0a0530044b22957f3e9eb21d360b42b86c669b01e1'
    'online_release.py' = '7ad2471b1134bb29b7674bd6aa6c946550ef91fd96b5d69664b6d33b594926e2'
}
foreach ($name in $checksums.Keys) {
    if ((Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name) -Algorithm SHA256).Hash -ne $checksums[$name]) { throw ('Tool checksum mismatch: '+$name) }
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'independent/runtime.json') -PathType Leaf)) { throw 'Run the audited r52 migration before this engine update.' }
$task = Get-ScheduledTask -TaskName 'Wuyou28Web'
$actions = ($task.Actions | ForEach-Object { $_.Arguments }) -join ' '
if ($task.State -ne 'Running' -or $actions -notlike '*C:\Wuyou28Web\webapp\deploy\run_vps.ps1*' -or $actions -notlike '*wuyoujnd28.com*') { throw 'Unexpected website task identity/state; no update.' }
$backup = (Resolve-Path -LiteralPath $Backup).Path
if (-not $backup.StartsWith((Join-Path $root 'release-backups\web-r107-'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Backup must be the R107 update backup folder.' }
$script:engineTool = Join-Path $PSScriptRoot 'engine_release.py'
function Invoke-Engine([string]$Action) {
    & $python $script:engineTool $Action --root $root --backup $backup --wait-seconds $WaitSeconds
    if ($LASTEXITCODE -ne 0) { throw ('Engine update action failed: '+$Action+'. Keep backup/output: '+$backup) }
}
function Start-VerifiedTask {
    for ($i=0; $i -lt 60; $i++) {
        if ((Get-ScheduledTask -TaskName 'Wuyou28Web').State -ne 'Running') { break }
        Start-Sleep -Seconds 1
    }
    if ((Get-ScheduledTask -TaskName 'Wuyou28Web').State -eq 'Running') { throw 'Previous supervisor task has not exited; no duplicate launch.' }
    Start-ScheduledTask -TaskName 'Wuyou28Web'
}
$lock = [IO.File]::Open((Join-Path $root '.release-update.lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
try {
    Write-Host 'Rollback to the previous website source. Waiting for running/armed tasks to finish naturally. Databases are NOT restored; draws already saved stay.' -ForegroundColor Cyan
    Invoke-Engine 'rollback-prepare'
    Invoke-Engine 'recover'
    Start-VerifiedTask
    Invoke-Engine 'verify'
} finally { $lock.Dispose() }
Write-Host 'ROLLBACK VERIFIED: previous source running, live data preserved. Betting was not started or resumed.' -ForegroundColor Green
