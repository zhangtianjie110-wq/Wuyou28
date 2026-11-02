"""Reversible relocation for the existing data-directory preference.

The single GUI owner processes pending requests before starting any writer.
Historical databases and unknown files are copied and retained, never purged.
"""
from __future__ import annotations
import hashlib,json,os,shutil,sqlite3,uuid
from datetime import datetime,timezone
from pathlib import Path

def _write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name('.w28-'+uuid.uuid4().hex[:16]+'.tmp')
    with temporary.open('w',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
    temporary.replace(path)

def _sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()

def resolve_data_directory(default,control):
    pointer=Path(control)/'data_location.json'
    if not pointer.exists():return Path(default)
    value=json.loads(pointer.read_text(encoding='utf-8'))
    target=Path(value['current_data_dir'])
    manifest=target/'migration_manifest.json'
    if not target.is_dir() or not manifest.is_file():
        raise RuntimeError('数据目录指针不可用；保留原目录，拒绝静默创建分叉历史')
    if _sha(manifest) != value.get('manifest_sha256'):
        raise RuntimeError('数据目录迁移清单校验失败；拒绝启动写入')
    return target

def request_migration(source,destination,control):
    source=Path(source).resolve();destination=Path(destination).resolve()
    if source==destination:
        pending=Path(control)/'data_location_request.json'
        if pending.is_file():pending.unlink()
        return
    if source.is_relative_to(destination) or destination.is_relative_to(source):raise ValueError('源与目标数据目录不能互相包含')
    if not destination.is_dir():raise ValueError('目标目录必须存在')
    # Explicitly reject installation/system roots and network destinations.
    if str(destination).startswith('\\\\') or destination==Path(destination.anchor):raise ValueError('不支持系统根目录或网络路径迁移')
    for env in ('WINDIR','PROGRAMFILES','PROGRAMFILES(X86)'):
        if os.environ.get(env) and destination.is_relative_to(Path(os.environ[env]).resolve()):raise ValueError('不能迁移到系统或安装目录')
    probe=destination/('.wuyou28-probe-'+uuid.uuid4().hex)
    try: probe.write_bytes(b'ok')
    finally:
        if probe.exists():probe.unlink()
    _write(Path(control)/'data_location_request.json',{'source':str(source),'destination':str(destination),'requested_at':datetime.now().astimezone().isoformat()})

def apply_pending_migration(source,control,*,checkpoint=None):
    """Call only after acquiring SingleInstance, before DB/services start.

    Shared external-engine directories remain explicit external dependencies;
    they are neither moved nor aliased into a second writer's data root.
    """
    control=Path(control);request=control/'data_location_request.json'
    if not request.is_file():return None
    value=json.loads(request.read_text(encoding='utf-8'));source=Path(source).resolve()
    if source!=Path(value['source']).resolve():
        # A crash after atomic pointer activation but before request archival
        # must not migrate again or strand the next startup.
        pointer=control/'data_location.json'
        state=json.loads(pointer.read_text(encoding='utf-8')) if pointer.exists() else {}
        if (Path(state.get('current_data_dir','')).resolve()==source
                and Path(state.get('previous_data_dir','')).resolve()==Path(value['source']).resolve()
                and resolve_data_directory(source,control)==source):
            request.replace(control/('data_location_request.completed.'+uuid.uuid4().hex+'.json'))
            return None
        raise ValueError('迁移请求源目录与活动目录不一致')
    destination=Path(value['destination']).resolve()
    if source==destination or destination.is_relative_to(source) or source.is_relative_to(destination):raise ValueError('迁移目录关系无效')
    files=[p for p in source.rglob('*') if p.is_file() and not p.is_symlink()]
    if any(p.is_symlink() for p in source.rglob('*')):raise ValueError('数据目录含符号链接，需先确认用途')
    size=sum(p.stat().st_size for p in files)
    if shutil.disk_usage(destination).free<size*2+16*1024*1024:raise OSError('迁移空间不足；原目录保持不变')
    token=uuid.uuid4().hex[:16];stage=destination/('.w28-stage-'+token);published=destination/('Wuyou28-data-'+token)
    stage.mkdir();manifest={'source':str(source),'destination':str(published),'files':[],'preserve_all_history':True,'external_engine_data':'unchanged; remains owned by its existing writer'}
    def point(name):
        if checkpoint:checkpoint(name)
    try:
        for path in files:
            if path==source/'migration_manifest.json':continue
            # Sidecars are represented by each Online Backup snapshot, not separately copied.
            if path.name.endswith(('-wal','-shm','-journal','.lock')):continue
            relative=path.relative_to(source);target=stage/relative;target.parent.mkdir(parents=True,exist_ok=True)
            with path.open('rb') as f: is_sqlite=f.read(16)==b'SQLite format 3\x00'
            details={}
            if is_sqlite:
                reader=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=15)
                writer=sqlite3.connect(target)
                try:
                    reader.backup(writer,pages=1024,sleep=.05);writer.commit()
                    if writer.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise ValueError('迁移快照完整性失败')
                    tables=[r[0] for r in writer.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                    details={'sqlite':True,'table_counts':{t:writer.execute('SELECT COUNT(*) FROM "'+t.replace('"','""')+'"').fetchone()[0] for t in tables}}
                    # Preserve user-selected directory in the migrated settings only.
                    if relative.name=='le28.db' and 'settings' in tables:
                        writer.execute("UPDATE settings SET value=? WHERE key='data_storage_dir'",(str(published),));writer.commit()
                finally:writer.close();reader.close()
            else:
                before=(path.stat().st_size,path.stat().st_mtime_ns);shutil.copy2(path,target)
                if before!=(path.stat().st_size,path.stat().st_mtime_ns) or _sha(path)!=_sha(target):raise ValueError('迁移期间文件发生变化，保留源目录并停止')
            manifest['files'].append({'path':relative.as_posix(),'bytes':target.stat().st_size,'sha256':_sha(target),**details})
        point('copied')
        _write(stage/'migration_manifest.json',manifest)
        stage.replace(published);point('published')
        pointer=control/'data_location.json'
        previous=json.loads(pointer.read_text(encoding='utf-8')) if pointer.exists() else None
        # This is the only activation point; incomplete staging is never a valid pointer.
        _write(pointer,{'current_data_dir':str(published),'previous_data_dir':str(source),'previous_pointer':previous,'manifest_sha256':_sha(published/'migration_manifest.json'),'switched_at':datetime.now().astimezone().isoformat()})
        request.replace(control/('data_location_request.completed.'+token+'.json'))
        return published
    except Exception:
        # Keep partial evidence for diagnosis; never publish a VALID marker or delete sources.
        _write(control/('data_location_failure.'+token+'.json'),{'source':str(source),'stage':str(stage),'published':str(published),'status':'FAIL'})
        raise

def rollback_activation(control, migrated):
    """Undo a failed relaunch before any service has opened the new directory."""
    pointer=Path(control)/'data_location.json'
    state=json.loads(pointer.read_text(encoding='utf-8'))
    if Path(state['current_data_dir']).resolve()!=Path(migrated).resolve():
        raise ValueError('数据目录已改变，拒绝覆盖版本指针')
    previous=state.get('previous_pointer')
    if previous is None:pointer.unlink()
    else:_write(pointer,previous)
    _write(Path(control)/'data_location_request.json',
           {'source':state['previous_data_dir'],'destination':str(Path(migrated).parent),
            'requested_at':datetime.now().astimezone().isoformat(),'reason':'relaunch failed; activation rolled back'})

def _exclusive_remove(path,expected):
    """Windows handle stays exclusive from identity check to deletion."""
    if os.name!='nt':return False
    import ctypes,msvcrt
    from ctypes import wintypes
    api=ctypes.WinDLL('kernel32',use_last_error=True)
    create=api.CreateFileW
    create.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    create.restype=wintypes.HANDLE
    handle=create(str(path),0x80000000|0x10000,0,None,3,0x00200000,None)
    if handle==ctypes.c_void_p(-1).value:return False
    # Reject a reparse-point leaf even if it changed after path validation.
    attrs=api.GetFileAttributesW;attrs.argtypes=[wintypes.LPCWSTR];attrs.restype=wintypes.DWORD
    try:
        if attrs(str(path)) & 0x400:return False
        fd=msvcrt.open_osfhandle(handle,os.O_RDONLY);handle=None
        with os.fdopen(fd,'rb') as stream:
            digest=hashlib.sha256()
            for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
            if digest.hexdigest()!=expected:return False
            disposition=wintypes.BOOL(True)
            dispose=api.SetFileInformationByHandle
            dispose.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
            dispose.restype=wintypes.BOOL
            return bool(dispose(msvcrt.get_osfhandle(stream.fileno()),4,ctypes.byref(disposition),ctypes.sizeof(disposition)))
    finally:
        if handle is not None:
            close=api.CloseHandle;close.argtypes=[wintypes.HANDLE];close(handle)

def cleanup_owned_temporaries(data_dir,days,*,now=None):
    """The existing retention preference never deletes authoritative history.

    Only registered, completed .tmp files with exact identity/hash may be removed.
    No registry means no cleanup. Backups, DBs, predictions and unknown files stay.
    """
    root=Path(data_dir).resolve();registry=root/'temporary_file_registry.json'
    if days is None or not registry.is_file():return []
    days=int(days)
    if not 30<=days<=3650:raise ValueError('invalid retention period')
    now=now or datetime.now(timezone.utc);removed=[]
    entries=json.loads(registry.read_text(encoding='utf-8'))
    for item in entries:
        original=root/item['path'];path=original.resolve()
        if not path.is_relative_to(root/'temp') or path.suffix!='.tmp' or not path.name.startswith('.wuyou28-tmp-') or item.get('state')!='completed':continue
        when=datetime.fromisoformat(item['completed_at'])
        if when.tzinfo is None or (now-when).total_seconds()<days*86400 or not path.is_file():continue
        if any(p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()) for p in (original,*original.parents)):continue
        try:
            if _exclusive_remove(path,item.get('sha256')):removed.append(str(path))
        except (OSError,PermissionError):continue
    return removed
