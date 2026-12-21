param([int]$Port = 8787, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$pythonPath = Join-Path $projectRoot '.venv-web/Scripts/pythonw.exe'
$dataRoot = if ($env:WUYOU28_WEB_HOME) { $env:WUYOU28_WEB_HOME } else { Join-Path $env:LOCALAPPDATA 'Wuyou28Web' }
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) { throw 'Run webapp/deploy/setup_local.ps1 first.' }
function Test-Website {
    try {
        $result = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/healthz" -TimeoutSec 2
        return ($result.ok -eq $true -and $result.app -eq 'wuyou28-web')
    } catch { return $false }
}
if (-not (Test-Website)) {
    New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null
    $process = Start-Process -FilePath $pythonPath -ArgumentList @('-m','webapp','--port',[string]$Port) `
        -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $dataRoot 'server.stdout.log') `
        -RedirectStandardError (Join-Path $dataRoot 'server.stderr.log')
    @{ pid=$process.Id; started_utc=$process.StartTime.ToUniversalTime().ToString('o'); python=$pythonPath; port=$Port } |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $dataRoot 'server-process.json') -Encoding UTF8
    $deadline = [DateTime]::UtcNow.AddSeconds(25)
    while (-not (Test-Website)) {
        if ($process.HasExited -or [DateTime]::UtcNow -ge $deadline) {
            throw "Website startup failed. See $dataRoot/server.stderr.log"
        }
        Start-Sleep -Milliseconds 300
        $process.Refresh()
    }
}
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port" }
Write-Output "Website ready: http://127.0.0.1:$Port"
