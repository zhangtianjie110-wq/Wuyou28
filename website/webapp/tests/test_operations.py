import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import re
import shutil
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from webapp.backups import BackupService, verify_snapshot
from webapp.server import create_app
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient, draw


def test_catalog_readiness_checks_current_history_worker_without_writing_data(site,monkeypatch):
    from types import SimpleNamespace
    app,_=site;monitor=app.state.operations;catalog=app.state.auto_simulation
    monitor.background=True;monitor.combination_runtime=None
    alive=SimpleNamespace(done=lambda:False)
    monkeypatch.setattr(catalog,"worker",alive)
    try:
        with app.state.store.connect() as db:before=list(db.iterdump())
        catalog.report=dict(ready=False)
        assert not monitor.collect()['checks']['condition_catalog']['ok']
        catalog.report=dict(ready=True)
        report=monitor.collect()['checks']
        assert report['condition_catalog']['ok']
        assert 'condition_simulation' not in report
        assert not hasattr(catalog,'paper') and not hasattr(catalog,'display_metrics')
        catalog.worker=SimpleNamespace(done=lambda:True)
        assert not monitor.collect()['checks']['condition_catalog']['ok']
        with app.state.store.connect() as db:assert list(db.iterdump())==before
    finally:
        catalog.worker=None;monitor.background=False


def test_history_diagnostics_do_not_require_a_retired_trigger_signal(site,monkeypatch):
    from types import SimpleNamespace
    app,_=site;monitor=app.state.operations
    monitor.background=True
    monitor.combination_runtime=SimpleNamespace(worker=SimpleNamespace(done=lambda:False),
        history_error=None,history_checked=datetime.now(timezone.utc).isoformat(),
        history_version='100',report={'ready':True,'state':'history-only'})
    with app.state.store.connect() as db:before=list(db.iterdump())
    try:
        report=monitor.collect()['checks']['combination_data']
        assert report['ok'] and report['model_state']=='history-only'
        assert 'signal' not in report
        with app.state.store.connect() as db:assert list(db.iterdump())==before
    finally:monitor.background=False;monitor.combination_runtime=None


@pytest.fixture
def site(tmp_path):
    app = create_app(tmp_path / 'data', vault=MemoryVault(KEY), client_factory=SampleClient, background=False)
    app.state.store.set_password(PASSWORD)
    with TestClient(app) as client:
        yield app, client


def test_online_backup_includes_wal_users_and_restores(tmp_path):
    root = tmp_path / 'data'
    central, user = WebStore(root), WebStore(root / 'users' / '2')
    # Keep connections open so committed changes remain in WAL during backup.
    with central.connect() as live, user.connect() as private:
        live.execute('INSERT INTO config VALUES(?,?)', ('restore-test', '"central"'))
        live.commit()
        private.execute('INSERT INTO config VALUES(?,?)', ('restore-test', '"private"'))
        private.commit()
        backups = BackupService(root, mirror=tmp_path / 'remote')
        assert backups.run_once(force=True)['state'] == 'ok'
    snapshot = backups.snapshots(backups.destination)[-1]
    manifest = verify_snapshot(snapshot)
    assert set(manifest['files']) == {'website.sqlite3', 'users/2/website.sqlite3'}
    assert verify_snapshot(backups.mirror / snapshot.name) == manifest
    restored = tmp_path / 'restored'
    shutil.copytree(snapshot, restored)
    assert WebStore(restored).get('restore-test') == 'central'
    assert WebStore(restored / 'users' / '2').get('restore-test') == 'private'
    assert not any(p.suffix in ('.session', '.key') for p in snapshot.rglob('*'))


