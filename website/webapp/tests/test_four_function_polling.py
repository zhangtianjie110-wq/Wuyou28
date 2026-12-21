import asyncio
import re

from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from webapp.tests.samples import KEY, SampleClient
from webapp.tests.test_website import site


def test_main_assets_and_account_workers_have_no_retired_background_jobs(site):
    app, client = site
    assert not app.state.service.legacy_polling
    assert not app.state.service.warm_hall
    worker = app.state.account_context(2)[1]
    assert not worker.legacy_polling and not worker.warm_hall
    html = client.get('/').text
    for url in re.findall(r'(?:src|href)="(/static/[^" ]+)"', html):
        assert client.get(url).status_code == 200, url
    for name in ('home.js', 'statistics.js', 'omission.js', 'streaks.js',
                 'scheme-editor.js', 'flight.js', 'hall-backtest.js', 'free-prediction.js'):
        assert client.get('/static/' + name).status_code == 404


def test_four_function_polling_skips_retired_statistics_and_watches(tmp_path):
    async def scenario():
        service = RainService(WebStore(tmp_path), MemoryVault(KEY),
                              client_factory=SampleClient, legacy_polling=False)
        calls = []
        complete = asyncio.Event()
        original = service.fetch
        async def fetch(endpoint, params, **kwargs):
            calls.append(endpoint)
            result = await original(endpoint, params, **kwargs)
            if params.get('limit') == 100:
                complete.set()
            return result
        service.fetch = fetch
        # A saved algorithm must not activate retired prediction polling.
        service.store.watches = lambda: [{'algorithm_id': 1, 'enabled': True}]
        try:
            await service.start()
            await asyncio.wait_for(complete.wait(), 3)
            await asyncio.sleep(0)
            assert calls == ['kj', 'kj']
            assert service.statistics_refresh is None
            assert service.hall_warmup is None
        finally:
            await service.close()
    asyncio.run(scenario())
