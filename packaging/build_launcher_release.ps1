param(
    [string]$OutputDirectory = "",
    [string]$PackageUrl = ""
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path $root "dist\phase3"
}
$output = New-Item -ItemType Directory -Force -Path $OutputDirectory
$work = Join-Path $OutputDirectory "_build"
$runtimeDist = Join-Path $work "runtime-dist"
$launcherDist = Join-Path $work "launcher-dist"
foreach ($path in @($runtimeDist, $launcherDist)) {
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $path | Out-Null
}

$versionPayload = Get-Content -LiteralPath (Join-Path $root "resources\version.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$version = [string]$versionPayload.version
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid app version: $version" }

# Codex adds its document/media helper runtimes to PATH for the interactive
# workspace.  Those folders contain their own api-ms/ucrt DLL set; if left in
# PATH PyInstaller mistakes the helper DLLs for application dependencies and
# Windows security scanning can lock them during COLLECT.  Resolve Python first,
# then give the release build a clean PATH containing only Python and Windows.
$pythonExecutable = (& python -c "import sys; print(sys.executable)").Trim()
if ([string]::IsNullOrWhiteSpace($pythonExecutable) -or -not (Test-Path -LiteralPath $pythonExecutable -PathType Leaf)) {
    throw "Python executable was not found"
}
$pythonRoot = Split-Path $pythonExecutable
$env:PATH = (@(
    $pythonRoot,
    (Join-Path $pythonRoot "Scripts"),
    (Join-Path $env:SystemRoot "System32"),
    $env:SystemRoot
) -join ";")

$runtimeSpecSource = Join-Path $root "wuyou28_runtime.spec"
if (-not (Test-Path -LiteralPath $runtimeSpecSource)) { throw "runtime spec was not found" }
& $pythonExecutable -m PyInstaller --noconfirm --clean --distpath $runtimeDist --workpath (Join-Path $work "runtime-build") $runtimeSpecSource
if ($LASTEXITCODE -ne 0) { throw "runtime PyInstaller build failed" }
& $pythonExecutable -m PyInstaller --noconfirm --clean --distpath $launcherDist --workpath (Join-Path $work "launcher-build") (Join-Path $root "wuyou28_launcher.spec")
if ($LASTEXITCODE -ne 0) { throw "launcher PyInstaller build failed" }
$builtRuntime = Get-ChildItem -LiteralPath $runtimeDist -Directory -Force |
    Select-Object -First 1 -ExpandProperty FullName
if ([string]::IsNullOrWhiteSpace($builtRuntime)) { throw "built runtime directory was not found" }
# Verify every Windows API Set DLL discovered during Analysis is provided by the
# host OS. These forwarding DLLs are part of Windows 10 and must be resolved from
# System32; bundling duplicate copies is unnecessary and triggers security-file
# locking on this machine. All application/Qt DLLs remain bundled and hashed.
$apiSetMapPath = Join-Path $root "build\generated_api_set_binaries.json"
if (-not (Test-Path -LiteralPath $apiSetMapPath -PathType Leaf)) { throw "API Set DLL map was not generated" }
$apiSetMap = Get-Content -LiteralPath $apiSetMapPath -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($entry in @($apiSetMap)) {
    $source = [string]$entry.source
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "API Set DLL source was not found: $source" }
}
# The same security policy also locks duplicate VC runtime DLL names. This
# machine has the supported Microsoft VC runtime installed system-wide, so
# verify those canonical System32 copies and let Windows resolve them normally.
foreach ($dllName in @("MSVCP140.dll", "MSVCP140_1.dll", "MSVCP140_2.dll", "VCRUNTIME140.dll", "VCRUNTIME140_1.dll")) {
    $source = Join-Path (Join-Path $env:SystemRoot "System32") $dllName
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "System VC runtime DLL was not found: $dllName" }
}
# PyInstaller copies bundled resource trees verbatim. Remove interpreter
# caches before freezing the runtime so the source payload is immutable and
# no transient evaluator bytecode can become part of the release artifact.
Get-ChildItem -LiteralPath $builtRuntime -Recurse -Force -Directory -Filter "__pycache__" |
    Sort-Object FullName -Descending |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
Get-ChildItem -LiteralPath $builtRuntime -Recurse -Force -File |
    Where-Object { $_.Extension -in @(".pyc", ".pyo") } |
    ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
