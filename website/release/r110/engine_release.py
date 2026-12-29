"""R110 idle-only engine migration on top of R108 or R109: tails open the analysis page, recent appearances filter at once.

No SQL writes, forced task stops or DB restores. Draw backfill happens after
start, by the website itself, through the normal validated save path.
"""
import argparse
from contextlib import closing, ExitStack
import importlib.util
from itertools import zip_longest
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import time
import uuid

HERE = Path(__file__).absolute().parent
sys.path.insert(0, str(HERE / 'payload'))
from webapp.independent_control import atomic, contained, contract, process_lock, read, runtime, sha, verify_source, website_pointer
from webapp.simulation_remote import RemoteSimulation, load_config
from webapp.update_guard import FENCE

spec = importlib.util.spec_from_file_location('audited_online_release', HERE / 'online_release.py')
online = importlib.util.module_from_spec(spec);spec.loader.exec_module(online)
require = online.require


def package():
    value=read(HERE/'release.json')
    files,identity=verify_source(HERE/'payload',value['source_manifest'])
    require(files==value['additions'] and contract(files)==value['execution_contract'],'Release source/contract mismatch')
    return value


def databases(data):
    return online.databases(data)


def running(db):
    return (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone()
            and db.execute("SELECT 1 FROM tasks WHERE state='running' LIMIT 1").fetchone())


def activity(data):
    busy=[]
    for path in databases(data):
        with closing(online.readonly(path)) as db:
            require(db.execute('PRAGMA quick_check').fetchone()[0]=='ok','Database integrity failed: '+str(path))
            if running(db): busy.append((path.relative_to(data).as_posix(), 'running'))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='web_task_runs'").fetchone():
                busy.extend((path.relative_to(data).as_posix(),row[0]) for row in db.execute('SELECT task_id FROM web_task_runs WHERE armed=1'))
    return busy


def wait_idle(data, seconds, *, sleeper=time.sleep, clock=time.monotonic):
    require(0<=seconds<=86400,'Invalid idle timeout')
    end=clock()+seconds
    while activity(data):
        require(clock()<end,'Running/armed tasks still active; no fence, shutdown or update performed')
        print('WAIT: existing simulations continue. Historical unresolved orders do not block.',flush=True)
        sleeper(min(15,max(0,end-clock())))


def fence_idle(data, release):
    """Hold every account writer lock while checking idle and fencing starts."""
    fence=data/FENCE
    require(not fence.exists(),'Existing maintenance fence needs inspection')
    with ExitStack() as stack:
        for path in databases(data):
            db=stack.enter_context(closing(sqlite3.connect(path,timeout=10)))
            db.execute('BEGIN IMMEDIATE')
            require(not running(db), 'Running task appeared during preflight')
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='web_task_runs'").fetchone():
                require(not db.execute('SELECT 1 FROM web_task_runs WHERE armed=1').fetchone(),'A task started during preflight; nothing stopped')
        # No UPDATE/INSERT/DELETE; all transactions are rolled back on close.
        with fence.open('x',encoding='utf-8') as stream:
            json.dump(dict(release=release['id'],manual_release_required=True),stream)


def idle_lock(root):
    config=runtime(root);data=Path(config['data_root'])
    stack=ExitStack()
    try:
        for name in ('independent-supervisor.lock','simulation-worker.lock','server.lock'):
            stack.enter_context(process_lock(data/name))
    except Exception:
        stack.close();raise
    return stack


def verify_rows(data, backup):
    index=read(backup/'snapshot.json')
    paths={p.relative_to(data).as_posix():p for p in databases(data)}
    require(set(paths)==set(index),'Database set changed while stopped')
    for name,path in paths.items():
        original=contained(backup,name)
        require(sha(original.read_bytes())==index[name]['sha256'],'Snapshot checksum mismatch')
        with closing(online.readonly(original)) as before,closing(online.readonly(path)) as after:
            require(after.execute('PRAGMA quick_check').fetchone()[0]=='ok','Live database integrity failed')
            schema='SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'
            require(before.execute(schema).fetchall()==after.execute(schema).fetchall(),'Database schema changed')
            for (table,) in before.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
                quoted='"'+table.replace('"','""')+'"'
                columns=before.execute('PRAGMA table_info('+quoted+')').fetchall()
                query='SELECT * FROM '+quoted+' ORDER BY '+','.join(str(i+1) for i in range(len(columns)))
                missing=object()
                require(all(a==b for a,b in zip_longest(before.execute(query),after.execute(query),fillvalue=missing)),
                    'Stopped-service rows changed: '+name+':'+table)
    print('EVERY DATABASE TABLE AND ROW VERIFIED UNCHANGED',flush=True)


