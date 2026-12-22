$ErrorActionPreference = 'Stop'
$report = [ordered]@{
    computer = $env:COMPUTERNAME
    user = [Environment]::UserName
    os = (Get-CimInstance Win32_OperatingSystem).Caption
    free_disk_gb = [math]::Round((Get-PSDrive C).Free / 1GB, 2)
    listening = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
        Where-Object { $_.LocalPort -in @(80,443,8787) } |
        Select-Object LocalAddress,LocalPort,OwningProcess)
    runtimes = @(Get-Command python.exe,py.exe,caddy.exe -ErrorAction SilentlyContinue |
        Select-Object Name,Source)
    candidate_python = @(Get-ChildItem 'C:\Wuyou28','C:\Install' -Filter python.exe -Recurse -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty FullName)
    website_directory_exists = Test-Path 'C:\Wuyou28Web'
    website_data_exists = Test-Path (Join-Path $env:LOCALAPPDATA 'Wuyou28Web\website.sqlite3')
    web_tasks = @(Get-ScheduledTask -ErrorAction SilentlyContinue |
        Where-Object { $_.TaskName -match 'Caddy|Wuyou28Web' } |
        Select-Object TaskName,State)
}
$reportPath = Join-Path $PSScriptRoot '..\..\maintenance\domain-vps-preflight-20261110.json'
$report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $reportPath -Encoding UTF8
Write-Output 'PREFLIGHT_COMPLETE'
