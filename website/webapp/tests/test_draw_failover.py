"""R97: Rain -> pc28fa -> kj-28 failover; one failed source never stops draws."""
import asyncio
from datetime import timedelta

import pytest

from app.yu28 import YU28Error, parse_latest_response
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from webapp.tests.samples import KEY
from webapp.tests.test_public_draws import Upstream, build_truth, row


class Rain:
    """Fake keyed Rain client over the same truth table (full seconds)."""
    def __init__(self, truth, state):
        self.truth, self.state = truth, state

    def _draw(self, issue):
        return parse_latest_response(dict(countdown='01:00', data=[row(self.truth, issue)]))

    def fetch_text_trend(self, limit=1):
        self.state['calls'] += 1
        if self.state['down']:
            raise YU28Error('API Key 无效或未授权', 401)
        top = self.state['latest']
        return dict(countdown='01:00', data=[self._draw(i) for i in range(top, top - limit, -1)])

    def fetch_draw_by_issue(self, issue):
        self.state['calls'] += 1
        if self.state['down']:
            raise YU28Error('YU28 服务暂时不可用', 503)
        return self._draw(int(issue))

    def close(self):
        pass

    def __getattr__(self, name):  # algorithm endpoints are not used here
        if name.startswith('fetch_'):
            return lambda **_: (_ for _ in ()).throw(AssertionError(name))
        raise AttributeError(name)


def setup(tmp_path, *, latest=3519330, rain_latest=None, rain_down=False):
    truth = build_truth()
    up = Upstream(truth, latest, truth[latest][0] + timedelta(seconds=30))
    store = WebStore(tmp_path / 'data')
    store.save_draws([row(truth, i) for i in range(3519300, 3519320)])
    svc = RainService(store, MemoryVault(KEY), repair_history=True, legacy_polling=False)
    state = dict(down=rain_down, latest=rain_latest or latest, calls=0)
    svc.factory = lambda key: Rain(truth, state)
    svc.public_draws.get, svc.public_draws.now = up.get, up.now
    return truth, up, store, svc, state


def live(svc):
    with svc.store.connect() as db:  # bypass the 1-second response cache between calls
        db.execute("UPDATE responses SET captured_at='2020-01-01T00:00:00+00:00'")
    async def go():
        return (await svc.fetch('kj', {'limit': 1}, force=True, strict=True))['payload']
    return asyncio.run(go())


def test_rain_is_primary_when_healthy(tmp_path, monkeypatch):
    truth, up, store, svc, state = setup(tmp_path)
    monkeypatch.setattr('time.time', lambda: truth[3519330][0].timestamp() - 8*3600 + 30)
    assert live(svc)['data'][0]['nbr'] == '3519330'
    assert svc.draw_source_used == 'rain' and state['calls'] == 1 and not up.calls
    asyncio.run(svc.close())


def test_rain_failure_falls_back_without_blocking(tmp_path):
    truth, up, store, svc, state = setup(tmp_path, rain_down=True)
    payload = live(svc)
    assert payload['data'][0] == {**row(truth, 3519330), 'countdown': payload['countdown']}
    assert svc.draw_source_used == 'pc28fa' and not svc.blocked and svc.last_error == ''
    assert svc.status()['state'] != 'error' and svc.status()['rain_draw_error']
    calls = state['calls']
    live(svc)  # inside the back-off window Rain is not retried
    assert state['calls'] == calls
    svc.rain_draw_retry_at = 0; state['down'] = False
    live(svc)
    assert state['calls'] == calls + 1
    asyncio.run(svc.close())


def test_stalled_rain_feed_switches_to_newer_public_draw(tmp_path, monkeypatch):
    truth, up, store, svc, state = setup(tmp_path, latest=3519330, rain_latest=3519320)
    # Real clock 30 s after the 3519330 draw: Rain's 3519320 is ~35 minutes old.
    monkeypatch.setattr('time.time', lambda: truth[3519330][0].timestamp() - 8*3600 + 30)
    assert live(svc)['data'][0]['nbr'] == '3519330' and svc.draw_source_used == 'pc28fa'
    asyncio.run(svc.close())


def test_rain_and_pc28fa_down_uses_kj28(tmp_path):
    truth, up, store, svc, state = setup(tmp_path, latest=3519321, rain_down=True)
    up.primary_down = True
    payload = live(svc)
    assert payload['data'][0] == {**row(truth, 3519321), 'countdown': payload['countdown']}
    assert svc.draw_source_used == 'kj28'
    asyncio.run(svc.close())


def test_all_sources_down_keeps_last_saved_draw_readable(tmp_path):
    truth, up, store, svc, state = setup(tmp_path, rain_down=True)
    up.primary_down = up.backup_down = True
    async def go():
        with pytest.raises(Exception):
            await svc.fetch('kj', {'limit': 1}, force=True, strict=True)
        # Pages and the app read the saved history; nothing is erased.
        return store.draws(page_size=1)['items'][0]['nbr']
    assert asyncio.run(go()) == '3519319'
    assert not svc.blocked
    asyncio.run(svc.close())


def test_history_repair_falls_back_when_rain_down(tmp_path, monkeypatch):
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK', 'off')
    truth, up, store, svc, state = setup(tmp_path, rain_down=True)
    store.save_draws([row(truth, 3519330)])
    async def go():
        for _ in range(30):
            if not await svc.repair_one():
                break
    asyncio.run(go())
    assert store.history_quality()['missing_issues'] == 0
    saved = {r['nbr']: r['time'] for r in store.draws(page_size=100)['items']}
    assert all(saved[str(i)] == row(truth, i)['time'] for i in range(3519300, 3519331))
    asyncio.run(svc.close())
