param([string]$CurrentDir = "", [switch]$Wait, [switch]$SelfTest)
$ErrorActionPreference = "Stop"
& "$PSScriptRoot\stop.ps1" -CurrentDir $CurrentDir
& "$PSScriptRoot\start.ps1" -CurrentDir $CurrentDir -Wait:$Wait -SelfTest:$SelfTest
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "RESTART = PASS"
