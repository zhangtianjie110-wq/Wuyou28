import asyncio
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from webapp.operations import OperationsMonitor
from webapp.runtime_logs import log_config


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
