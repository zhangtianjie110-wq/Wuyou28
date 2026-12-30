"""Online website update: readonly SQLite snapshots and source-pointer rollback.

No SQL mutations, maintenance fence, process kill, task-state gate or worker
restart. Engine updates are deliberately outside this protocol.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/'payload'))
from webapp.independent_control import (MANIFEST, atomic, contained, contract,
    process_lock, read, runtime, sha, verify_source, website_pointer)
from webapp.simulation_remote import RemoteSimulation, load_config


def require(value,message):
    if not value: raise RuntimeError(message)


def release():
    value=read(HERE/'release.json')
    require(value['online_protocol']==1,'Unsupported release protocol')
    files,identity=verify_source(HERE/'payload',value['source_manifest'])
    require(files==value['additions'],'Payload differs from release manifest')
    require(contract(files)==value['execution_contract'],'Invalid execution contract')
    return value


def stage(root,package):
    # Content-addressed directories are never overwritten, including rollbacks.
    source='versions/'+package['source_manifest']+'/source'
    target=contained(root,source)
    if target.exists():
        verify_source(target,package['source_manifest'])
    else:
        temporary=target.parent/('staging-'+uuid.uuid4().hex)
        temporary.mkdir(parents=True)
        for name in [*package['additions'],MANIFEST]:
            path=contained(temporary,name);path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(contained(HERE/'payload',name),path)
        verify_source(temporary,package['source_manifest'])
        temporary.rename(target)
    return dict(protocol=1,generation=uuid.uuid4().hex,source=source,manifest=package['source_manifest'])


def provision(root,data,python,package,*,web_port=8787,worker_port=8789):
    require(not (root/'independent/runtime.json').exists(),'Independent runtime already exists')
    require(load_config(data) is None,'Existing worker configuration must be inspected')
    require(not (data/'simulation-worker.key').exists(),'Existing worker key must be inspected')
    require(not any((root/'independent'/name).exists() for name in
        ('website.json','shutdown.json','status.json','migration-owned.json')),'Existing independent control files must be inspected')
    pointer=stage(root,package)
    atomic(root/'independent/migration-owned.json',dict(data=str(data.resolve()),manifest=package['source_manifest']))
    # Token stays in the already ACL-restricted account data root, never on a
    # command line or in the distributable/source version folders.
    key=data/'simulation-worker.key'
    fd=os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf-8') as stream:stream.write(secrets.token_hex(32))
    atomic(data/'simulation-worker.json',dict(protocol=1,
        endpoint='http://127.0.0.1:'+str(worker_port),token_file=key.name))
    atomic(root/'independent/website.json',pointer)
    from webapp.full_history_analytics import archive_path
    archive=archive_path()
    if not archive.is_file():archive=root/'data/yu28_history_full.sqlite3'
    atomic(root/'independent/runtime.json',dict(protocol=1,data_root=str(data.resolve()),full_history=str(archive.resolve()),
        python=str(python.resolve()),worker_port=worker_port,web_port=web_port,
        worker_source=pointer['source'],worker_manifest=pointer['manifest']))
    return pointer


def worker_identity(root):
    config=runtime(root)
    files,_=verify_source(config['worker_path'],config['worker_manifest'])
    remote=RemoteSimulation(load_config(Path(config['data_root'])),1)
    value=remote._request('/health')
    require(value.get('app')=='wuyou28-simulation' and value.get('ok') is True
        and value.get('protocol')==1 and value.get('source_manifest')==config['worker_manifest'],
        'Worker identity/source/protocol mismatch')
    return config,files,value


def same_worker(root,expected):
    actual=worker_identity(root)[2]
    require(all(actual[k]==expected[k] for k in ('pid','instance','started','source_manifest')),
        'Worker identity changed during website update; inspect running tasks')


def databases(data):
    require((data/'website.sqlite3').is_file(),'Account database missing')
    paths=[data/'website.sqlite3']
    paths.extend(p for p in (data/'users').glob('*/website.sqlite3') if p.parent.name.isdecimal())
    archive=data/'simulation-history/history.sqlite3'
    if archive.is_file():paths.append(archive)
    require(all(p.resolve().is_relative_to(data.resolve()) for p in paths),'Database path escapes data root')
    return paths


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=10)


def integrity(data):
    for path in databases(data):
        with closing(readonly(path)) as db:
            require(db.execute('PRAGMA quick_check').fetchone()[0]=='ok','Database integrity failed: '+str(path))


def snapshot(data,destination):
    require(not destination.exists(),'Snapshot already exists')
    destination.mkdir(parents=True)
    if os.name=='nt':
        sid=subprocess.check_output(['whoami','/user','/fo','csv','/nh'],text=True).strip().split(',')[-1].strip('"')
        subprocess.run(['icacls',str(destination),'/inheritance:r','/grant:r',
            '*'+sid+':(OI)(CI)F','*S-1-5-18:(OI)(CI)F','*S-1-5-32-544:(OI)(CI)F'],check=True,capture_output=True)
    else:destination.chmod(0o700)
    result={}
    for path in databases(data):
        name=path.relative_to(data).as_posix()
        target=contained(destination,name);target.parent.mkdir(parents=True,exist_ok=True)
        deadline=time.monotonic()+180
        def progress(*_):require(time.monotonic()<deadline,'Online snapshot timed out')
        with closing(readonly(path)) as origin,closing(sqlite3.connect(target)) as backup:
            origin.backup(backup,pages=256,progress=progress,sleep=.05)
            require(backup.execute('PRAGMA quick_check').fetchone()[0]=='ok','Online backup integrity failed')
            tables={name:backup.execute('SELECT count(*) FROM "'+name.replace('"','""')+'"').fetchone()[0]
                for (name,) in backup.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        result[name]=dict(sha256=sha(target.read_bytes()),tables=tables)
    atomic(destination/'snapshot.json',result)
    return result


def get(base,path):
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request=urllib.request.Request(base+path+('&' if '?' in path else '?')+'update='+uuid.uuid4().hex,
        headers={'Cache-Control':'no-cache','Accept-Encoding':'identity'})
    with opener.open(request,timeout=5) as response:return response.read()


def verify_web(root,pointer,*,assets=None,timeout=90,base=None):
    config=runtime(root)
    base=base or 'http://127.0.0.1:'+str(config['web_port'])
    deadline=time.monotonic()+timeout
    last='website unavailable'
    while True:
        try:
            value=json.loads(get(base,'/healthz'))
            require(value.get('app')=='wuyou28-web' and value.get('ok') is True
                and value.get('execution')=='independent'
                and value.get('generation')==pointer['generation']
                and value.get('source_manifest')==pointer['manifest'],'Website version identity mismatch')
            require(b'<html' in get(base,'/').lower(),'Website HTML missing')
            if assets:
                for path,expected in assets.items():
                    require(sha(get(base,path))==expected,'Public asset mismatch: '+path)
            return value
        except (OSError,ValueError,RuntimeError) as error:
            last=str(error)
        if time.monotonic()>=deadline:raise RuntimeError('Website validation failed: '+last)
        time.sleep(.5)


def new_generation(pointer):
    return dict(pointer,generation=uuid.uuid4().hex)


def online(root,package,*,backup=None,timeout=90):
    with process_lock(root/'.release-update.lock'):
        config,worker_files,identity=worker_identity(root)
        from webapp.update_guard import updating
        require(not updating(Path(config['data_root'])),'A maintenance fence is active; finish/inspect the first migration before online updates')
        require(package['execution_contract']==contract(worker_files),'Release needs a separate engine migration')
        before=website_pointer(root)
        verify_source(contained(root,before['source']),before['manifest'])
        verify_web(root,before,timeout=10)
        # A previous interrupted switch must be resolved from its journal,
        # rather than silently stacking another release on top.
        journal=root/'independent/update-journal.json'
        if journal.exists():require(read(journal)['state'] in ('complete','rolled-back'),'Unfinished website switch; use recover')
        after=stage(root,package)
        backup=backup or root/'release-backups'/('online-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
        require(backup.resolve().is_relative_to((root/'release-backups').resolve()),'Invalid backup path')
        snapshot(Path(config['data_root']),backup/'databases')
        record=dict(state='prepared',before=before,after=after,worker=identity,backup=str(backup.resolve()))
        atomic(backup/'switch.json',record);atomic(journal,record)
        same_worker(root,identity)
        try:
            atomic(root/'independent/website.json',after)
            verify_web(root,after,assets=package['http_assets'],timeout=timeout)
            same_worker(root,identity)
            integrity(Path(config['data_root']))
            record['state']='complete';atomic(journal,record);atomic(backup/'switch.json',record)
        except BaseException:
            # Pointer only: never copy snapshots over the live SQLite files.
            restored=new_generation(before)
            atomic(root/'independent/website.json',restored)
            verify_web(root,restored,timeout=timeout)
            same_worker(root,identity)
            record.update(state='rolled-back',restored=restored)
            atomic(journal,record);atomic(backup/'switch.json',record)
            raise
        print('ONLINE UPDATE VERIFIED: worker PID/instance unchanged; live tasks continue. Backup: '+str(backup))
        return record


def recover(root,backup,*,timeout=90):
    with process_lock(root/'.release-update.lock'):
        require(backup.resolve().is_relative_to((root/'release-backups').resolve()),'Invalid recovery path')
        record=read(backup/'switch.json')
        config,files,identity=worker_identity(root)
        current=website_pointer(root)
        require(current['manifest'] in (record['before']['manifest'],record['after']['manifest']),
            'A newer website is installed; refusing unrelated rollback')
        before=record['before'];target=contained(root,before['source'])
        target_files,_=verify_source(target,before['manifest'])
        require(contract(target_files)==contract(files),'Rollback incompatible with current worker')
        # A fresh online snapshot also preserves runtime writes since update.
        snapshot(Path(config['data_root']),backup/('rollback-snapshot-'+uuid.uuid4().hex))
        restored=new_generation(before)
        atomic(root/'independent/website.json',restored)
        verify_web(root,restored,timeout=timeout);same_worker(root,identity)
        integrity(Path(config['data_root']))
        record.update(state='rolled-back',restored=restored)
        atomic(root/'independent/update-journal.json',record);atomic(backup/'switch.json',record)
        print('WEBSITE ROLLBACK VERIFIED: worker and live databases preserved.')


def remove_migration_config(root,data):
    # Called only by the fenced first-migration recovery, after proving both
    # children stopped. The real databases and immutable versions stay intact.
    owned=root/'independent/migration-owned.json'
    if not owned.exists():return
    require(read(owned)['data']==str(data.resolve()),'Migration ownership belongs to another data directory')
    status=root/'independent/status.json'
    if status.exists():require(read(status).get('stopped') is True,'Independent processes are still running')
    from contextlib import ExitStack
    with ExitStack() as locks:
        for name in ('independent-supervisor.lock','simulation-worker.lock','server.lock'):
            locks.enter_context(process_lock(data/name))
        for path in (root/'independent/runtime.json',root/'independent/website.json',
                     root/'independent/shutdown.json',root/'independent/status.json',
                     data/'simulation-worker.json',data/'simulation-worker.key',owned):
            path.unlink(missing_ok=True)


def shutdown_migration(root,data):
    from webapp.update_guard import updating
    require(updating(data),'Migration maintenance fence required')
    require((root/'independent/migration-owned.json').exists(),'First migration ownership marker required')
    status=root/'independent/status.json'
    if status.exists() and not read(status).get('stopped'):
        config,_,_=worker_identity(root)
        RemoteSimulation(load_config(data),1)._request('/shutdown-migration',{})
        atomic(root/'independent/shutdown.json',dict(requested=time.time()))
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            if read(status).get('stopped'):break
            time.sleep(.5)
        else:raise RuntimeError('Migration shutdown not confirmed; preserve source/data/fence for inspection')
    remove_migration_config(root,data)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['provision','online','recover','verify','shutdown-migration'])
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--data',type=Path)
    parser.add_argument('--python',type=Path)
    parser.add_argument('--backup',type=Path)
    args=parser.parse_args();root=args.root.resolve()
    package=release()
    if args.action=='provision':
        require(args.data and args.python,'Data and Python paths required')
        provision(root,args.data,args.python,package)
    elif args.action=='online':online(root,package)
    elif args.action=='recover':
        require(args.backup,'Backup path required');recover(root,args.backup)
    elif args.action=='shutdown-migration':
        require(args.data,'Data path required');shutdown_migration(root,args.data)
    else:
        worker_identity(root);verify_web(root,website_pointer(root),assets=package['http_assets'])
        print('Independent website and simulation worker verified.')


if __name__=='__main__':main()
