param(
    [Parameter(Mandatory = $true)][string]$SourceRoot,
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [Parameter(Mandatory = $true)][string]$BuildId,
    [Parameter(Mandatory = $true)][string]$Version,
    [Parameter(Mandatory = $true)][string]$RuntimeZip,
    [Parameter(Mandatory = $true)][string]$RuntimePayloadManifest
)

$ErrorActionPreference = "Stop"
$script:ElevationApproved = $false
function Test-AdministratorToken {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        # IsInRole checks the effective token; a deny-only Administrators SID
        # on a UAC-filtered Medium token does not satisfy this check.
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } finally {
        $identity.Dispose()
    }
}
function Assert-AdministratorPrivileges {
    if (-not (Test-AdministratorToken)) {
        throw "Administrator privileges required."
    }
}
Assert-AdministratorPrivileges
$script:ElevationApproved = $true

$diagPath = if ([string]::IsNullOrWhiteSpace($env:WUYOU28_HELPER_DIAG_PATH)) {
    "C:\Wuyou28HelperFormalReinstallDebug.log"
} else {
    $env:WUYOU28_HELPER_DIAG_PATH
}
$script:CurrentWriteStarted = $false
$script:CurrentExistedBeforeWrite = $false
$script:TransactionCommitted = $false
$script:TransactionStarted = $false
$script:RollbackLauncherHash = ""
$script:InstallMutex = $null
$script:InstallMutexHeld = $false
$runtimePayloadRoot = $null
$runtimeZipTarget = $null
$runtimePayloadManifestTarget = $null
$targetRuntime = $null
$installingRuntime = $null
$launcher = $null
$launcherTemp = $null
$launcherBackup = $null
$currentPath = $null
function Write-Diag([string]$Line) {
    if ([string]::IsNullOrWhiteSpace($diagPath)) {
        try { [Console]::Error.WriteLine("WUYOU28_DIAGNOSTIC_PATH_EMPTY;MESSAGE={0}", $Line) } catch { }
        return
    }
    try {
        Add-Content -LiteralPath $diagPath -Value $Line -Encoding UTF8
    } catch {
        try { [Console]::Error.WriteLine("WUYOU28_DIAGNOSTIC_WRITE_FAILED={0}", $_.Exception.Message) } catch { }
    }
}
function Write-DiagStageStart([string]$Stage) { Write-Diag "STAGE_START=$Stage" }
function Write-DiagStagePass([string]$Stage) { Write-Diag "STAGE_PASS=$Stage" }
function Write-DiagStageFail([string]$Stage) { Write-Diag "STAGE_FAIL=$Stage" }
function Get-Sha256Hex([string]$Path) {
    $sha256 = $null
    $stream = $null
    try {
        if ([string]::IsNullOrWhiteSpace($Path)) {
            throw [ArgumentException]::new("SHA256 input path is empty.", "Path")
        }
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
            throw [IO.FileNotFoundException]::new("SHA256 input file is missing.", $Path)
        }
        $sha256 = [Security.Cryptography.SHA256]::Create()
        $stream = [IO.File]::Open(
            (Get-Item -LiteralPath $Path -Force -ErrorAction Stop).FullName,
            [IO.FileMode]::Open,
            [IO.FileAccess]::Read,
            [IO.FileShare]::Read
        )
        $digest = $sha256.ComputeHash($stream)
        $hex = [BitConverter]::ToString($digest).Replace("-", "").ToUpperInvariant()
        if ($hex.Length -ne 64) { throw "SHA256 result length is invalid." }
        return $hex
    } catch {
        $hashError = $_
        Write-Diag ("HASH_EXCEPTION_TYPE={0};HASH_PATH={1}" -f $hashError.Exception.GetType().FullName, $Path)
        throw $hashError
    } finally {
        if ($null -ne $stream) { $stream.Dispose() }
        if ($null -ne $sha256) { $sha256.Dispose() }
    }
}
function Release-InstallMutex {
    if ($script:InstallMutexHeld -and $null -ne $script:InstallMutex) {
        try { $script:InstallMutex.ReleaseMutex() } catch { }
        try { $script:InstallMutex.Dispose() } catch { }
        $script:InstallMutexHeld = $false
    }
}
function Write-DiagState {
    foreach ($path in @($launcher, $launcherTemp, $launcherBackup, $currentPath)) {
        if ([string]::IsNullOrWhiteSpace($path)) {
            Write-Diag "FILE_STATE_SKIPPED=EMPTY_PATH"
            continue
        }
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            try {
                $item = Get-Item -LiteralPath $path
                $hash = Get-Sha256Hex $path
                Write-Diag ("FILE={0};Exists=YES;Size={1};LastWriteTime={2};SHA256={3}" -f $path, $item.Length, $item.LastWriteTime.ToString("o"), $hash)
            } catch {
                Write-Diag ("FILE={0};Exists=YES;STATE_READ_ERROR={1}" -f $path, $_.Exception.Message)
            }
        } else {
            Write-Diag ("FILE={0};Exists=NO" -f $path)
        }
    }
    $targetRuntimeExists = -not [string]::IsNullOrWhiteSpace($targetRuntime) -and (Test-Path -LiteralPath $targetRuntime -PathType Container)
    $targetRuntimeManifest = $targetRuntimeExists -and (Test-Path -LiteralPath (Join-Path $targetRuntime "runtime_manifest.json") -PathType Leaf)
    Write-Diag ("TARGET_RUNTIME_EXISTS={0};TARGET_RUNTIME_MANIFEST_EXISTS={1}" -f $targetRuntimeExists, $targetRuntimeManifest)
}
function Copy-RuntimeToStaging([string]$Source, [string]$Destination) {
    # NSIS extracts runtime files into a temporary tree.  PowerShell's
    # recursive Copy-Item can fail on extracted Windows API DLLs even when
    # the source is readable and the destination is writable.  Robocopy
    # copies file data/attributes while inheriting the destination ACL.
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    & robocopy $Source $Destination /E /COPY:DAT /DCOPY:DAT /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    $exitCode = $LASTEXITCODE
    if ($exitCode -gt 7) {
        throw "Runtime copy failed with robocopy exit code $exitCode"
    }
    Write-Diag ("RUNTIME_COPY_ROBOCOPY_EXIT_CODE={0}" -f $exitCode)
}
function Assert-RuntimePayload([string]$Path, [object]$Payload) {
    $files = @(Get-ChildItem -LiteralPath $Path -File -Recurse)
    if ($files.Count -ne [int]$Payload.file_count) { throw "Runtime file count mismatch: $($files.Count)" }
    foreach ($entry in @($Payload.files)) {
        $relative = ([string]$entry.relative_path).Replace('/', '\')
        $candidate = Join-Path $Path $relative
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { throw "Missing runtime payload file: $relative" }
        $item = Get-Item -LiteralPath $candidate -Force
        if ($item.Length -ne [int64]$entry.size) { throw "Runtime payload size mismatch: $relative" }
        if ((Get-Sha256Hex $candidate) -ne [string]$entry.sha256) { throw "Runtime payload hash mismatch: $relative" }
    }
}
function Expand-RuntimeZipToStaging([string]$ZipPath, [string]$Destination, [object]$Payload) {
    if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) { throw "Runtime ZIP is missing: $ZipPath" }
    $zipHash = Get-Sha256Hex $ZipPath
    if ($zipHash -ne [string]$Payload.zip_sha256) { throw "Runtime ZIP SHA256 mismatch" }
    if (Test-Path -LiteralPath $Destination) { Remove-Item -LiteralPath $Destination -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    # Windows PowerShell Expand-Archive can fail in its exception cleanup when
    # parent directories are implicit ZIP entries (for example PySide6/plugins/generic).
    # Extract entries directly so the transaction sees the actual extraction error.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $destinationRoot = ([IO.Path]::GetFullPath($Destination)).TrimEnd('\') + '\'
    $archive = [IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        foreach ($entry in $archive.Entries) {
            $relative = ([string]$entry.FullName).Replace('/', '\')
            if ([string]::IsNullOrWhiteSpace($relative)) { continue }
            $candidate = [IO.Path]::GetFullPath((Join-Path $Destination $relative))
            if (-not $candidate.StartsWith($destinationRoot, [StringComparison]::OrdinalIgnoreCase)) {
                throw "Unsafe runtime ZIP entry path: $($entry.FullName)"
            }
            $isDirectoryEntry = [string]::IsNullOrEmpty($entry.Name) -or $entry.FullName.EndsWith('/') -or $entry.FullName.EndsWith('\')
            if ($isDirectoryEntry) {
                [IO.Directory]::CreateDirectory($candidate) | Out-Null
                continue
            }
            $parent = [IO.Path]::GetDirectoryName($candidate)
            [IO.Directory]::CreateDirectory($parent) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $candidate, $true)
        }
    } finally {
        $archive.Dispose()
    }
    Assert-RuntimePayload $Destination $Payload
    Write-Diag ("RUNTIME_ZIP_SHA256={0};RUNTIME_PAYLOAD_FILES={1}" -f $zipHash, $Payload.file_count)
}
trap {
    # Script-level traps also catch errors raised before their textual position.
    # A failed elevation gate must not log or attempt transaction recovery.
    $originalError = $_
    if (-not $script:ElevationApproved) { throw $originalError }
    Write-DiagStageFail "UNHANDLED_EXCEPTION"
    Write-Diag ("EXCEPTION_TYPE={0}" -f $originalError.Exception.GetType().FullName)
    Write-Diag ("EXCEPTION_MESSAGE={0}" -f $originalError.Exception.Message)
    Write-Diag ("SCRIPT_STACK_TRACE={0}" -f $originalError.ScriptStackTrace)
    Write-Diag ("FAILING_LINE={0}" -f $originalError.InvocationInfo.ScriptLineNumber)
    Write-Diag ("FAILING_TEXT={0}" -f ([string]$originalError.InvocationInfo.Line).Trim())
    Write-Diag ("LASTEXITCODE={0}" -f $global:LASTEXITCODE)
    if ($script:TransactionStarted -and -not $script:TransactionCommitted) {
        if (Test-Path -LiteralPath $installingRuntime -PathType Container) {
            try {
                Remove-Item -LiteralPath $installingRuntime -Recurse -Force
                Write-Diag "RUNTIME_STAGING_CLEANUP=PASS"
            } catch {
                Write-Diag ("RUNTIME_STAGING_CLEANUP=FAIL;ERROR={0}" -f $_.Exception.Message)
            }
        }
        try {
            Restore-CurrentStateOnFailure
        } catch {
            Write-Diag ("CURRENT_STATE_ROLLBACK_FAILED={0}" -f $_.Exception.Message)
        }
        try {
            Invoke-LauncherRollback
        } catch {
            Write-Diag ("LAUNCHER_ROLLBACK_FAILED={0}" -f $_.Exception.Message)
        }
    }
    try { Write-DiagState } catch {
        Write-Diag ("DIAGNOSTIC_STATE_WRITE_FAILED={0}" -f $_.Exception.Message)
    }
    try { Release-InstallMutex } catch {
        Write-Diag ("MUTEX_RELEASE_FAILED={0}" -f $_.Exception.Message)
    }
    throw $originalError
}
$appName = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + "28"
$runtimeExeName = $appName + ".exe"
$sourceRuntime = Join-Path (Join-Path $SourceRoot "runtime") $BuildId
$sourceLauncher = Join-Path $SourceRoot "Wuyou28Launcher.exe"
$runtimeRoot = Join-Path $InstallRoot "runtime"
$targetRuntime = Join-Path $runtimeRoot $BuildId
$installingRuntime = Join-Path $runtimeRoot ($BuildId + ".installing")
$launcher = Join-Path $InstallRoot "Wuyou28Launcher.exe"
$launcherTemp = Join-Path $InstallRoot "Wuyou28Launcher.exe.installing"
$launcherBackup = Join-Path $InstallRoot "Wuyou28Launcher.exe.bak"
$currentPath = Join-Path $InstallRoot "current.json"
$currentTemp = Join-Path $InstallRoot "current.json.tmp"
$currentBackup = Join-Path $InstallRoot "current.json.transaction.bak"
$currentRollback = Join-Path $InstallRoot "current.json.rollback"
$runtimePayloadRoot = Join-Path $InstallRoot ".runtime_payload"
$runtimeZipTarget = Join-Path $runtimePayloadRoot "runtime_payload.zip"
$runtimePayloadManifestTarget = Join-Path $runtimePayloadRoot "runtime_payload_manifest.json"
$script:InstallMutex = New-Object Threading.Mutex($false, "Global\Wuyou28InstallerTransaction")
Write-Diag "DIAG_START=PASS"
Write-Diag ("POWERSHELL_VERSION={0};POWERSHELL_EXECUTABLE={1};PROCESS_BITS={2};PSMODULEPATH={3}" -f $PSVersionTable.PSVersion.ToString(), (Get-Process -Id $PID).Path, $(if ([Environment]::Is64BitProcess) { 64 } else { 32 }), $env:PSModulePath)
Write-Diag "HASH_IMPLEMENTATION=DOTNET_SHA256;MODULE_IMPORT=NOT_REQUIRED_DOTNET_SHA256"
Write-Diag ("INSTALLER_SCRIPT_PATH={0};INSTALLER_SCRIPT_SHA256={1}" -f $PSCommandPath, (Get-Sha256Hex $PSCommandPath))

function Assert-Runtime([string]$Path, [string]$ExpectedBuildId) {
    $manifestPath = Join-Path $Path "runtime_manifest.json"
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "Runtime manifest is missing" }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ([string]$manifest.build_id -ne $ExpectedBuildId) { throw "Runtime build id mismatch" }
    foreach ($item in @($manifest.critical_files)) {
        $relative = ([string]$item.relative_path).Replace("/", "\")
        $candidate = Join-Path $Path $relative
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { throw "Missing critical runtime file: $relative" }
        if ((Get-Item -LiteralPath $candidate).Length -ne [int64]$item.size) { throw "Runtime size mismatch: $relative" }
        if ((Get-Sha256Hex $candidate) -ne [string]$item.sha256) { throw "Runtime hash mismatch: $relative" }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Path $runtimeExeName) -PathType Leaf)) { throw "Runtime executable is missing" }
    return $manifest
}

