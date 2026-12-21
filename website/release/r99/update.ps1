param([ValidateRange(0,86400)][int]$WaitSeconds = 86400)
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
    'release.json' = 'fd974f0ad632dfc4b342daff8e05b3fcf3373bd9f817c4d28c8709849c82f010'
    'engine_release.py' = '40f678e0ee73d3e470e0969851e1255b03b3f89c750b069a0097c57a31e26f48'
    'online_release.py' = '7ad2471b1134bb29b7674bd6aa6c946550ef91fd96b5d69664b6d33b594926e2'
}
foreach ($name in $checksums.Keys) {
    if ((Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name) -Algorithm SHA256).Hash -ne $checksums[$name]) { throw ('Tool checksum mismatch: '+$name) }
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'independent/runtime.json') -PathType Leaf)) { throw 'Run the audited r52 migration before this engine update.' }
$task = Get-ScheduledTask -TaskName 'Wuyou28Web'
$actions = ($task.Actions | ForEach-Object { $_.Arguments }) -join ' '
if ($task.State -ne 'Running' -or $actions -notlike '*C:\Wuyou28Web\webapp\deploy\run_vps.ps1*' -or $actions -notlike '*wuyoujnd28.com*') { throw 'Unexpected website task identity/state; no update.' }
$backup = Join-Path $root ('release-backups\app-login-r99-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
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
    Write-Host ('Backup folder for this update: '+$backup) -ForegroundColor Cyan
    Write-Host 'Checking pc28fa.cc / kj-28.net from this VPS before touching anything...' -ForegroundColor Cyan
    Invoke-Engine 'probe'
    Write-Host 'Waiting for running/armed tasks to finish naturally. Historical orders never block. No betting will be started or resumed.' -ForegroundColor Cyan
    Invoke-Engine 'prepare'
    try {
        Invoke-Engine 'activate'
        Start-VerifiedTask
        Invoke-Engine 'verify'
    } catch {
        $failure = $_.Exception.Message
        Write-Warning $failure
        try {
            Invoke-Engine 'stop-recovery'
            Invoke-Engine 'recover'
            Start-VerifiedTask
            Invoke-Engine 'verify'
            Write-Warning 'Original source restored; live databases were not restored or overwritten.'
        } catch {
            Write-Warning ('Recovery needs inspection. Keep the maintenance fence, live data and backup: '+$backup+'. '+$_.Exception.Message)
        }
        throw $failure
    }
} finally { $lock.Dispose() }
Write-Host 'Waiting 60 seconds for the first public draw sync...' -ForegroundColor Cyan
Start-Sleep -Seconds 60
Invoke-Engine 'report'
Write-Host 'DEPLOYMENT VERIFIED: R99 APP LOGIN. Betting was not started or resumed.' -ForegroundColor Green
Write-Host ('Rollback, if ever needed: rollback.ps1 -Backup "'+$backup+'"') -ForegroundColor Green
