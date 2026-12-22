"""Current public API authentication through real parsers; no upstream sends."""
import asyncio
import io
import json
import traceback
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import pytest

from app.yu28 import YU28Client, YU28Error, _NoApiRedirect
from app.yu28_openapi import RainClient
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient


class Response:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def read(self, _limit):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class Connection:
    def __init__(self):
        self.calls = []
        self.closed = False

    def request(self, method, path, headers):
        query = parse_qs(urlsplit(path).query, keep_blank_values=True)
        assert method == 'GET' and query.pop('key') == [KEY]
        assert KEY not in str(headers) and 'X-Api-Key' not in headers
        self.calls.append(path)

    def getresponse(self):
        # Synthetic server accepts only the new wire authentication above.
        payload = SampleClient(KEY)._request_json('https://yu28.top' + self.calls[-1])
        return Response(payload)

    def close(self):
        self.closed = True


@pytest.mark.parametrize('method,params,endpoint,query', [
    ('fetch_latest', {}, 'kj', {'nbr': ['1']}),
    ('fetch_text_trend', {'limit': 100}, 'kj', {'nbr': ['100']}),
    ('fetch_draw_by_issue', {'issue': '100'}, 'qh', {'nbr': ['100']}),
    ('fetch_keno', {'limit': 100}, 'keno', {'nbr': ['100']}),
    ('fetch_daily_stats', {'day': '2026-11-08'}, 'yk', {'date': ['2026-11-08']}),
    ('fetch_daily_stats', {'start': '2026-11-01', 'end': '2026-11-08'}, 'yk',
     {'from': ['2026-11-01'], 'to': ['2026-11-08']}),
    ('fetch_omission', {}, 'yl', {}),
    ('fetch_long_dragon', {}, 'cl', {}),
    ('fetch_hall', {'query': '大小 & key=other', 'category': 'big_small'}, 'dt',
     {'page': ['1'], 'pageSize': ['20'], 'sort': ['rate20_desc'], 'window': ['20'],
      'category': ['big_small'], 'q': ['大小 & key=other']}),
    ('fetch_algorithm', {'value': '#909'}, 'sf', {'id': ['909']}),
])
def test_all_selected_methods_authenticate_and_preserve_parameters(method, params, endpoint, query):
    connection = Connection()
    client = RainClient(KEY, connection_factory=lambda *a, **kw: connection)
    try:
        getattr(client, method)(**params)
        path = urlsplit(connection.calls[0])
        assert path.path == f'/api/{endpoint}.json'
        assert parse_qs(path.query) == dict(query, key=[KEY])
    finally:
        client.close()


@pytest.mark.parametrize('client_type', [YU28Client, RainClient])
@pytest.mark.parametrize('url', [
    'http://yu28.top/api/kj.json', 'https://evil.test/api/kj.json',
    'https://yu28.top.evil.test/api/kj.json', 'https://yu28.top@evil.test/api/kj.json',
    'https://user@yu28.top/api/kj.json', 'https://yu28.top:443/api/kj.json',
    'https://yu28.top/api/kj.json#secret', 'https://yu28.top/api/ds.json',
    'https://yu28.top/api/../kj.json', 'https://yu28.top/api/kj.json?key=',
    'https://yu28.top/api/kj.json?api_key=other',
    'https://yu28.top/api/kj.json?API_KEY=other',
    'https://yu28.top/api/kj.json?%6bey=other',
    'https://yu28.top/api/kj.json?apikey=other',
])
def test_untrusted_destinations_and_caller_keys_fail_before_transport(client_type, url):
    options = {'connection_factory': lambda *a, **kw: pytest.fail('connection opened')} if client_type is RainClient else {}
    client = client_type(KEY, **options)
    with patch('app.yu28._open_api_request', side_effect=AssertionError('connection opened')):
        with pytest.raises(ValueError):
            client._request_json(url)


@pytest.mark.parametrize('client_type', [YU28Client, RainClient])
@pytest.mark.parametrize('failure', ['http', 'network', 'json'])
def test_rendered_errors_do_not_disclose_query_credentials(client_type, failure, caplog):
    url = 'https://yu28.top/api/kj.json?nbr=1&key=' + KEY
    payload = {'error': {'message': 'request ' + url}}
    if client_type is YU28Client:
        error = HTTPError(url, 401, '', {}, io.BytesIO(json.dumps(payload).encode()))
        if failure == 'network':
            error = URLError(url)
        response = Response(payload)
        if failure == 'json':
            response.read = lambda n: (KEY + '\xff').encode('latin-1')
        context = patch('app.yu28._open_api_request', **({'return_value': response} if failure == 'json' else {'side_effect': error}))
        client = YU28Client(KEY)
    else:
        connection = Connection()
        response = Response(payload)
        response.status = 401
        if failure == 'json':
            response.status = 200
            response.read = lambda n: (KEY + '\xff').encode('latin-1')
        connection.getresponse = lambda: response
        if failure == 'network':
            def fail():
                raise TimeoutError(url)
            connection.getresponse = fail
        client = RainClient(KEY, connection_factory=lambda *a, **kw: connection)
        from contextlib import nullcontext
        context = nullcontext()
    with context:
        try:
            client.fetch_latest()
        except YU28Error as exc:
            rendered = ''.join(traceback.format_exception(exc))
        else:
            pytest.fail('expected error')
    assert KEY not in rendered + caplog.text
    if client_type is RainClient:
        assert connection.closed and len(connection.calls) == 1


def test_base_transport_disables_redirects():
    with patch('app.yu28.build_opener') as factory:
        factory.return_value.open.return_value = Response(SampleClient(KEY)._request_json('https://yu28.top/api/kj.json?nbr=1'))
        YU28Client(KEY).fetch_latest()
    handler = factory.call_args.args[0]
    assert isinstance(handler, _NoApiRedirect)
    assert handler.redirect_request(None, None, 302, '', {}, 'https://evil.test/') is None


def test_shared_latest_and_exact_history_use_query_auth_and_save_valid_draws(tmp_path):
    connections = []
    def factory(key):
        def connect(*a, **kw):
            connection = Connection()
            connections.append(connection)
            return connection
        return RainClient(key, connection_factory=connect)
    async def scenario():
        central = RainService(WebStore(tmp_path/'central'), MemoryVault(KEY), client_factory=factory)
        member = RainService(WebStore(tmp_path/'member'), MemoryVault(), draw_source=central)
        try:
            latest = await member.fetch('kj', {'limit': 1}, strict=True)
            history = await member.fetch('qh', {'issue': '100'}, strict=True)
            assert latest['payload']['data'][0]['nbr'] == '101'
            assert history['payload']['data'][0]['nbr'] == '100'
            assert [row['nbr'] for row in central.store.draws()['items']] == ['101', '100']
            assert not member.store.draws()['items']
            # Repeated member views use the shared server cache without another RPC.
            await member.fetch('kj', {'limit': 1}, strict=True)
            await member.fetch('qh', {'issue': '100'}, strict=True)
            assert sum(len(c.calls) for c in connections) == 2
            assert KEY not in json.dumps(latest) + json.dumps(history)
        finally:
            await member.close()
            await central.close()
    asyncio.run(scenario())
