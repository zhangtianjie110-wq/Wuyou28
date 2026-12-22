param()
$ErrorActionPreference = 'Stop'
$dataRoot = if ($env:WUYOU28_WEB_HOME) { $env:WUYOU28_WEB_HOME } else { Join-Path $env:LOCALAPPDATA 'Wuyou28Web' }
$infoPath = Join-Path $dataRoot 'server-process.json'
if (-not (Test-Path -LiteralPath $infoPath -PathType Leaf)) { Write-Output 'No managed website process.'; exit 0 }
$info = Get-Content -LiteralPath $infoPath -Raw -Encoding UTF8 | ConvertFrom-Json
$process = Get-Process -Id $info.pid -ErrorAction SilentlyContinue
if ($null -eq $process) { Write-Output 'Website is already stopped.'; exit 0 }
$command = Get-CimInstance Win32_Process -Filter "ProcessId=$($info.pid)"
if ($process.Path -ne $info.python -or
    $process.StartTime.ToUniversalTime().ToString('o') -ne $info.started_utc -or
    $command.CommandLine -notmatch '\s-m\s+webapp(?:\s|$)') {
    throw 'Process identity changed. Refusing to stop an unrelated process.'
}
Stop-Process -Id $process.Id
Write-Output 'Website stopped. Saved data retained.'
