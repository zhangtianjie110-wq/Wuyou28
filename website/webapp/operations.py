"""Local business diagnostics, with a deliberately minimal public readiness response."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone, timedelta
import logging
import time
import shutil
from collections import deque

from .backups import database_paths, readonly
from .service import age_seconds
from .draw_schedule import draw_status, settlement_wait

log = logging.getLogger(__name__)


class OperationsMonitor:
    def __init__(self, root, service, backups, *, background=True):
        self.root, self.service, self.backups = root, service, backups
        self.background = background
        self.worker = None
        self.started_at = time.monotonic()
        self.report = {'ok': False, 'state': 'starting', 'checked_at': None, 'checks': {}}
        self.alerts = deque(maxlen=50)
        self.history_check_at=0
        self.history_check=None

    def collect(self):
        service = self.service
        sync = service.status()
        payload, stamp = service.store.cached('kj', limit=1)
        latest = (payload or {}).get('data') or []
        draw_age = None
        if latest:
            try:
                # Upstream times have Beijing timezone when no explicit offset is supplied.
                value = datetime.fromisoformat(latest[0]['time'])
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone(timedelta(hours=8)))
                draw_age = time.time() - value.timestamp()
            except (ValueError, KeyError, TypeError):
                pass
        worker_alive = bool(service.worker and not service.worker.done())
        freshness = age_seconds(stamp)
        waiting = draw_status(latest[0] if latest else None, timestamp=time.time())
        sync_ok = (not sync['sync_enabled'] or (sync['api_configured']
                   and (getattr(service, 'public_draws', None) is not None or not service.blocked) and not service.last_error
                   and 0 <= freshness < 180 and draw_age is not None
                   and (0 <= draw_age < 600 or waiting['expected'])))
        checks = {
            'synchronization': {'ok': sync_ok, 'state': sync['state'],
                                'cache_age_seconds': round(freshness) if freshness != float('inf') else None,
                                'draw_age_seconds': round(draw_age) if draw_age is not None else None,
                                'configured': sync['api_configured'], 'enabled': sync['sync_enabled'],
                                'draw_status': waiting},
            'sync_worker': {'ok': not self.background or worker_alive},
            'backup': {**self.backups.status, 'ok': self.backups.status['state'] == 'ok',
                       'worker_alive': bool(self.backups.worker and not self.backups.worker.done())},
        }
        quality = service.store.history_quality()
        checks['draw_history'] = dict(quality, ok=quality['missing_issues']==0 and quality['conflicts']==0,
            repair_enabled=service.repair_history,
            worker_alive=bool(service.history_worker and not service.history_worker.done()))
        if self.background and not checks['backup']['worker_alive']:
            checks['backup']['ok'] = False
        runtime=getattr(self,'combination_runtime',None)
        if self.background and runtime is not None:
            alive=bool(runtime.worker and not runtime.worker.done())
            checks['combination_data']={'ok':alive and not runtime.history_error and age_seconds(runtime.history_checked)<45
                and bool(runtime.report.get('ready')),
                'worker_alive':alive,'last_issue':runtime.history_version,'error':runtime.history_error,
                'model_state':runtime.report.get('state')}
            if hasattr(runtime,'occurrence_index'):
                interval=300 if self.history_check and self.history_check['ok'] else 15
                if self.history_check is None or time.monotonic()-self.history_check_at>=interval:
                    from .history_integrity import check_history
                    self.history_check=check_history(runtime.store,requires_full=getattr(runtime,'requires_full_occurrence_history',False))
                    self.history_check_at=time.monotonic()
                checks['history_integrity']=self.history_check
                stats=getattr(getattr(self,'condition_catalog',None),'history_stats',None)
                if stats is not None:
                    signature=stats.signature
                    index=runtime.occurrence_index
                    current=(signature is not None and str(signature[1])==str(runtime.history_version)
                             and stats.source_signature==index.source_signature
                             and index.source_signature is not None
                             and index.archive_stamp()==index.source_signature[1]
                             and not runtime.history_error and not quality['conflicts'])
                    checks['condition_statistics']=dict(ok=bool(current),state='current' if current else 'waiting',
                        through=str(signature[1]) if signature else None,target=runtime.history_version,
                        worker_alive=bool(stats.worker and stats.worker.is_alive()))
        catalog=getattr(self,'condition_catalog',None)
        if self.background and catalog is not None:
            alive=bool(catalog.worker and not catalog.worker.done())
            checks['condition_catalog']=dict(ok=alive and bool(catalog.report.get('ready')),worker_alive=alive)
        pending, old, uncertain, count = 0, 0, 0, 0
        for path in database_paths(self.root):
            with closing(readonly(path)) as db:
                db.execute('SELECT 1 FROM config LIMIT 1').fetchone()
                # Read counts only: diagnostics never arm tasks or poll Telegram.
                rows = db.execute("SELECT created_at, delivery, acceptance, issue, pnl FROM web_task_orders WHERE pnl IS NULL "
                                  "AND delivery!='NOT_SENT' AND acceptance!='REJECTED'").fetchall()
                pending += len(rows)
                for item in rows:
                    item = dict(zip(('created_at','delivery','acceptance','issue','pnl'), item))
                    created, delivery = item['created_at'], item['delivery']
                    age = age_seconds(created)
                    old += int(age > 900 and not settlement_wait(dict(item), latest[0] if latest else None, timestamp=time.time()))
                    uncertain += int(delivery == 'UNKNOWN' or (delivery == 'SUBMITTING' and age > 120))
                count += 1
        checks['databases'] = {'ok': count > 0, 'count': count}
        checks['settlements'] = {'ok': not old and not uncertain, 'pending': pending,
                                 'older_than_15_minutes': old, 'uncertain': uncertain}
        disk = shutil.disk_usage(self.root)
        checks['disk'] = {'ok': disk.free >= max(2 * 1024**3, disk.total * .05),
                          'free_bytes': disk.free, 'total_bytes': disk.total}
        ok = all(value['ok'] for value in checks.values())
        return {'ok': ok, 'state': 'ready' if ok else 'degraded',
                'checked_at': datetime.now(timezone.utc).isoformat(), 'checks': checks}

    async def refresh(self):
        try:
            report = await asyncio.to_thread(self.collect)
        except Exception:
            report = {'ok': False, 'state': 'degraded',
                      'checked_at': datetime.now(timezone.utc).isoformat(),
                      'checks': {'diagnostics': {'ok': False}}}
            log.exception('Website diagnostics failed')
        previous = self.report
        self.report = report
        failed = sorted(key for key, value in report['checks'].items() if not value['ok'])
        previous_failed = sorted(key for key, value in previous['checks'].items() if not value['ok'])
        if report['state'] != previous['state'] or failed != previous_failed:
            log.warning('Website readiness: %s; failed checks: %s', report['state'], ', '.join(failed) or 'none')
            self.alerts.append({'at': report['checked_at'], 'state': report['state'], 'failed': failed})

    def summary(self):
        """Admin-only reminders contain check names, never credentials or raw errors."""
        status = self.public_status()
        failed = sorted(key for key, value in self.report['checks'].items() if not value['ok'])
        if not status['ok'] and not failed:
            failed = ['diagnostics']
        return {**status, 'checked_at': self.report['checked_at'], 'failed': failed}

    def public_status(self):
        # A stalled monitor must not leave an old successful result green forever.
        if self.report['checked_at'] is None and time.monotonic() - self.started_at < 60:
            return {'ok': False, 'state': 'starting'}
        ok = self.report['ok'] and age_seconds(self.report['checked_at']) < 90
        return {'ok': ok, 'state': 'ready' if ok else 'degraded'}

    async def start(self):
        self.worker = asyncio.create_task(self._loop(), name='website-operations-monitor')

    async def _loop(self):
        while True:
            await self.refresh()
            # Recheck quickly while startup workers are populating their first results.
            # Failures remain visible; no grace period turns an unhealthy check green.
            await asyncio.sleep(2 if time.monotonic() - self.started_at < 60 else 30)

    async def close(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
