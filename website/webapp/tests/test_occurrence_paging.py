"""Window summaries have one owner; page reads keep integrity and isolation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import pytest

from .test_combination_occurrences import source, rows
from .test_website import site, login


@pytest.mark.parametrize('sliding,research',[(False,False),(False,True),(True,False),(True,True)])
def test_historical_maximum_is_independent_of_window_page_and_current_wait(source,sliding,research):
    c,data,store,runtime,create=source
    if sliding:c['source']='zhima'
    if research:c['research1086']=True
    # The longest completed interval is older than every finite sample.
    data[:]=rows(['0+0+0']+['1+0+0']*2+['0+0+0']*300+['1+0+0']*4200+['0+0+0']*400)
    index=create();index.build(c)
    full=index.result(c,0)
    maximum=max(r['gap'] for r in full['hits'] if r['gap'] is not None)
    assert maximum==302 and full['current']==400
    with store.connect() as db:before=list(db.iterdump())
    for window in (50,100,200,500,1000,2000,0):
        for page in (1,2):
            result=index.compact_result(c,window,page)
            assert result['historicalMaximum']==maximum
            if window:assert result['observation']['maximum']<maximum
        assert index.result(c,window,window=window)['historicalMaximum']==maximum
    with store.connect() as db:assert list(db.iterdump())==before
    # A completed new record refreshes the cached maximum and survives restart.
    data.extend(rows(['1+0+0']*2,data[-1][0]+1));index.build(c)
    assert index.compact_result(c,50,1)['historicalMaximum']==402
    restarted=create();restarted.build(c)
    assert restarted.compact_result(c,100,2)['historicalMaximum']==402


@pytest.mark.parametrize('hits',[0,1])
def test_historical_maximum_is_unknown_without_a_completed_interval(source,hits):
    c,data,store,runtime,create=source
    data[:]=rows(['0+0+0']+['1+0+0']*(hits*2)+['0+0+0']*400)
    index=create();index.build(c)
    assert index.result(c,0)['historicalMaximum'] is None
    assert index.compact_result(c,100,1)['historicalMaximum'] is None


@pytest.mark.parametrize('sliding,research',[(False,False),(False,True),(True,False)])
def test_pages_share_summary_without_sharing_mutable_responses(source,monkeypatch,sliding,research):
    c,data,store,runtime,create=source
    if sliding:c['source']='zhima'
    if research:c['research1086']=True
    data[:]=rows(['0+0+0']+['1+0+0']*1500)
    index=create();index.build(c);queries=[];connect=store.connect
    @contextmanager
    def traced():
        with connect() as db:
            db.set_trace_callback(queries.append);yield db
    monkeypatch.setattr(store,'connect',traced)
    with store.connect() as db:before=list(db.iterdump())
    first=index.compact_result(c,100,1)
    second=index.compact_result(c,100,2)
    assert first['page']==1 and second['page']==2
    assert first['chartHits']==second['chartHits'] and first['observation']==second['observation']
    assert len(first['hits'])==len(second['hits'])==20
    assert {r['index'] for r in first['hits']}.isdisjoint(r['index'] for r in second['hits'])
    assert sum('min(ordinal-rn)' in q for q in queries)==1
    assert sum('SELECT avg(gap),max(gap)' in q for q in queries)==1
    assert len(index.compact_cache)==1
    first['chartHits'][0]['end'][2]='caller mutation'
    second['observation']['samples']=-1
    fresh=index.compact_result(c,100,1)
    assert fresh['chartHits'][0]['end'][2]!='caller mutation'
    assert fresh['observation']['samples']>0
    with ThreadPoolExecutor(max_workers=8) as pool:
        pages=list(pool.map(lambda p:index.compact_result(c,100,p),[1,2,3,4,5]*4))
    assert [r['page'] for r in pages]==[1,2,3,4,5]*4
    assert len(index.compact_cache)==1
    with store.connect() as db:assert list(db.iterdump())==before
    # A newer checkpoint replaces the effective summary without changing rows
    # held by an earlier caller or losing the all-history ordinal.
    data.extend(rows(['1+0+0']*4,data[-1][0]+1));index.build(c)
    updated=index.compact_result(c,100,1)
    assert updated['last']==data[-1] and updated['total']>fresh['total']
    assert fresh['last']!=updated['last']
    index.close()


def test_cached_summary_never_bypasses_integrity_and_empty_last_pages(source):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    first=index.compact_result(c,50,1)
    assert index.compact_result(c,50,999)['hits']==first['hits']
    with store.connect() as db:
        db.execute('UPDATE occurrence_hits SET ordinal=99 WHERE key=? AND ordinal=1',(c['key'],))
    with pytest.raises(ValueError,match='不一致'):index.compact_result(c,50,1)
    index.close()


def test_summary_cache_is_bounded_and_index_shutdown_joins_worker(source):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    # Exercise the existing chart-size dimension to create distinct summaries.
    for size in range(3,133):index.compact_result(c,50,1,chart_size=size)
    assert len(index.compact_cache)==128
    future=index.executor.submit(lambda:index.compact_result(c,50,1))
    index.close()
    assert future.done() and all(not thread.is_alive() for thread in index.executor._threads)
