param([ValidateSet('Workspace','Runtime')][string]$Scope)
$ErrorActionPreference = 'Stop'
$taskRoot = 'C:\Users\Administrator\Documents\Codex\2026-09-23\history-data-sync-v066'
$taskOutput = Join-Path $taskRoot 'disk_cleanup_20261101'
$taskPlan = Get-Content -LiteralPath (Join-Path $taskOutput 'plan.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$taskInstall = 'C:\Program Files\无忧28'
$taskAllowed = @(
    'acceptance_closure_20261023', 'incremental_closure_20261023', 'audit_readonly_20261023',
    'condition_population_20261031_evidence', 'condition_behavior_20261031_evidence',
    'condition_retention_20261031_evidence', 'condition_refresh_perf_20261031_evidence',
    'sync_optimization_20261101'
)
$taskResults = [System.Collections.Generic.List[object]]::new()
$taskMutex = $null
$taskMutexHeld = $false
function Assert-NoReparse([string]$Candidate) {
    $taskCheck = Get-Item -LiteralPath $Candidate -Force
    while ($null -ne $taskCheck) {
        if ($taskCheck.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point rejected: $Candidate" }
        if ($taskCheck.PSIsContainer) { $taskCheck = $taskCheck.Parent }
        else { $taskCheck = $taskCheck.Directory }
        if ($null -eq $taskCheck) { break }
    }
}
try {
    if ($Scope -eq 'Runtime') {
        $taskMutex = [Threading.Mutex]::new($false, 'Global\Wuyou28InstallerTransaction')
        $taskMutexHeld = $taskMutex.WaitOne(0)
        if (-not $taskMutexHeld) { throw 'Installer transaction is active' }
        $taskEntries = @($taskPlan.runtime_dirs)
        $taskProtected = @($taskPlan.protected_builds)
        foreach ($taskPointer in @('current.json','current.json.bak')) {
            $taskState = Get-Content -LiteralPath (Join-Path $taskInstall $taskPointer) -Raw -Encoding UTF8 | ConvertFrom-Json
            $taskProtected += @($taskState.current_build_id, $taskState.previous_build_id, $taskState.last_known_good_build_id)
        }
        $taskProcessPaths = @(Get-CimInstance Win32_Process | Where-Object ExecutablePath | Select-Object -ExpandProperty ExecutablePath)
        foreach ($taskEntry in $taskEntries) {
            $taskPath = [IO.Path]::GetFullPath([string]$taskEntry.path)
            $taskParent = [IO.Path]::GetDirectoryName($taskPath)
            $taskName = [IO.Path]::GetFileName($taskPath)
            if ($taskParent -ne (Join-Path $taskInstall 'runtime') -or $taskName -notmatch '^[0-9A-F]{24}(\.installing)?$') { throw "Invalid runtime target: $taskPath" }
            if ($taskName -in $taskProtected) { throw "Protected build: $taskPath" }
            if (@($taskProcessPaths | Where-Object { $_.StartsWith($taskPath + '\', [StringComparison]::OrdinalIgnoreCase) }).Count) { throw "Runtime is in use: $taskPath" }
            if (Test-Path -LiteralPath $taskPath) {
                Assert-NoReparse $taskPath
                if (@(Get-ChildItem -LiteralPath $taskPath -Recurse -Force | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }).Count) { throw "Nested reparse point: $taskPath" }
            }
        }
    } else {
        $taskEntries = @($taskPlan.files)
        foreach ($taskEntry in $taskEntries) {
            $taskPath = [IO.Path]::GetFullPath([string]$taskEntry.path)
            $taskValid = $false
            foreach ($taskName in $taskAllowed) {
                $taskBoundary = [IO.Path]::GetFullPath((Join-Path $taskRoot $taskName)) + '\'
                if ($taskPath.StartsWith($taskBoundary, [StringComparison]::OrdinalIgnoreCase)) { $taskValid = $true; break }
            }
            if (-not $taskValid -or [IO.Path]::GetExtension($taskPath) -notin @('.db','.sqlite3')) { throw "Invalid workspace target: $taskPath" }
            if (Test-Path -LiteralPath $taskPath) {
                Assert-NoReparse $taskPath
                $taskFile = Get-Item -LiteralPath $taskPath -Force
                if ($taskFile.PSIsContainer -or $taskFile.Length -ne [long]$taskEntry.bytes) { throw "File changed since inventory: $taskPath" }
                foreach ($taskSuffix in @('-wal','-shm','-journal')) {
                    if ((Test-Path -LiteralPath ($taskPath + $taskSuffix)) -and (Get-Item -LiteralPath ($taskPath + $taskSuffix)).Length -gt 0) { throw "Active database sidecar: $taskPath" }
                }
                $taskProbe = [IO.File]::Open($taskPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
                $taskProbe.Dispose()
            }
        }
    }
    # Every absolute target has now been checked against its exact boundary.
    foreach ($taskEntry in $taskEntries) {
        $taskPath = [IO.Path]::GetFullPath([string]$taskEntry.path)
        try {
            if (Test-Path -LiteralPath $taskPath) {
                if ($Scope -eq 'Runtime') { Remove-Item -LiteralPath $taskPath -Recurse -Force }
                else { Remove-Item -LiteralPath $taskPath -Force }
            }
            $taskResults.Add([pscustomobject]@{path=$taskPath; bytes=$taskEntry.bytes; status='removed'})
        } catch {
            $taskResults.Add([pscustomobject]@{path=$taskPath; bytes=$taskEntry.bytes; status='failed'; error=$_.Exception.Message})
        }
    }
} catch {
    $taskResults.Add([pscustomobject]@{status='preflight_failed';error=$_.Exception.Message})
} finally {
    if ($taskMutexHeld) { $taskMutex.ReleaseMutex() }
    if ($null -ne $taskMutex) { $taskMutex.Dispose() }
    $taskResults | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $taskOutput ($Scope + '_result.json')) -Encoding UTF8
}
$taskResults | Group-Object status | Select-Object Name,Count | ConvertTo-Json -Compress
if (@($taskResults | Where-Object { $_.status -ne 'removed' }).Count) { exit 1 }
