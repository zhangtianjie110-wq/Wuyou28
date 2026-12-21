"""Aggregate counters must match the sliding appearance history, without writes."""
from collections import defaultdict
from contextlib import contextmanager
import json
from concurrent.futures import Future
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from webapp.catalog_history_stats import CatalogHistoryStats, route_index
from webapp.condition_universe import universe


@pytest.fixture
def statistics(tmp_path):
    path=tmp_path/'draws.sqlite3'
    @contextmanager
    def connect():
        with sqlite3.connect(path) as db:
            yield db
    with connect() as db:
        db.execute('CREATE TABLE occurrence_draws(issue INTEGER PRIMARY KEY, number TEXT)')
    catalog=SimpleNamespace(store=SimpleNamespace(root=tmp_path,connect=connect),runtime=SimpleNamespace())
    return catalog,connect


def expected(numbers):
    hits=defaultdict(list)
    for length in (2,3):
        for end in range(length-1,len(numbers)):
            seq=[sum(map(int,n.split('+'))) for n in numbers[end-length+1:end+1]]
            hits[','.join(['sum']*length)+':'+ '|'.join(map(str,seq))].append(end+1)
    return hits


def check(engine,numbers):
    hits=expected(numbers)
    for key,result in engine.snapshot.items():
        issues=hits[key]
        assert result['appearanceCount']==len(issues)
        assert result['currentOmission']==len(numbers)-(issues[-1] if issues else 0)
        average=(issues[-1]-issues[0])/(len(issues)-1) if len(issues)>1 else None
        assert result['averageOmission']==average
        gaps=[b-a for a,b in zip(issues,issues[1:])]
        assert result['intervalShare']==(100*sum(g<=2.5*average for g in gaps)/len(gaps) if gaps else None)
        assert result['previousMultiple']==(gaps[-1]/average if gaps else None)
        assert result['currentMultiple']==(result['currentOmission']/average if gaps else None)


def test_complete_space_overlaps_average_and_incremental_restart(statistics):
    catalog,connect=statistics
    assert len({route_index(c) for c in universe.values()})==len(universe)
    numbers=['0+0+0','4+4+5']*8+['0+0+3','9+9+9','1+2+3','0+0+0']*14+['3+3+4']*6
    with connect() as db:
        db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(numbers,1))
        before=list(db.iterdump())
    engine=CatalogHistoryStats(catalog);engine._scan();check(engine,numbers)
    assert engine.snapshot['sum,sum:0|13']['appearanceCount']==8
    assert engine.snapshot['sum,sum:0|13']['averageOmission']==2
    with connect() as db:assert list(db.iterdump())==before
    added=['1+2+3','1+2+3','4+4+5','4+4+5']
    with connect() as db:
        db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(added,len(numbers)+1))
    restarted=CatalogHistoryStats(catalog);restarted._scan();check(restarted,numbers+added)
    assert restarted.signature==(1,len(numbers+added),len(numbers+added))
    # Independent full replay must produce identical checkpoints and metrics.
    restarted.path.unlink()
    fresh=CatalogHistoryStats(catalog);fresh._scan()
    assert fresh.snapshot==restarted.snapshot


def test_missing_history_never_publishes_statistics(statistics):
    catalog,connect=statistics
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',[(1,'1+2+3'),(3,'1+2+3')])
    engine=CatalogHistoryStats(catalog);engine._scan()
    assert engine.snapshot is None and not engine.path.exists()


def test_old_two_leg_cache_is_never_reused(statistics):
    catalog,connect=statistics
    old=catalog.store.root/'condition-history-stats-v1.json'
    old.write_text('{"version":4,"counts":[999999]}',encoding='utf-8')
    with connect() as db:
        db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',[(1,'0+0+0'),(2,'4+4+5')])
    engine=CatalogHistoryStats(catalog);engine._scan()
    check(engine,['0+0+0','4+4+5'])
    assert engine.path != old and old.read_text()=='{"version":4,"counts":[999999]}'
    assert len(engine.state['counts'])==784+28**3
    assert route_index(dict(types=['sum']*3,seq=['10']*3))==784+10*784+10*28+10
    for kinds,seq in ((['sum','tail'],['0']*2),(['tail']*4,['0']*4)):
        with pytest.raises(ValueError):
            route_index(dict(types=kinds,seq=seq,family=kinds[0]))


