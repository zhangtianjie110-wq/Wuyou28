"""Missing upstream draws recover without restarts or changing order evidence."""
import asyncio
from datetime import datetime, timedelta
import time
from types import SimpleNamespace

import pytest

from app.yu28 import YU28Error, parse_latest_response
from webapp.catalog_history_stats import CatalogHistoryStats
from webapp.combination_occurrences import OccurrenceIndex
from webapp.combination_runtime import CombinationRuntime, ZONE
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient
from .test_catalog_history_stats import statistics, warm_statistics
from .test_website import site, login


def draw(issue):
    stamp=datetime(2026,11,29,14,23,30)+timedelta(seconds=(issue-3512394)*210)
    return dict(nbr=str(issue),time=str(stamp),number='1+2+3=6',combination='小双')


def test_actual_gap_range_has_bounded_retries_including_old_installations(tmp_path):
    store=WebStore(tmp_path)
    store.save_draws([draw(3512394),draw(3512414)])
    quality=store.history_quality()
    assert quality['missing_issues']==19
    assert quality['gaps']==[dict(first='3512395',last='3512413',count=19)]
    for _ in range(15):store.history_repair_result('3512413','upstream unavailable')
    with store.connect() as db:
        at=db.execute('SELECT retry_at FROM history_repairs').fetchone()[0]
        assert 0<at-time.time()<=300
        db.execute('UPDATE history_repairs SET retry_at=?',(time.time()+60000,))
    # Unseen gaps take priority; the old deferred retry becomes eligible after
    # other gaps are waiting, rather than starving them.
    assert store.next_history_gap()=='3512412'
    for issue in range(3512395,3512413):store.history_repair_result(str(issue),'404')
    assert store.next_history_gap()=='3512413'


def test_history_response_must_match_before_any_draw_or_cache_write(tmp_path):
    class WrongClient(SampleClient):
        def fetch_draw_by_issue(self,issue):
            return parse_latest_response(dict(countdown='',data=[draw(3512420)]))
    async def scenario():
        store=WebStore(tmp_path);store.save_draws([draw(3512394),draw(3512414)])
        service=RainService(store,MemoryVault(KEY),client_factory=WrongClient)
        with store.connect() as db:before=[tuple(r) for r in db.execute('SELECT * FROM draws ORDER BY nbr')]
        try:
            assert await service.repair_one()
            with store.connect() as db:
                assert [tuple(r) for r in db.execute('SELECT * FROM draws ORDER BY nbr')]==before
                assert db.execute("SELECT count(*) FROM responses WHERE key LIKE 'qh:%'").fetchone()[0]==0
            assert store.history_quality()['missing_issues']==19
        finally:await service.close()
    asyncio.run(scenario())


def test_404_batch_retries_and_recovered_rows_resume_catalog_and_occurrences(tmp_path,monkeypatch):
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB',str(tmp_path/'absent.sqlite3'))
    available=[False];calls=[]
    class Client(SampleClient):
        def fetch_draw_by_issue(self,issue):
            if not available[0]:raise YU28Error('not yet available',404)
            return parse_latest_response(dict(countdown='',data=[draw(int(issue))]))
        def fetch_text_trend(self,limit=1):
            calls.append(limit)
            issues=range(3512414,3512393,-1) if available[0] else (3512414,3512394)
            return dict(countdown='',data=[parse_latest_response(dict(countdown='',data=[draw(i)])) for i in issues])
    async def scenario():
        store=WebStore(tmp_path/'data');store.save_draws([draw(3512394)])
        seed=[[3512394,draw(3512394)['time'],'1+2+3',6]]
        config=dict(key='p0,p0:1|1',types=['p0','p0'],seq=['1','1'],theory=.01)
        runtime=CombinationRuntime(store,seed=dict(routes=[dict(config=config)]),history_seed=seed,
                                   clock=lambda:datetime(2026,11,29,16,tzinfo=ZONE))
        runtime.refresh();assert runtime.report['ready']
        store.save_draws([draw(3512414)])
        runtime.refresh()
        assert not runtime.report['ready']
        assert '3512395—3512413' in runtime.history_error
        service=RainService(store,MemoryVault(KEY),client_factory=Client,repair_history=True,legacy_polling=False)
        index=OccurrenceIndex(runtime);runtime.occurrence_index=index
        catalog=SimpleNamespace(store=store,runtime=runtime)
        stats=CatalogHistoryStats(catalog)
        try:
            # Neither order evidence nor unrelated configuration is touched by recovery.
            store.put('web_order_recovery:sent',dict(status='UNKNOWN',nonce=123))
            with store.connect() as db:
                protected={t:[tuple(r) for r in db.execute('SELECT * FROM '+t)] for t in
                           ('web_task_orders','web_task_runs','task_records','schemes','tasks')}
            assert await service.repair_one()
            assert not service.blocked and stats.request() is None
            service._schedule_history_batch('3512414',recheck=True)
            await service.history_refresh
            assert store.history_quality()['missing_issues']==19
            previous=service.history_refresh
            service._schedule_history_batch('3512414',recheck=True)
            assert service.history_refresh is previous  # No unbounded request burst.
            available[0]=True
            service.history_batch_at=time.monotonic()-61
            with store.connect() as db:
                db.execute("UPDATE responses SET captured_at='2020-01-01T00:00:00+00:00'")
            service._schedule_history_batch('3512414',recheck=True)
            await service.history_refresh
            assert calls==[100,100] and store.history_quality()['missing_issues']==0
            runtime.refresh();assert runtime.report['ready'] and runtime.history_error is None
            index.build(config)
            assert index.result(config,0)['total']==10
            stats._scan()
            from webapp.condition_universe import universe
            assert len(stats.snapshot)==len(universe)
            assert stats.snapshot['sum,sum:9|2']['appearanceCount']==0
            assert store.get('web_order_recovery:sent')==dict(status='UNKNOWN',nonce=123)
            with store.connect() as db:
                for t,rows in protected.items():assert [tuple(r) for r in db.execute('SELECT * FROM '+t)]==rows
        finally:
            stats.close();index.close();await service.close();runtime.history_reads.close()
    asyncio.run(scenario())


