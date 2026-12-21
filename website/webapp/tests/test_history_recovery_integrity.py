"""Rain-only recovery: preserved evidence, no silent corrections, restart-safe results."""
import asyncio
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from app.yu28 import YU28Error, parse_latest_response
from webapp.catalog_history_stats import CatalogHistoryStats
from webapp.combination_occurrences import OccurrenceIndex
from webapp.combination_runtime import CombinationRuntime
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient
from .test_history_recovery import draw
from .test_website import site, login


@pytest.mark.parametrize('field,value',[
    ('nbr','０１２'),('nbr','00012'),('nbr','0'),
    ('time','2026-02-30 14:23:30'),('time','2026-11-29 25:00:00'),
    ('number','10+0+0=10'),('number','١+٢+٣=6'),
])
def test_invalid_draws_never_enter_database_or_evidence(tmp_path,field,value):
    store=WebStore(tmp_path)
    with pytest.raises(YU28Error):store.save_draws([dict(draw(3512394),**{field:value})])
    with store.connect() as db:
        assert not db.execute('SELECT * FROM draws').fetchall()
        assert not db.execute('SELECT * FROM draw_evidence').fetchall()


@pytest.mark.parametrize('change',[dict(number='2+2+3=7',combination='小单'),dict(time='2026-11-29 14:23:31')])
def test_conflict_rejects_entire_batch_retains_evidence_across_restart(tmp_path,change):
    store=WebStore(tmp_path);old=draw(3512394);store.save_draws([old],source='rain:kj')
    store.put('web_order_recovery:unknown',dict(delivery='UNKNOWN'))
    with store.connect() as db:
        protected={t:[tuple(r) for r in db.execute('SELECT * FROM '+t)] for t in
                   ('web_task_orders','web_task_runs','task_records','tasks')}
    incoming=dict(old,**change)
    for _ in range(2):
        with pytest.raises(ValueError,match='冲突'):
            store.save_draws([incoming,draw(3512395)],source='rain:kj')
    restarted=WebStore(tmp_path)
    assert restarted.draws()['total']==1
    assert restarted.draws()['items'][0]['number']==old['number']
    assert restarted.draws()['items'][0]['time']==old['time']
    assert restarted.history_quality()['conflicts']==1
    assert '3512394' in restarted.history_blocker()
    with restarted.connect() as db:
        conflict=db.execute('SELECT * FROM draw_conflicts').fetchone()
        assert conflict['observations']==2 and json.loads(conflict['original'])[0]=='3512394'
        assert db.execute('SELECT count(*) FROM draw_evidence').fetchone()[0]==2
        assert KEY not in str([tuple(r) for r in db.execute('SELECT * FROM draw_evidence')])
        for table,rows in protected.items():assert [tuple(r) for r in db.execute('SELECT * FROM '+table)]==rows
    assert restarted.get('web_order_recovery:unknown')==dict(delivery='UNKNOWN')


def test_duplicate_response_and_order_do_not_create_false_conflict(tmp_path):
    store=WebStore(tmp_path)
    rows=[draw(3512394),draw(3512395)]
    assert store.save_draws(rows)==2
    assert store.save_draws(list(reversed(rows))+rows)==0
    assert store.history_blocker() is None
    with store.connect() as db:
        assert db.execute('SELECT count(*),sum(observations) FROM draw_evidence').fetchone()[:]==(1,2)


def test_old_gap_never_starves_behind_repeated_recent_failures(tmp_path):
    store=WebStore(tmp_path);store.save_draws([draw(3512000),draw(3512414)])
    for issue in range(3512314,3512414):
        store.history_repair_result(str(issue),'404')
    with store.connect() as db:db.execute('UPDATE history_repairs SET retry_at=0')
    assert store.next_history_gap()=='3512313'
    # A gap much larger than the recent-100 window remains individually repairable.
    assert store.history_quality()['missing_issues']==413


