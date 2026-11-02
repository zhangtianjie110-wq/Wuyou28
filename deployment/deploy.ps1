[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)][string]$ReleaseArtifact,
    [string]$CurrentDir = "C:\Wuyou28\current",
    [string]$ReleaseDir = "C:\Wuyou28\releases",
    [string]$BackupDir = "C:\Wuyou28\backups",
    [switch]$Apply
)
. "$PSScriptRoot\_common.ps1"
$artifact = (Resolve-Path -LiteralPath $ReleaseArtifact -ErrorAction Stop).Path
$productName = Get-Wuyou28ProductName
$exe = Join-Path $artifact ($productName + ".exe")
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Release artifact must contain $productName.exe: $artifact" }
$version = Get-Wuyou28ExeVersion $exe
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$release = Join-Path $ReleaseDir (($version -replace '[^0-9A-Za-z._-]', '_') + "_" + $stamp)
Write-Host "DEPLOY_PLAN artifact=$artifact release=$release current=$CurrentDir backup=$BackupDir"
Write-Host "DATA_POLICY preserve=LOCALAPPDATA runtime data (no copy/delete)"
if (-not $Apply) { Write-Host "DEPLOY = DRY_RUN"; exit 0 }
New-Item -ItemType Directory -Force -Path $ReleaseDir,$BackupDir | Out-Null
New-Item -ItemType Directory -Force -Path $release | Out-Null
Copy-Item -LiteralPath (Join-Path $artifact "*") -Destination $release -Recurse -Force
if (Test-Path -LiteralPath $CurrentDir -PathType Container) {
    & "$PSScriptRoot\stop.ps1" -CurrentDir $CurrentDir
    $backup = Join-Path $BackupDir ($stamp + "_current")
    Move-Item -LiteralPath $CurrentDir -Destination $backup
}
Move-Item -LiteralPath $release -Destination $CurrentDir
try {
    & "$PSScriptRoot\health_check.ps1" -CurrentDir $CurrentDir
    if ($LASTEXITCODE -ne 0) { throw "health check failed" }
    & "$PSScriptRoot\start.ps1" -CurrentDir $CurrentDir
    & "$PSScriptRoot\health_check.ps1" -CurrentDir $CurrentDir -SkipSelfTest
    if ($LASTEXITCODE -ne 0) { throw "post-start health check failed" }
    Write-Host "DEPLOY = PASS"
} catch {
    & "$PSScriptRoot\rollback.ps1" -CurrentDir $CurrentDir -BackupDir $BackupDir -Apply
    throw
}