function Write-JsonAtomic([hashtable]$Payload) {
    if ($env:WUYOU28_HELPER_TEST_FAIL_CURRENT_WRITE -eq "1") {
        Write-Diag "CURRENT_JSON_WRITE_FAILURE_INJECTED=YES"
        throw "Injected current.json write failure"
    }
    $json = $Payload | ConvertTo-Json -Depth 5
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllText($currentTemp, $json + [Environment]::NewLine, $utf8)
    if (Test-Path -LiteralPath $currentPath -PathType Leaf) {
        [IO.File]::Replace($currentTemp, $currentPath, $currentBackup, $true)
    } else {
        [IO.File]::Move($currentTemp, $currentPath)
    }
}

function Restore-CurrentStateOnFailure {
    if (-not $script:CurrentWriteStarted) { return }
    if ($script:CurrentExistedBeforeWrite -and (Test-Path -LiteralPath $currentRollback -PathType Leaf)) {
        Copy-Item -LiteralPath $currentRollback -Destination $currentPath -Force
        Write-Diag "CURRENT_STATE_ROLLBACK=TRANSACTION_SNAPSHOT"
    } elseif (-not $script:CurrentExistedBeforeWrite -and (Test-Path -LiteralPath $currentPath -PathType Leaf)) {
        Remove-Item -LiteralPath $currentPath -Force
        Write-Diag "CURRENT_STATE_ROLLBACK=REMOVE_NEW_POINTER"
    }
    if (Test-Path -LiteralPath $currentTemp -PathType Leaf) {
        Remove-Item -LiteralPath $currentTemp -Force
    }
    if (Test-Path -LiteralPath $currentBackup -PathType Leaf) {
        Remove-Item -LiteralPath $currentBackup -Force
    }
}