def test_bad_disposable_cache_rebuilds_and_full_history_start_is_required(statistics):
    catalog,connect=statistics
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',[(1,'1+2+3'),(2,'1+2+3')])
    engine=CatalogHistoryStats(catalog);engine.path.write_text('{invalid',encoding='utf-8')
    engine._scan();check(engine,['1+2+3']*2)
    state=json.loads(engine.path.read_bytes());state.pop('tail');engine.path.write_text(json.dumps(state))
    restarted=CatalogHistoryStats(catalog);restarted._scan()
    assert restarted.snapshot==engine.snapshot
    with connect() as db:db.execute('DELETE FROM occurrence_draws WHERE issue=1')
    catalog.runtime.requires_full_occurrence_history=True
    missing=CatalogHistoryStats(catalog);missing._scan()
    assert missing.snapshot is None


def test_request_does_not_wait_for_history_worker(statistics,monkeypatch):
    catalog,_=statistics
    catalog.runtime.history_version='8'
    catalog.runtime.occurrence_index=SimpleNamespace(source_signature=(8,None),sync_job=None,archive_stamp=lambda:None)
    engine=CatalogHistoryStats(catalog)
    started=threading.Event();release=threading.Event()
    def slow():
        started.set();release.wait(3)
    monkeypatch.setattr(engine,'_build',slow)
    try:
        begin=time.perf_counter()
        assert engine.request() is None
        assert time.perf_counter()-begin<.2
        assert started.wait(1)
        assert engine.request() is None
    finally:
        release.set();engine.close()


def test_short_batches_do_not_each_pay_windows_timer_tick(statistics,monkeypatch):
    catalog,connect=statistics
    numbers=['1+2+3']*13000
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(numbers,1))
    engine=CatalogHistoryStats(catalog);waits=[]
    monkeypatch.setattr('webapp.catalog_history_stats.time.monotonic',lambda:0)
    monkeypatch.setattr(engine.stop,'wait',lambda timeout:waits.append(timeout) or False)
    engine._scan()
    assert not waits
    check(engine,numbers)


def test_cooperation_and_cancellation_do_not_publish_partial_statistics(statistics,monkeypatch):
    catalog,connect=statistics
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',((n,'1+2+3') for n in range(1,13001)))
    engine=CatalogHistoryStats(catalog)
    ticks=iter([0,.06])
    monkeypatch.setattr('webapp.catalog_history_stats.time.monotonic',lambda:next(ticks))
    def stop_during_yield(timeout):
        assert timeout==.001
        engine.stop.set();return True
    monkeypatch.setattr(engine.stop,'wait',stop_during_yield)
    engine._scan()
    assert engine.snapshot is None and engine.state is None and not engine.path.exists()
    # A later worker starts from the unchanged raw history and produces all rows.
    monkeypatch.undo()
    resumed=CatalogHistoryStats(catalog);resumed._scan()
    check(resumed,['1+2+3']*13000)


def warm_statistics(statistics, stamp=None):
    catalog,connect=statistics
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',((i,'1+2+3') for i in range(1,9)))
    requests=[];current=[stamp]
    index=SimpleNamespace(source_signature=(8,stamp),sync_job=Future(),archive_stamp=lambda:current[0],sync_in_background=lambda:requests.append(1))
    catalog.runtime.occurrence_index=index;catalog.runtime.history_version='8'
    engine=CatalogHistoryStats(catalog);engine._scan()
    return engine,index,requests,current


def test_warm_metrics_survive_pending_noop_source_check(statistics,monkeypatch):
    engine,index,requests,_=warm_statistics(statistics)
    snapshot=engine.snapshot
    monkeypatch.setattr(engine,'_build',lambda:pytest.fail('Warm reads must not rebuild statistics'))
    for _ in range(25):assert engine.request() is snapshot
    assert not index.sync_job.done() and not requests and engine.worker is None
    index.sync_job.set_result(None)
    assert engine.request() is snapshot


