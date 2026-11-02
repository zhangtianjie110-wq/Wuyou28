[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$Notes,
    [string]$PythonPath = "python",
    [string]$ConfigPath = "release_config.json",
    [string]$ExecutablePath = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$versionPath = Join-Path $root "resources\version.json"
$versionPayload = Get-Content -LiteralPath $versionPath -Raw -Encoding UTF8 | ConvertFrom-Json
$declaredVersion = [string]$versionPayload.version
if ($Version -ne $declaredVersion) {
    throw "Version argument does not match resources/version.json. Build the requested version first."
}

$exe = if ([string]::IsNullOrWhiteSpace($ExecutablePath)) {
    $dist = Join-Path $root "dist"
    $candidate = Get-ChildItem -LiteralPath $dist -Recurse -Filter "*.exe" -File |
        Where-Object { Test-Path -LiteralPath (Join-Path $_.DirectoryName "_internal") } |
        Select-Object -First 1
    if ($candidate) { $candidate.FullName } else { "" }
} else {
    Join-Path $root $ExecutablePath
}
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw "Update payload does not exist: $exe"
}

Write-Host "UPDATE_PUBLISH_START version=$Version"
Write-Host "UPDATE_PUBLISH_TESTS tests/test_update_manager.py tests/test_release.py"
& $PythonPath -m pytest -q (Join-Path $root "tests\test_update_manager.py") (Join-Path $root "tests\test_release.py")
if ($LASTEXITCODE -ne 0) { throw "Targeted tests failed; publishing stopped." }

$arguments = @(
    (Join-Path $root "release.py"),
    "--config", (Join-Path $root $ConfigPath),
    "--exe", $exe,
    "--output", (Join-Path $root "release_output\version.json"),
    "--notes", $Notes
)
if ($DryRun) { $arguments += "--dry-run" }

& $PythonPath @arguments
if ($LASTEXITCODE -ne 0) { throw "Release publisher failed." }
Write-Host "UPDATE_PUBLISH = PASS"