def own_fence(data,release):
    require(read(data/FENCE).get('release')==release['id'],'Maintenance fence belongs to another release')


def upstream_preflight():
    # Fail before any fence/stop if the VPS cannot read and prove public draws.
    from webapp.public_draws import probe
    report=probe()
    print('PUBLIC DRAW SOURCES OK: '+json.dumps(report,ensure_ascii=False),flush=True)
    return report


def draw_report(root):
    """Read-only: latest saved draw and remaining gap, for the operator."""
    data=Path(runtime(root)['data_root'])
    with closing(online.readonly(data/'website.sqlite3')) as db:
        issues=[int(r[0]) for r in db.execute('SELECT nbr FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT 2000')]
        latest=db.execute('SELECT nbr,time,number FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT 1').fetchone()
        sources=dict(db.execute("SELECT source,count(*) FROM draw_evidence WHERE source IN ('pc28fa:kj','pc28fa:qh','kj28:kj') GROUP BY source").fetchall())
        conflicts=db.execute('SELECT count(*) FROM draw_conflicts').fetchone()[0]
    gaps=[(b+1,a-1) for a,b in zip(issues,issues[1:]) if a>b+1]
    missing=sum(last-first+1 for first,last in gaps)
    print('LATEST DRAW: '+(' '.join(map(str,latest)) if latest else 'none'),flush=True)
    print('MISSING IN RECENT 2000: '+str(missing)+('  first gaps: '+', '.join(f'{a}-{b}' for a,b in gaps[-3:]) if gaps else ''),flush=True)
    print('PUBLIC SOURCE EVIDENCE: '+json.dumps(sources)+'  CONFLICTS: '+str(conflicts),flush=True)
    return missing


INSTALLED = 10     # exit code of "installed"; update.ps1 stops there


def installed(root, release):
    """Website and engine both run this release and no update is half done. Reads only."""
    config=runtime(root)
    return (website_pointer(root)['manifest']==config['worker_manifest']==release['source_manifest']
            and not (Path(config['data_root'])/FENCE).exists())


INTERRUPTED = 11   # exit code of "interrupted"; update.ps1 restores the previous source first
UNRESOLVED = ('stopped', 'ready', 'rollback-ready', 'stopped-for-rollback')


def interrupted(root):
    """What an update that never finished left behind: (its release, its backup) or None. Reads only.

    The fence names the release. The backup is None when that update stopped before writing its
    journal: source pointers only change after the journal exists, so they are still the old ones.
    """
    fence=Path(runtime(root)['data_root'])/FENCE
    if not fence.exists():return None
    owner=dict(id=read(fence)['release'])
    found=[]
    for path in (root/'release-backups').glob('*/switch.json'):
        # An older journal belongs to an update before this fence.
        if path.stat().st_mtime+2<fence.stat().st_mtime:continue
        journal=read(path)
        if (journal['release'],journal['root'])==(owner['id'],str(root.resolve())) and journal['state'] in UNRESOLVED:found.append(path)
    require(len(found)<2,'More than one unfinished update; inspect release-backups')
    return owner,found[0].parent if found else None


def interrupted_restore(root, step):
    """Back to the source from before the unfinished update; update.ps1 starts the service between the steps."""
    found=interrupted(root)
    require(found is not None,'No unfinished update')
    owner,backup=found
    data=Path(runtime(root)['data_root'])
    if step=='stop':stop_all(root,data)
    elif step=='restore':
        if backup:return activate_stopped(root,owner,backup,rollback=True)
        with idle_lock(root):(root/'independent/shutdown.json').unlink(missing_ok=True)
    else:
        if backup:return finish(root,owner,backup)
        online.verify_web(root,website_pointer(root),timeout=120)
        config,_,_=started_worker(root)
        require(config['worker_manifest']==website_pointer(root)['manifest'],'Engine source identity mismatch')
        require(not activity(data),'Installer must never start or resume betting')
        (data/FENCE).unlink()
        print('PREVIOUS SOURCE RUNNING; LIVE DATA PRESERVED',flush=True)