function Invoke-Hidden([string]$Executable, [string]$Arguments) {
    if ($env:WUYOU28_HELPER_TEST_FAIL_SELF_TEST -eq "1" -and $Arguments -eq "--self-test") {
        Write-Diag "SELF_TEST_FAILURE_INJECTED=YES"
        return 78
    }
    if ($env:WUYOU28_HELPER_TEST_SKIP_SELF_TEST -eq "1" -and $Arguments -eq "--self-test") {
        Write-Diag "SELF_TEST_SUCCESS_INJECTED=YES"
        return 0
    }
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $Executable
    $info.Arguments = $Arguments
    $info.WorkingDirectory = Split-Path -Parent $Executable
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($info)
    $process.WaitForExit()
    return $process.ExitCode
}

function Test-UsableLauncher([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    try {
        $item = Get-Item -LiteralPath $Path -Force
        if ($item.Length -lt 2) { return $false }
        $stream = [IO.File]::OpenRead($Path)
        try {
            $header = New-Object byte[] 2
            $read = $stream.Read($header, 0, 2)
        } finally {
            $stream.Dispose()
        }
        return ($read -eq 2 -and $header[0] -eq 0x4D -and $header[1] -eq 0x5A)
    } catch {
        return $false
    }
}

function Test-IncomingLauncher([string]$Path) {
    if (-not (Test-UsableLauncher $Path)) { return $false }
    return ((Get-Sha256Hex $Path) -eq (Get-Sha256Hex $sourceLauncher))
}

function Set-RollbackLauncherHash([string]$Path) {
    if (-not (Test-UsableLauncher $Path)) { throw "Rollback launcher is not usable" }
    $script:RollbackLauncherHash = Get-Sha256Hex $Path
    Write-Diag ("ROLLBACK_LAUNCHER_HASH={0}" -f $script:RollbackLauncherHash)
}

function Test-RollbackLauncher([string]$Path) {
    if (-not (Test-UsableLauncher $Path)) { return $false }
    if ([string]::IsNullOrWhiteSpace($script:RollbackLauncherHash)) { return $false }
    return ((Get-Sha256Hex $Path) -eq $script:RollbackLauncherHash)
}

function Test-CurrentRuntimePointer {
    if (-not (Test-Path -LiteralPath $currentPath -PathType Leaf)) { return $true }
    try {
        $state = Get-Content -LiteralPath $currentPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $stateBuildId = [string]$state.current_build_id
        if ($stateBuildId -notmatch '^[A-F0-9]{24}$') { return $false }
        $stateRuntime = Join-Path $runtimeRoot $stateBuildId
        $null = Assert-Runtime $stateRuntime $stateBuildId
        return $true
    } catch {
        Write-Diag ("CURRENT_RUNTIME_POINTER_VALIDATION_ERROR={0}" -f $_.Exception.Message)
        return $false
    }
}

function Assert-NoLauncherDirectory([string]$Path, [string]$Label) {
    if (Test-Path -LiteralPath $Path -PathType Container) {
        throw "$Label is a directory: $Path"
    }
}

function Move-LauncherAtomically([string]$Source, [string]$Destination, [string]$Label) {
    Assert-NoLauncherDirectory $Source "$Label source"
    Assert-NoLauncherDirectory $Destination "$Label destination"
    if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "$Label source is missing: $Source" }
    if (Test-Path -LiteralPath $Destination -PathType Leaf) { throw "$Label destination already exists: $Destination" }
    [IO.File]::Move($Source, $Destination)
}

