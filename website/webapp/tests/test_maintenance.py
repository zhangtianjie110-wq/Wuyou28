import asyncio
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
import os

from webapp.maintenance import candidates, prune
from webapp.operations import OperationsMonitor
from webapp.runtime_logs import log_config


def test_cleanup_keeps_recent_outputs_runtime_and_backups(tmp_path, monkeypatch):
    (tmp_path / 'webapp').mkdir()
    (tmp_path / 'webapp/server.py').touch()
    now = 1800000000
    for i in range(7):
        p = tmp_path / f'.pytest-old-{i}'
        p.mkdir()
        (p / 'fake.sqlite3').write_text('test-only')
        os.utime(p / 'fake.sqlite3', (now - 900000 - i, now - 900000 - i))
        os.utime(p, (now - 900000 - i, now - 900000 - i))
    # Active output protects an old directory even if its directory timestamp is old.
    os.utime(tmp_path / '.pytest-old-5/fake.sqlite3', (now, now))
    for name in ('data', 'release-backups', 'dist/release/runtime'):
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / 'keep').write_text('keep')
    selected = candidates(tmp_path, now=now)
    assert {p.name for p in selected} == {'.pytest-old-3', '.pytest-old-4', '.pytest-old-6'}
    assert prune(tmp_path)['removed'] == []
    assert all(p.exists() for p in selected)
    monkeypatch.setattr('webapp.maintenance.time.time', lambda: now)
    result = prune(tmp_path, apply=True)
    assert set(result['removed']) == {str(p) for p in selected}
    assert (tmp_path / '.pytest-old-5/fake.sqlite3').exists()
    assert (tmp_path / 'data/keep').exists()
    assert (tmp_path / 'dist/release/runtime/keep').exists()


def test_server_log_rotates_and_has_bounded_archives(tmp_path):
    config = log_config(tmp_path)
    assert config['loggers']['uvicorn']['handlers'] == ['file']
    args = dict(config['handlers']['file'])
    args.pop('class')
    args.pop('formatter')
    assert args['maxBytes'] == 2 * 1024**2 and args['backupCount'] == 5
    handler = RotatingFileHandler(**{**args, 'maxBytes': 100})
    import logging
    try:
        for _ in range(30):
            handler.emit(logging.LogRecord('check', logging.WARNING, '', 0, 'x' * 90, (), None))
    finally:
        handler.close()
    assert len(list((tmp_path / 'logs').glob('website.log*'))) == 6


def test_admin_alert_history_is_bounded_and_records_recovery(tmp_path):
    monitor = OperationsMonitor(tmp_path, None, None)
    counter = [0]
    def collect():
        counter[0] += 1
        ok = counter[0] % 2 == 0
        return {'ok': ok, 'state': 'ready' if ok else 'degraded',
                'checked_at': datetime.now(timezone.utc).isoformat(), 'checks': {'backup': {'ok': ok}}}
    monitor.collect = collect
    async def exercise():
        for _ in range(55):
            await monitor.refresh()
    asyncio.run(exercise())
    assert len(monitor.alerts) == 50
    assert monitor.summary()['failed'] == ['backup']
    assert any(event['state'] == 'ready' for event in monitor.alerts)
