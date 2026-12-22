# R109 装好以后清理服务器上的旧更新包、旧备份、旧版本程序。
#   cleanup.ps1           只看清单，不删任何东西；清单存到 C:\Wuyou28Web\cleanup-plan.txt
#   cleanup.ps1 -Delete   删除清单里的东西（先重新检查一遍）
param([switch]$Delete)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = 'C:\Wuyou28Web'
$site = 'https://wuyoujnd28.com'
$plan = Join-Path $root 'cleanup-plan.txt'
$env:PYTHONUTF8 = '1'

function Read-Json($path) { [IO.File]::ReadAllText($path) | ConvertFrom-Json }
function Get-Size($path) {
    if (Test-Path -LiteralPath $path -PathType Leaf) { return (Get-Item -LiteralPath $path -Force).Length }
    $sum = 0L
    foreach ($file in (Get-ChildItem -LiteralPath $path -Recurse -Force -File -ErrorAction SilentlyContinue)) { $sum += $file.Length }
    $sum
}
function Show($title, $rows) {
    Write-Host ''; Write-Host $title -ForegroundColor Cyan
    if (-not $rows) { Write-Host '  （没有）'; return }
    foreach ($row in $rows) { Write-Host ('  {0,9:N1} MB  {1}  {2}' -f ($row.Size / 1MB), $row.Path, $row.Note) }
    Write-Host ('  {0,9:N1} MB  合计' -f (($rows | Measure-Object Size -Sum).Sum / 1MB))
}
function New-Row($path, $note) { [pscustomobject]@{ Path = $path; Size = (Get-Size $path); Note = $note } }
function Get-Health($base) { try { Invoke-RestMethod ($base + '/healthz') -TimeoutSec 15 } catch { $null } }
function Get-Entries($folder) { @(Get-ChildItem -LiteralPath (Join-Path $root $folder) -Force -ErrorAction SilentlyContinue) }

# 1. 现在必须是装好的 R109，网站正常，没有做到一半的更新
$runtime = Read-Json (Join-Path $root 'independent/runtime.json')
$website = Read-Json (Join-Path $root 'independent/website.json')
$data = $runtime.data_root
if ((Test-Path -LiteralPath (Join-Path $data '.release-maintenance.json')) -or (Test-Path -LiteralPath (Join-Path $root 'independent/shutdown.json'))) { throw '有一次更新没做完，现在不能清理。没有删除任何东西。' }
if ($website.manifest -ne $runtime.worker_manifest) { throw '网站和后台的版本不一致，现在不能清理。没有删除任何东西。' }
$local = Get-Health ('http://127.0.0.1:' + $runtime.web_port)
if (-not $local -or $local.source_manifest -ne $website.manifest) { throw '网站没有正常运行，现在不能清理。没有删除任何东西。' }
$public = Get-Health $site
if (-not $public -or -not $public.ok) { throw "$site 打不开，现在不能清理。没有删除任何东西。" }

# 2. 要留下的：R109 那次更新的备份、它要退回的旧程序、它的更新包
$backup = $null
foreach ($entry in (Get-Entries 'release-backups' | Where-Object { $_.PSIsContainer -and $_.Name -like 'web-r109-*' } | Sort-Object Name -Descending)) {
    $file = Join-Path $entry.FullName 'switch.json'
    if (-not (Test-Path -LiteralPath $file) -or -not (Test-Path -LiteralPath (Join-Path $entry.FullName 'databases/snapshot.json'))) { continue }
    $journal = Read-Json $file
    if ($journal.state -eq 'verified' -and $journal.target.manifest -eq $website.manifest) { $backup = $entry; break }
}
if (-not $backup) { throw '现在运行的不是装好的 R109，或者找不到它的备份。先装好 R109 再清理。没有删除任何东西。' }
$package = $null
foreach ($entry in (Get-Entries 'release-packages' | Where-Object { $_.PSIsContainer -and $_.Name -like 'r109*' } | Sort-Object LastWriteTime -Descending)) {
    $file = Join-Path $entry.FullName 'release.json'
    if ((Test-Path -LiteralPath $file) -and (Test-Path -LiteralPath (Join-Path $entry.FullName 'rollback.ps1')) -and (Read-Json $file).source_manifest -eq $website.manifest) { $package = $entry; break }
}
if (-not $package) { throw '找不到装 R109 用的更新包，退回时要用它。没有删除任何东西。' }
$inUse = @($website.source, $runtime.worker_source, $journal.before.source, $journal.runtime.worker_source, $journal.target.source) |
    ForEach-Object { $parts = $_ -split '[\\/]'; if ($parts.Count -ne 3 -or $parts[0] -ne 'versions' -or $parts[1] -notmatch '^[0-9a-f]{64}$') { throw "程序位置和预期不一样：$_ 。没有删除任何东西。" }; $parts[1] } | Sort-Object -Unique
foreach ($name in $inUse) { if (-not (Test-Path -LiteralPath (Join-Path $root "versions/$name/source") -PathType Container)) { throw "正在用的程序不见了：$name 。没有删除任何东西。" } }