function Remove-LauncherArtifact([string]$Path, [string]$Label) {
    Assert-NoLauncherDirectory $Path $Label
    if (Test-Path -LiteralPath $Path -PathType Leaf) { Remove-Item -LiteralPath $Path -Force }
}

function Get-LauncherPredicateState {
    return [pscustomobject]@{
        FinalPhysicalExists = Test-Path -LiteralPath $launcher -PathType Leaf
        FinalIncomingValid = Test-IncomingLauncher $launcher
        FinalRollbackValid = Test-RollbackLauncher $launcher
        StagingPhysicalExists = Test-Path -LiteralPath $launcherTemp -PathType Leaf
        StagingIncomingValid = Test-IncomingLauncher $launcherTemp
        BackupPhysicalExists = Test-Path -LiteralPath $launcherBackup -PathType Leaf
        BackupRollbackValid = Test-RollbackLauncher $launcherBackup
    }
}

function Write-LauncherPredicateState([string]$Stage) {
    $state = Get-LauncherPredicateState
    Write-Diag ("LAUNCHER_STATE_STAGE={0};FINAL_PHYSICAL_EXISTS={1};FINAL_INCOMING_VALID={2};FINAL_ROLLBACK_VALID={3};STAGING_PHYSICAL_EXISTS={4};STAGING_INCOMING_VALID={5};BACKUP_PHYSICAL_EXISTS={6};BACKUP_ROLLBACK_VALID={7}" -f $Stage, $state.FinalPhysicalExists, $state.FinalIncomingValid, $state.FinalRollbackValid, $state.StagingPhysicalExists, $state.StagingIncomingValid, $state.BackupPhysicalExists, $state.BackupRollbackValid)
    return $state
}

function Assert-RecoveryInvariant([string]$Stage) {
    $state = Write-LauncherPredicateState $Stage
    $validFinal = $state.FinalPhysicalExists -and ($state.FinalIncomingValid -or $state.FinalRollbackValid)
    $validStaging = $state.StagingPhysicalExists -and $state.StagingIncomingValid
    $validBackup = $state.BackupPhysicalExists -and $state.BackupRollbackValid
    if (-not ($validFinal -or $validStaging -or $validBackup)) {
        throw "Launcher recovery invariant failed at $Stage"
    }
}

function Restore-BackupToFinal {
    if (-not (Test-RollbackLauncher $launcherBackup)) { throw "Backup launcher failed its transaction hash validation" }
    if (-not (Test-CurrentRuntimePointer)) { throw "Backup launcher current runtime pointer is invalid" }
    if (Test-Path -LiteralPath $launcher -PathType Leaf) { Remove-Item -LiteralPath $launcher -Force }
    Write-Diag ("RECOVERY_COPY_SOURCE={0};RECOVERY_COPY_DESTINATION={1}" -f $launcherBackup, $launcher)
    Copy-Item -LiteralPath $launcherBackup -Destination $launcher -Force
    if (-not (Test-RollbackLauncher $launcher)) { throw "Recovered backup launcher failed transaction validation" }
}