def test_old_statistics_never_claim_current_during_live_history_gap(statistics):
    engine,index,requests,_=warm_statistics(statistics)
    assert engine.request() is engine.snapshot
    engine.catalog.runtime.history_error='缺少3512395—3512413'
    assert engine.request() is None
    engine.catalog.runtime.history_error=None
    assert engine.request() is engine.snapshot


def test_background_worker_rechecks_gaps_even_while_individual_retries_wait(tmp_path,monkeypatch):
    async def scenario():
        store=WebStore(tmp_path);store.save_draws([draw(3512394),draw(3512414)])
        for issue in range(3512395,3512414):store.history_repair_result(str(issue),'404')
        service=RainService(store,MemoryVault(KEY),repair_history=True)
        scheduled=[]
        monkeypatch.setattr(service,'_schedule_history_batch',lambda issue,**kw:scheduled.append((issue,kw)))
        async def end_loop(delay):raise asyncio.CancelledError
        monkeypatch.setattr('webapp.service.asyncio.sleep',end_loop)
        try:
            with pytest.raises(asyncio.CancelledError):await service._history_loop()
            assert scheduled==[('3512414',dict(recheck=True))]
        finally:await service.close()
    asyncio.run(scenario())


def test_catalog_during_gap_hides_warm_statistics_and_exposes_cause(site):
    app,client=site;login(client)
    runtime=app.state.combination_runtime;catalog=app.state.auto_simulation
    runtime.occurrence_index=OccurrenceIndex(runtime)
    runtime.history_version='4';runtime.occurrence_index.source_signature=(4,None)
    runtime.history_error=None;runtime.report=dict(ready=True);catalog.report=dict(ready=True)
    with app.state.store.connect() as db:
        db.executemany('INSERT INTO occurrence_draws VALUES(?,?,?,?)',[
            (i,'2026-01-01 00:00:00','1+2+3',6) for i in range(1,5)])
    catalog.history_stats._scan()
    assert client.get('/api/auto-simulation/conditions').json()['statisticsReady']
    error='开奖历史缺少第 3512395—3512413 期（19期），正在自动重试补齐'
    runtime.history_error=error;runtime.report=dict(ready=False)
    catalog.report=dict(ready=False,error=error)
    data=client.get('/api/auto-simulation/conditions').json()
    assert data['ready'] and not data['historyReady'] and not data['statisticsReady']
    assert data['historyError']==error and len(data['items'])==25
    assert all(item['appearanceCount'] is None and item['averageOmission'] is None
               and item.get('currentOmission') is None for item in data['items'])
    runtime.history_error=None;runtime.report=dict(ready=True);catalog.report=dict(ready=True)
    assert client.get('/api/auto-simulation/conditions').json()['statisticsReady']
