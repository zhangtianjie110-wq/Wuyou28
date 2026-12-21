# Wuyou28 website watchdog: checks the site every minute and sends a Telegram
# message when it goes down, when draws stop updating, and when it recovers.
#
# Install once (administrator PowerShell on the VPS):
#   [Environment]::SetEnvironmentVariable('WUYOU28_ALERT_TELEGRAM_TOKEN', '<bot token>', 'Machine')
#   [Environment]::SetEnvironmentVariable('WUYOU28_ALERT_TELEGRAM_CHAT', '<chat id>', 'Machine')
#   powershell -NoProfile -ExecutionPolicy Bypass -File watch_site.ps1 -Install
# Send a test message:
#   powershell -NoProfile -ExecutionPolicy Bypass -File watch_site.ps1 -Test
# Remove:
#   powershell -NoProfile -ExecutionPolicy Bypass -File watch_site.ps1 -Uninstall
#
# The bot token and chat id live only in machine environment variables, never
# in this file or the repository. This watchdog runs on the same VPS, so it
# cannot report the VPS itself going offline; pair it with an outside monitor
# (for example a free uptime service pinging https://wuyoujnd28.com/readyz).
param(
    [string]$Site = 'https://wuyoujnd28.com',
    [int]$FailuresBeforeAlert = 3,
    [int]$StaleDrawMinutes = 12,
    [switch]$Install,
    [switch]$Uninstall,
    [switch]$Test
)
$ErrorActionPreference = 'Stop'
$TaskName = 'Wuyou28 Site Watchdog'
$StateDir = Join-Path $env:ProgramData 'Wuyou28Web'
$StatePath = Join-Path $StateDir 'watchdog-state.json'

function Send-Alert([string]$Text) {
    $token = [Environment]::GetEnvironmentVariable('WUYOU28_ALERT_TELEGRAM_TOKEN', 'Machine')
    $chat = [Environment]::GetEnvironmentVariable('WUYOU28_ALERT_TELEGRAM_CHAT', 'Machine')
    if (-not $token -or -not $chat) { throw 'WUYOU28_ALERT_TELEGRAM_TOKEN / WUYOU28_ALERT_TELEGRAM_CHAT are not set' }
    $body = @{ chat_id = $chat; text = $Text; disable_web_page_preview = $true } | ConvertTo-Json -Compress
    Invoke-RestMethod -Method Post -Uri "https://api.telegram.org/bot$token/sendMessage" -ContentType 'application/json; charset=utf-8' `
        -Body ([Text.Encoding]::UTF8.GetBytes($body)) -TimeoutSec 20 | Out-Null
}

if ($Install) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Site $Site"
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew -StartWhenAvailable
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -User 'SYSTEM' -RunLevel Highest -Force | Out-Null
    Write-Host "Installed scheduled task '$TaskName' (every minute)." -ForegroundColor Green
    exit 0
}
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed scheduled task '$TaskName'."
    exit 0
}
if ($Test) {
    Send-Alert "无忧28 监控测试：告警通道正常（$(Get-Date -Format 'yyyy-MM-dd HH:mm')）"
    Write-Host 'Test message sent.' -ForegroundColor Green
    exit 0
}

New-Item -ItemType Directory -Force $StateDir | Out-Null
$state = @{ failures = 0; down = $false; lastIssue = 0; issueSince = (Get-Date).ToString('o'); stale = $false }
if (Test-Path $StatePath) {
    try { (Get-Content $StatePath -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $state[$_.Name] = $_.Value } } catch { }
}

$problem = $null
try {
    $ready = Invoke-WebRequest -Uri "$Site/readyz" -UseBasicParsing -TimeoutSec 20
    if ($ready.StatusCode -ne 200) { $problem = "readyz 返回 $($ready.StatusCode)" }
} catch {
    $code = $_.Exception.Response.StatusCode.value__
    $problem = if ($code) { "readyz 返回 $code" } else { '网站无法访问' }
}

if ($problem) { $state.failures = [int]$state.failures + 1 } else { $state.failures = 0 }
if ($state.failures -ge $FailuresBeforeAlert -and -not $state.down) {
    $state.down = $true
    Send-Alert "无忧28 网站异常：$problem，已连续 $($state.failures) 分钟。"
} elseif ($state.failures -eq 0 -and $state.down) {
    $state.down = $false
    Send-Alert '无忧28 网站已恢复正常。'
}

# Draws: the newest issue must keep moving, except during the nightly pause.
if (-not $problem) {
    try {
        $latest = Invoke-RestMethod -Uri "$Site/api/public/draws?page=1&page_size=1" -TimeoutSec 20
        $issue = [int64]$latest.items[0].nbr
        if ($issue -ne [int64]$state.lastIssue) {
            $state.lastIssue = $issue
            $state.issueSince = (Get-Date).ToString('o')
            if ($state.stale) { $state.stale = $false; Send-Alert "无忧28 开奖已恢复更新（最新 $issue 期）。" }
        } else {
            $history = Invoke-RestMethod -Uri "$Site/api/public/draw-history?after=$issue" -TimeoutSec 20
            $minutes = ((Get-Date) - [datetime]::Parse($state.issueSince)).TotalMinutes
            if ($history.maintenanceUntil) {
                # Nightly pause: restart the clock so reopening is not reported as a stall.
                $state.issueSince = (Get-Date).ToString('o')
            } elseif ($minutes -ge $StaleDrawMinutes -and -not $state.stale) {
                $state.stale = $true
                Send-Alert "无忧28 开奖停止更新：最新一期 $issue，已经 $([int]$minutes) 分钟没有新一期。"
            }
        }
    } catch { }
}

$state | ConvertTo-Json | Set-Content -Path $StatePath -Encoding UTF8
