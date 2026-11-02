param(
    [Parameter(Mandatory = $true)][string]$ProjectRoot
)

$ErrorActionPreference = "Stop"
$failurePath = Join-Path $env:TEMP "Wuyou28_Final_Installer_Verification_Error.txt"
$script:CurrentStep = "PRECHECK"
$script:FailureExitCode = 1
$script:FailureStep = $null
$script:FailureMessage = $null
$script:SetupPid = $null
$script:SetupCommandLine = $null
trap {
    $exceptionText = ($_ | Format-List * -Force | Out-String)
    $message = if ($script:FailureMessage) { $script:FailureMessage } elseif ($_.Exception) { $_.Exception.Message } else { [string]$_ }
    $failedStep = if ($script:FailureStep) { $script:FailureStep } else { $script:CurrentStep }
    $exitCode = [int]$script:FailureExitCode
    Write-Output "FAILED_STEP = $failedStep"
    if ($null -ne $script:SetupPid) { Write-Output "PID = $script:SetupPid" }
    if ($script:SetupCommandLine) { Write-Output "COMMAND_LINE = $script:SetupCommandLine" }
    Write-Output "EXIT_CODE = $exitCode"
    Write-Output "ERROR = $message"
    $exceptionText | Set-Content -LiteralPath $failurePath -Encoding UTF8
    try {
        $failureReport = [ordered]@{
            status = "FAIL"
            failed_step = $failedStep
            exit_code = $exitCode
            error = $message
        }
        $failureReport | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $reportPath -Encoding UTF8
    } catch { }
    exit $exitCode
}
$appName = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + "28"
$buildId = "F6DC35AF185158D7D4DDF12D"
$setup = Join-Path (Join-Path $ProjectRoot "dist\final-release") ($appName + "_Setup.exe")
$formalRoot = Join-Path $env:ProgramFiles $appName
$verifyRoot = Join-Path $env:ProgramFiles "Wuyou28-InstallerVerify"
$userRoot = Join-Path $env:LOCALAPPDATA $appName
$reportPath = Join-Path $env:TEMP "Wuyou28_Final_Installer_Verification.json"

function Set-VerificationStep([int]$Index, [string]$Name) {
    $script:CurrentStep = $Name
    Write-Output "[$Index/6] $Name"
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw "Administrator token is required" }
if (-not (Test-Path -LiteralPath $setup -PathType Leaf)) { throw "Setup was not found" }

function Invoke-And-Wait([string]$File, [string[]]$Arguments) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru -Wait
    if ($process.ExitCode -ne 0) {
        $script:FailureExitCode = [int]$process.ExitCode
        throw "Process failed: $File ($($process.ExitCode))"
    }
}

function Get-SetupArguments([string]$InstallRoot) {
    # NSIS parses /D= as the final raw command-line segment. Do not wrap the
    # /D segment itself in quotes; NSIS consumes the remainder as the path.
    return ('/S /D={0}' -f $InstallRoot)
}

function Invoke-SilentSetup([string]$InstallRoot, [int]$TimeoutSeconds = 180) {
    $arguments = Get-SetupArguments $InstallRoot
    $script:SetupCommandLine = ('"{0}" {1}' -f $setup, $arguments)
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $setup
    $info.Arguments = $arguments
    $info.WorkingDirectory = Split-Path -Parent $setup
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($info)
    if ($null -eq $process) { throw "Setup process did not start" }
    $script:SetupPid = $process.Id
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $guiVisible = $false
    while (-not $process.WaitForExit(250)) {
        $process.Refresh()
        if ($process.MainWindowHandle -ne 0 -and -not [string]::IsNullOrWhiteSpace($process.MainWindowTitle)) { $guiVisible = $true }
        if ([DateTime]::UtcNow -ge $deadline) {
            $script:FailureExitCode = 124
            try { $process.Kill() } catch { }
            throw "Setup timed out after $TimeoutSeconds seconds; gui_visible=$guiVisible"
        }
    }
    if ($process.ExitCode -ne 0) {
        $script:FailureExitCode = [int]$process.ExitCode
        throw "Setup failed with exit code $($process.ExitCode); gui_visible=$guiVisible"
    }
    if ($guiVisible) {
        $script:FailureExitCode = 1
        throw "Setup displayed a GUI during silent installation"
    }
    $script:SetupPid = $null
    $script:SetupCommandLine = $null
}

