import asyncio
import threading
import pytest
from app.yu28 import YU28Error
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from webapp.tests.samples import SampleClient, KEY


def test_slow_statistics_does_not_block_draw_reads_and_refresh_is_single(tmp_path):
    entered, release = threading.Event(), threading.Event()
    class Client(SampleClient):
        def fetch_daily_stats(self, **kwargs):
            entered.set()
            assert release.wait(5)
            raise YU28Error('optional statistics unavailable',503)
    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=Client)
        try:
            service._schedule_statistics()
            job=service.statistics_refresh
            assert await asyncio.to_thread(entered.wait,2)
            service._schedule_statistics()
            assert service.statistics_refresh is job
            result=await asyncio.wait_for(service.fetch('kj',{'limit':1},strict=True),1)
            assert result['payload']['data'] and service.status()['state']=='online'
            release.set()
            await job
            assert service.status()['error']==''
        finally:
            release.set()
            await service.close()
    asyncio.run(scenario())


def test_optional_failures_keep_their_own_error_without_draw_alarm(tmp_path):
    class Client(SampleClient):
        def fetch_omission(self):
            raise YU28Error('optional unavailable',503)
    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=Client)
        try:
            await service.fetch('kj',{'limit':1})
            service.store.save('yl',{}, {'data':{'大':2}})
            with service.store.connect() as db:
                db.execute("UPDATE responses SET captured_at='2020-01-01T00:00:00+00:00' WHERE key LIKE 'yl:%'")
            result=await service.fetch('yl',{},force=True)
            assert result['stale'] and result['error']=='optional unavailable'
            assert service.status()['state']=='online'
        finally: await service.close()
    asyncio.run(scenario())


def test_unrelated_success_cannot_clear_draw_or_auth_failure(tmp_path):
    class Client(SampleClient):
        def fetch_text_trend(self, **kwargs):
            raise YU28Error('draw unavailable',503)
    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=Client)
        try:
            with pytest.raises(YU28Error):await service.fetch('kj',{'limit':1},strict=True)
            await service.fetch('yl',{})
            assert service.status()['state']=='error'
            assert service.status()['error']=='draw unavailable'
        finally:await service.close()
    asyncio.run(scenario())


def test_optional_auth_failure_still_blocks_service(tmp_path):
    class Client(SampleClient):
        def fetch_omission(self):raise YU28Error('unauthorized',401)
    async def scenario():
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=Client)
        try:
            with pytest.raises(YU28Error):await service.fetch('yl',{},strict=True)
            assert service.blocked and service.status()['state']=='error'
            with pytest.raises(ValueError):await service.fetch('kj',{'limit':1})
        finally:await service.close()
    asyncio.run(scenario())
