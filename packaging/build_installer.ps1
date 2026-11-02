param(
    [string]$ReleaseDirectory = "",
    [string]$OutputDirectory = ""
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$productName = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + "28"
$versionPayload = Get-Content -LiteralPath (Join-Path $root "resources\version.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$version = [string]$versionPayload.version
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid version: $version" }
$fileVersion = "$version.0"

if ([string]::IsNullOrWhiteSpace($ReleaseDirectory)) {
    $ReleaseDirectory = Join-Path $root "dist\stage5-strategy-rule-v2-final"
}
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path $root "dist\final-release"
}
$release = (Resolve-Path -LiteralPath $ReleaseDirectory).Path
$output = New-Item -ItemType Directory -Force -Path $OutputDirectory
$launcher = Join-Path $release "Wuyou28Launcher.exe"
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw "Launcher is missing: $launcher" }

$runtimeManifests = @(Get-ChildItem -LiteralPath (Join-Path $release "runtime") -Filter "runtime_manifest.json" -File -Recurse)
if ($runtimeManifests.Count -ne 1) { throw "Release must contain exactly one runtime manifest" }
$manifestPath = $runtimeManifests[0].FullName
$manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$buildId = [string]$manifest.build_id
if ($buildId -notmatch '^[A-F0-9]{24}$') { throw "Invalid build id: $buildId" }
$runtimeRoot = Split-Path -Parent $manifestPath
if ((Split-Path -Leaf $runtimeRoot) -ne $buildId) { throw "Runtime directory does not match build id" }
if ([string]$manifest.app_version -ne $version) { throw "Runtime version does not match release version" }

foreach ($item in @($manifest.critical_files)) {
    $relative = ([string]$item.relative_path).Replace('/', '\')
    $candidate = Join-Path $runtimeRoot $relative
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { throw "Missing runtime file: $relative" }
    if ((Get-Item -LiteralPath $candidate).Length -ne [int64]$item.size) { throw "Runtime size mismatch: $relative" }
    if ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash -ne [string]$item.sha256) { throw "Runtime hash mismatch: $relative" }
}

$nsisProgramFiles = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
$nsisCandidates = @()
if (-not [string]::IsNullOrWhiteSpace($nsisProgramFiles)) {
    $nsisCandidates += (Join-Path $nsisProgramFiles "NSIS\makensis.exe")
}
$nsisCandidates += (Join-Path ([Environment]::GetEnvironmentVariable("ProgramFiles")) "NSIS\makensis.exe")
if (-not [string]::IsNullOrWhiteSpace(${env:ProgramFiles(x86)})) {
    $nsisCandidates += (Join-Path ${env:ProgramFiles(x86)} "NSIS\makensis.exe")
}
$nsisCandidates += "C:\Program Files (x86)\NSIS\makensis.exe"
$makensis = $nsisCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if ([string]::IsNullOrWhiteSpace($makensis)) { throw "NSIS 3.x was not found" }
$final = Join-Path $output ($productName + "_Setup.exe")
if (Test-Path -LiteralPath $final) { Remove-Item -LiteralPath $final -Force }

$runtimePackage = Get-ChildItem -LiteralPath $release -Filter "wuyou28-runtime-$version-$buildId.zip" -File | Select-Object -First 1
if ($null -eq $runtimePackage) { throw "Validated full runtime package is missing" }
$runtimePayloadManifest = Join-Path $release "runtime_payload_manifest.json"
if (-not (Test-Path -LiteralPath $runtimePayloadManifest -PathType Leaf)) { throw "Runtime payload manifest is missing" }
& $makensis "/DRELEASE_ROOT=$release" "/DRUNTIME_ROOT=$runtimeRoot" "/DRUNTIME_PACKAGE=$($runtimePackage.FullName)" "/DRUNTIME_PAYLOAD_MANIFEST=$runtimePayloadManifest" "/DOUTPUT_EXE=$final" "/DPACKAGING_ROOT=$PSScriptRoot" "/DBUILD_ID=$buildId" "/DPRODUCT_VERSION=$version" "/DPRODUCT_FILE_VERSION=$fileVersion" (Join-Path $PSScriptRoot "wuyou28.nsi")
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $final -PathType Leaf)) { throw "NSIS installer build failed" }

$copiedPackage = Join-Path $output $runtimePackage.Name
Copy-Item -LiteralPath $runtimePackage.FullName -Destination $copiedPackage -Force
$copiedManifest = Join-Path $output "runtime_manifest.json"
Copy-Item -LiteralPath $manifestPath -Destination $copiedManifest -Force
Copy-Item -LiteralPath $runtimePayloadManifest -Destination (Join-Path $output "runtime_payload_manifest.json") -Force
$copiedUpdateManifest = Join-Path $output "update_manifest.json"
Copy-Item -LiteralPath (Join-Path $release "update_manifest.json") -Destination $copiedUpdateManifest -Force

$previousBuildId = "E5D9E8A33899527C18071DC7"
$previousManifestPath = Join-Path $root "dist\stage5-final\runtime\$previousBuildId\runtime_manifest.json"
if (-not (Test-Path -LiteralPath $previousManifestPath -PathType Leaf)) { throw "Previous known-good manifest is missing" }
$previousInfo = [ordered]@{
    build_id = $previousBuildId
    runtime_manifest = $previousManifestPath
    runtime_manifest_sha256 = (Get-FileHash -LiteralPath $previousManifestPath -Algorithm SHA256).Hash
    status = "KNOWN_GOOD"
}
$previousInfo | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $output "previous_known_good.json") -Encoding UTF8

$setupHash = (Get-FileHash -LiteralPath $final -Algorithm SHA256).Hash
$runtimeHash = [string]$manifest.runtime_hash
$metadata = [ordered]@{
    app_version = $version
    build_id = $buildId
    setup_file = $final
    setup_size = (Get-Item -LiteralPath $final).Length
    setup_sha256 = $setupHash
    runtime_sha256 = $runtimeHash
    runtime_package = $copiedPackage
    runtime_manifest = $copiedManifest
    previous_known_good_build_id = $previousBuildId
    published_at = [DateTime]::UtcNow.ToString("o")
}
$metadata | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $output "release_metadata.json") -Encoding UTF8
@(
    "$setupHash  $($productName)_Setup.exe",
    "$((Get-FileHash -LiteralPath $copiedPackage -Algorithm SHA256).Hash)  $($runtimePackage.Name)",
    "$((Get-FileHash -LiteralPath $copiedManifest -Algorithm SHA256).Hash)  runtime_manifest.json"
) | Set-Content -LiteralPath (Join-Path $output "SHA256SUMS.txt") -Encoding UTF8

Write-Host "SETUP_BUILD = PASS"
Write-Host "WUYOU28_VERSION = $version"
Write-Host "BUILD_ID = $buildId"
Write-Host "SETUP_FILE = $final"
Write-Host "SETUP_SIZE = $((Get-Item -LiteralPath $final).Length)"
Write-Host "SETUP_SHA256 = $setupHash"
Write-Host "RUNTIME_SHA256 = $runtimeHash"
