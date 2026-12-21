param([Parameter(Mandatory=$true)][string]$Domain)
$ErrorActionPreference = 'Stop'
if ($Domain -notmatch '^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$') { throw 'Enter your DNS hostname without a scheme or path.' }
$env:WUYOU28_WEB_ORIGIN = 'https://'+$Domain.ToLowerInvariant()
$env:PYTHONUTF8 = '1'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location $projectRoot
$pythonPath = Join-Path $projectRoot '.venv-web/Scripts/python.exe'
if (Test-Path -LiteralPath (Join-Path $projectRoot 'independent/runtime.json') -PathType Leaf) {
    $runtime = Get-Content -LiteralPath (Join-Path $projectRoot 'independent/runtime.json') -Raw | ConvertFrom-Json
    $workerSource = [IO.Path]::GetFullPath((Join-Path $projectRoot $runtime.worker_source))
    if (-not $workerSource.StartsWith(($projectRoot + '\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Worker source escapes installation.' }
    $env:PYTHONPATH = $workerSource
    & $pythonPath (Join-Path $workerSource 'webapp/independent_supervisor.py') --root $projectRoot
    exit $LASTEXITCODE
}
& $pythonPath -m webapp --host 127.0.0.1 --port 8787
exit $LASTEXITCODE
