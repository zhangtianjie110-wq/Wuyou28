"""Snapshot reuse must never hide commits, old snapshots, or failed work."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading

import pytest
from webapp.combination_runtime import CombinationRuntime
from webapp.snapshot_reads import SnapshotReads
from .test_combination_occurrences import source,rows


def test_snapshot_pin_racing_commit_disables_reuse(source):
    c,data,store,runtime,create=source;index=create();index.build(c)
    memo=SnapshotReads(store);calls=[]
    try:
        with store.connect() as db:
            db.execute('BEGIN');token=memo.pin(db)
            assert memo.read(token,'test',lambda:'old')=='old'
        with store.connect() as db:
            db.execute('BEGIN')
            def trace(sql):
                if sql.startswith('SELECT rootpage'):
                    # Commit precisely between observer's first sample and
                    # pinning the caller snapshot; the token must be unusable.
                    store.put('race','committed')
            db.set_trace_callback(trace)
            assert memo.pin(db) is None
            assert memo.read(None,'test',lambda:'new')=='new'
        with store.connect() as db:
            db.execute('BEGIN');new=memo.pin(db)
            assert new!=token
            assert memo.read(new,'test',lambda:'new')=='new'
        memo.close();memo.close()
        with store.connect() as db:
            with pytest.raises(RuntimeError,match='closed'):memo.pin(db)
    finally:memo.close();index.close()


def test_commit_after_pin_keeps_older_snapshot_separate(source):
    c,data,store,runtime,create=source;index=create();index.build(c)
    memo=SnapshotReads(store,limit=2)
    try:
        with store.connect() as old:
            old.execute('BEGIN');older=memo.pin(old)
            with store.connect() as db:db.execute('UPDATE occurrence_hits SET gap=123 WHERE ordinal=2')
            with store.connect() as fresh:
                fresh.execute('BEGIN');newer=memo.pin(fresh)
                value=memo.read(newer,'gap',lambda:fresh.execute('SELECT gap FROM occurrence_hits WHERE ordinal=2').fetchone()[0])
            assert value==123 and older!=newer
            assert memo.read(older,'gap',lambda:old.execute('SELECT gap FROM occurrence_hits WHERE ordinal=2').fetchone()[0])!=123
            for i in range(5):memo.read(older,i,lambda:i)
            assert len(memo.cache)==2
    finally:memo.close();index.close()


def test_index_close_drains_inflight_summary_before_observer_disposal(source,monkeypatch):
    c,data,store,_,create=source;index=create();index.build(c)
    entered=threading.Event();release=threading.Event();closing=threading.Event()
    original=index._compact_page
    def held(*a,**kw):entered.set();assert release.wait(5);return original(*a,**kw)
    monkeypatch.setattr(index,'_compact_page',held)
    def close():closing.set();index.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        read=pool.submit(index.compact_result,c,0,1)
        try:
            assert entered.wait(2)
            stopped=pool.submit(close);assert closing.wait(2)
            assert not index.reads.closed and not stopped.done()
        finally:release.set()
        assert read.result(timeout=5)['ready'];stopped.result(timeout=5)
    assert index.reads.closed and not index.compact_cache


def test_history_bounds_reuse_invalidates_without_caching_freshness(source,monkeypatch):
    c,data,store,_,create=source;runtime=CombinationRuntime(store,seed={})
    runtime._schema();runtime.history_version=str(data[-1][0]);runtime.history_error=None
    with store.connect() as db:db.executemany('INSERT INTO combination_history VALUES(?,?,?,?)',data)
    queries=[];connect=store.connect
    @contextmanager
    def traced():
        with connect() as db:db.set_trace_callback(queries.append);yield db
    monkeypatch.setattr(store,'connect',traced)
    try:
        first=runtime.history(data[-1][0]);runtime.history(data[-1][0])
        assert sum(q=='SELECT count(*) FROM combination_history' for q in queries)==1
        runtime.history_error='fresh failure'
        assert runtime.history(data[-1][0])['error']=='fresh failure'
        runtime.history_error=None;store.put('unrelated','commit')
        runtime.history(data[-1][0])
        assert sum(q=='SELECT count(*) FROM combination_history' for q in queries)==2
        with store.connect() as db:db.execute('DELETE FROM combination_history WHERE issue=?',(data[2][0],))
        with pytest.raises(ValueError,match='缺期'):runtime.history(data[-1][0])
    finally:asyncio.run(runtime.close())
    assert runtime.history_reads.closed


def test_same_checkpoint_revision_invalidates_summary_and_integrity(source):
    c,data,store,_,create=source;index=create();index.build(c)
    try:
        first=index.compact_result(c,0,1)
        with store.connect() as db:db.execute('UPDATE occurrence_hits SET gap=123 WHERE ordinal=2')
        changed=index.compact_result(c,0,1)
        assert changed['average']!=first['average']
        with store.connect() as db:db.execute('UPDATE occurrence_hits SET ordinal=99 WHERE ordinal=2')
        with pytest.raises(ValueError,match='不一致'):index.compact_result(c,0,1)
    finally:index.close()


def test_account_commits_do_not_retain_a_chart_for_each_snapshot(source):
    c,data,store,_,create=source;index=create();index.build(c)
    try:
        first=index.compact_result(c,0,1)
        for i in range(140):
            store.put('synthetic-account-write',i)
            assert index.compact_result(c,0,1)==first
            assert len(index.compact_cache)==1
        assert len(index.reads.cache)<=128
    finally:index.close()


def test_late_older_condition_cannot_republish_retired_snapshot(source,monkeypatch):
    c,data,store,_,create=source;index=create();index.build(c)
    other=dict(c)
    for n in range(100):
        other['key']=c['key']+str(n)
        if hash(other['key'])%32!=hash(c['key'])%32:break
    else:raise AssertionError('Could not choose a separate lock stripe')
    index.build(other);entered=threading.Event();release=threading.Event()
    original=index.reads.read
    def held(token,key,compute):
        if isinstance(key,tuple) and key[:2]==('selected',c['key']):
            entered.set();assert release.wait(5)
        return original(token,key,compute)
    monkeypatch.setattr(index.reads,'read',held)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            old=pool.submit(index.compact_result,c,0,1)
            try:
                assert entered.wait(2);store.put('synthetic-revision',1)
                fresh=index.compact_result(other,0,1);latest=index.compact_snapshot
            finally:release.set()
            assert old.result(timeout=5)['total']==fresh['total']
        assert all(key[0]==latest for key in index.compact_cache)
    finally:release.set();index.close()


def test_cold_parallel_validation_is_single_and_error_can_retry(source,monkeypatch):
    from webapp import history_integrity
    c,data,store,_,create=source;index=create();index.build(c)
    original=history_integrity.index_faults;calls=[];barrier=threading.Barrier(8)
    def checked(*args):calls.append(1);return original(*args)
    monkeypatch.setattr(history_integrity,'index_faults',checked)
    def read(_):barrier.wait();return index.compact_result(c,0,1)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:outputs=list(pool.map(read,range(8)))
        assert len(calls)==1 and all(r==outputs[0] for r in outputs)
        store.put('invalidate',1)
        def failed(*args):raise RuntimeError('failed validation')
        monkeypatch.setattr(history_integrity,'index_faults',failed)
        with pytest.raises(RuntimeError,match='failed validation'):index.compact_result(c,0,1)
        monkeypatch.setattr(history_integrity,'index_faults',checked)
        assert index.compact_result(c,0,1)==outputs[0]
    finally:index.close()


def test_windows_reuse_snapshot_wide_integer_summary(source,monkeypatch):
    c,data,store,_,create=source;index=create();index.build(c)
    connect=store.connect;queries=[]
    @contextmanager
    def traced():
        with connect() as db:db.set_trace_callback(queries.append);yield db
    monkeypatch.setattr(store,'connect',traced)
    try:
        for window in (0,50,100,200,500,1000):index.compact_result(c,window,1)
        assert sum('min(ordinal-rn)' in q for q in queries)==1
        store.put('synthetic-change',1);index.compact_result(c,0,1)
        assert sum('min(ordinal-rn)' in q for q in queries)==2
    finally:index.close()


@pytest.mark.parametrize('sliding,research',[(False,False),(False,True),(True,False)])
def test_sample_chart_and_deep_pages_match_independent_full_result(source,sliding,research):
    c,data,store,_,create=source
    if sliding:c['source']='zhima'
    if research:c['research1086']=True
    data[:]=rows(['0+0+0']+sum((['1+0+0']*(i%7+2)+['0+0+0'] for i in range(900)),[]))
    index=create();index.build(c)
    try:
        with store.connect() as db:before=list(db.iterdump())
        all_hits=index.result(c,0,window=0)['hits']
        for window in (0,50,100,200,500,1000):
            full=index.result(c,0,window=window);hits=full['hits'];count=len(hits)
            selected=all_hits[-window:] if window else all_hits
            gaps=[r['gap'] for r in selected if r['gap'] is not None]
            for chart_size in (3,17,600):
                stride=max(1,(count+chart_size-3)//(chart_size-2))
                chart=[r for i,r in enumerate(hits,1) if i in (1,count) or i%stride==0][:chart_size]
                for page in (1,2,7,17,999999):
                    got=index.compact_result(c,window,page,chart_size=chart_size)
                    expected=list(reversed(hits))[(got['page']-1)*20:got['page']*20]
                    # Research detail keeps its preceding gap; chart omits it.
                    if research and expected and expected[-1]['index']==hits[0]['index']:
                        with store.connect() as db:gap=db.execute('SELECT gap FROM occurrence_hits WHERE key=? AND ordinal=?',(c['key'],expected[-1]['index'])).fetchone()[0]
                        expected[-1]=dict(expected[-1],gap=gap)
                    assert got['hits']==expected
                    assert got['chartHits']==chart
                    assert got['average']==(sum(gaps)/len(gaps) if gaps else None)
                    assert got['observation']['maximum']==(max(gaps) if gaps else None)
                    for field in ('window','samples','intervals','sum'):
                        assert got['observation'][field]==full['observation'][field]
        with store.connect() as db:assert list(db.iterdump())==before
    finally:index.close()


def test_irregular_selected_gaps_keep_offset_and_window_fallback(source):
    c,data,store,_,create=source;data[:]=rows(['0+0+0']+['1+0+0']*40)
    index=create();index.build(c)
    try:
        with store.connect() as db:db.execute('UPDATE occurrence_hits SET gap=NULL WHERE ordinal=5')
        full=index.result(c,0,window=0)['hits']
        got=index.compact_result(c,0,1,page_size=7,chart_size=6)
        assert got['hits']==list(reversed(full))[:7]
        stride=max(1,(len(full)+3)//4)
        assert got['chartHits']==[r for i,r in enumerate(full,1) if i in (1,len(full)) or i%stride==0][:6]
    finally:index.close()


def test_swapped_ordinals_keep_chart_and_paging_order(source):
    c,data,store,_,create=source;data[:]=rows(['0+0+0']+['1+0+0']*40)
    index=create();index.build(c)
    try:
        with store.connect() as db:
            db.execute('UPDATE occurrence_hits SET ordinal=CASE ordinal WHEN 5 THEN 8 WHEN 8 THEN 5 ELSE ordinal END')
        full=index.result(c,0,window=0)['hits']
        got=index.compact_result(c,0,2,page_size=7,chart_size=6)
        assert got['hits']==list(reversed(full))[7:14]
        stride=max(1,(len(full)+3)//4)
        assert got['chartHits']==[r for i,r in enumerate(full,1) if i in (1,len(full)) or i%stride==0][:6]
    finally:index.close()