@pytest.mark.parametrize('source',['response','archive'])
def test_saved_rain_data_restores_missing_draw_without_network(tmp_path,source):
    async def scenario():
        store=WebStore(tmp_path/'data');store.save_draws([draw(3512394),draw(3512396)])
        if source=='response':
            store.save('kj',dict(limit=100),dict(data=[draw(3512394),draw(3512395),draw(3512396)]))
        else:
            archive=tmp_path/'approved-rain.sqlite3'
            with sqlite3.connect(archive) as db:
                db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
                db.execute('INSERT INTO draws VALUES(?,?,?,?)',(3512395,draw(3512395)['time'],'1+2+3',6))
            store.full_history_path=archive
        service=RainService(store,MemoryVault(KEY))
        service._call=lambda *_:pytest.fail('Saved genuine data should not require a network read')
        try:
            assert await service.repair_one()
            assert store.history_quality()['missing_issues']==0
            assert store.history_quality()['recovery']['single']['source']=='rain:saved'
            with store.connect() as db:assert db.execute("SELECT count(*) FROM draw_evidence WHERE source='rain:saved'").fetchone()[0]==1
        finally:await service.close()
    asyncio.run(scenario())


def test_bad_cache_timestamp_falls_back_to_live_rain_and_records_error(tmp_path):
    class Client(SampleClient):
        def fetch_draw_by_issue(self,issue):
            return parse_latest_response(dict(countdown='',data=[draw(int(issue))]))
    async def scenario():
        store=WebStore(tmp_path);store.save_draws([draw(3512394),draw(3512396)])
        bad=dict(draw(3512395),time='2026-11-29 13:00:00')
        store.save('qh',dict(issue='3512395'),dict(data=[bad]))
        service=RainService(store,MemoryVault(KEY),client_factory=Client)
        try:
            await service.repair_one()
            quality=store.history_quality()
            assert quality['missing_issues']==0 and not quality['conflicts']
            assert quality['recovery']['saved']['state']=='invalid'
            assert quality['recovery']['single']['source']=='rain:qh'
        finally:await service.close()
    asyncio.run(scenario())


def test_slow_single_repair_does_not_occupy_live_or_prediction_executor(tmp_path):
    entered=threading.Event();release=threading.Event()
    class Client(SampleClient):
        def fetch_draw_by_issue(self,issue):
            entered.set();assert release.wait(5)
            return parse_latest_response(dict(countdown='',data=[draw(int(issue))]))
        def fetch_text_trend(self,limit=1):
            return dict(countdown='',data=[parse_latest_response(dict(countdown='',data=[draw(3512414)]))])
    async def scenario():
        store=WebStore(tmp_path);store.save_draws([draw(3512394),draw(3512414)])
        service=RainService(store,MemoryVault(KEY),client_factory=Client)
        job=asyncio.create_task(service.repair_one())
        try:
            assert await asyncio.to_thread(entered.wait,3)
            live=await asyncio.wait_for(service.fetch('kj',dict(limit=1),force=True,strict=True),2)
            assert live['payload']['data'][0]['nbr']=='3512414'
            assert await asyncio.wait_for(service.run_sync(lambda:'available',prediction=True),2)=='available'
        finally:
            release.set();await job;await service.close()
    asyncio.run(scenario())


def test_conflict_blocks_already_warm_condition_statistics_before_next_worker_tick(site):
    app,client=site;login(client)
    runtime=app.state.combination_runtime;catalog=app.state.auto_simulation
    store=app.state.store
    store.save_draws([draw(3512394)])
    runtime.history_error=None;runtime.history_version='3512394';runtime.report=dict(ready=True)
    catalog.report=dict(ready=True)
    with pytest.raises(ValueError):store.save_draws([dict(draw(3512394),number='2+2+3=7',combination='小单')])
    data=client.get('/api/auto-simulation/conditions').json()
    assert not data['historyReady'] and not data['statisticsReady']
    assert '3512394' in data['historyError'] and '冲突' in data['historyError']
    assert all(row['appearanceCount'] is None for row in data['items'])


