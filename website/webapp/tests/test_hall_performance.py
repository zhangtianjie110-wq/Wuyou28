"""Cache latency, retry suppression and isolation of foreground hall reads."""
import asyncio
import threading
import time

import pytest

from app.yu28 import YU28Error
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient, algorithm


def params(category='big_small', window=20):
    return dict(page=1,page_size=20,sort=f'rate{window}_desc',window=window,
                category=category,query='')


def directory(options):
    return dict(items=[dict(algorithm(909),category=options['category'])],total=1,
                page=1,pageSize=20,sort=options['sort'])


def test_warmup_matches_browser_keys_and_is_shared_only(tmp_path):
    calls=[]

    class Client(SampleClient):
        def fetch_hall(self, **options):
            calls.append(options)
            return directory(options)

    async def scenario():
        shared=RainService(WebStore(tmp_path/'shared'),MemoryVault(KEY),client_factory=Client,warm_hall=True)
        private=RainService(WebStore(tmp_path/'private'),MemoryVault(KEY),client_factory=Client)
        try:
            private._schedule_hall_warmup()
            assert private.hall_warmup is None
            shared._schedule_hall_warmup()
            deadline=time.monotonic()+3
            while len(calls)<8 and time.monotonic()<deadline:
                await asyncio.sleep(.01)
            expected=[params(category,window) for window in (20,100)
                      for category in ('big_small','odd_even','combo_predict','kill_group')]
            assert calls==expected
            # Each page read hits the exact startup cache, with no upstream call.
            for options in expected:
                result=await shared.fetch('dt',options)
                assert not result['stale']
                assert result['payload']['items'][0]['category']==options['category']
            assert len(calls)==8
        finally:
            await private.close()
            await shared.close()
        assert shared.hall_warmup.done()

    asyncio.run(scenario())


def test_paused_sync_does_not_prewarm(tmp_path):
    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),warm_hall=True)
        service.store.put('sync_enabled',False)
        try:
            service._schedule_hall_warmup()
            await asyncio.sleep(.02)
            assert not service.clients
        finally:
            await service.close()
    asyncio.run(scenario())


def test_failed_refresh_preserves_snapshot_and_backs_off(tmp_path):
    calls=[]

    class OfflineClient(SampleClient):
        def fetch_hall(self, **options):
            calls.append(options)
            raise YU28Error('网络暂不可用',503)

    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=OfflineClient)
        options=params()
        snapshot=directory(options)
        service.store.save('dt',options,snapshot)
        with service.store.connect() as db:
            db.execute("UPDATE responses SET captured_at='2020-01-01T00:00:00+00:00'")
        try:
            result=await service.fetch('dt',options)
            assert result['stale'] and result['refreshing']
            await asyncio.gather(*list(service.background_refreshes.values()))
            for _ in range(15):
                result=await service.fetch('dt',options)
                assert result['payload']==snapshot and result['stale']
                assert result['error']=='网络暂不可用'
                assert 0<result['retry_after']<=5 and not result['refreshing']
            assert len(calls)==1
            retry=service.hall_retries[service._hall_key(options)]
            retry['at']=time.monotonic()-1
            await service.fetch('dt',options)
            await asyncio.gather(*list(service.background_refreshes.values()))
            assert len(calls)==2 and 5<service._hall_retry(options)[1]<=10
            service.reconfigure()
            assert not service.hall_retries
        finally:
            await service.close()
    asyncio.run(scenario())


def test_cold_failed_reads_do_not_repeat_network_timeout(tmp_path):
    calls=[]

    class OfflineClient(SampleClient):
        def fetch_hall(self, **options):
            calls.append(options)
            raise YU28Error('网络暂不可用',503)

    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=OfflineClient)
        try:
            with pytest.raises(YU28Error):
                await service.fetch('dt',params())
            for _ in range(5):
                with pytest.raises(ValueError,match='网络暂不可用'):
                    await service.fetch('dt',params())
            assert len(calls)==1
        finally:
            await service.close()
    asyncio.run(scenario())


def test_hall_cold_read_bypasses_blocked_draw_queue_and_merges_duplicates(tmp_path):
    entered,release=threading.Event(),threading.Event()
    calls=[]

    class Client(SampleClient):
        def fetch_text_trend(self, **options):
            entered.set()
            assert release.wait(4)
            return super().fetch_text_trend(**options)

        def fetch_hall(self, **options):
            calls.append(options)
            return directory(options)

    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=Client)
        draw=asyncio.create_task(service.fetch('kj',{'limit':1}))
        try:
            assert await asyncio.to_thread(entered.wait,1)
            results=await asyncio.wait_for(asyncio.gather(
                *(service.fetch('dt',params()) for _ in range(10))),1)
            assert all(result['payload']==directory(params()) for result in results)
            assert len(calls)==1
            assert not draw.done()
        finally:
            release.set()
            await draw
            await service.close()
    asyncio.run(scenario())