function Recover-StagingToFinal {
    if (-not (Test-IncomingLauncher $launcherTemp)) { throw "Staging launcher failed validation" }

    # Keep a validated copy before consuming staging.  This preserves a
    # recoverable launcher if promotion or final validation fails.
    if (-not (Test-Path -LiteralPath $launcherBackup -PathType Leaf)) {
        Copy-Item -LiteralPath $launcherTemp -Destination $launcherBackup
        if (-not (Test-IncomingLauncher $launcherBackup)) { throw "Staging backup failed validation" }
    }
    if ([string]::IsNullOrWhiteSpace($script:RollbackLauncherHash)) {
        Set-RollbackLauncherHash $launcherBackup
    }
    if (Test-Path -LiteralPath $launcher -PathType Leaf) { Remove-Item -LiteralPath $launcher -Force }
    Write-Diag ("PROMOTE_COPY_SOURCE={0};PROMOTE_COPY_DESTINATION={1}" -f $launcherTemp, $launcher)
    Copy-Item -LiteralPath $launcherTemp -Destination $launcher
    if (-not (Test-IncomingLauncher $launcher)) { throw "Recovered staging launcher failed validation" }
    # Keep staging until the runtime self-test and current-pointer commit pass.
    Write-Diag "RECOVERED_STAGING_PRESERVED=YES"
}

function Invoke-LauncherRollback {
    Write-Diag "ROLLBACK_ATTEMPTED=YES"
    if (Test-RollbackLauncher $launcherBackup) {
        Write-Diag "ROLLBACK_SOURCE=BACKUP"
        Restore-BackupToFinal
        if (-not (Test-RollbackLauncher $launcher)) { throw "Rollback backup validation failed" }
        Write-Diag "ROLLBACK_VALIDATION=PASS"
        Assert-RecoveryInvariant "ROLLBACK_BACKUP"
        return
    }
    if (Test-RollbackLauncher $launcher) {
        Write-Diag "ROLLBACK_SOURCE=FINAL"
        Write-Diag "ROLLBACK_VALIDATION=PASS"
        Assert-RecoveryInvariant "ROLLBACK_FINAL"
        return
    }
    if (Test-IncomingLauncher $launcherTemp) {
        Write-Diag "ROLLBACK_SOURCE=STAGING"
        if (Test-Path -LiteralPath $launcher -PathType Leaf) { Remove-Item -LiteralPath $launcher -Force }
        Write-Diag ("ROLLBACK_COPY_SOURCE={0};ROLLBACK_COPY_DESTINATION={1}" -f $launcherTemp, $launcher)
        Copy-Item -LiteralPath $launcherTemp -Destination $launcher
        if (-not (Test-IncomingLauncher $launcher)) { throw "Rollback staging validation failed" }
        Write-Diag "ROLLBACK_VALIDATION=PASS"
        Assert-RecoveryInvariant "ROLLBACK_STAGING"
        return
    }
    Write-Diag "ROLLBACK_SOURCE=NONE"
    Write-Diag "ROLLBACK_VALIDATION=FAIL"
    throw "Launcher rollback has no valid final, backup, or staging copy"
}

function Replace-LauncherWithRecovery {
    Write-Diag "REPLACE_LAUNCHER_STRATEGY=VALIDATE_BACKUP_REMOVE_COPY_VALIDATE"
    if (-not (Test-IncomingLauncher $launcherTemp)) { throw "Replacement staging launcher failed validation" }
    if (-not (Test-UsableLauncher $launcher)) { throw "Existing launcher failed validation before backup" }
    Assert-NoLauncherDirectory $launcherBackup "BACKUP"
    if (Test-Path -LiteralPath $launcherBackup -PathType Leaf) { Remove-LauncherArtifact $launcherBackup "STALE_BACKUP" }
    Write-Diag ("BACKUP_COPY_SOURCE={0};BACKUP_COPY_DESTINATION={1}" -f $launcher, $launcherBackup)
    Copy-Item -LiteralPath $launcher -Destination $launcherBackup
    Set-RollbackLauncherHash $launcher
    if (-not (Test-RollbackLauncher $launcherBackup)) { throw "Existing launcher backup failed hash validation" }

    try {
        Write-Diag ("PROMOTE_REMOVE_FINAL={0}" -f $launcher)
        Remove-LauncherArtifact $launcher "PROMOTE_OLD_FINAL"
        Write-Diag ("PROMOTE_COPY_SOURCE={0};PROMOTE_COPY_DESTINATION={1}" -f $launcherTemp, $launcher)
        Copy-Item -LiteralPath $launcherTemp -Destination $launcher -Force
        if ($env:WUYOU28_HELPER_TEST_FAIL_AFTER_PROMOTE -eq "1") {
            Write-Diag "PROMOTE_FINAL_TEST_FAILURE=INJECTED"
            throw "Injected failure after launcher promotion"
        }
        if (-not (Test-IncomingLauncher $launcher)) { throw "Replacement launcher failed validation" }
        if (-not (Test-IncomingLauncher $launcherTemp)) { throw "Replacement staging recovery copy failed validation" }
        if (-not (Test-RollbackLauncher $launcherBackup)) { throw "Replacement rollback backup failed validation" }
        $null = Write-LauncherPredicateState "PROMOTE_COMPLETE"
        Write-Diag ("PROMOTE_FINAL_SHA256={0};PROMOTE_BACKUP_SHA256={1}" -f (Get-Sha256Hex $launcher), (Get-Sha256Hex $launcherBackup))
        Write-Diag "PROMOTED_STAGING_PRESERVED=YES"
        Write-Diag "PROMOTE_FINAL_VALIDATION=PASS"
    } catch {
        Write-Diag ("PROMOTE_FINAL_EXCEPTION={0}" -f $_.Exception.GetType().FullName)
        Invoke-LauncherRollback
        if (-not (Test-IncomingLauncher $launcherTemp)) {
            Write-Diag ("FAILED_PROMOTE_STAGING_SOURCE={0};FAILED_PROMOTE_STAGING_DESTINATION={1}" -f $sourceLauncher, $launcherTemp)
            Copy-Item -LiteralPath $sourceLauncher -Destination $launcherTemp -Force
            if (-not (Test-IncomingLauncher $launcherTemp)) { throw "Failed promotion staging recovery validation failed" }
        }
        throw
    }
}

