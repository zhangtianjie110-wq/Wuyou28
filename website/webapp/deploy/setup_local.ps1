param([string]$PythonExe = 'python', [switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$pythonPath = Join-Path $projectRoot '.venv-web/Scripts/python.exe'
Push-Location $projectRoot
try {
    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        & $PythonExe -m venv (Join-Path $projectRoot '.venv-web')
        if ($LASTEXITCODE -ne 0) { throw 'Unable to create the web runtime.' }
    }
    & $pythonPath -m pip install -r (Join-Path $projectRoot 'webapp/requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Unable to install the web dependencies.' }
    & $pythonPath -m webapp --ensure-admin
    if ($LASTEXITCODE -ne 0) { throw 'Unable to initialize website login.' }
    if (-not $NoShortcut) {
        $shell = New-Object -ComObject WScript.Shell
        $title = ([char]0x65E0).ToString()+([char]0x5FE7).ToString()+'28'+([char]0x7F51).ToString()+([char]0x7AD9).ToString()+'.lnk'
        $shortcut = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) $title))
        $shortcut.TargetPath = Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
        $shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+(Join-Path $PSScriptRoot 'start_local.ps1')+'"'
        $shortcut.WorkingDirectory = $projectRoot
        $shortcut.IconLocation = (Join-Path $env:SystemRoot 'System32/shell32.dll')+',220'
        $shortcut.Description = 'Wuyou28 personal website'
        $shortcut.Save()
        if (-not (Test-Path -LiteralPath (Join-Path ([Environment]::GetFolderPath('Desktop')) $title) -PathType Leaf)) {
            throw 'The desktop shortcut was not saved. Run start_local.ps1 directly.'
        }
    }
    Write-Output 'Setup complete. Use the desktop website shortcut to start.'
} finally { Pop-Location }
