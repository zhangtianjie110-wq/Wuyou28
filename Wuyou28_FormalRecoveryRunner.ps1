$ErrorActionPreference = 'Stop'
$root = 'C:\Users\Administrator\Documents\Codex\2026-09-23\history-data-sync-v066'
$source = Join-Path $root 'dist\stage5-strategy-rule-v2-final'
$helper = Join-Path $root 'packaging\install_launcher_runtime.ps1'
$build = '727960A5A2DDDAB9B5F27591'
$version = '1.0.0'
$product = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + '28'
$install = Join-Path $env:ProgramFiles $product
$resultFile = 'C:\Users\Administrator\AppData\Local\Temp\Wuyou28_FormalRecovery_Result.txt'
$runtime = Join-Path (Join-Path $install 'runtime') $build
$launcher = Join-Path $install 'Wuyou28Launcher.exe'
$staging = Join-Path $install 'Wuyou28Launcher.exe.installing'
$backup = Join-Path $install 'Wuyou28Launcher.exe.bak'
$current = Join-Path $install 'current.json'
$manifest = Join-Path $runtime 'runtime_manifest.json'
$runtimeExe = Join-Path $runtime ($product + '.exe')

function Write-Result([string]$Line) { Add-Content -LiteralPath $resultFile -Value $Line -Encoding UTF8 }
function Hash-OrMissing([string]$Path) {
    if (Test-Path -LiteralPath $Path -PathType Leaf) { return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash }
    return 'MISSING'
}
function Write-State([string]$Label) {
    $pointer = $null
    if (Test-Path -LiteralPath $current -PathType Leaf) { $pointer = Get-Content -LiteralPath $current -Raw -Encoding UTF8 | ConvertFrom-Json }
    Write-Result ("{0};FINAL={1};STAGING={2};BACKUP={3};LAUNCHER_SHA256={4};CURRENT_SHA256={5};RUNTIME_MANIFEST_SHA256={6};RUNTIME_EXE_SHA256={7};CURRENT_BUILD_ID={8};PREVIOUS_BUILD_ID={9};LKG_BUILD_ID={10}" -f $Label, (Test-Path -LiteralPath $launcher -PathType Leaf), (Test-Path -LiteralPath $staging -PathType Leaf), (Test-Path -LiteralPath $backup -PathType Leaf), (Hash-OrMissing $launcher), (Hash-OrMissing $current), (Hash-OrMissing $manifest), (Hash-OrMissing $runtimeExe), $pointer.current_build_id, $pointer.previous_build_id, $pointer.last_known_good_build_id)
}
function Run-Helper {
    try {
        & $helper -SourceRoot $source -InstallRoot $install -BuildId $build -Version $version
        return 0
    } catch {
        return 1
    }
}

Remove-Item -LiteralPath $resultFile -Force -ErrorAction SilentlyContinue
Write-State 'BEFORE'
$first = Run-Helper
Write-Result ('HELPER_EXIT_CODE=' + $first)
Write-State 'AFTER_FIRST'
$second = Run-Helper
Write-Result ('HELPER_SECOND_EXIT_CODE=' + $second)
Write-State 'AFTER_SECOND'
$formalStatus = 'FAIL'
if ($first -eq 0 -and $second -eq 0 -and (Test-Path -LiteralPath $launcher -PathType Leaf) -and -not (Test-Path -LiteralPath $staging)) { $formalStatus = 'PASS' }
Write-Result ('FORMAL_RESULT=' + $formalStatus)
