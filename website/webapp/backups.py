"""Daily verified SQLite snapshots, including per-user databases, never credentials."""
from __future__ import annotations

import asyncio
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from urllib.parse import quote

log = logging.getLogger(__name__)


def filesystem_path(path):
    """Use Windows extended paths internally, without requiring a machine policy change."""
    path = str(Path(path).resolve())
    if os.name == 'nt' and not path.startswith('\\\\?\\'):
        path = '\\\\?\\UNC\\' + path[2:] if path.startswith('\\\\') else '\\\\?\\' + path
    return Path(path)


def database_paths(root):
    root = Path(root).resolve()
    paths = [root / 'website.sqlite3']
    users = root / 'users'
    if users.is_dir():
        paths += sorted(p / 'website.sqlite3' for p in users.iterdir()
                        if p.name.isdecimal() and p.is_dir() and not p.is_symlink())
    return [p for p in paths if p.is_file() and not p.is_symlink()
            and p.resolve().is_relative_to(root)]


def snapshot_database_paths(root):
    paths=database_paths(root)
    root=Path(root).resolve()
    history=root/'simulation-history/history.sqlite3'
    if history.is_file() and not history.is_symlink() and history.resolve().is_relative_to(root):
        paths.append(history)
    return paths


def readonly(path):
    path = filesystem_path(path)
    uri = 'file:'+quote(str(path), safe=':') if os.name == 'nt' else path.as_uri()
    return sqlite3.connect(uri + '?mode=ro', uri=True, timeout=5)


def private_directory(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == 'nt':
        # External destinations must not inherit access for other machine users.
        sid = subprocess.check_output(['whoami', '/user', '/fo', 'csv', '/nh'], text=True).strip().split(',')[-1].strip('"')
        subprocess.run(['icacls', str(path), '/inheritance:r', '/grant:r',
                        f'*{sid}:(OI)(CI)F', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F'],
                       check=True, capture_output=True)
    else:
        path.chmod(0o700)


def publish_directory(source, target):
    # Antivirus scanners can briefly hold a newly verified directory on Windows.
    for attempt in range(5):
        try:
            source.rename(target)
            return
        except PermissionError:
            if os.name != 'nt' or attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))