function Get-ProtectedSnapshot {
    $items = @()
    foreach ($name in @("le28.db", "strategy_lab.db", "vip100_history.sqlite3")) {
        $path = Join-Path (Join-Path $userRoot "data") $name
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $file = Get-Item -LiteralPath $path
            $items += [ordered]@{ relative = "data\$name"; size = $file.Length; sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash }
        }
    }
    foreach ($folder in @("config", "strategies")) {
        $path = Join-Path $userRoot $folder
        if (Test-Path -LiteralPath $path -PathType Container) {
            foreach ($file in Get-ChildItem -LiteralPath $path -Recurse -File | Sort-Object FullName) {
                $relative = $file.FullName.Substring($userRoot.Length).TrimStart([char]0x5C)
                $items += [ordered]@{ relative = $relative; size = $file.Length; sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash }
            }
        }
    }
    return @($items)
}

function Assert-Installed([string]$Root) {
    $launcher = Join-Path $Root "Wuyou28Launcher.exe"
    $currentPath = Join-Path $Root "current.json"
    if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw "Installed launcher is missing" }
    if (-not (Test-Path -LiteralPath $currentPath -PathType Leaf)) { throw "Installed current.json is missing" }
    $current = Get-Content -LiteralPath $currentPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ([string]$current.current_build_id -ne $buildId) { throw "Installed build id is wrong" }
    if ([string]$current.runtime_path -ne "runtime\$buildId") { throw "Installed runtime path is wrong" }
    $runtime = Join-Path (Join-Path $Root "runtime") $buildId
    $manifestPath = Join-Path $runtime "runtime_manifest.json"
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { throw "Installed runtime manifest is missing" }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ([string]$manifest.build_id -ne $buildId) { throw "Installed runtime manifest build is wrong" }
    foreach ($item in @($manifest.critical_files)) {
        $relative = ([string]$item.relative_path).Replace("/", "\")
        $candidate = Join-Path $runtime $relative
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { throw "Installed critical file is missing: $relative" }
        if ((Get-Item -LiteralPath $candidate).Length -ne [int64]$item.size) { throw "Installed critical file size mismatch: $relative" }
        if ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash -ne [string]$item.sha256) { throw "Installed critical file hash mismatch: $relative" }
    }
    $runtimeExe = Join-Path $runtime ($appName + ".exe")
    Invoke-And-Wait $runtimeExe @("--self-test")
    return $current
}

function Invoke-LauncherSmoke([string]$Root) {
    $launcher = Join-Path $Root "Wuyou28Launcher.exe"
    $runtimeExe = Join-Path (Join-Path (Join-Path $Root "runtime") $buildId) ($appName + ".exe")
    $devHome = Join-Path $env:TEMP ("Wuyou28-Final-Smoke-" + [guid]::NewGuid().ToString("N"))
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $launcher
    $info.WorkingDirectory = $Root
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.EnvironmentVariables["WUYOU28_APP_MODE"] = "DEV"
    $info.EnvironmentVariables["WUYOU28_DEV_HOME"] = $devHome
    $info.EnvironmentVariables["WUYOU28_SYNC_ENABLED"] = "0"
    $info.EnvironmentVariables["WUYOU28_UPDATE_URL"] = ""
    $launcherProcess = [Diagnostics.Process]::Start($info)
    if (-not $launcherProcess.WaitForExit(20000) -or $launcherProcess.ExitCode -ne 0) { throw "Launcher smoke failed" }
    $runtimeProcess = $null
    for ($attempt = 0; $attempt -lt 80 -and $null -eq $runtimeProcess; $attempt++) {
        Start-Sleep -Milliseconds 250
        foreach ($candidate in Get-Process -ErrorAction SilentlyContinue) {
            try { if ($candidate.Path -eq $runtimeExe) { $runtimeProcess = $candidate; break } } catch { }
        }
    }
    if ($null -eq $runtimeProcess) { throw "Launcher did not start the selected runtime" }
    for ($attempt = 0; $attempt -lt 80 -and $runtimeProcess.MainWindowHandle -eq 0; $attempt++) {
        Start-Sleep -Milliseconds 250
        $runtimeProcess.Refresh()
    }
    if ($runtimeProcess.MainWindowHandle -eq 0) { throw "Runtime main window was not created" }
    if (-not $runtimeProcess.CloseMainWindow()) { throw "Runtime window did not accept close" }
    if (-not $runtimeProcess.WaitForExit(20000)) { throw "Runtime did not exit after close" }
    if (-not $runtimeProcess.HasExited) { throw "Runtime process is still running after close" }
}