def stop_all(root, data):
    """Graceful stop behind the fence, also when the supervisor or the engine has already exited."""
    require(not activity(data),'Executing tasks cannot be stopped for recovery')
    def ask():
        # Asked again until it is gone: an engine that is still starting cannot hear the first request.
        try:RemoteSimulation(load_config(data),1)._request('/shutdown-migration',{})
        except Exception:pass
    ask()
    atomic(root/'independent/shutdown.json',dict(requested=time.time()))
    end=time.monotonic()+120
    while True:
        try:
            with idle_lock(root):break
        except (OSError,ValueError):
            require(time.monotonic()<end,'Recovery shutdown not confirmed; no rollback')
            ask();time.sleep(.5)


def started_worker(root, timeout=120):
    """The engine answers a little later than the website after a start: wait for it."""
    end=time.monotonic()+timeout
    while True:
        try:return online.worker_identity(root)
        except Exception:
            if time.monotonic()>=end:raise
            time.sleep(.5)


def check_space(root, data):
    """Before anything stops: room for the database backup, the one a recovery takes, and the new source."""
    size=sum(p.stat().st_size for path in databases(data) for p in (path,Path(str(path)+'-wal')) if p.exists())
    source=sum(p.stat().st_size for p in (HERE/'payload').rglob('*') if p.is_file())
    free=shutil.disk_usage(root).free
    need=2*size+source+1024**3
    gb=lambda n:f'{n/1024**3:.2f} GB'
    print(f'磁盘空间：这次更新会新增约 {gb(size+source)}（数据库备份 {gb(size)}，程序 {gb(source)}），剩余 {gb(free)}',flush=True)
    require(free>=need,f'磁盘空间不够：至少要剩余 {gb(need)}，现在只有 {gb(free)}。网站没有停，没有做任何改动')


def prepare(root, release, backup, seconds):
    require(backup.resolve().is_relative_to((root/'release-backups').resolve()),'Backup outside installation')
    upstream_preflight()
    require(not backup.exists(),'Backup already exists; never overwrite recovery evidence')
    config,worker_files,identity=online.worker_identity(root)
    require(contract(worker_files) in release['supported_execution_contracts'],'Unsupported worker source; inspect before migration')
    before=website_pointer(root)
    website_files,_=verify_source(contained(root,before['source']),before['manifest'])
    require(contract(website_files)==contract(worker_files),'Website/worker execution mismatch')
    require(before['manifest'] in release['supported_website_manifests'],'Unsupported website source')
    online.verify_web(root,before)
    data=Path(config['data_root'])
    check_space(root,data)
    wait_idle(data,seconds)
    fence_idle(data,release)
    try:
        online.same_worker(root,identity)
        require(not activity(data),'A task became active; shutdown refused')
    except Exception:
        own_fence(data,release);(data/FENCE).unlink();raise
    # Both APIs and the supervisor recheck idle/fence. No kill or pause command.
    RemoteSimulation(load_config(data),1)._request('/shutdown-migration',{})
    atomic(root/'independent/shutdown.json',dict(requested=time.time()))
    end=time.monotonic()+120
    while True:
        try:
            with idle_lock(root):break
        except (OSError,ValueError):
            require(time.monotonic()<end,'Graceful shutdown not confirmed; fence retained, no source change')
            time.sleep(.5)
    with idle_lock(root):
        require(not activity(data),'Unexpected active task after shutdown')
        online.snapshot(data,backup/'databases')
        journal=dict(release=release['id'],root=str(root.resolve()),data=str(data.resolve()),
            before=before,runtime=read(root/'independent/runtime.json'),state='stopped',worker=identity)
        atomic(backup/'switch.json',journal)
        verify_rows(data,backup/'databases')
    print('IDLE ENGINE STOPPED AND BACKED UP: '+str(backup),flush=True)


def rollback_prepare(root, release, backup, seconds):
    """After a verified R110 install: idle-stop again so 'recover' can restore the previous source.

    Live databases are snapshotted again and never replaced; draws added after R110 stay.
    """
    journal,data=checkpoint(root,release,backup)
    require(journal['state']=='verified','Only a verified R110 install can be rolled back with this backup')
    current=website_pointer(root)
    require(current['manifest']==release['source_manifest'],'Installed website is not R110; refusing rollback')
    config,worker_files,identity=online.worker_identity(root)
    wait_idle(data,seconds)
    fence_idle(data,release)
    try:
        online.same_worker(root,identity)
        require(not activity(data),'A task became active; shutdown refused')
    except Exception:
        own_fence(data,release);(data/FENCE).unlink();raise
    RemoteSimulation(load_config(data),1)._request('/shutdown-migration',{})
    atomic(root/'independent/shutdown.json',dict(requested=time.time()))
    end=time.monotonic()+120
    while True:
        try:
            with idle_lock(root):break
        except (OSError,ValueError):
            require(time.monotonic()<end,'Graceful shutdown not confirmed; fence retained, no source change')
            time.sleep(.5)
    with idle_lock(root):
        require(not activity(data),'Unexpected active task after shutdown')
        journal.update(state='stopped-for-rollback',installed=current)
        atomic(backup/'switch.json',journal)
    print('IDLE ENGINE STOPPED FOR ROLLBACK: '+str(backup),flush=True)