# 3. 要删的：只看这三个文件夹的第一层
$remove = @(); $keep = @(); $unknown = @()
foreach ($entry in (Get-Entries 'release-packages')) {
    if ($entry.FullName -eq $package.FullName) { $keep += New-Row $entry.FullName '退回 R109 以前要用' }
    elseif ($entry.PSIsContainer -or $entry.Extension -eq '.zip') { $remove += New-Row $entry.FullName '旧更新包' }
    else { $unknown += New-Row $entry.FullName '不认识，不删' }
}
foreach ($entry in (Get-Entries 'release-backups')) {
    if ($entry.FullName -eq $backup.FullName) { $keep += New-Row $entry.FullName 'R109 更新前的备份' }
    elseif ($entry.PSIsContainer) { $remove += New-Row $entry.FullName '旧更新备份（含当时的数据库）' }
    else { $unknown += New-Row $entry.FullName '不认识，不删' }
}
foreach ($entry in (Get-Entries 'versions')) {
    if ($inUse -contains $entry.Name) { $keep += New-Row $entry.FullName $(if ($website.source -like "*$($entry.Name)*") { '正在用的程序' } else { '退回时要用的旧程序' }) }
    elseif ($entry.PSIsContainer -and $entry.Name -match '^[0-9a-f]{64}$') { $remove += New-Row $entry.FullName '旧版本程序' }
    else { $unknown += New-Row $entry.FullName '不认识，不删' }
}
$free = (Get-Item -LiteralPath $root).PSDrive.Free

if (-not $Delete) {
    Show '会删除' $remove
    Show '保留' $keep
    if ($unknown) { Show '不认识的，不删' $unknown }
    Show '其他，一律不动' @(Get-ChildItem -LiteralPath $root -Force | Where-Object { $_.Name -notin 'release-packages', 'release-backups', 'versions', 'cleanup-plan.txt' } | ForEach-Object { New-Row $_.FullName '' })
    Show '数据目录，一律不动' @(Get-ChildItem -LiteralPath $data -Force | ForEach-Object { New-Row $_.FullName '' })
    Write-Host ''; Write-Host '旧统计数据（这次不删，只看大小）' -ForegroundColor Cyan
    @'
import re, sqlite3, sys
from pathlib import Path
root = Path(sys.argv[1])
files = sorted(root.glob('condition-history-stats-*.json'))
print('  %9.1f MB  condition-history-stats-*.json (%d)' % (sum(f.stat().st_size for f in files) / 2**20, len(files)))
OLD = re.compile(r'^(combination_history|occurrence_)')
paths = [root / 'website.sqlite3', *sorted((root / 'users').glob('*/website.sqlite3'))]
total = 0
for path in paths:
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
        if not OLD.match(name): continue
        quoted = '"' + name.replace('"', '""') + '"'
        columns = [c[1].replace('"', '""') for c in db.execute('PRAGMA table_info(' + quoted + ')')]
        # Content only: free pages and indexes come on top.
        rows, size = db.execute('SELECT count(*), coalesce(sum(' + '+'.join('coalesce(length(CAST("%s" AS BLOB)),0)' % c for c in columns) + '),0) FROM ' + quoted).fetchone()
        total += size
        print('  %9.1f MB  %s : %s (%d)' % (size / 2**20, path.relative_to(root).as_posix(), name, rows))
    db.close()
print('  %9.1f MB  total in databases' % (total / 2**20))
'@ | & (Join-Path $root '.venv-web/Scripts/python.exe') - $data
    if ($LASTEXITCODE -ne 0) { Write-Warning '旧统计数据的大小没有算出来，不影响清理。' }
    [IO.File]::WriteAllLines($plan, [string[]]@($remove | ForEach-Object { $_.Path }))
    Write-Host ''
    Write-Host ('只列了清单，没有删除任何东西。删除后大约多出 {0:N2} GB，现在剩余 {1:N2} GB。' -f ((($remove | Measure-Object Size -Sum).Sum) / 1GB), ($free / 1GB)) -ForegroundColor Green
    return
}

# 4. 删除：只删清单里有、而且刚才重新检查后仍然该删的
if (-not (Test-Path -LiteralPath $plan)) { throw '先运行看清单的命令。没有删除任何东西。' }
$listed = [IO.File]::ReadAllLines($plan)
$todo = @($remove | Where-Object { $listed -contains $_.Path })
if (-not $todo) { Write-Host '清单里没有要删的东西。' -ForegroundColor Green; return }
try { $lock = [IO.File]::Open((Join-Path $root '.release-update.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
catch { throw '有更新窗口开着，等它做完再清理。没有删除任何东西。' }
$failed = 0
try {
    foreach ($row in $todo) {
        # 文件夹里有指向别处的链接就跳过，免得删到外面去
        $links = @(@(Get-Item -LiteralPath $row.Path -Force) + @(Get-ChildItem -LiteralPath $row.Path -Recurse -Force) | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint })
        if ($links) { Write-Warning ('里面有链接，跳过：' + $row.Path); $failed++; continue }
        try { Remove-Item -LiteralPath $row.Path -Recurse -Force; Write-Host ('已删除 ' + $row.Path) }
        catch { Write-Warning ('没删掉：' + $row.Path + '  ' + $_.Exception.Message); $failed++ }
    }
} finally { $lock.Dispose() }
$after = Get-Health ('http://127.0.0.1:' + $runtime.web_port)
$now = (Get-Item -LiteralPath $root).PSDrive.Free
Write-Host ('剩余空间：{0:N2} GB → {1:N2} GB' -f ($free / 1GB), ($now / 1GB))
if (-not $after -or $after.source_manifest -ne $website.manifest) { throw '清理后网站没有响应，请把上面的内容全部发回来。' }
if ($failed) { Write-Warning "有 $failed 项没删，网站正常。请把上面的内容发回来。" }
else { Write-Host '清理完成，网站正常。R109 更新前的备份还留着。' -ForegroundColor Green }