def test_new_draw_never_reuses_previous_head_metrics(statistics):
    engine,index,requests,_=warm_statistics(statistics)
    engine.catalog.runtime.history_version='9'
    assert engine.request() is None and requests==[1]
    assert engine.worker is None


@pytest.mark.parametrize('changed',[None,('archive.sqlite3',2,999),('replacement.sqlite3',1,100)])
def test_changed_or_removed_archive_never_serves_warm_metrics(statistics,changed):
    engine,index,requests,current=warm_statistics(statistics,('archive.sqlite3',1,100))
    current[0]=changed
    assert engine.request() is None and requests==[1] and engine.worker is None


def test_same_head_does_not_make_unvalidated_checkpoint_current(statistics):
    engine,index,requests,_=warm_statistics(statistics)
    engine.source_signature=(8,('old-archive',1,1))
    assert engine.request() is None
    # Until source validation finishes, a saved aggregate cannot start a scan.
    assert engine.worker is None and not requests


def test_selected_draw_window_excludes_cross_boundary_routes_and_rolls_forward(statistics):
    catalog,connect=statistics
    numbers=['0+0+0','4+4+5']*25003
    with connect() as db:
        db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(numbers,1))
        before=list(db.iterdump())
    full=CatalogHistoryStats(catalog);full._scan()
    recent=CatalogHistoryStats(catalog,50000);recent._scan()
    check(recent,numbers[-50000:])
    assert recent.signature==(7,50006,50000)
    assert recent.snapshot['sum,sum:0|13']['appearanceCount']==25000
    assert full.snapshot['sum,sum:0|13']['appearanceCount']==25003
    assert full.path!=recent.path
    with connect() as db:
        assert list(db.iterdump())==before
        db.execute('INSERT INTO occurrence_draws VALUES(50007,?)',('0+0+0',))
    recent._scan();check(recent,(numbers+['0+0+0'])[-50000:])
    assert recent.signature==(8,50007,50000)
    fresh=CatalogHistoryStats(catalog,50000);fresh._scan()
    assert fresh.snapshot==recent.snapshot
    catalog.runtime.requires_full_occurrence_history=True
    with connect() as db:db.execute('DELETE FROM occurrence_draws WHERE issue=1')
    incomplete=CatalogHistoryStats(catalog,50000);incomplete._scan()
    assert incomplete.snapshot is None


def test_share_counts_every_measured_gap_including_more_than_100(statistics):
    catalog,connect=statistics
    numbers=['0+0+9','0+0+2']
    for gap in [2]*120+[50]*20+[100]*20:
        numbers+=['4+4+5']*(gap-2)+['0+0+9','0+0+2']
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(numbers,1))
    engine=CatalogHistoryStats(catalog);engine._scan();check(engine,numbers)
    result=engine.snapshot['sum,sum:9|2']
    assert result['appearanceCount']==161
    gaps=[2]*120+[50]*20+[100]*20
    average=sum(gaps)/len(gaps)
    assert result['intervalShare']==100*sum(g<=2.5*average for g in gaps)/len(gaps)
    assert result['intervalShare']!=100*sum(g<=2.5*average for g in gaps[-100:])/100
    assert sum(g<=2*average for g in gaps)!=sum(g<=2.5*average for g in gaps)


def test_window_append_restart_and_large_jump_match_replay_without_rescanning(statistics):
    catalog,connect=statistics
    import random
    rng=random.Random(28)
    choices=['0+0+0','0+0+2','0+0+9','9+9+9','4+4+5']
    numbers=[rng.choice(choices) for _ in range(50010)]
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(numbers,1))
    engine=CatalogHistoryStats(catalog,50000);engine._scan()
    old=engine.state
    queries=[]
    @contextmanager
    def traced():
        with connect() as db:
            db.set_trace_callback(queries.append)
            yield db
    catalog.store.connect=traced
    for count,restart in ((1,False),(37,False),(11,True),(50005,True)):
        added=[rng.choice(choices) for _ in range(count)]
        head=len(numbers)
        with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(added,head+1))
        numbers+=added
        if restart:engine=CatalogHistoryStats(catalog,50000)
        queries.clear();engine._scan();check(engine,numbers[-50000:])
        if count<50000:
            assert any(f'issue>{head} AND issue<=' in sql for sql in queries)
        assert old['last']==50010  # Copy-on-write preserves the published state.
    # A validated source revision at the same head rebuilds, including interior rows.
    catalog.runtime.occurrence_index=SimpleNamespace(source_signature=(len(numbers),'revised'))
    changed=len(numbers)-100
    with connect() as db:db.execute('UPDATE occurrence_draws SET number=? WHERE issue=?',('0+0+0',changed))
    numbers[changed-1]='0+0+0'
    engine._scan();check(engine,numbers[-50000:])