# Normalize the root executable name before creating the manifest. Some
# Windows PowerShell/console code-page combinations leave the collected EXE
# with a damaged Unicode filename even though the file bytes are valid.
$runtimeExecutableName = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + "28.exe"
$builtExecutable = Join-Path $builtRuntime $runtimeExecutableName
if (-not (Test-Path -LiteralPath $builtExecutable -PathType Leaf)) {
    $exeCandidates = @(Get-ChildItem -LiteralPath $builtRuntime -Filter "*.exe" -File)
    if ($exeCandidates.Count -ne 1) {
        throw "expected exactly one root runtime EXE to normalize; found $($exeCandidates.Count)"
    }
    Copy-Item -LiteralPath $exeCandidates[0].FullName -Destination $builtExecutable -Force
    if ($exeCandidates[0].FullName -ne $builtExecutable) {
        Remove-Item -LiteralPath $exeCandidates[0].FullName -Force
    }
}
if (-not (Test-Path -LiteralPath $builtExecutable -PathType Leaf)) {
    throw "runtime EXE normalization failed before manifest generation"
}
$manifest = Join-Path $builtRuntime "runtime_manifest.json"
& $pythonExecutable (Join-Path $root "packaging\create_runtime_manifest.py") --root $builtRuntime --version $version
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $manifest)) { throw "runtime manifest generation failed" }
$manifestPayload = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
$buildId = [string]$manifestPayload.build_id
if ([string]::IsNullOrWhiteSpace($buildId)) { throw "runtime manifest has no build_id" }

$runtimeRoot = Join-Path $OutputDirectory (Join-Path "runtime" $buildId)
if (Test-Path -LiteralPath $runtimeRoot) { Remove-Item -LiteralPath $runtimeRoot -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Split-Path $runtimeRoot) | Out-Null
Copy-Item -LiteralPath $builtRuntime -Destination $runtimeRoot -Recurse -Force
$runtimeExecutableName = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + "28.exe"
$builtExecutable = Join-Path $builtRuntime $runtimeExecutableName
if (-not (Test-Path -LiteralPath $builtExecutable -PathType Leaf)) {
    throw "built runtime executable was not found: $builtExecutable"
}
# Keep the launcher contract stable even when a Windows file-copy provider
# loses the Unicode filename while copying the collected runtime directory.
Copy-Item -LiteralPath $builtExecutable -Destination (Join-Path $runtimeRoot $runtimeExecutableName) -Force
if (-not (Test-Path -LiteralPath (Join-Path $runtimeRoot $runtimeExecutableName) -PathType Leaf)) {
    throw "runtime executable copy was not created"
}

$launcher = Get-ChildItem -LiteralPath $launcherDist -Filter "Wuyou28Launcher.exe" -File -Recurse | Select-Object -First 1
if ($null -eq $launcher) { throw "Wuyou28Launcher.exe was not generated" }
Copy-Item -LiteralPath $launcher.FullName -Destination (Join-Path $OutputDirectory "Wuyou28Launcher.exe") -Force

$package = Join-Path $OutputDirectory ("wuyou28-runtime-{0}-{1}.zip" -f $version, $buildId)
if (Test-Path -LiteralPath $package) { Remove-Item -LiteralPath $package -Force }
$payloadManifest = Join-Path $OutputDirectory "runtime_payload_manifest.json"
& $pythonExecutable (Join-Path $root "packaging\create_runtime_payload_manifest.py") --root $runtimeRoot --zip $package --output $payloadManifest --build-id $buildId --version $version
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $payloadManifest -PathType Leaf)) { throw "runtime payload manifest generation failed" }
$packageHash = (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToUpperInvariant()
$manifestHash = (Get-FileHash -LiteralPath (Join-Path $runtimeRoot "runtime_manifest.json") -Algorithm SHA256).Hash.ToUpperInvariant()
if ([string]::IsNullOrWhiteSpace($PackageUrl)) {
    $PackageUrl = ([Uri]$package).AbsoluteUri
}
$updateManifest = [ordered]@{
    app_version = $version
    build_id = $buildId
    package_url = $PackageUrl
    package_sha256 = $packageHash
    package_size = (Get-Item -LiteralPath $package).Length
    runtime_manifest_sha256 = $manifestHash
    published_at = [DateTime]::UtcNow.ToString("o")
    minimum_launcher_version = "1.0.0"
}
$updateManifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $OutputDirectory "update_manifest.json") -Encoding UTF8

Write-Host "LAUNCHER_BUILD = PASS"
Write-Host "FULL_RUNTIME_PACKAGE = PASS"
Write-Host "BUILD_ID = $buildId"
Write-Host "RUNTIME = $runtimeRoot"
Write-Host "LAUNCHER = $(Join-Path $OutputDirectory 'Wuyou28Launcher.exe')"
Write-Host "PACKAGE = $package"
Write-Host "UPDATE_MANIFEST = $(Join-Path $OutputDirectory 'update_manifest.json')"
