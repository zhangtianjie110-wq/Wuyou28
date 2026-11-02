try {
    # Keep this helper ASCII-only because Windows PowerShell 5.1 reads a
    # UTF-8 script without a BOM using the active ANSI code page.
    $programFilesRoots = @(
        ${env:ProgramW6432}
        [Environment]::GetFolderPath('ProgramFiles')
        ${env:ProgramFiles(x86)}
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique
    $installPath = $null
    foreach ($programFiles in $programFilesRoots) {
        foreach ($directory in (Get-ChildItem -LiteralPath $programFiles -Directory -Force)) {
            $candidate = Join-Path $directory.FullName 'wuyou28.exe'
            if (Test-Path -LiteralPath $candidate) {
                $installPath = $directory.FullName
                break
            }
        }
        if ($installPath) { break }
    }
    if (-not $installPath) { throw 'No install directory contains wuyou28.exe.' }
    $source = Join-Path $installPath 'wuyou28.exe'
    $name = [string]::Concat([char]0x65e0, [char]0x5fe7, '28.exe')
    $destination = Join-Path $installPath $name
    Copy-Item -LiteralPath $source -Destination $destination -Force -ErrorAction Stop
    $length = (Get-Item -LiteralPath $destination -ErrorAction Stop).Length
    if ($length -le 0) { throw 'Destination executable is empty.' }
    exit 0
} catch {
    try {
        $_.Exception.ToString() | Out-File -LiteralPath (Join-Path $env:TEMP 'wuyou28_rename_error.txt') -Encoding ASCII -Force
    } catch { }
    exit 1
}