def test_window_cancel_does_not_mutate_published_checkpoint(statistics,monkeypatch):
    catalog,connect=statistics
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',((n,'0+0+2') for n in range(1,50002)))
    engine=CatalogHistoryStats(catalog,50000);engine._scan()
    original=engine.state;checkpoint=engine.path.read_bytes()
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',((n,'0+0+9') for n in range(50002,55002)))
    ticks=iter([0,.06])
    monkeypatch.setattr('webapp.catalog_history_stats.time.monotonic',lambda:next(ticks))
    monkeypatch.setattr(engine.stop,'wait',lambda timeout:engine.stop.set() or True)
    engine._scan()
    assert engine.state is original and engine.path.read_bytes()==checkpoint
    assert json.loads(checkpoint)==original
    monkeypatch.undo()
    resumed=CatalogHistoryStats(catalog,50000);resumed._scan()
    check(resumed,['0+0+2']*45000+['0+0+9']*5000)


def test_warm_append_publishes_before_slow_checkpoint_and_preserves_old_state(statistics,monkeypatch):
    from pathlib import Path
    catalog,connect=statistics
    numbers=['0+0+0','4+4+5']*8
    with connect() as db:db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',enumerate(numbers,1))
    index=SimpleNamespace(source_signature=(16,None),sync_job=None,archive_stamp=lambda:None)
    catalog.runtime.occurrence_index=index;catalog.runtime.history_version='16'
    engine=CatalogHistoryStats(catalog);engine._scan()
    original=json.dumps(engine.state,sort_keys=True)
    old=engine.state
    with connect() as db:db.execute("INSERT INTO occurrence_draws VALUES(17,'0+0+0')")
    index.source_signature=(17,None);catalog.runtime.history_version='17'
    writing=threading.Event();release=threading.Event();write=Path.write_text
    def slow_write(path,*args,**kwargs):
        if path==engine.path.with_suffix('.tmp'):
            writing.set();assert release.wait(5)
        return write(path,*args,**kwargs)
    monkeypatch.setattr(Path,'write_text',slow_write)
    try:
        result=engine.request()
        assert writing.wait(2)
        assert engine.request() is engine.snapshot
        assert engine.worker.is_alive()
        check(engine,numbers+['0+0+0'])
        assert json.dumps(old,sort_keys=True)==original
    finally:release.set();engine.close()


def test_catalog_warms_selected_windows_immediately_after_source_sync():
    import asyncio
    from webapp.condition_catalog import ConditionCatalog
    async def exercise():
        sync=Future();waiting=asyncio.Event();warmed=asyncio.Event();calls=[]
        catalog=ConditionCatalog.__new__(ConditionCatalog)
        catalog.wake=asyncio.Event()
        catalog.runtime=SimpleNamespace(occurrence_index=SimpleNamespace(sync_job=sync))
        catalog.refresh=lambda:calls.append('refresh')
        loop=asyncio.get_running_loop()
        def warm():calls.append('warm');loop.call_soon_threadsafe(warmed.set)
        catalog._warm_statistics=warm
        task=asyncio.create_task(catalog._loop())
        try:
            while not calls:await asyncio.sleep(.001)
            assert calls==['refresh']
            sync.set_result(None)
            await asyncio.wait_for(warmed.wait(),1)
            assert calls==['refresh','warm']
        finally:task.cancel();await asyncio.gather(task,return_exceptions=True)
    asyncio.run(exercise())