function Ensure-LauncherRecoveryCopy {
    if (-not (Test-IncomingLauncher $launcher)) { throw "Cannot create launcher recovery copy without a valid final launcher" }
    if (Test-IncomingLauncher $launcherTemp) {
        Write-Diag "INCOMING_TRANSACTION_COPY=EXISTING_STAGING"
    } else {
        Copy-Item -LiteralPath $sourceLauncher -Destination $launcherTemp -Force
        if (-not (Test-IncomingLauncher $launcherTemp)) { throw "Incoming transaction copy failed validation" }
        Write-Diag "INCOMING_TRANSACTION_COPY=CREATED_FROM_SOURCE"
    }
    if (-not (Test-RollbackLauncher $launcherBackup)) {
        Copy-Item -LiteralPath $launcherTemp -Destination $launcherBackup -Force
        Set-RollbackLauncherHash $launcherBackup
        Write-Diag "ROLLBACK_TRANSACTION_COPY=CREATED_FROM_STAGING"
    } else {
        Write-Diag "ROLLBACK_TRANSACTION_COPY=EXISTING_BACKUP"
    }
    Assert-RecoveryInvariant "RECOVERY_COPY_READY"
}

function Assert-InstallReadyInvariant([string]$Stage) {
    $state = Write-LauncherPredicateState $Stage
    if (-not $state.FinalPhysicalExists) { throw "Physical final launcher is required at $Stage" }
    if (-not $state.FinalIncomingValid) { throw "Incoming final launcher validation is required at $Stage" }
    if (-not ($state.BackupPhysicalExists -and $state.BackupRollbackValid)) {
        throw "A valid rollback backup is required at $Stage"
    }
}

function Assert-BeforeSelfTestInvariant {
    if ($env:WUYOU28_HELPER_TEST_REMOVE_FINAL_BEFORE_SELF_TEST -eq "1") {
        Remove-LauncherArtifact $launcher "INJECT_FINAL_MISSING_BEFORE_SELF_TEST"
        Write-Diag "FINAL_MISSING_BEFORE_SELF_TEST_INJECTED=YES"
    }
    if (-not (Test-IncomingLauncher $launcher)) {
        Write-Diag "PRE_SELF_TEST_FINAL_INVALID=RECOVER"
        if (Test-IncomingLauncher $launcherTemp) {
            Write-Diag "PRE_SELF_TEST_RECOVERY=STAGING"
            Recover-StagingToFinal
        } elseif (Test-RollbackLauncher $launcherBackup) {
            Write-Diag "PRE_SELF_TEST_RECOVERY=BACKUP"
            Restore-BackupToFinal
        }
    }
    Assert-InstallReadyInvariant "BEFORE_SELF_TEST"
}

function Recover-LauncherState {
    Write-DiagStageStart "RECOVER_LAUNCHER_STATE"
    Assert-NoLauncherDirectory $launcher "FINAL"
    Assert-NoLauncherDirectory $launcherTemp "STAGING"
    Assert-NoLauncherDirectory $launcherBackup "BACKUP"

    $finalExists = Test-Path -LiteralPath $launcher -PathType Leaf
    $stagingExists = Test-Path -LiteralPath $launcherTemp -PathType Leaf
    $backupExists = Test-Path -LiteralPath $launcherBackup -PathType Leaf
    if ($backupExists -and (Test-UsableLauncher $launcherBackup)) {
        Set-RollbackLauncherHash $launcherBackup
    } elseif ($finalExists -and (Test-UsableLauncher $launcher)) {
        Set-RollbackLauncherHash $launcher
    }
    $null = Write-LauncherPredicateState "RECOVERY_ENTRY"

    if ($finalExists) {
        if (-not (Test-UsableLauncher $launcher)) { throw "Final launcher is not a usable file" }
        if ($stagingExists) {
            if (Test-IncomingLauncher $launcherTemp) {
                Write-Diag "RECOVERY_STAGING=VALID_INCOMING_PRESERVED"
            } else {
                Remove-LauncherArtifact $launcherTemp "INVALID_STAGING"
            }
        }
        if ($backupExists) {
            if (Test-RollbackLauncher $launcherBackup) {
                Write-Diag "RECOVERY_BACKUP=VALID_ROLLBACK_PRESERVED"
            } else {
                Remove-LauncherArtifact $launcherBackup "INVALID_BACKUP"
            }
        }
        $null = Write-LauncherPredicateState "AFTER_RECOVER"
        Write-DiagStagePass "RECOVER_LAUNCHER_STATE"
        return
    }

    if ($stagingExists) {
        if (Test-IncomingLauncher $launcherTemp) {
            Recover-StagingToFinal
            if (-not (Test-IncomingLauncher $launcher)) { throw "Recovered staging launcher failed validation" }
            Write-DiagStagePass "RECOVER_LAUNCHER_STATE"
            return
        }

        if ($backupExists -and (Test-UsableLauncher $launcherBackup)) {
            Restore-BackupToFinal
            Remove-LauncherArtifact $launcherTemp "INVALID_STAGING"
        } else {
            throw "Staging launcher is invalid and no usable backup is available"
        }
    } elseif ($backupExists) {
        if (-not (Test-UsableLauncher $launcherBackup)) { throw "Backup launcher is not usable" }
        Set-RollbackLauncherHash $launcherBackup
        Restore-BackupToFinal
    }

    Write-DiagStagePass "RECOVER_LAUNCHER_STATE"
}

