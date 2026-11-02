param(
    [string]$CurrentDir = "",
    [string]$DataDir = "",
    [string]$OutputPath = ""
)
. "$PSScriptRoot\_common.ps1"
$paths = Get-Wuyou28Paths -CurrentDir $CurrentDir -DataDir $DataDir
$name = $paths.ProductName
$tasks = @(Get-ScheduledTask -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -match 'AutoStart|Strategy AutoRunner' })
$processes = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { try { $_.Path -eq $paths.Exe } catch { $false } })
$data = @(Get-ChildItem -LiteralPath $paths.DataDir -File -ErrorAction SilentlyContinue | Select-Object Name,Length,LastWriteTime)
$logs = @(Get-ChildItem -LiteralPath $paths.LogDir -File -ErrorAction SilentlyContinue | Select-Object Name,Length,LastWriteTime)
$result = [ordered]@{
    checked_at = (Get-Date).ToString('o')
    app_name = $name
    current_version = Get-Wuyou28ExeVersion $paths.Exe
    install_dir = $paths.CurrentDir
    executable = $paths.Exe
    executable_exists = Test-Path -LiteralPath $paths.Exe -PathType Leaf
    processes = @($processes | Select-Object Id,ProcessName,Path)
    tasks = @($tasks | Select-Object TaskName,State,TaskPath)
    data_dir = $paths.DataDir
    data_files = $data
    log_dir = $paths.LogDir
    log_files = $logs
}
if ($OutputPath) { $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $OutputPath -Encoding UTF8 }
$result | ConvertTo-Json -Depth 8
