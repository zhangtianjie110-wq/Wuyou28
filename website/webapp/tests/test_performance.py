import asyncio
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from webapp.performance import RequestPerformance, PerformanceMiddleware
from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient


def test_report_requires_admin_and_never_retains_credentials_or_query(tmp_path):
    app = create_app(tmp_path / 'data', vault=MemoryVault(KEY), client_factory=SampleClient, background=False)
    app.state.store.set_password(PASSWORD)
    with TestClient(app) as client:
        assert client.get('/api/admin/performance').status_code == 401
        client.get('/not-a-route/secret-path?token=secret-query')
        client.post('/api/login', json={'password': PASSWORD})
        response = client.get('/api/admin/performance')
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        report = response.json()
        assert any(e['route'] == '/api/login' and e['status'] == 200 for e in report['recent'])
        assert any(e['route'] == 'unmatched' and e['status'] == 404 for e in report['recent'])
        assert all(e['duration_ms'] >= 0 for e in report['recent'])
        client.post('/api/register', json={'username': 'tester123', 'password': 'TestPassword1!', 'confirm_password': 'TestPassword1!'})
        assert client.get('/api/admin/performance').status_code == 403
    raw = json.dumps(report) + app.state.performance.path.read_text(encoding='utf-8')
    for secret in (KEY, PASSWORD, 'secret-query', 'secret-path', 'tester123'):
        assert secret not in raw


def test_bounded_window_rotating_log_and_disk_failure_are_nonfatal(tmp_path):
    monitor = RequestPerformance(tmp_path)
    scope = {'method': 'GET', 'route': SimpleNamespace(path='/combination/{name:path}'),
             'path_params': {'name': 'occurrences.json'}}
    for _ in range(320):
        monitor.record(scope, 200, .012, 100, 'ok')
    report = monitor.snapshot()
    assert report['total'] == 320 and len(report['recent']) == 300
    assert report['summary'][0]['p95_ms'] == 12
    assert not monitor.path.exists()
    monitor.record(scope, 503, 1.2, 30, 'service_unavailable')
    assert json.loads(monitor.path.read_text())['route'] == '/combination/occurrences.json'
    monitor.handler.maxBytes = 400
    for _ in range(20):
        monitor.record(scope, 503, 1.2, 30, 'service_unavailable')
    assert len(list(monitor.path.parent.glob('performance.jsonl*'))) == 3
    monitor.close()
    blocked = tmp_path / 'unwritable'
    blocked.write_text('not a directory')
    monitor = RequestPerformance(blocked)
    monitor.record(scope, 503, 1.2, 30, 'service_unavailable')
    assert monitor.snapshot()['log_write_failed'] is True


def test_streamed_body_counted_and_unhandled_error_propagates(tmp_path):
    monitor = RequestPerformance(tmp_path)
    async def ok(scope, receive, send):
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': b'abc', 'more_body': True})
        await send({'type': 'http.response.body', 'body': b'de'})
    sent = []
    async def send(message):
        sent.append(message)
    asyncio.run(PerformanceMiddleware(ok, monitor)({'type': 'http', 'method': 'GET'}, None, send))
    assert monitor.recent[-1]['bytes'] == 5 and len(sent) == 3
    async def broken(*args):
        raise RuntimeError('secret exception text')
    try:
        asyncio.run(PerformanceMiddleware(broken, monitor)({'type': 'http'}, None, send))
    except RuntimeError:
        pass
    else:
        raise AssertionError('middleware swallowed exception')
    assert monitor.recent[-1]['outcome'] == 'exception'
    monitor.close()
    assert 'secret exception text' not in monitor.path.read_text()