Write-DiagStageStart "PARAMETER_VALIDATE"
$mutexAcquired = $script:InstallMutex.WaitOne(0)
if (-not $mutexAcquired) { throw "Another Wuyou28 installer transaction is already running" }
$script:InstallMutexHeld = $true
Write-Diag "INSTALL_MUTEX=ACQUIRED"
if ($BuildId -notmatch '^[A-F0-9]{24}$') { throw "Invalid build id" }
if (-not (Test-Path -LiteralPath $sourceLauncher -PathType Leaf)) { throw "Source launcher is missing" }
Write-DiagStagePass "PARAMETER_VALIDATE"
Write-DiagStageStart "CHECK_EXISTING_RUNTIME"
$manifest = $null
if (-not (Test-Path -LiteralPath $RuntimePayloadManifest -PathType Leaf)) { throw "Runtime payload manifest is missing" }
$payload = Get-Content -LiteralPath $RuntimePayloadManifest -Raw -Encoding UTF8 | ConvertFrom-Json
if ([string]$payload.build_id -ne $BuildId) { throw "Runtime payload build id mismatch" }
if ([string]$payload.app_version -ne $Version) { throw "Runtime payload version mismatch" }
Write-DiagStagePass "CHECK_EXISTING_RUNTIME"

Write-DiagStageStart "RUNTIME_DESTINATION_CHECK"
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
New-Item -ItemType Directory -Force -Path $runtimeRoot | Out-Null
New-Item -ItemType Directory -Force -Path $runtimePayloadRoot | Out-Null
if (([IO.Path]::GetFullPath($RuntimeZip)) -ne ([IO.Path]::GetFullPath($runtimeZipTarget))) {
    # This cache is shared by successive maintenance installs.  Always stage
    # the explicitly supplied payload; retaining an older valid ZIP here can
    # otherwise reject a newer build before extraction.
    Copy-Item -LiteralPath $RuntimeZip -Destination $runtimeZipTarget -Force
}
if (([IO.Path]::GetFullPath($RuntimePayloadManifest)) -ne ([IO.Path]::GetFullPath($runtimePayloadManifestTarget))) {
    Copy-Item -LiteralPath $RuntimePayloadManifest -Destination $runtimePayloadManifestTarget -Force
}
if (-not (Test-Path -LiteralPath $runtimeZipTarget -PathType Leaf)) { throw "Runtime ZIP staging is missing" }
$payload = Get-Content -LiteralPath $runtimePayloadManifestTarget -Raw -Encoding UTF8 | ConvertFrom-Json
if ([string]$payload.build_id -ne $BuildId) { throw "Staged runtime payload build id mismatch" }
Write-Diag ("RUNTIME_DESTINATION_EXISTS={0}" -f (Test-Path -LiteralPath $targetRuntime -PathType Container))
Write-DiagStagePass "RUNTIME_DESTINATION_CHECK"
Write-DiagStageStart "RUNTIME_COPY_OR_SKIP"
$script:TransactionStarted = $true
if (-not (Test-Path -LiteralPath $targetRuntime -PathType Container)) {
    Expand-RuntimeZipToStaging $runtimeZipTarget $installingRuntime $payload
    $null = Assert-Runtime $installingRuntime $BuildId
    Move-Item -LiteralPath $installingRuntime -Destination $targetRuntime
} elseif (Test-Path -LiteralPath $installingRuntime -PathType Container) {
    Remove-Item -LiteralPath $installingRuntime -Recurse -Force
    Write-Diag "RUNTIME_STAGING_CLEANUP=EXISTING_TARGET"
}
$null = Assert-Runtime $targetRuntime $BuildId
Write-DiagStagePass "RUNTIME_COPY_OR_SKIP"
Write-DiagState

Write-DiagStageStart "PREPARE_LAUNCHER_STAGING"
Write-DiagState
Recover-LauncherState
$null = Write-LauncherPredicateState "AFTER_RECOVER"
Write-DiagStagePass "PREPARE_LAUNCHER_STAGING"
Write-DiagStageStart "COPY_LAUNCHER_TO_INSTALLING"
Copy-Item -LiteralPath $sourceLauncher -Destination $launcherTemp -Force
Write-DiagStagePass "COPY_LAUNCHER_TO_INSTALLING"
Write-DiagStageStart "VALIDATE_STAGED_LAUNCHER"
if ((Get-Sha256Hex $launcherTemp) -ne (Get-Sha256Hex $sourceLauncher)) { throw "Launcher hash mismatch" }
Write-DiagStagePass "VALIDATE_STAGED_LAUNCHER"
Write-DiagStageStart "BACKUP_EXISTING_LAUNCHER"
if (Test-Path -LiteralPath $launcher -PathType Leaf) {
    Write-Diag "FINAL_PHYSICAL_EXISTS=True"
    Write-Diag "BACKUP_PHYSICAL_EXISTS=$((Test-Path -LiteralPath $launcherBackup -PathType Leaf))"
    Write-DiagStagePass "BACKUP_EXISTING_LAUNCHER"
    if (Test-IncomingLauncher $launcher) {
        Write-Diag "SAME_BUILD_LAUNCHER_MATCH=SKIP_REPLACEMENT"
        Write-Diag "SAME_BUILD_STAGING_PRESERVED=YES"
    } else {
        Write-DiagStageStart "REPLACE_LAUNCHER"
        Replace-LauncherWithRecovery
        Write-DiagStagePass "REPLACE_LAUNCHER"
    }
} else {
    Write-Diag "FINAL_PHYSICAL_EXISTS=False"
    Write-Diag "BACKUP_PHYSICAL_EXISTS=$((Test-Path -LiteralPath $launcherBackup -PathType Leaf))"
    Write-DiagStagePass "BACKUP_EXISTING_LAUNCHER"
    Write-DiagStageStart "REPLACE_LAUNCHER"
    Recover-StagingToFinal
    Write-DiagStagePass "REPLACE_LAUNCHER"
}
$null = Write-LauncherPredicateState "AFTER_LAUNCHER_REPLACE"
if (-not (Test-IncomingLauncher $launcher)) {
    Write-Diag "FINAL_INCOMING_INVALID_AFTER_REPLACE=ROLLBACK"
    Invoke-LauncherRollback
}
if (-not (Test-IncomingLauncher $launcher)) { throw "Final launcher is missing or invalid after replacement" }
Write-DiagStageStart "FINAL_VALIDATE"
if (-not (Test-IncomingLauncher $launcher)) { throw "Final launcher failed validation before cleanup" }
Write-DiagStagePass "FINAL_VALIDATE"
Ensure-LauncherRecoveryCopy
Write-DiagStageStart "PRESERVE_TRANSACTION_COPIES"
$null = Write-LauncherPredicateState "TRANSACTION_COPIES_PRESERVED"
Write-DiagStagePass "PRESERVE_TRANSACTION_COPIES"
Assert-BeforeSelfTestInvariant

