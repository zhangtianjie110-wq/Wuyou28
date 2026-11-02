param(
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [Parameter(Mandatory = $true)][string]$BuildId
)

$ErrorActionPreference = "Stop"
$productName = ([char]0x65E0).ToString() + ([char]0x5FE7).ToString() + "28"
$uninstallName = ([char]0x5378).ToString() + ([char]0x8F7D).ToString() + " " + $productName
$launcher = Join-Path $InstallRoot "Wuyou28Launcher.exe"
$uninstaller = Join-Path $InstallRoot "Uninstall.exe"
$icon = Join-Path $InstallRoot ("runtime\{0}\_internal\resources\wuyou28.ico" -f $BuildId)
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw "Launcher is missing: $launcher" }
if (-not (Test-Path -LiteralPath $uninstaller -PathType Leaf)) { throw "Uninstaller is missing: $uninstaller" }
if (-not (Test-Path -LiteralPath $icon -PathType Leaf)) { throw "Formal icon is missing: $icon" }

$shell = New-Object -ComObject WScript.Shell
$links = @(
    @{ Path = (Join-Path ([Environment]::GetFolderPath("Desktop")) ($productName + ".lnk")); Target = $launcher },
    @{ Path = (Join-Path ([Environment]::GetFolderPath("CommonPrograms")) ($productName + "\" + $productName + ".lnk")); Target = $launcher },
    @{ Path = (Join-Path ([Environment]::GetFolderPath("CommonPrograms")) ($productName + "\" + $uninstallName + ".lnk")); Target = $uninstaller }
)

foreach ($entry in $links) {
    $parent = Split-Path -Parent $entry.Path
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    $shortcut = $shell.CreateShortcut($entry.Path)
    $shortcut.TargetPath = $entry.Target
    $shortcut.WorkingDirectory = $InstallRoot
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Save()
    $verify = $shell.CreateShortcut($entry.Path)
    if ($verify.TargetPath -ne $entry.Target) { throw "Shortcut target mismatch: $($entry.Path)" }
    if ($verify.WorkingDirectory -ne $InstallRoot) { throw "Shortcut working directory mismatch: $($entry.Path)" }
    if ($verify.IconLocation -notlike "$icon,*") { throw "Shortcut icon mismatch: $($entry.Path)" }
}