def verify_snapshot(path):
    path = filesystem_path(path)
    manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
    if not manifest.get('files') or 'website.sqlite3' not in manifest['files']:
        raise ValueError('备份缺少主数据库')
    for name, checksum in manifest['files'].items():
        target = filesystem_path(path / name)
        if not target.resolve().is_relative_to(path.resolve()) or target.suffix != '.sqlite3':
            raise ValueError('备份路径不合法')
        if hashlib.sha256(target.read_bytes()).hexdigest() != checksum:
            raise ValueError('备份校验失败')
        with closing(readonly(target)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('备份数据库完整性检查失败')
    return manifest


class BackupService:
    def __init__(self, root, *, mirror=None, retain=14, interval=86400):
        self.root = Path(root).resolve()
        self.destination = filesystem_path(self.root / 'backups' / 'daily')
        mirror_root = Path(mirror).resolve() if mirror else None
        if mirror_root and (mirror_root == self.root or mirror_root.is_relative_to(self.root)):
            raise ValueError('异地备份目录必须位于网站数据目录之外')
        # Manage permissions/retention only inside our own subdirectory, never a disk root.
        self.mirror = filesystem_path(mirror_root / 'wuyou28-web-daily') if mirror_root else None
        self.retain = max(1, retain)
        self.interval = interval
        self.worker = None
        self.lock = threading.Lock()
        self.status = {'state': 'waiting', 'last_success': None, 'mirror_configured': bool(self.mirror)}

    def snapshots(self, destination):
        if not destination.exists():
            return []
        return sorted(p for p in destination.glob('snapshot-*') if p.is_dir() and not p.is_symlink()
                      and (p / 'manifest.json').is_file())

    def prune(self, destination):
        for path in self.snapshots(destination)[:-self.retain]:
            # Only remove completed, verifiable snapshots directly under our own directory.
            if path.resolve().parent != destination.resolve():
                raise ValueError('备份清理路径不合法')
            verify_snapshot(path)
            shutil.rmtree(path)

    def run_once(self, *, force=False):
        with self.lock:
            try:
                self._run_once(force=force)
            except Exception:
                self.status = {**self.status, 'state': 'error'}
                log.exception('Daily database backup failed')
                raise
            return dict(self.status)

    def mirror_snapshot(self, completed):
        if not self.mirror:
            return
        private_directory(self.mirror)
        target = self.mirror / completed.name
        if target.exists():
            verify_snapshot(target)
        else:
            mirror_stage = self.mirror / ('.pending-' + completed.name + '-' + uuid.uuid4().hex[:8])
            try:
                shutil.copytree(filesystem_path(completed), filesystem_path(mirror_stage),
                                ignore=shutil.ignore_patterns('*-shm', '*-wal'))
                verify_snapshot(mirror_stage)
                publish_directory(mirror_stage, target)
            finally:
                if filesystem_path(mirror_stage).exists():
                    shutil.rmtree(filesystem_path(mirror_stage))
        self.prune(self.mirror)

    def _run_once(self, *, force):
        snapshots = self.snapshots(self.destination)
        if not force and snapshots:
            latest = snapshots[-1]
            manifest = json.loads((latest / 'manifest.json').read_text(encoding='utf-8'))
            recent = time.time() - manifest['created_epoch'] < self.interval
            if recent:
                verify_snapshot(latest)
                # Retry the same verified local snapshot instead of generating hourly duplicates.
                self.mirror_snapshot(latest)
                self.prune(self.destination)
                self.status = {**self.status, 'state': 'ok', 'last_success': manifest['created_at']}
                return
        private_directory(self.destination)
        created = datetime.now(timezone.utc)
        name = 'snapshot-' + created.strftime('%Y%m%dT%H%M%S%fZ-') + uuid.uuid4().hex[:8]
        stage = self.destination / ('.pending-' + name)
        stage.mkdir(mode=0o700)
        manifest = {'created_at': created.isoformat(), 'created_epoch': created.timestamp(), 'files': {},
                    'consistency': 'Each SQLite database is a transactionally consistent online snapshot.'}
        try:
            for source in snapshot_database_paths(self.root):
                relative = source.relative_to(self.root)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                deadline = time.monotonic() + 120
                def progress(*_args):
                    if time.monotonic() > deadline:
                        raise TimeoutError('数据库备份超时')
                with closing(readonly(source)) as origin, closing(sqlite3.connect(target)) as output:
                    origin.backup(output, pages=256, progress=progress, sleep=0.05)
                manifest['files'][relative.as_posix()] = hashlib.sha256(target.read_bytes()).hexdigest()
            (stage / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
            verify_snapshot(stage)
            completed = self.destination / name
            publish_directory(stage, completed)
            self.prune(self.destination)
            self.mirror_snapshot(completed)
            self.status = {**self.status, 'state': 'ok', 'last_success': created.isoformat()}
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    async def start(self):
        self.worker = asyncio.create_task(self._loop(), name='website-daily-backup')

    async def _loop(self):
        while True:
            try:
                await asyncio.to_thread(self.run_once)
            except Exception:
                pass  # Status stays failed, health monitoring reports it; retry in one hour.
            await asyncio.sleep(3600)

    async def close(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            # Do not leave a backup thread writing after application shutdown.
            await asyncio.to_thread(self._drain)

    def _drain(self):
        with self.lock:
            pass


if __name__ == '__main__':
    import argparse
    from .store import default_root
    parser = argparse.ArgumentParser(description='网站在线备份或只读校验备份')
    parser.add_argument('--root', type=Path, default=default_root())
    parser.add_argument('--mirror', type=Path)
    parser.add_argument('--verify', type=Path)
    args = parser.parse_args()
    if args.verify:
        result = verify_snapshot(args.verify)
    else:
        result = BackupService(args.root, mirror=args.mirror or os.environ.get('WUYOU28_WEB_BACKUP_MIRROR')).run_once(force=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))