def test_retention_integrity_and_failed_backup_preserves_previous(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    store = WebStore(root)
    backups = BackupService(root, retain=2)
    for _ in range(3):
        backups.run_once(force=True)
    previous = backups.snapshots(backups.destination)
    assert len(previous) == 2
    import webapp.backups as module
    monkeypatch.setattr(module, 'database_paths', lambda _root: [])
    with pytest.raises(ValueError):
        backups.run_once(force=True)
    assert backups.status['state'] == 'error'
    assert backups.snapshots(backups.destination) == previous
    assert not list(backups.destination.glob('.pending-*'))
    for path in previous:
        verify_snapshot(path)
    with (previous[-1] / 'website.sqlite3').open('ab') as stream:
        stream.write(b'corruption')
    with pytest.raises(ValueError, match='校验失败'):
        verify_snapshot(previous[-1])


def test_daily_restart_skips_recent_backup_and_rejects_internal_mirror(tmp_path):
    root = tmp_path / 'data'
    WebStore(root)
    backups = BackupService(root)
    backups.run_once()
    restarted = BackupService(root)
    assert restarted.run_once()['state'] == 'ok'
    assert len(restarted.snapshots(restarted.destination)) == 1
    with pytest.raises(ValueError):
        BackupService(root, mirror=root / 'more-backups')


def test_mirror_outage_keeps_local_backup_and_retries_same_snapshot(tmp_path, monkeypatch):
    root = tmp_path / 'data'
    WebStore(root)
    backups = BackupService(root, mirror=tmp_path / 'remote')
    import webapp.backups as module
    original = module.private_directory
    def unavailable(path):
        if path == backups.mirror:
            raise OSError('remote storage unavailable')
        original(path)
    monkeypatch.setattr(module, 'private_directory', unavailable)
    for _ in range(2):
        with pytest.raises(OSError):
            backups.run_once()
    snapshots = backups.snapshots(backups.destination)
    assert len(snapshots) == 1
    verify_snapshot(snapshots[0])
    monkeypatch.setattr(module, 'private_directory', original)
    assert backups.run_once()['state'] == 'ok'
    assert backups.snapshots(backups.destination) == snapshots
    verify_snapshot(backups.mirror / snapshots[0].name)


def test_health_detects_stale_draw_even_with_fresh_cache_and_protects_details(site,monkeypatch):
    from types import SimpleNamespace
    # This scenario tests synchronization freshness, independently of host disk usage.
    monkeypatch.setattr('webapp.operations.shutil.disk_usage',lambda _:SimpleNamespace(total=100*1024**3,free=50*1024**3,used=50*1024**3))
    app, client = site
    assert client.get('/healthz').status_code == 200
    assert client.get('/readyz').status_code == 503
    assert client.get('/api/admin/health').status_code == 401
    assert 'operations' not in client.get('/api/public/overview').json()
    app.state.backups.run_once(force=True)
    latest = {**draw(), 'time': datetime.now(timezone.utc).isoformat()}
    app.state.store.save('kj', {'limit': 1}, {'data': [latest], 'countdown': '02:40'})
    asyncio.run(app.state.operations.refresh())
    assert client.get('/readyz').json() == {'ok': True, 'state': 'ready'}
    client.post('/api/login', json={'password': PASSWORD})
    report = client.get('/api/admin/health').json()
    reminder = client.get('/api/overview').json()['operations']
    assert set(reminder) == {'ok', 'state', 'checked_at', 'failed'}
    assert KEY not in str(reminder)
    assert isinstance(report['alerts'], list)
    assert report['checks']['databases']['count'] == 1
    assert KEY not in str(report)
    latest['time'] = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    app.state.store.save('kj', {'limit': 1}, {'data': [latest]})
    asyncio.run(app.state.operations.refresh())
    assert client.get('/readyz').status_code == 503
    assert not app.state.operations.report['checks']['synchronization']['ok']
    app.state.operations.report['ok'] = True
    app.state.operations.report['checked_at'] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    assert client.get('/readyz').status_code == 503
    client.post('/api/register', json={'username': 'tester123', 'password': 'TestPassword1!', 'confirm_password': 'TestPassword1!'})
    assert client.get('/api/admin/health').status_code == 403
    assert 'operations' not in client.get('/api/overview').json()


def test_readiness_distinguishes_initial_collection_from_failure(site, monkeypatch):
    from webapp import operations
    app, client = site
    monitor = app.state.operations
    monkeypatch.setattr(operations.time, 'monotonic', lambda: monitor.started_at + 1)
    assert client.get('/readyz').json() == {'ok': False, 'state': 'starting'}
    monkeypatch.setattr(operations.time, 'monotonic', lambda: monitor.started_at + 61)
    assert client.get('/readyz').json() == {'ok': False, 'state': 'degraded'}
    monitor.report = {'ok': False, 'state': 'degraded',
                      'checked_at': datetime.now(timezone.utc).isoformat(), 'checks': {}}
    monkeypatch.setattr(operations.time, 'monotonic', lambda: monitor.started_at + 1)
    assert client.get('/readyz').json() == {'ok': False, 'state': 'degraded'}


def test_content_versions_cache_only_matching_assets_and_keep_html_fresh(site):
    app, client = site
    home = client.get('/')
    assert home.headers['cache-control'] == 'no-cache'
    scripts = re.findall(r'/static/([\w.-]+)\?v=([a-f0-9]{20})', home.text)
    assert {'site.css','site.js','account.js'} <= {name for name,_ in scripts}
    links=re.findall(r'<link\b[^>]*rel="stylesheet"[^>]*>',home.text)
    assert len(links)==2
    assert 'href="/static/site.css?v=' in links[0]
    assert 'id="mobile-material"' in links[1]
    assert 'href="/static/mobile-material.css?v=' in links[1]
    assert 'media="(max-width:767px)"' in links[1]
    from webapp.server import STATIC
    for name, version in scripts:
        if name=='site.css':
            # Hash the expanded stylesheet served to the browser, including imports.
            raw=client.get('/static/site.css').content
            assert b'@import' not in raw and b'--beach-paper:' in raw
        elif name=='site.js':
            raw=client.get('/static/site.js').content
            for part in ('app.js','page-modules.js'):
                assert (STATIC / part).read_bytes() in raw
        else:raw = (STATIC / name).read_bytes()
        assert hashlib.sha256(raw).hexdigest().startswith(version)
        response = client.get(f'/static/{name}?v={version}')
        assert response.content == raw
        assert 'immutable' in response.headers['cache-control']
    name, version = scripts[0]
    valid = client.get(f'/static/{name}?v={version}')
    cached = client.get(f'/static/{name}?v={version}', headers={'If-None-Match': valid.headers['etag']})
    assert cached.status_code == 304 and 'immutable' in cached.headers['cache-control']
    assert client.get(f'/static/{name}?v=old').headers['cache-control'] == 'no-cache'
    assert client.get('/static/index.html').headers['cache-control'] == 'no-cache'
    assert client.get('/api/public/overview').headers['cache-control'] == 'no-store'


def test_background_services_start_backup_and_shutdown_cleanly(tmp_path):
    app = create_app(tmp_path / 'data', vault=MemoryVault(KEY), client_factory=SampleClient, background=True)
    with TestClient(app) as client:
        deadline = time.monotonic() + 10
        while app.state.backups.status['state'] == 'waiting' and time.monotonic() < deadline:
            time.sleep(.02)
        assert app.state.backups.status['state'] == 'ok'
        assert app.state.backups.worker and not app.state.backups.worker.done()
        assert app.state.operations.worker and not app.state.operations.worker.done()
        assert client.get('/healthz').status_code == 200
    assert app.state.backups.worker.done()
    assert app.state.operations.worker.done()
    assert app.state.service.closed


def test_naive_beijing_draw_time_needs_no_windows_timezone_database(site):
    app,_=site
    latest={**draw(),'time':datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')}
    app.state.store.save('kj',{'limit':1},{'data':[latest]})
    report=app.state.operations.collect()
    assert report['checks']['synchronization']['draw_age_seconds'] in (0,1)


def test_maintenance_health_requires_fresh_cache_and_no_transport_fault(site,monkeypatch):
    from webapp import draw_schedule, operations, service
    app,client=site
    zone=timezone(timedelta(hours=8))
    fixed=datetime(2026,11,12,19,25,tzinfo=zone)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)
    monkeypatch.setattr(draw_schedule,'datetime',Clock)
    monkeypatch.setattr(service,'datetime',Clock)
    monkeypatch.setattr(operations.time,'time',lambda:fixed.timestamp())
    latest={**draw(),'time':'2026-11-12 18:56:30'}
    app.state.store.save_draws([latest])
    app.state.store.save('kj',{'limit':1},{'data':[latest],'countdown':'00:00'})
    monkeypatch.setattr(service,'age_seconds',lambda stamp:0)
    monkeypatch.setattr(operations,'age_seconds',lambda stamp:0)
    report=app.state.operations.collect()['checks']['synchronization']
    assert report['ok'] and report['draw_status']['state']=='maintenance'
    public=client.get('/api/public/overview').json()
    assert not public['status']['error'] and public['status']['draw_status']['expected']
    assert public['user'] is None and public['tasks']==[]
    app.state.service.last_error='transport failed'
    assert not app.state.operations.collect()['checks']['synchronization']['ok']
    app.state.service.last_error=''
    monkeypatch.setattr(operations,'age_seconds',lambda stamp:181)
    assert not app.state.operations.collect()['checks']['synchronization']['ok']
    monkeypatch.setattr(operations,'age_seconds',lambda stamp:0)
    fixed=datetime(2026,11,12,19,40,tzinfo=zone)
    assert not app.state.operations.collect()['checks']['synchronization']['ok']


def test_disk_space_alert_does_not_change_or_delete_data(site, monkeypatch):
    from webapp import operations
    from types import SimpleNamespace
    app, _client = site
    monkeypatch.setattr(operations.shutil, 'disk_usage', lambda _path: SimpleNamespace(total=100*1024**3, free=1024**3))
    report = app.state.operations.collect()
    assert report['checks']['disk']['ok'] is False
    assert report['checks']['disk']['free_bytes'] == 1024**3
    assert app.state.store.root.exists()
