from __future__ import annotations

import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import re
import logging
import os
import threading
import time

from app.yu28_openapi import RainClient, ENDPOINTS
from app.yu28_store import poll_delay
from .draw_schedule import draw_status
from . import public_draws

log = logging.getLogger(__name__)
STATISTICS_ENDPOINTS = frozenset(('yk', 'yl', 'cl'))


def age_seconds(stamp):
    try:
        return max(0, (datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds())
    except (ValueError, TypeError):
        return float('inf')


def public_error(exc):
    # Even an upstream diagnostic must never accidentally echo a credential.
    return re.sub(r'yu28_[0-9a-fA-F]{16}', '[密钥已隐藏]', str(exc))[:240]


class RainService:
    def __init__(self, store, vault, *, client_factory=RainClient, repair_history=False, warm_hall=False, legacy_polling=True, draw_source=None):
        self.store, self.vault, self.factory = store, vault, client_factory
        self.draw_source = draw_source
        self.draw_store = draw_source.store if draw_source is not None else store
        # Draws come from keyless public sources; Rain keys stay for algorithms only.
        self.public_draws = (public_draws.PublicDraws(store) if draw_source is None
            and client_factory is RainClient and public_draws.enabled() else None)
        self.rain_draw_retry_at = 0
        self.rain_draw_failures = 0
        self.rain_draw_error = ''
        self.draw_source_used = ''
        self.local = threading.local()
        self.clients = []
        self.clients_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rain-web')
        self.statistics_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rain-statistics')
        self.statistics_lock = asyncio.Lock()
        self.statistics_refresh = None
        self.history_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rain-draw-history')
        self.repair_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rain-draw-repair')
        self.history_lock = asyncio.Lock()
        self.history_refresh = None
        # Keep user-facing algorithm reads out of the draw/statistics queue.
        self.hall_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='rain-hall')
        self.prediction_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix='rain-prediction')
        self.lock = asyncio.Lock()
        # Same-algorithm reads share one fetch; unrelated predictions can load
        # together without delaying draw synchronization or other page data.
        self.prediction_locks = [asyncio.Lock() for _ in range(64)]
        self.wake = asyncio.Event()
        self.draw_listeners = set()
        # Historical recovery wakes analysis only, never live execution listeners.
        self.history_listeners = set()
        self.history_fallback_at = 0
        self.history_fallback_cache = None
        self.execution_issue = ''
        self.worker = None
        self.last_error = ''
        self.blocked = False
        self.started = time.time()
        self.failures = 0
        self.zero_reads = 0
        self.cursor = 0
        self.last_watch = 0
        self.last_stats = 0
        self.legacy_polling = legacy_polling
        self.last_issue = ''
        self.history_requested = ''
        self.history_needed = ''
        self.history_retry_at = 0
        self.history_batch_at = None
        self.repair_history = repair_history
        self.history_worker = None
        self.background_refreshes = {}
        self.hall_locks = [asyncio.Lock() for _ in range(64)]
        self.hall_retries = OrderedDict()
        self.warm_hall = warm_hall
        self.hall_warmup = None
        self.closed = False

    async def run_sync(self, func, *args, prediction=False, hall=False, statistics=False, history=False, repair=False):
        pool = self.repair_pool if repair else self.history_pool if history else self.statistics_pool if statistics else self.hall_pool if hall else (self.prediction_pool if prediction else self.pool)
        return await asyncio.get_running_loop().run_in_executor(pool, func, *args)

    async def start(self):
        if self.worker is None:
            self.worker = asyncio.create_task(self._account_loop() if self.draw_source is not None else self._loop(), name='rain-web-background')
        self._schedule_hall_warmup()
        if self.draw_source is None and self.repair_history and self.history_worker is None:
            self.history_worker = asyncio.create_task(self._history_loop(), name='rain-history-repair')

    async def close(self):
        if self.closed:
            return
        self.closed = True
        hall_jobs=[*getattr(self,'hall50_jobs',{}).values(),*getattr(self,'hall50_directory_jobs',{}).values()]
        for job in hall_jobs:
            if not job.done():job.cancel()
        if hall_jobs:
            await asyncio.gather(*hall_jobs,return_exceptions=True)
        if self.history_worker:
            self.history_worker.cancel()
            try:
                await self.history_worker
            except asyncio.CancelledError:
                pass
        if self.worker:
            self.worker.cancel()
            try:
                await self.worker
            except asyncio.CancelledError:
                pass
        if self.statistics_refresh:
            self.statistics_refresh.cancel()
            await asyncio.gather(self.statistics_refresh, return_exceptions=True)
        if self.history_refresh:
            self.history_refresh.cancel()
            await asyncio.gather(self.history_refresh, return_exceptions=True)
        refreshes=list(self.background_refreshes.values())
        for task in refreshes:
            if not task.done():task.cancel()
        if refreshes:
            await asyncio.gather(*refreshes,return_exceptions=True)
        if self.hall_warmup and not self.hall_warmup.done():
            self.hall_warmup.cancel()
            await asyncio.gather(self.hall_warmup,return_exceptions=True)
        # Drain prediction reads before closing their connections. The normal
        # queue also drains before cleanup, avoiding a socket close race.
        await asyncio.to_thread(self.prediction_pool.shutdown, wait=True, cancel_futures=True)
        await asyncio.to_thread(self.hall_pool.shutdown, wait=True, cancel_futures=True)
        await asyncio.to_thread(self.statistics_pool.shutdown, wait=True, cancel_futures=True)
        await asyncio.to_thread(self.history_pool.shutdown, wait=True, cancel_futures=True)
        await asyncio.to_thread(self.repair_pool.shutdown, wait=True, cancel_futures=True)
        await self.run_sync(self._close_clients)
        self.pool.shutdown(wait=True, cancel_futures=True)

    def _close_clients(self):
        for client in self.clients:
            client.close()
        self.clients.clear()

    def reconfigure(self):
        self.blocked = False
        self.failures = 0
        self.last_error = ''
        self.hall_retries.clear()
        self.wake.set()
        self._schedule_hall_warmup()

    def _schedule_hall_warmup(self):
        if not self.warm_hall or self.closed or (self.hall_warmup and not self.hall_warmup.done()):
            return
        try:
            loop=asyncio.get_running_loop()
        except RuntimeError:
            return
        self.hall_warmup=loop.create_task(self._warm_hall(),name='rain-hall-warmup')

    async def _warm_hall(self):
        # Match the browser's exact cache keys. Only the shared directory service
        # warms these eight first pages; private account workers never duplicate it.
        while not self.closed:
            try:
                enabled=self.store.get('sync_enabled', True) and not self.blocked and bool(self.vault.load())
            except Exception:
                enabled=False
            if enabled:
                for window in (20,100):
                    for category in ('big_small','odd_even','combo_predict','kill_group'):
                        if self.closed or self.blocked or not self.store.get('sync_enabled', True):
                            break
                        try:
                            await self.fetch('dt',dict(page=1,page_size=20,sort=f'rate{window}_desc',
                                window=window,category=category,query=''),strict=True)
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            # A network outage should not trigger eight timeouts
                            # in succession. Keep the previous good snapshots.
                            break
                    else:
                        continue
                    break
            await asyncio.sleep(60)

    @staticmethod
    def _hall_key(params):
        return tuple(sorted(params.items()))

    def _hall_retry(self, params):
        retry=self.hall_retries.get(self._hall_key(params))
        if retry is None:
            return '',0
        remaining=max(0,int(retry['at']-time.monotonic()+.999))
        return retry['error'],remaining

    def _hall_failure(self,params,error):
        key=self._hall_key(params)
        failures=min(6,self.hall_retries.get(key,{}).get('failures',0)+1)
        self.hall_retries[key]=dict(error=error,failures=failures,
            at=time.monotonic()+min(120,5*2**(failures-1)))
        self.hall_retries.move_to_end(key)
        while len(self.hall_retries)>256:
            self.hall_retries.popitem(last=False)

    def _public(self, endpoint):
        return self.public_draws is not None and endpoint in ('kj', 'qh')

    def _call_public(self, endpoint, params):
        if endpoint == 'qh':
            payload, source = self.public_draws.by_issue(params['issue'])
            if str(payload['data'][0]['nbr']) != str(params['issue']):
                raise ValueError('历史接口返回期号不匹配')
            self.store.validate_repair_time(payload['data'])
        else:
            payload, source = self.public_draws.latest(params.get('limit', 1))
        self.store.save_draws(payload['data'], source=source+':'+endpoint)
        return payload, self.store.save(endpoint, params, payload)

    def _call(self, endpoint, params):
        if self._public(endpoint):
            return self._call_draw(endpoint, params)
        return self._call_rain(endpoint, params)

    def _call_draw(self, endpoint, params):
        """Draw failover: Rain (when a key is saved) -> pc28fa.cc -> kj-28.net.

        A Rain failure, expired key or stalled feed only moves draws to the
        public sources; it never blocks pages, the app or the algorithm hall.
        """
        try:
            key = self.vault.load()
        except Exception:
            key = ''
        if key and time.monotonic() >= self.rain_draw_retry_at:
            try:
                payload, stamp = self._call_rain(endpoint, params)
                if endpoint == 'kj' and params.get('limit', 1) == 1:
                    self._require_fresh(payload)
                self.rain_draw_failures = 0
                self.draw_source_used = 'rain'
                return payload, stamp
            except Exception as exc:
                self.rain_draw_failures += 1
                self.rain_draw_retry_at = time.monotonic() + min(300, 15*2**min(self.rain_draw_failures-1, 4))
                self.rain_draw_error = public_error(exc)
                log.warning('Rain draw source failed, using public sources: endpoint=%s type=%s',
                            endpoint, type(exc).__name__)
        payload, stamp = self._call_public(endpoint, params)
        self.draw_source_used = self.public_draws.last_source
        return payload, stamp

    @staticmethod
    def _require_fresh(payload):
        from .draw_schedule import draw_at
        latest = (payload.get('data') or [None])[0]
        when = draw_at(latest)
        if when is None:
            raise ValueError('雨28 最新开奖缺少时间')
        if time.time()-when.timestamp() > 300 and not draw_status(latest)['expected']:
            raise ValueError('雨28 最新开奖已停滞，切换备用源')

    def _call_rain(self, endpoint, params):
        key = self.vault.load()
        if not key:
            raise ValueError('请先在设置中保存雨28接口密钥')
        client = getattr(self.local, 'client', None)
        if client is None or key != self.local.client_key:
            if client:
                client.close()
                with self.clients_lock:
                    self.clients.remove(client)
                self.local.client = None
            client = self.factory(key)
            self.local.client, self.local.client_key = client, key
            with self.clients_lock:
                self.clients.append(client)
        methods = {'kj': client.fetch_text_trend, 'qh': client.fetch_draw_by_issue,
                   'keno': client.fetch_keno, 'yk': client.fetch_daily_stats,
                   'yl': client.fetch_omission, 'cl': client.fetch_long_dragon,
                   'dt': client.fetch_hall, 'sf': client.fetch_algorithm}
        payload = methods[endpoint](**params)
        if endpoint == 'qh':
            if str(payload.nbr) != str(params['issue']):
                raise ValueError('历史接口返回期号不匹配')
            payload = {'countdown': payload.countdown, 'data': [payload.payload()]}
        elif endpoint == 'kj':
            payload = dict(payload, data=[row.payload() for row in payload['data']])
        if endpoint in ('kj', 'qh'):
            if endpoint=='qh':
                self.store.validate_repair_time(payload['data'])
            self.store.save_draws(payload['data'],source='rain:'+endpoint)
        stamp = self.store.save(endpoint, params, payload)
        if self.legacy_polling and endpoint == 'kj' and params.get('limit') == 1:
            self.store.capture_local_forecasts(payload)
        return payload, stamp

    async def fetch(self, endpoint, params, *, force=False, strict=False):
        if endpoint not in ENDPOINTS:
            raise ValueError('此接口未启用')
        if self.draw_source is not None and endpoint in ('kj', 'qh', 'keno'):
            return await self.draw_source.fetch(endpoint, params, force=force, strict=strict)
        ttl = {'kj': 10, 'qh': 86400, 'keno': 30, 'yk': 120, 'yl': 60, 'cl': 60, 'dt': 20, 'sf': 10}[endpoint]
        payload, stamp = self.store.cached(endpoint, **params)
        if payload is not None and age_seconds(stamp) < (1 if force else ttl):
            return dict(payload=payload, captured_at=stamp, stale=False, error='')
        # The algorithm hall is a read-heavy page. Its last successful page is
        # useful while the upstream is slow, so serve it immediately and refresh
        # the exact query once in the background instead of making the browser
        # wait for a network timeout before it can render.
        if endpoint == 'dt' and payload is not None and not force and not strict:
            self._refresh_in_background(endpoint,params)
            error,retry_after=self._hall_retry(params)
            task=self.background_refreshes.get((endpoint,self._hall_key(params)))
            return dict(payload=payload,captured_at=stamp,stale=True,
                error=self.last_error if self.blocked else error,retry_after=retry_after,
                refreshing=bool(task and not task.done()))
        if endpoint == 'sf':
            lock = self.prediction_locks[int(params['value']) % len(self.prediction_locks)]
        elif endpoint == 'dt':
            lock=self.hall_locks[hash(self._hall_key(params))%len(self.hall_locks)]
        elif endpoint in STATISTICS_ENDPOINTS:
            lock = self.statistics_lock
        elif endpoint == 'kj' and params.get('limit', 1) != 1:
            lock = self.history_lock
        else:
            lock = self.lock
        async with lock:
            payload, stamp = self.store.cached(endpoint, **params)
            if payload is not None and age_seconds(stamp) < (1 if force else ttl):
                return dict(payload=payload, captured_at=stamp, stale=False, error='')
            if self.blocked and not self._public(endpoint):
                if payload is not None and not strict:
                    return dict(payload=payload, captured_at=stamp, stale=True, error=self.last_error)
                raise ValueError(self.last_error or '接口已暂停，请更新密钥')
            if endpoint == 'dt':
                error,retry_after=self._hall_retry(params)
                if retry_after:
                    raise ValueError(error or '算法列表稍后自动重试')
            try:
                payload, stamp = await self.run_sync(self._call, endpoint, params,
                    prediction=endpoint == 'sf', hall=endpoint == 'dt', statistics=endpoint in STATISTICS_ENDPOINTS,
                    history=endpoint == 'kj' and params.get('limit', 1) != 1)
                # An unrelated successful read cannot clear a real draw failure.
                if endpoint == 'kj' and params.get('limit', 1) == 1 and (self._public(endpoint) or not self.blocked):
                    self.last_error = ''
                    issue=str(payload['data'][0]['nbr']) if payload.get('data') else ''
                    if issue and issue!=self.execution_issue:
                        self.execution_issue=issue
                        for listener in tuple(self.draw_listeners):
                            try:listener()
                            except Exception:pass  # A listener cannot invalidate a saved draw.
                if endpoint == 'dt':
                    self.hall_retries.pop(self._hall_key(params),None)
                return dict(payload=payload, captured_at=stamp, stale=False, error='')
            except Exception as exc:
                error = public_error(exc)
                if endpoint == 'dt':
                    self._hall_failure(params,error)
                if getattr(exc, 'status', None) in (400, 401, 403) and not self._public(endpoint):
                    self.blocked = True
                if (endpoint == 'kj' and params.get('limit', 1) == 1) or self.blocked:
                    self.last_error = error
                if payload is not None and not strict:
                    return dict(payload=payload, captured_at=stamp, stale=True, error=error)
                raise

    def _refresh_in_background(self,endpoint,params):
        if self.closed or self.blocked or (endpoint=='dt' and self._hall_retry(params)[1]):
            return
        key=(endpoint,tuple(sorted(params.items())))
        task=self.background_refreshes.get(key)
        if task is not None and not task.done():return
        async def refresh():
            try:
                await self.fetch(endpoint,params,force=True,strict=True)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Keep serving the last good directory. The next page request
                # can schedule another refresh without exposing a transient error.
                pass
            finally:
                if self.background_refreshes.get(key) is asyncio.current_task():
                    self.background_refreshes.pop(key,None)
        task=asyncio.create_task(refresh(),name='rain-hall-refresh')
        self.background_refreshes[key]=task

    def _schedule_statistics(self):
        if self.closed or self.blocked or (self.statistics_refresh and not self.statistics_refresh.done()):
            return
        async def refresh():
            for endpoint in ('yk', 'yl', 'cl'):
                if self.closed or self.blocked or not self.store.get('sync_enabled', True):
                    break
                try:
                    await self.fetch(endpoint, {}, force=True, strict=True)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning('Auxiliary upstream read failed: endpoint=%s type=%s', endpoint, type(exc).__name__)
                    # Keep cached statistics; a failed optional read must not hold
                    # the latest draw queue or create a burst of more timeouts.
                    break
        self.statistics_refresh = asyncio.create_task(refresh(), name='rain-statistics-refresh')

    def _schedule_history_batch(self, issue, *, recheck=False):
        if (self.closed or self.blocked or (not recheck and self.history_requested == issue)
                or (recheck and self.history_batch_at is not None and time.monotonic()-self.history_batch_at < 30)
                or time.monotonic() < self.history_retry_at
                or (self.history_refresh and not self.history_refresh.done())):
            return
        async def refresh():
            try:
                await self.fetch('kj', {'limit': 100}, force=True, strict=True)
                quality = await self.run_sync(self.store.history_quality, history=True)
                await asyncio.to_thread(self.store.recovery_state,'batch',state='waiting-source' if quality['missing_issues'] else 'complete',
                    last_success_at=time.time(),missing_issues=quality['missing_issues'],through=quality['latest'])
                self.history_batch_at = time.monotonic()
                self.history_requested = issue
                if self.history_needed == issue:
                    self.history_needed = ''
                self.history_retry_at = 0
                self._notify_history()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.history_retry_at = time.monotonic() + 30
                await asyncio.to_thread(self.store.recovery_state,'batch',state='error',error=public_error(exc),
                                        retry_after_seconds=30)
                log.warning('Draw history batch failed: type=%s', type(exc).__name__)
        self.history_refresh = asyncio.create_task(refresh(), name='rain-draw-history-refresh')

    async def _refresh_watches(self):
        if time.time()-self.last_watch < 10:
            return
        watches = ([row['algorithm_id'] for row in self.store.watches() if row['enabled']]
                   if self.legacy_polling else [])
        watches = list(dict.fromkeys(watches))
        for offset in range(min(8, len(watches))):
            identity = watches[(self.cursor+offset) % len(watches)]
            try:
                await self.fetch('sf', {'value': identity}, force=True, strict=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Auxiliary upstream read failed: endpoint=sf type=%s', type(exc).__name__)
                if self.blocked:
                    break
        self.cursor += 8
        self.last_watch = time.time()

    async def _account_loop(self):
        # All current pages and combination executions read central draws.
        # Idle accounts perform no upstream requests and need no draw API key.
        while True:
            try:
                if self.store.get('sync_enabled', True) and not self.blocked:
                    await self._refresh_watches()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning('Account settlement refresh failed: type=%s', type(exc).__name__)
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=10)
                self.wake.clear()
            except asyncio.TimeoutError:
                pass

    async def _loop(self):
        while True:
            delay = 15
            try:
                if self.store.get('sync_enabled', True) and (self.public_draws is not None or not self.blocked):
                    previous = self.store.draws(page_size=2)['items']
                    result = await self.fetch('kj', {'limit': 1}, force=True, strict=True)
                    payload = result['payload']
                    self.failures = 0
                    issue = payload['data'][0]['nbr']
                    changed = issue != self.last_issue
                    self.last_issue = issue
                    if changed:
                        self.zero_reads = 0
                    elif payload['countdown'] in ('00:00', '00:00:00'):
                        self.zero_reads += 1
                    delay = poll_delay(payload['countdown'], self.zero_reads)
                    # A timely stream already saves every draw. Only bootstrap
                    # or a forward gap needs a costly recent-history request.
                    if len(previous) < 2 or int(issue) > int(previous[0]['nbr']) + 1:
                        self.history_needed = issue
                    if self.history_needed:
                        self._schedule_history_batch(self.history_needed)
                    if self.legacy_polling and (changed or time.time()-self.last_stats >= 180):
                        self._schedule_statistics()
                        self.last_stats = time.time()
                    await self._refresh_watches()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = public_error(exc)
                self.failures += 1
                delay = min(60, 5*2**min(self.failures-1, 4))
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=delay)
                self.wake.clear()
            except asyncio.TimeoutError:
                pass

    def status(self):
        try:
            configured = self.public_draws is not None or bool(self.vault.load())
        except Exception:
            configured = False
        payload, stamp = self.store.cached('kj', limit=1)
        enabled = self.store.get('sync_enabled', True)
        state = ('unconfigured' if not configured else 'paused' if not enabled else
                 'error' if self.last_error or (self.blocked and self.public_draws is None)
                 else 'online' if age_seconds(stamp)<60 else 'waiting')
        return dict(state=state, error=self.last_error, captured_at=stamp, sync_enabled=enabled,
                    draw_source=self.draw_source_used, rain_draw_error=self.rain_draw_error
                    if time.monotonic() < self.rain_draw_retry_at else '',
                    api_configured=configured, uptime_seconds=int(time.time()-self.started),
                    draw_status=draw_status(next(iter((payload or {}).get('data') or []), None)))

    async def repair_one(self):
        issue = await self.run_sync(self.store.next_history_gap, repair=True)
        if not issue:
            return False
        try:
            # Recover previously saved Rain evidence first. This needs no new
            # upstream response and never treats algorithm predictions as draws.
            restored = await self.run_sync(self._restore_cached_draw, issue, repair=True)
            payload = None
            fallback = False
            if not restored:
                try:
                    payload, _ = await self.run_sync(self._call, 'qh', {'issue': issue}, repair=True)
                except Exception as exc:
                    if getattr(exc,'status',None) not in (None,404,500,502,503,504):
                        raise
                    fallback = await self.run_sync(self._restore_public_history,issue,repair=True)
                    if not fallback:
                        raise
            if payload and payload['data'][0]['nbr'] != issue:
                raise ValueError('历史接口返回期号不匹配')
        except Exception as exc:
            await self.run_sync(self.store.history_repair_result, issue, public_error(exc), repair=True)
            await asyncio.to_thread(self.store.recovery_state,'single',state='waiting-source',issue=issue,error=public_error(exc))
            if getattr(exc, 'status', None) in (400,401,403):
                self.blocked = True
                self.last_error = public_error(exc)
        else:
            await self.run_sync(self.store.history_repair_result, issue, repair=True)
            await asyncio.to_thread(self.store.recovery_state,'single',state='recovered',issue=issue,
                                    last_success_at=time.time(),source='pc2868:history' if fallback else 'rain:saved' if restored else
                                    (self.public_draws.last_source+':qh' if self.public_draws is not None else 'rain:qh'))
            self._notify_history()
        return True

    def _notify_history(self):
        for listener in tuple(self.history_listeners):
            try:
                listener()
            except Exception:
                log.exception('History analysis notification failed')

    def _restore_public_history(self, issue):
        if os.environ.get('WUYOU28_HISTORY_FALLBACK','on').lower() == 'off':
            return False
        from .history_fallback import PublicHistoryClient, SOURCE, URL, verified_repair
        client = PublicHistoryClient()
        try:
            # The incident's original response ships with the release, so these
            # nineteen results do not depend on either website staying online.
            rows,fingerprint = client.snapshot()
            candidates,overlaps = verified_repair(self.store,rows,issue)
            if not candidates:
                if time.monotonic()-self.history_fallback_at >= 60:
                    self.history_fallback_at = time.monotonic()
                    self.history_fallback_cache = client.fetch()
                if not self.history_fallback_cache:
                    return False
                rows,fingerprint = self.history_fallback_cache
                candidates,overlaps = verified_repair(self.store,rows,issue)
            if not candidates:
                return False
            self.store.save_draws(candidates,source=SOURCE)
            self.store.recovery_state('fallback',state='recovered',source=SOURCE,url=URL,
                payload_sha256=fingerprint,overlap_count=overlaps,
                recovered_issues=[r['nbr'] for r in candidates],last_success_at=time.time())
            return True
        except Exception as exc:
            self.store.recovery_state('fallback',state='rejected',issue=issue,error=public_error(exc))
            return False

    def _restore_cached_draw(self, issue):
        rows=self.store.cached_history_draws(issue)
        if not rows:return False
        try:
            self.store.validate_repair_time(rows)
        except ValueError as exc:
            self.store.recovery_state('saved',state='invalid',issue=issue,error=public_error(exc))
            return False
        self.store.save_draws(rows,source='rain:saved')
        return True

    async def _history_loop(self):
        while True:
            delay = 10
            try:
                if self.store.get('sync_enabled', True) and (self.public_draws is not None
                        or (not self.blocked and self.vault.load())):
                    if await self.repair_one():
                        delay = 3
                    # A successful HTTP history response can still contain gaps.
                    # Recheck the recent batch while individual issues back off;
                    # recovered upstream rows then arrive together, without a
                    # restart or waiting for every per-issue retry to expire.
                    if self.history_batch_at is None or time.monotonic()-self.history_batch_at >= 30:
                        quality = await self.run_sync(self.store.history_quality, history=True)
                        if quality['missing_issues']:
                            self._schedule_history_batch(quality['latest'], recheck=True)
            except asyncio.CancelledError:
                raise
            except Exception:
                # History repair must not stop live updates. Persistent per-issue
                # errors are stored separately and retried with bounded backoff.
                delay = 60
            await asyncio.sleep(delay)

    def watches(self):
        latest = self.draw_store.draws(page_size=1)['items']
        issue = str(int(latest[0]['nbr'])+1) if latest else ''
        _, draw_stamp = self.draw_store.cached('kj', limit=1)
        waiting = draw_status(latest[0] if latest else None)
        output = []
        for watch in self.store.watches():
            if not watch['enabled']:
                continue
            detail, stamp = self.store.cached('sf', value=watch['algorithm_id'])
            state, rate = '等待更新', None
            if detail:
                hits, total = map(int,detail['hit'+str(watch['window'])].split('/'))
                rate = round(hits/total*100, 1) if total else None
                if waiting['expected'] and age_seconds(draw_stamp)<=60:
                    state = waiting['message']
                elif age_seconds(draw_stamp)>60:
                    state = '开奖数据已过期'
                elif age_seconds(stamp)>60:
                    state = '数据已过期'
                elif detail.get('predictNbr') != issue:
                    state = '等待下期预测'
                elif rate is None or rate < watch['min_rate']:
                    state = '未达阈值'
                else:
                    state = '达到条件'
            output.append(dict(watch, detail=detail, captured_at=stamp, state=state, rate=rate))
        return output
