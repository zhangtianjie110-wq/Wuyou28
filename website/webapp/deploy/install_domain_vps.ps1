param([string]$SourceRoot = '', [switch]$LocalRun, [switch]$ResumeCaddy)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'
if ($env:COMPUTERNAME -ne 'EV-CHQG3L42MMQ') { throw 'This installer is for the existing VPS only.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Open PowerShell as Administrator.' }
$accountName = $identity.Name
$identity.Dispose()
if (-not $SourceRoot) { $SourceRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path }
$stageRoot = 'C:\Install\Wuyou28Web'
New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null
if (-not $LocalRun) {
    $localScript = Join-Path $stageRoot 'install_domain_vps.ps1'
    Copy-Item -LiteralPath $PSCommandPath -Destination $localScript -Force
    & $localScript -SourceRoot $SourceRoot -LocalRun -ResumeCaddy:$ResumeCaddy
    return
}
$root = 'C:\Wuyou28Web'
$caddyRoot = 'C:\Wuyou28Caddy'
$savedReport = if ($ResumeCaddy) { Get-Content (Join-Path $stageRoot 'deployment-report.json') -Raw | ConvertFrom-Json } else { $null }
$report = [ordered]@{ computer=$env:COMPUTERNAME; domain='wuyoujnd28.com'; stage='starting'; success=$false }
function Save-Report {
    $report.updated_utc = [DateTime]::UtcNow.ToString('o')
    $json = $report | ConvertTo-Json -Depth 5
    $json | Set-Content (Join-Path $stageRoot 'deployment-report.json') -Encoding UTF8
    try { $json | Set-Content (Join-Path $SourceRoot 'maintenance\domain-vps-deployment-20261110.json') -Encoding UTF8 } catch { }
}
function Set-Stage([string]$value) {
    $report.stage = $value
    Save-Report
    Write-Host ('DEPLOY_STAGE=' + $value)
}
try {
    Set-Stage 'checking_existing_services'
    foreach ($name in @('Wuyou28Web','Wuyou28Caddy')) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw ('Existing task detected: '+$name+'. Stop for review before replacing it.') }
    }
    if (Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @(80,443,8787) }) {
        throw 'A required port is already in use. Stop for review.'
    }
    if ($ResumeCaddy) {
        $installedZip = Join-Path $stageRoot 'website.zip'
        if (-not $savedReport.package_sha256 -or -not (Test-Path $installedZip) -or
            (Get-FileHash $installedZip -Algorithm SHA256).Hash -ne $savedReport.package_sha256 -or
            -not (Test-Path (Join-Path $root '.venv-web\Scripts\python.exe'))) {
            throw 'The previous website installation could not be verified for resume.'
        }
        $report.package_sha256 = $savedReport.package_sha256
    } else {
    if (Test-Path (Join-Path $root 'webapp\server.py')) { throw 'Existing website source detected; review before updating.' }
    Set-Stage 'copying_latest_website'
    $sourceZip = Join-Path $SourceRoot 'dist\wuyou28-personal-web-20261110.zip'
    $zip = Join-Path $stageRoot 'website.zip'
    $sourceHash = (Get-FileHash -LiteralPath $sourceZip -Algorithm SHA256).Hash
    Copy-Item -LiteralPath $sourceZip -Destination $zip -Force
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $sourceHash) { throw 'Website transfer checksum mismatch.' }
    $report.package_sha256 = $sourceHash
    New-Item -ItemType Directory -Path $root,$caddyRoot -Force | Out-Null
    Expand-Archive -LiteralPath $zip -DestinationPath $root -Force
    Set-Stage 'installing_python'
    $pythonRoot = 'C:\Wuyou28Python313'
    $python = Join-Path $pythonRoot 'python.exe'
    if (-not (Test-Path $python)) {
        $installer = Join-Path $stageRoot 'python-3.13.9-amd64.exe'
        Invoke-WebRequest 'https://www.python.org/ftp/python/3.13.9/python-3.13.9-amd64.exe' -OutFile $installer -UseBasicParsing
        $signature = Get-AuthenticodeSignature -LiteralPath $installer
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notlike '*Python Software Foundation*') { throw 'Python installer signature verification failed.' }
        $process = Start-Process -FilePath $installer -ArgumentList @('/quiet','InstallAllUsers=1',('TargetDir="'+$pythonRoot+'"'),'PrependPath=0','Include_test=0','Include_launcher=0','Include_pip=1') -WindowStyle Hidden -Wait -PassThru
        if ($process.ExitCode -notin @(0,3010)) { throw ('Python installation failed: '+$process.ExitCode) }
    }
    if (-not (Test-Path $python)) { throw 'Python executable was not installed.' }
    Set-Stage 'installing_website_dependencies'
    Set-Location $root
    $env:PYTHONUTF8 = '1'
    & $python -m venv (Join-Path $root '.venv-web')
    if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed.' }
    $webPython = Join-Path $root '.venv-web\Scripts\python.exe'
    & $webPython -m pip install -r (Join-Path $root 'webapp\requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Website dependency installation failed.' }
    & $webPython -m webapp --ensure-admin
    if ($LASTEXITCODE -ne 0) { throw 'Website initialization failed.' }
    }
    Set-Stage 'installing_caddy'
    $release = Invoke-RestMethod 'https://api.github.com/repos/caddyserver/caddy/releases/latest' -Headers @{'User-Agent'='Wuyou28Deployment'}
    $asset = @($release.assets | Where-Object { $_.name -match '^caddy_.*_windows_amd64\.zip$' })
    $checksumAsset = @($release.assets | Where-Object { $_.name -match '^caddy_.*_checksums\.txt$' })
    if ($asset.Count -ne 1 -or $checksumAsset.Count -ne 1) { throw 'Could not identify Caddy release assets.' }
    $caddyZip = Join-Path $stageRoot $asset[0].name
    $checksums = Join-Path $stageRoot 'caddy-checksums.txt'
    Invoke-WebRequest $asset[0].browser_download_url -OutFile $caddyZip -UseBasicParsing
    Invoke-WebRequest $checksumAsset[0].browser_download_url -OutFile $checksums -UseBasicParsing
    $checksumLine = @(Get-Content $checksums | Where-Object { $_ -match ('\s+\*?'+[regex]::Escape($asset[0].name)+'$') })
    if ($checksumLine.Count -ne 1) { throw 'Caddy checksum entry missing or ambiguous.' }
    $expectedChecksum = ($checksumLine[0] -split '\s+')[0]
    $checksumAlgorithm = switch ($expectedChecksum.Length) { 64 { 'SHA256' } 128 { 'SHA512' } default { throw 'Unsupported Caddy checksum format.' } }
    if ($expectedChecksum -ne (Get-FileHash $caddyZip -Algorithm $checksumAlgorithm).Hash) { throw 'Caddy checksum verification failed.' }
    Expand-Archive $caddyZip -DestinationPath $caddyRoot -Force
    $caddy = Join-Path $caddyRoot 'caddy.exe'
    Copy-Item (Join-Path $root 'webapp\deploy\Caddyfile.wuyoujnd28.com') (Join-Path $caddyRoot 'Caddyfile') -Force
    & $caddy validate --config (Join-Path $caddyRoot 'Caddyfile') --adapter caddyfile
    if ($LASTEXITCODE -ne 0) { throw 'Caddy configuration validation failed.' }
    $report.caddy_version = $release.tag_name
    Set-Stage 'configuring_startup'
    Write-Host 'Enter the VPS Windows password in the credential prompt. It is used only to register startup tasks.'
    $credential = Get-Credential -UserName $accountName -Message 'VPS Windows account for automatic website startup'
    if ($null -eq $credential -or $credential.UserName -ne $accountName) { throw 'Use the same Windows account that initialized the website.' }
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -RestartCount 20 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -MultipleInstances IgnoreNew
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $webAction = New-ScheduledTaskAction -Execute $powershell -Argument '-NoProfile -ExecutionPolicy Bypass -File "C:\Wuyou28Web\webapp\deploy\run_vps.ps1" -Domain wuyoujnd28.com' -WorkingDirectory $root
    $caddyAction = New-ScheduledTaskAction -Execute $caddy -Argument 'run --config "C:\Wuyou28Caddy\Caddyfile" --adapter caddyfile' -WorkingDirectory $caddyRoot
    $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($credential.Password)
    try {
        $taskPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
        Register-ScheduledTask -TaskName 'Wuyou28Web' -Action $webAction -Trigger $trigger -Settings $settings -User $accountName -Password $taskPassword -RunLevel Highest | Out-Null
        Register-ScheduledTask -TaskName 'Wuyou28Caddy' -Action $caddyAction -Trigger $trigger -Settings $settings -User $accountName -Password $taskPassword -RunLevel Highest | Out-Null
    } finally {
        $taskPassword = $null
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
        $credential = $null
    }
    if (-not (Get-NetFirewallRule -Name 'Wuyou28Web-HTTPS' -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -Name 'Wuyou28Web-HTTPS' -DisplayName 'Wuyou28 website HTTP HTTPS' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 80,443 | Out-Null
    }
    Set-Stage 'starting_website_and_https'
    Start-ScheduledTask -TaskName 'Wuyou28Web'
    Start-ScheduledTask -TaskName 'Wuyou28Caddy'
    $report.success = $true
    $report.admin_access_file = Join-Path $env:LOCALAPPDATA 'Wuyou28Web\web-access.txt'
    Set-Stage 'started_awaiting_external_verification'
    Write-Host 'DEPLOY_STARTED: https://wuyoujnd28.com'
    Write-Host ('Website administrator login is saved on this VPS: '+$report.admin_access_file)
    Write-Host 'Do not share that login file. HTTPS certificate issuance may take a few minutes.'
} catch {
    $report.error = $_.Exception.Message
    Save-Report
    throw
}