def checkpoint(root, release, backup):
    journal=read(backup/'switch.json')
    require(journal['release']==release['id'] and journal['root']==str(root.resolve()),'Foreign migration journal')
    return journal,Path(journal['data'])


def activate_stopped(root, release, backup, *, rollback=False):
    journal,data=checkpoint(root,release,backup)
    own_fence(data,release)
    with idle_lock(root):
        require(not activity(data),'Armed tasks block engine switch')
        if rollback:
            # The website may have made legitimate runtime writes since launch.
            # Snapshot live data now; never restore the original database backup.
            snapshot=backup/('rollback-live-'+uuid.uuid4().hex)
            online.snapshot(data,snapshot)
            target=journal['before'];config=journal['runtime']
            verify_source(contained(root,target['source']),target['manifest'])
        else:
            snapshot=backup/'databases'
            verify_rows(data,snapshot)
            target=online.stage(root,release)
            config=dict(journal['runtime'],worker_source=target['source'],worker_manifest=target['manifest'])
        atomic(root/'independent/runtime.json',config)
        atomic(root/'independent/website.json',target)
        verify_rows(data,snapshot)
        journal.update(state='rollback-ready' if rollback else 'ready',target=target,checkpoint=str(snapshot))
        atomic(backup/'switch.json',journal)
        # This is only a stop request/status record; account/order data untouched.
        (root/'independent/shutdown.json').unlink(missing_ok=True)
    print('SOURCE POINTERS AND ALL ROWS VERIFIED; READY FOR EXPLICIT SERVICE START',flush=True)


def finish(root, release, backup):
    journal,data=checkpoint(root,release,backup)
    own_fence(data,release)
    target=journal['target']
    assets=release['http_assets'] if journal['state']!='rollback-ready' else None
    online.verify_web(root,target,assets=assets,timeout=120)
    config,files,identity=started_worker(root)
    require(config['worker_manifest']==target['manifest'],'Engine source identity mismatch')
    require(not activity(data),'Installer must never start or resume betting')
    # Prestart exact comparison already passed; runtime startup may create only
    # its own service metadata. Live databases are never replaced by a backup.
    (data/FENCE).unlink()
    journal['state']='rolled-back' if journal['state']=='rollback-ready' else 'verified'
    atomic(backup/'switch.json',journal)
    print('R110 UPDATE AND IDENTITY VERIFIED' if journal['state']=='verified' else 'SOURCE ROLLBACK VERIFIED; LIVE DATA PRESERVED',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['installed','interrupted','interrupted-stop','interrupted-restore','interrupted-verify','prepare','activate','verify','recover','stop-recovery','probe','report','rollback-prepare'])
    parser.add_argument('--root',required=True,type=Path)
    parser.add_argument('--backup',type=Path)
    parser.add_argument('--wait-seconds',default=86400,type=int)
    args=parser.parse_args();root=args.root.resolve()
    release=package()
    if args.action=='installed':sys.exit(INSTALLED if installed(root,release) else 0)
    if args.action=='interrupted':sys.exit(INTERRUPTED if interrupted(root) else 0)
    if args.action.startswith('interrupted-'):
        with process_lock(root/'.engine-release.lock'):interrupted_restore(root,args.action.split('-')[1])
        return
    if args.action=='probe':upstream_preflight();return
    if args.action=='report':draw_report(root);return
    require(args.backup is not None,'--backup required');backup=args.backup.resolve()
    with process_lock(root/'.engine-release.lock'):
        if args.action=='prepare':prepare(root,release,backup,args.wait_seconds)
        elif args.action=='activate':activate_stopped(root,release,backup)
        elif args.action=='recover':activate_stopped(root,release,backup,rollback=True)
        elif args.action=='verify':finish(root,release,backup)
        elif args.action=='rollback-prepare':rollback_prepare(root,release,backup,args.wait_seconds)
        else:
            journal,data=checkpoint(root,release,backup)
            own_fence(data,release)
            stop_all(root,data)


if __name__=='__main__':main()
