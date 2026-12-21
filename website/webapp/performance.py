"""Bounded request diagnostics; never retain URLs, identities or payloads."""
from collections import deque
from datetime import datetime, timezone
import json
from logging.handlers import RotatingFileHandler
import logging
from pathlib import Path
import time


class RequestPerformance:
    def __init__(self, root):
        self.recent = deque(maxlen=300)
        self.total = 0
        self.failed = 0
        self.log_failed = False
        self.handler = None
        self.path = Path(root) / 'diagnostics' / 'performance.jsonl'

    def record(self, scope, status, elapsed, size, outcome):
        route = getattr(scope.get('route'), 'path', 'unmatched')
        if route == '/combination/{name:path}':
            name = scope.get('path_params', {}).get('name')
            if name in {'history.json', 'conditions.json', 'occurrences.json', 'strategy-status.json'}:
                route = '/combination/' + name
        method = scope.get('method')
        event = dict(at=datetime.now(timezone.utc).isoformat(), route=route,
                     method=method if method in {'GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'} else 'OTHER',
                     status=status, duration_ms=round(elapsed * 1000, 2), bytes=size, outcome=outcome)
        self.total += 1
        self.failed += int(outcome != 'ok')
        self.recent.append(event)
        # Keep fast requests in memory; persist slow requests and failures only.
        if elapsed < 1 and outcome == 'ok':
            return
        try:
            if self.handler is None:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.handler = RotatingFileHandler(self.path, maxBytes=1024*1024, backupCount=2, encoding='utf-8')
                self.handler.setFormatter(logging.Formatter('%(message)s'))
                # Handler errors must never print sensitive exception context.
                self.handler.handleError = lambda _record: setattr(self, 'log_failed', True)
            message = json.dumps(event, ensure_ascii=True, separators=(',', ':'))
            self.handler.handle(logging.LogRecord('performance', logging.INFO, '', 0, message, (), None))
        except Exception:
            self.log_failed = True

    def snapshot(self):
        groups = {}
        for event in self.recent:
            key = event['method'] + ' ' + event['route']
            groups.setdefault(key, []).append(event)
        summary = []
        for name, events in groups.items():
            times = sorted(e['duration_ms'] for e in events)
            summary.append(dict(name=name, count=len(events), failures=sum(e['outcome'] != 'ok' for e in events),
                                p95_ms=times[max(0, (len(times)*95+99)//100-1)], max_ms=times[-1]))
        return dict(total=self.total, failures=self.failed, window_limit=300,
                    log_write_failed=self.log_failed, summary=summary, recent=list(self.recent))

    def close(self):
        if self.handler:
            self.handler.close()
            self.handler = None


class PerformanceMiddleware:
    def __init__(self, app, monitor):
        self.app, self.monitor = app, monitor

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        started, status, size, outcome = time.perf_counter(), 500, 0, 'exception'

        async def measured_send(message):
            nonlocal status, size, outcome
            if message['type'] == 'http.response.start':
                status = message['status']
                outcome = ('ok' if status < 400 else 'unauthorized' if status == 401 else
                           'forbidden' if status == 403 else 'rate_limited' if status == 429 else
                           'service_unavailable' if status == 503 else 'server_error' if status >= 500 else 'client_error')
            if message['type'] == 'http.response.body':
                size += len(message.get('body', b''))
            await send(message)

        try:
            await self.app(scope, receive, measured_send)
        except BaseException:
            outcome = 'exception'
            raise
        finally:
            # Diagnostics must never change request or cancellation behavior.
            try:
                self.monitor.record(scope, status, time.perf_counter()-started, size, outcome)
            except Exception:
                self.monitor.log_failed = True
