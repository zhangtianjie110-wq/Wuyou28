"""Lifetime display averages stay independent from legacy observation windows."""
import pytest

from webapp.tests.test_combination_occurrences import source, rows


@pytest.mark.parametrize('sliding', [False, True])
def test_lifetime_average_keeps_older_gaps_and_latest_completion(source, sliding):
    c, data, store, runtime, create = source
    c.update(key='p0:1', types=['p0'], seq=['1'], theory=.1)
    if sliding:c['source']='zhima'
    data[:] = rows(['0+0+0','1+0+0']+['0+0+0']*300+['1+0+0']+['0+0+0','1+0+0']*120+['0+0+0']*50+['1+0+0'],1)
    index=create();index.build(c)
    full=index.result(c,0)
    gaps=[r['gap'] for r in full['hits'] if r['gap'] is not None]
    expected=sum(gaps)/len(gaps)
    assert full['current']==0 and gaps[-1]==51 and max(gaps)==301
    assert expected!=sum(gaps[-50:])/50
    with store.connect() as db:before=list(db.iterdump())
    for window in (50,100,200,500,1000,2000,0):
        report=index.result(c,window,window=window)
        assert report['historicalAverage']==expected
        for page in (1,2):
            compact=index.compact_result(c,window,page)
            assert compact['historicalAverage']==expected
            assert compact['recordCount']==min(window,len(gaps)) if window else compact['recordCount']==len(gaps)
    with store.connect() as db:assert list(db.iterdump())==before
    data.extend(rows(['0+0+0']*400,data[-1][0]+1));index.build(c)
    assert index.compact_result(c,50,1)['historicalAverage']==expected
    assert index.result(c,50,window=50)['current']==400


@pytest.mark.parametrize('hits', [0,1])
def test_lifetime_average_is_unknown_without_two_occurrences(source,hits):
    c,data,store,runtime,create=source
    data[:]=rows(['0+0+0']+['1+0+0']*(hits*2)+['0+0+0']*400)
    index=create();index.build(c)
    assert index.result(c,50,window=50)['historicalAverage'] is None
    assert index.compact_result(c,50,1)['historicalAverage'] is None


@pytest.mark.parametrize('window', [50, 100, 200, 500, 2000])
def test_complete_windows_exclude_newly_completed_gap_and_keep_orders(source, window):
    c, data, store, runtime, create = source
    c.update(key='p0:1', types=['p0'], seq=['1'], theory=.1)
    numbers = ['0+0+0', '1+0+0'] + ['0+0+0', '1+0+0'] * max(220, window+20)
    numbers += ['0+0+0'] * 100 + ['1+0+0']
    data[:] = rows(numbers, 1)
    index = create()
    index.build(c)
    with store.connect() as db:
        before = '\n'.join(db.iterdump())
    report = index.result(c, 100, window=window)
    assert report['observation'] == dict(window=window, samples=window, intervals=window, sum=window*2)
    assert report['current'] == 0
    assert len(report['hits']) == window and report['hits'][-1]['gap'] == 101
    assert report == index.result(c, 100, window=window)
    with store.connect() as db:
        assert '\n'.join(db.iterdump()) == before
    # After a miss, that completed gap belongs to the prior sample window.
    data.extend(rows(['0+0+0'], data[-1][0]+1))
    index.build(c)
    report = index.result(c, 100, window=window)
    assert report['observation']['sum'] == (window-1)*2+101
    assert report['current'] == 1


def test_insufficient_intervals_do_not_supply_a_trigger_mean(source):
    c, data, store, runtime, create = source
    index = create()
    index.build(c)
    report = index.result(c, 100, window=50)
    assert report['observation']['sum'] is None
    assert report['observation']['samples'] < 50
    assert all(r['gap'] is not None for r in report['hits'])
    with pytest.raises(ValueError, match='样本无效'):
        index.result(c, 100, window=51)


def test_window_api_rejects_unknown_counts_and_preserves_old_response(source):
    import json
    import threading
    from types import SimpleNamespace
    from fastapi import HTTPException
    from webapp.combinations import response

    c, data, store, runtime, create = source
    runtime.lock = threading.RLock()
    runtime.occurrence_index = create()
    runtime.occurrence_index.build(c)
    def call(**params):
        request = SimpleNamespace(query_params=dict(key=c['key'], limit='100') | params)
        return response('occurrences.json', store.root, runtime=runtime, request=request)
    for value in ('51', '-50', '50.0', '501', '1 OR 1'):
        with pytest.raises(HTTPException) as caught:
            call(window=value)
        assert caught.value.status_code == 422
    report = json.loads(call(window='50').body)
    assert report['ready'] and report['observation']['window'] == 50
    for compact in ('0', '1'):
        report = json.loads(call(limit='2000', window='2000', compact=compact).body)
        assert report['ready'] and report['observation']['window'] == 2000
        assert report['observation']['samples'] < 2000
        assert report['observation']['sum'] is None
    old = json.loads(call().body)
    assert 'observation' not in old
    assert len(old['hits']) == 3  # Existing callers still select occurrences.
