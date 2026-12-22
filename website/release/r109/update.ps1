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
    'release.json' = '4b9bbc83fdcdc266e8ad5627a937df8662ff90a9172e437a6e5a48560a29ee5d'
    'engine_release.py' = '731940ce32ae3addc8c4648e9d514db2af2a607dcddb9733636855a76bc0e2a8'
    'online_release.py' = '7ad2471b1134bb29b7674bd6aa6c946550ef91fd96b5d69664b6d33b594926e2'
}
foreach ($name in $checksums.Keys) {
    if ((Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name) -Algorithm SHA256).Hash -ne $checksums[$name]) { throw ('Tool checksum mismatch: '+$name) }
}
if (-not (Test-Path -LiteralPath (Join-Path $root 'independent/runtime.json') -PathType Leaf)) { throw 'Run the audited r52 migration before this engine update.' }
$task = Get-ScheduledTask -TaskName 'Wuyou28Web' -ErrorAction SilentlyContinue
$actions = if ($task) { ($task.Actions | ForEach-Object { $_.Arguments }) -join ' ' } else { '' }
if ($actions -notlike '*C:\Wuyou28Web\webapp\deploy\run_vps.ps1*' -or $actions -notlike '*wuyoujnd28.com*') { throw '计划任务 Wuyou28Web 不存在，或者设置和预期不一样。没有做任何改动，请把这段内容发回来。' }
$backup = Join-Path $root ('release-backups\web-r109-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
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
function Test-Engine([string]$Action) {
    & $python $script:engineTool $Action --root $root
    if ($LASTEXITCODE -notin 0, 10, 11) { throw ('检查没有通过：'+$Action+'。没有做任何改动，请把上面的内容发回来。') }
}
# An update that was cut short leaves the website stopped: put the previous source back and start it.
function Restore-Interrupted {
    Test-Engine 'interrupted'
    if ($LASTEXITCODE -ne 11) { return }
    Write-Host '有一次更新没做完，网站可能停着。先恢复到更新前的版本，数据库不会被覆盖……' -ForegroundColor Yellow
    Invoke-Engine 'interrupted-stop'
    Invoke-Engine 'interrupted-restore'
    Start-VerifiedTask
    Invoke-Engine 'interrupted-verify'
    Write-Host '已经恢复到更新前的版本，网站在运行。' -ForegroundColor Green
}
# A click in the window (QuickEdit) freezes the script and Ctrl+C ends it, possibly while the website is stopped.
function Protect-Window {
    try {
        [Console]::TreatControlCAsInput = $true
        $console = Add-Type -PassThru -Namespace Wuyou28 -Name ConsoleMode -MemberDefinition @'
[DllImport("kernel32.dll")] public static extern IntPtr GetStdHandle(int id);
[DllImport("kernel32.dll")] public static extern bool GetConsoleMode(IntPtr handle, out uint mode);
[DllImport("kernel32.dll")] public static extern bool SetConsoleMode(IntPtr handle, uint mode);
'@
        $handle = $console::GetStdHandle(-10); $mode = [uint32]0
        if ($console::GetConsoleMode($handle, [ref]$mode)) {
            $script:restoreWindow = { [void]$console::SetConsoleMode($handle, $mode) }.GetNewClosure()
            [void]$console::SetConsoleMode($handle, (($mode -band 0xFFFFFFBFL) -bor 0x80))
        }
    } catch { }   # not a normal console window: nothing to protect
}
$script:restoreWindow = $null
try { $lock = [IO.File]::Open((Join-Path $root '.release-update.lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None) }
catch { throw '另一个更新窗口还开着。没有做任何改动：先看那个窗口，等它做完；如果它卡住了，关掉它再运行一次同一条命令。' }
try {
    Protect-Window
    Write-Host '更新中请不要关这个窗口。万一中断了，再运行一次同一条命令，会先恢复网站再继续。' -ForegroundColor Cyan
    Restore-Interrupted
    Test-Engine 'installed'
    if ($LASTEXITCODE -eq 10) {
        Write-Host '已经是最新版本 R109，不用再装。' -ForegroundColor Green
        exit 0
    }
    if ((Get-ScheduledTask -TaskName 'Wuyou28Web').State -ne 'Running') {
        throw "网站没有在运行，没有做任何改动。先运行 Start-ScheduledTask Wuyou28Web ，等一分钟确认网站能打开，再运行这条更新命令。还是打不开就把这段内容发回来。"
    }
    Write-Host ('Backup folder for this update: '+$backup) -ForegroundColor Cyan
    Write-Host 'Checking pc28fa.cc / kj-28.net from this VPS before touching anything...' -ForegroundColor Cyan
    Invoke-Engine 'probe'
    Write-Host 'Waiting for running/armed tasks to finish naturally. Historical orders never block. No betting will be started or resumed.' -ForegroundColor Cyan
    try {
        Invoke-Engine 'prepare'
        Invoke-Engine 'activate'
        Start-VerifiedTask
        Invoke-Engine 'verify'
    } catch {
        $failure = $_.Exception.Message
        Write-Warning $failure
        try { Restore-Interrupted }
        catch { Write-Warning ('自动恢复没有成功，网站可能停着。请再运行一次同一条命令；还是不行就把全部内容发回来。备份在 '+$backup+'。'+$_.Exception.Message) }
        throw ('没有更新成功：'+$failure)
    }
} finally {
    $lock.Dispose()
    if ($script:restoreWindow) { & $script:restoreWindow }
    try { [Console]::TreatControlCAsInput = $false } catch { }
}
Write-Host 'Waiting 60 seconds for the first public draw sync...' -ForegroundColor Cyan
Start-Sleep -Seconds 60
Invoke-Engine 'report'
Write-Host 'DEPLOYMENT VERIFIED: R109 WEB. Betting was not started or resumed.' -ForegroundColor Green
Write-Host ('Rollback, if ever needed: powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'+(Join-Path $PSScriptRoot 'rollback.ps1')+'" -Backup "'+$backup+'"') -ForegroundColor Green