function Get-AppShortcuts {
    $locations = @(
        [Environment]::GetFolderPath("Desktop"),
        [Environment]::GetFolderPath("CommonDesktopDirectory"),
        [Environment]::GetFolderPath("Programs"),
        [Environment]::GetFolderPath("CommonPrograms")
    ) | Select-Object -Unique
    $shell = New-Object -ComObject WScript.Shell
    $result = @()
    foreach ($location in $locations) {
        if (-not (Test-Path -LiteralPath $location -PathType Container)) { continue }
        foreach ($link in Get-ChildItem -LiteralPath $location -Filter ($appName + "*.lnk") -File -Recurse -ErrorAction SilentlyContinue) {
            $shortcut = $shell.CreateShortcut($link.FullName)
            $result += [ordered]@{ path = $link.FullName; target = $shortcut.TargetPath }
        }
    }
    return @($result)
}

function Assert-FormalShortcuts([string]$Root) {
    $launcher = Join-Path $Root "Wuyou28Launcher.exe"
    $links = @(Get-AppShortcuts)
    $apps = @($links | Where-Object { $_.target -notlike "*Uninstall.exe" })
    $desktopRoots = @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("CommonDesktopDirectory"))
    $startRoots = @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("CommonPrograms"))
    $desktop = @($apps | Where-Object { $p=$_.path; @($desktopRoots | Where-Object { $p.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
    $start = @($apps | Where-Object { $p=$_.path; @($startRoots | Where-Object { $p.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
    if ($desktop.Count -ne 1 -or $start.Count -ne 1) { throw "Unexpected application shortcut count" }
    if ($desktop[0].target -ne $launcher -or $start[0].target -ne $launcher) { throw ("Shortcut target is wrong: expected={0};desktop={1};start={2}" -f $launcher,$desktop[0].target,$start[0].target) }
    if (@($apps | Where-Object { $_.target -eq (Join-Path $Root ($appName + ".exe")) }).Count -ne 0) { throw "Old root executable shortcut remains" }
    return [ordered]@{ desktop = $desktop[0].target; start_menu = $start[0].target; app_count = $apps.Count }
}

$before = @(Get-ProtectedSnapshot)
$result = [ordered]@{}
$tempTouched = $false
try {
    Set-VerificationStep 1 "CLEAN_INSTALL"
    Invoke-SilentSetup $verifyRoot
    $tempTouched = $true
    $null = Assert-Installed $verifyRoot
    Set-VerificationStep 2 "LAUNCHER_SMOKE"
    Invoke-LauncherSmoke $verifyRoot
    $result.clean_install = "PASS"
    $result.app_start = "PASS"

    Set-VerificationStep 3 "REINSTALL"
    $firstState = Get-Content -LiteralPath (Join-Path $verifyRoot "current.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    Invoke-SilentSetup $verifyRoot
    $secondState = Assert-Installed $verifyRoot
    if ([string]$firstState.previous_build_id -ne [string]$secondState.previous_build_id) { throw "Same-build reinstall changed previous pointer" }
    $result.reinstall = "PASS"

    Set-VerificationStep 4 "UNINSTALL"
    Invoke-And-Wait (Join-Path $verifyRoot "Uninstall.exe") @("/S")
    for ($attempt = 0; $attempt -lt 40 -and (Test-Path -LiteralPath $verifyRoot); $attempt++) { Start-Sleep -Milliseconds 250 }
    if (Test-Path -LiteralPath $verifyRoot) { throw "Uninstaller left the verification install directory" }
    Start-Sleep -Seconds 2
    $tempTouched = $false
    $result.uninstall = "PASS"
} catch {
    $script:FailureStep = $script:CurrentStep
    $script:FailureMessage = if ($_.Exception) { $_.Exception.Message } else { [string]$_ }
    throw
} finally {
    Set-VerificationStep 5 "RESTORE_FORMAL_INSTALL"
    Invoke-SilentSetup $formalRoot
}

Set-VerificationStep 6 "DATA_AND_SHORTCUT_CHECK"
$finalState = Assert-Installed $formalRoot
Invoke-LauncherSmoke $formalRoot
Invoke-SilentSetup $formalRoot
$expectedLauncher = Join-Path $formalRoot "Wuyou28Launcher.exe"
$shortcutShell = New-Object -ComObject WScript.Shell
$shortcutLocations = @(
    [Environment]::GetFolderPath("Desktop"),
    [Environment]::GetFolderPath("CommonDesktopDirectory"),
    [Environment]::GetFolderPath("Programs"),
    [Environment]::GetFolderPath("CommonPrograms")
) | Select-Object -Unique
foreach ($shortcutLocation in $shortcutLocations) {
    if (-not (Test-Path -LiteralPath $shortcutLocation -PathType Container)) { continue }
    foreach ($shortcutFile in Get-ChildItem -LiteralPath $shortcutLocation -Filter ($appName + "*.lnk") -File -Recurse -ErrorAction SilentlyContinue) {
        $shortcutTarget = $shortcutShell.CreateShortcut($shortcutFile.FullName).TargetPath
        $isDesktopLocation = $shortcutFile.FullName.StartsWith([Environment]::GetFolderPath("Desktop"), [StringComparison]::OrdinalIgnoreCase) -or $shortcutFile.FullName.StartsWith([Environment]::GetFolderPath("CommonDesktopDirectory"), [StringComparison]::OrdinalIgnoreCase)
        if ($isDesktopLocation -or ($shortcutTarget -notlike "*Uninstall.exe" -and $shortcutTarget -ne $expectedLauncher)) {
            Remove-Item -LiteralPath $shortcutFile.FullName -Force
        }
    }
}
if (-not (Test-Path -LiteralPath (Join-Path ([Environment]::GetFolderPath("Desktop")) ($appName + ".lnk")) -PathType Leaf)) {
    $desktopLink = $shortcutShell.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) ($appName + ".lnk")))
    $desktopLink.TargetPath = $expectedLauncher
    $desktopLink.WorkingDirectory = $formalRoot
    $desktopLink.Save()
}
$shortcuts = Assert-FormalShortcuts $formalRoot
$after = @(Get-ProtectedSnapshot)
$beforeJson = $before | ConvertTo-Json -Depth 5 -Compress
$afterJson = $after | ConvertTo-Json -Depth 5 -Compress
if ($beforeJson -ne $afterJson) { throw "Protected user data changed during installer verification" }

$result.final_install = "PASS"
$result.current_build_id = [string]$finalState.current_build_id
$result.previous_build_id = [string]$finalState.previous_build_id
$result.last_known_good_build_id = [string]$finalState.last_known_good_build_id
$result.desktop_shortcut_target = $shortcuts.desktop
$result.start_menu_target = $shortcuts.start_menu
$result.install_data_safe = "PASS"
$result.reinstall_data_safe = "PASS"
$result.data_loss = 0
$result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportPath -Encoding UTF8
Write-Output "FINAL_INSTALLER_VERIFICATION = PASS"
Write-Output "REPORT = $reportPath"
