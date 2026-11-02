$ErrorActionPreference = "Stop"

function Get-Wuyou28ProductName {
    return (0x65E0, 0x5FE7, 0x32, 0x38 | ForEach-Object { [char]$_ }) -join ""
}

function Get-Wuyou28Paths {
    param(
        [string]$CurrentDir = "",
        [string]$DataDir = "",
        [string]$ReleaseDir = "",
        [string]$BackupDir = "",
        [string]$LogDir = ""
    )
    $name = Get-Wuyou28ProductName
    if ([string]::IsNullOrWhiteSpace($CurrentDir)) { $CurrentDir = Join-Path $env:ProgramFiles $name }
    if ([string]::IsNullOrWhiteSpace($DataDir)) { $DataDir = Join-Path $env:LOCALAPPDATA "$name\data" }
    if ([string]::IsNullOrWhiteSpace($ReleaseDir)) { $ReleaseDir = "C:\Wuyou28\releases" }
    if ([string]::IsNullOrWhiteSpace($BackupDir)) { $BackupDir = "C:\Wuyou28\backups" }
    if ([string]::IsNullOrWhiteSpace($LogDir)) { $LogDir = Join-Path $env:LOCALAPPDATA "$name\logs" }
    [pscustomobject]@{
        ProductName = $name
        CurrentDir = $CurrentDir
        Exe = Join-Path $CurrentDir "$name.exe"
        DataDir = $DataDir
        VipHistory = Join-Path $DataDir "vip100_history.sqlite3"
        StrategyDb = Join-Path $DataDir "strategy_lab.db"
        Le28Db = Join-Path $DataDir "le28.db"
        ReleaseDir = $ReleaseDir
        BackupDir = $BackupDir
        LogDir = $LogDir
    }
}

function Get-Wuyou28ExeVersion([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    $info = (Get-Item -LiteralPath $Path).VersionInfo
    $value = [string]$info.ProductVersion
    if ([string]::IsNullOrWhiteSpace($value)) { $value = [string]$info.FileVersion }
    if ([string]::IsNullOrWhiteSpace($value)) { return $null }
    return $value.Trim()
}

function Get-Vip100HistoryStats {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string]$PythonPath = ""
    )
    $exists = Test-Path -LiteralPath $Path -PathType Leaf
    $size = if ($exists) { (Get-Item -LiteralPath $Path).Length } else { 0 }
    $hash = if ($exists) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToUpperInvariant() } else { $null }
    $python = $null
    if (-not [string]::IsNullOrWhiteSpace($PythonPath)) {
        if (Test-Path -LiteralPath $PythonPath -PathType Leaf) { $python = $PythonPath }
    } else {
        $command = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($command) { $python = $command.Source }
    }
    $stats = [pscustomobject]@{
        Exists = $exists
        Size = $size
        SHA256 = $hash
        Integrity = "UNKNOWN"
        PeriodCount = $null
        PredictionCount = $null
        AlgorithmCount = $null
        QuerySource = $null
    }
    if (-not $exists -or $null -eq $python) { return $stats }
    # Keep the native Python argument ASCII-only for Windows PowerShell 5.1.
    # The UTF-8 path is passed through a temporary file instead.
    $query = "import json,sqlite3,sys; p=open(sys.argv[1],encoding='utf-8').read().strip(); c=sqlite3.connect('file:'+p+'?mode=ro',uri=True); r={'integrity':c.execute('pragma integrity_check').fetchone()[0],'period_count':c.execute('select count(*) from vip100_reconstructed_runs').fetchone()[0],'prediction_count':c.execute('select count(*) from vip100_reconstructed_predictions').fetchone()[0],'algorithm_count':c.execute('select count(distinct algorithm_id) from vip100_reconstructed_predictions').fetchone()[0]}; print(json.dumps(r)); c.close()"
    try {
        $pathFile = Join-Path ([IO.Path]::GetTempPath()) ("wuyou28-db-path-" + [Guid]::NewGuid().ToString("N") + ".txt")
        [IO.File]::WriteAllText($pathFile, $Path, (New-Object Text.UTF8Encoding($false)))
        $raw = & $python -c $query $pathFile 2>$null
        Remove-Item -LiteralPath $pathFile -Force -ErrorAction SilentlyContinue
        if ($LASTEXITCODE -eq 0 -and $raw) {
            $value = ($raw -join "") | ConvertFrom-Json
            $stats.Integrity = [string]$value.integrity
            $stats.PeriodCount = $value.period_count
            $stats.PredictionCount = $value.prediction_count
            $stats.AlgorithmCount = $value.algorithm_count
            $stats.QuerySource = $python
        }
    } catch { }
    return $stats
}

function Get-Yu28HistoryStats {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string]$PythonPath = ""
    )
    $result = [pscustomobject]@{ Exists = (Test-Path -LiteralPath $Path -PathType Leaf); Count = $null; Integrity = "UNKNOWN" }
    if (-not $result.Exists) { return $result }
    $python = $PythonPath
    if ([string]::IsNullOrWhiteSpace($python)) { $command = Get-Command python.exe -ErrorAction SilentlyContinue; if ($command) { $python = $command.Source } }
    if ($null -eq $python -or -not (Test-Path -LiteralPath $python -PathType Leaf)) { return $result }
    $query = "import json,sqlite3,sys; p=open(sys.argv[1],encoding='utf-8').read().strip(); c=sqlite3.connect('file:'+p+'?mode=ro',uri=True); r={'integrity':c.execute('pragma integrity_check').fetchone()[0],'count':c.execute('select count(*) from yu28_draws').fetchone()[0]}; print(json.dumps(r)); c.close()"
    try {
        $pathFile = Join-Path ([IO.Path]::GetTempPath()) ("wuyou28-yu28-path-" + [Guid]::NewGuid().ToString("N") + ".txt")
        [IO.File]::WriteAllText($pathFile, $Path, (New-Object Text.UTF8Encoding($false)))
        $raw = & $python -c $query $pathFile 2>$null
        Remove-Item -LiteralPath $pathFile -Force -ErrorAction SilentlyContinue
        if ($LASTEXITCODE -eq 0 -and $raw) {
            $value = ($raw -join "") | ConvertFrom-Json
            $result.Integrity = [string]$value.integrity
            $result.Count = $value.count
        }
    } catch { }
    return $result
}

function Write-Wuyou28JsonOrList($Value, [switch]$Json) {
    if ($Json) { $Value | ConvertTo-Json -Depth 6 } else { $Value | Format-List }
}
