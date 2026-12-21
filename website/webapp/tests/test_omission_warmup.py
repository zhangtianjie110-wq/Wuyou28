"""Startup prewarming must neither hold HTTP readiness nor outlive shutdown."""
from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import KEY,SampleClient


@pytest.mark.parametrize('failed',[False,True])
def test_warmup_is_background_read_and_shutdown_drains_it(tmp_path,monkeypatch,caplog,failed):
    entered=threading.Event();release=threading.Event()
    seen=[]
    def summary():
        entered.set()
        assert release.wait(10),'warmup test was not released'
        if failed:raise ValueError('synthetic unavailable history')
        return {}
    def history(store):
        seen.append(store)
        return SimpleNamespace(summary=summary)
    monkeypatch.setattr('webapp.next_draw_history.history',history)
    app=create_app(tmp_path/'site',vault=MemoryVault(KEY),client_factory=SampleClient,
                   background=True,legacy_history=tmp_path/'missing.db')
    for name in ('payments','service','combination_runtime','auto_simulation','backups','operations','notifications'):
        component=getattr(app.state,name)
        monkeypatch.setattr(component,'start',AsyncMock())
        monkeypatch.setattr(component,'close',AsyncMock())
    client=TestClient(app)
    client.__enter__()
    try:
        assert entered.wait(5)
        assert client.get('/healthz').status_code==200
        assert seen==[app.state.store]
        with ThreadPoolExecutor(1) as executor:
            stopping=executor.submit(client.__exit__,None,None,None)
            try:assert not stopping.done()
            finally:release.set()
            stopping.result(timeout=10)
    finally:
        release.set()
    if failed:assert 'Omission history warmup failed' in caplog.text