def test_backtest_marks_integrity_failure_for_hiding_already_rendered_chart(site):
    app,client=site;login(client)
    runtime=app.state.combination_runtime;store=app.state.store
    config=dict(key='p0,p0,p0:1|1|1',label='synthetic',types=['p0']*3,seq=['1']*3,theory=.001,odds=1000)
    runtime.seed=dict(routes=[dict(config=config)])
    runtime.history_seed=[[3512394,draw(3512394)['time'],'1+2+3',6]]
    store.save_draws([draw(i) for i in range(3512394,3512415)])
    runtime.refresh()
    # This test checks invalidation of an already built chart. A first API read
    # may legitimately return ready=False while its async index is building.
    runtime.occurrence_index=OccurrenceIndex(runtime)
    runtime.occurrence_index.build(config)
    url='/combination/occurrences.json?key=p0,p0,p0:1%7C1%7C1&limit=0&window=0'
    assert client.get(url).json()['ready']
    with pytest.raises(ValueError):store.save_draws([dict(draw(3512414),number='2+2+3=7',combination='小单')])
    response=client.get(url)
    assert response.status_code==409 and response.headers['X-Wuyou-History-Invalid']=='1'
    assert '冲突' in response.json()['detail']


def test_old_database_initializes_new_evidence_tables_without_changing_existing_rows(tmp_path):
    store=WebStore(tmp_path)
    store.put('web_order_recovery:cancel',dict(delivery='UNKNOWN'))
    with store.connect() as db:
        # Disposable pre-upgrade schema, never a live database.
        for table in ('draw_evidence','draw_conflicts','history_recovery_state'):db.execute('DROP TABLE '+table)
        tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        before={t:[tuple(r) for r in db.execute('SELECT * FROM '+t)] for t in tables}
    restarted=WebStore(tmp_path)
    with restarted.connect() as db:
        for table,rows in before.items():assert [tuple(r) for r in db.execute('SELECT * FROM '+table)]==rows
        assert db.execute('SELECT count(*) FROM draw_evidence').fetchone()[0]==0
    assert restarted.get('web_order_recovery:cancel')==dict(delivery='UNKNOWN')


def test_partial_recovery_restart_and_incremental_statistics_match_clean_replay(tmp_path):
    seed=[[3512394,draw(3512394)['time'],'1+2+3',6]]
    config=dict(key='p0,p0:1|1',types=['p0','p0'],seq=['1','1'],theory=.01)
    def engine(store):
        runtime=CombinationRuntime(store,seed=dict(routes=[dict(config=config)]),history_seed=seed)
        index=OccurrenceIndex(runtime);runtime.occurrence_index=index
        stats=CatalogHistoryStats(SimpleNamespace(store=store,runtime=runtime))
        return runtime,index,stats
    async def scenario():
        store=WebStore(tmp_path/'recovered');store.save_draws([draw(3512394)])
        runtime,index,stats=engine(store)
        try:
            runtime.refresh();index.build(config);stats._scan()
            store.save_draws([draw(i) for i in (3512395,3512396,3512414)])
            runtime.refresh();assert not runtime.report['ready'] and stats.request() is None
        finally:stats.close();await runtime.close()
        restarted=WebStore(tmp_path/'recovered');runtime,index,stats=engine(restarted)
        fresh_store=WebStore(tmp_path/'fresh');fresh,fresh_index,fresh_stats=engine(fresh_store)
        try:
            runtime.refresh();assert '3512397—3512413' in runtime.history_error
            restarted.save_draws([draw(i) for i in range(3512397,3512414)])
            runtime.refresh();index.build(config);stats._scan()
            fresh_store.save_draws([draw(i) for i in range(3512394,3512415)])
            fresh.refresh();fresh_index.build(config);fresh_stats._scan()
            assert runtime.report['ready'] and runtime.history_error is None
            assert index.result(config,0)==fresh_index.result(config,0)
            assert stats.snapshot==fresh_stats.snapshot and stats.signature==fresh_stats.signature
            assert restarted.history_quality()['missing_issues']==0
            # A duplicate recovered batch is idempotent and does not duplicate hits.
            restarted.save_draws([draw(i) for i in range(3512397,3512414)])
            runtime.refresh();index.build(config)
            assert index.result(config,0)==fresh_index.result(config,0)
        finally:
            stats.close();fresh_stats.close();await runtime.close();await fresh.close()
    asyncio.run(scenario())
