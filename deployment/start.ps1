param([string]$CurrentDir = "", [switch]$Wait, [switch]$SelfTest)
. "$PSScriptRoot\_common.ps1"
$paths = Get-Wuyou28Paths -CurrentDir $CurrentDir
if (-not (Test-Path -LiteralPath $paths.Exe -PathType Leaf)) { throw "EXE not found: $($paths.Exe)" }
$args = @(); if ($SelfTest) { $args += "--self-test" }
$params = @{ FilePath = $paths.Exe; WorkingDirectory = $paths.CurrentDir; PassThru = $true; Wait = [bool]$Wait }
if ($args.Count -gt 0) { $params.ArgumentList = $args }
$process = Start-Process @params
Write-Host "START = PASS PID=$($process.Id) APP_MODE=$([string]$(if($env:WUYOU28_APP_MODE){$env:WUYOU28_APP_MODE}else{'STRATEGY'}))"
if ($Wait) { exit $process.ExitCode }