Write-DiagStageStart "READ_CURRENT_JSON"
$old = $null
if (Test-Path -LiteralPath $currentPath -PathType Leaf) {
    try { $old = Get-Content -LiteralPath $currentPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $old = $null }
}
Write-DiagStagePass "READ_CURRENT_JSON"
Write-DiagStageStart "DETECT_CURRENT_BUILD"
$oldCurrent = if ($null -ne $old) { [string]$old.current_build_id } else { "" }
Write-Diag "CURRENT_BUILD_ID=$oldCurrent"
Write-DiagStagePass "DETECT_CURRENT_BUILD"
Write-DiagStageStart "DETECT_SAME_BUILD"
$sameBuild = $oldCurrent -eq $BuildId
Write-Diag "SAME_BUILD=$sameBuild"
$previous = if ($sameBuild) { [string]$old.previous_build_id } else { $oldCurrent }
Write-Diag "PREVIOUS_BUILD_ID=$previous"
Write-DiagStagePass "DETECT_SAME_BUILD"
$runtimeExe = Join-Path $targetRuntime $runtimeExeName
$selfTestExitCode = Invoke-Hidden $runtimeExe "--self-test"
Write-Diag "SELF_TEST_EXIT_CODE=$selfTestExitCode"
if ($selfTestExitCode -ne 0) { throw "Packaged runtime self-test failed" }
$null = Write-LauncherPredicateState "AFTER_SELF_TEST_INITIAL"
if (-not (Test-IncomingLauncher $launcher)) {
    Write-Diag "FINAL_INCOMING_INVALID_AFTER_SELF_TEST=RECOVER"
    if (Test-IncomingLauncher $launcherTemp) {
        Recover-StagingToFinal
    } elseif (Test-UsableLauncher $launcherBackup) {
        Restore-BackupToFinal
    } else {
        throw "No launcher recovery source after runtime self-test"
    }
}
Assert-InstallReadyInvariant "AFTER_SELF_TEST"
Write-DiagStagePass "FINAL_VALIDATE"

Write-DiagStageStart "WRITE_CURRENT_JSON"
$payload = @{
    app_version = $Version
    current_build_id = $BuildId
    previous_build_id = $previous
    last_known_good_build_id = $BuildId
    runtime_path = "runtime\$BuildId"
    updated_at = [DateTime]::UtcNow.ToString("o")
}
$script:CurrentWriteStarted = $true
$script:CurrentExistedBeforeWrite = Test-Path -LiteralPath $currentPath -PathType Leaf
if ($script:CurrentExistedBeforeWrite) {
    Copy-Item -LiteralPath $currentPath -Destination $currentRollback -Force
} elseif (Test-Path -LiteralPath $currentRollback -PathType Leaf) {
    Remove-Item -LiteralPath $currentRollback -Force
}
Write-JsonAtomic $payload
$null = Write-LauncherPredicateState "AFTER_WRITE_CURRENT"
Write-DiagStagePass "WRITE_CURRENT_JSON"
Write-DiagStageStart "PRESERVE_PREVIOUS_POINTER"
$verify = Get-Content -LiteralPath $currentPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ([string]$verify.current_build_id -ne $BuildId -or [string]$verify.previous_build_id -ne $previous -or [string]$verify.last_known_good_build_id -ne $BuildId) {
    throw "Installed current state verification failed"
}
$null = Write-LauncherPredicateState "AFTER_VERIFY_CURRENT"
if (-not (Test-IncomingLauncher $launcher)) {
    Write-Diag "FINAL_INCOMING_INVALID_AFTER_CURRENT_VERIFY=RECOVER"
    Recover-StagingToFinal
}
Assert-InstallReadyInvariant "AFTER_CURRENT_POINTER_VERIFY"
$script:TransactionCommitted = $true
Remove-LauncherArtifact $launcherTemp "FINAL_STAGING_CLEANUP"
if (Test-Path -LiteralPath $launcherBackup -PathType Leaf) { Remove-LauncherArtifact $launcherBackup "FINAL_BACKUP_CLEANUP" }
if (Test-Path -LiteralPath $currentRollback -PathType Leaf) { Remove-Item -LiteralPath $currentRollback -Force }
if (Test-Path -LiteralPath $currentBackup -PathType Leaf) { Remove-Item -LiteralPath $currentBackup -Force }
Write-DiagStagePass "PRESERVE_PREVIOUS_POINTER"
Write-DiagStagePass "WRITE_LKG"
Write-DiagStagePass "FINAL_VALIDATE"
Write-DiagState
Release-InstallMutex
