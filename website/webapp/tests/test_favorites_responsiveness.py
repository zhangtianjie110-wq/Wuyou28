"""A busy favorites database must not block the website event loop."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import httpx
import pytest

from webapp import mobile
from webapp.condition_universe import universe
from webapp.server import COOKIE
from .test_website import site


@pytest.mark.parametrize('method', ['POST', 'PATCH'])
def test_favorite_write_lock_keeps_other_requests_responsive(site, monkeypatch, method):
    app, _ = site
    store = app.state.store
    token, csrf = store.create_session(1)
    key = next(iter(universe))
    body = {'keys': [key]} if method == 'POST' else {'key': key, 'saved': True}
    acquired, entered, release = threading.Event(), threading.Event(), threading.Event()
    original = mobile.favorites

    def observed(*args, **kwargs):
        entered.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(mobile, 'favorites', observed)

    def hold_writer():
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            acquired.set()
            assert release.wait(3), 'test writer timed out'

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://testserver',
                                    cookies={COOKIE: token}, headers={'X-CSRF-Token': csrf}) as client:
            pending = asyncio.create_task(client.request(method, '/api/combination-favorites', json=body))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                started = time.monotonic()
                health = await client.get('/healthz')
                assert health.status_code == 200
                assert time.monotonic() - started < .5
                assert not release.is_set() and not pending.done()
            finally:
                release.set()
                response = await pending
            assert response.status_code == 200, response.text
            assert response.json()['keys'] == [key]

    with ThreadPoolExecutor(max_workers=1) as pool:
        locked = pool.submit(hold_writer)
        try:
            assert acquired.wait(2)
            asyncio.run(scenario())
        finally:
            release.set()
            locked.result()
