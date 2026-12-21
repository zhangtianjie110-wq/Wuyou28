"""Persistent historical occurrences: alignment, durable replay, and real sources."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import threading
from types import SimpleNamespace

import pytest

from webapp.combination_occurrences import OccurrenceIndex, custom_sum_config
from webapp.store import WebStore


def rows(numbers, first=100):
    origin = datetime(2026, 1, 1)
    return [[first+i, (origin+timedelta(minutes=i)).isoformat(' '), n,
             sum(map(int, n.split('+')))] for i, n in enumerate(numbers)]


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB', str(tmp_path/'unconfigured.sqlite3'))
    store = WebStore(tmp_path/'data')
    config = dict(key='p0,p0:1|1', types=['p0','p0'], seq=['1','1'], theory=.01)
    data = rows(['0+0+0']+['1+0+0']*7)
    runtime = SimpleNamespace(store=store, conditions=lambda:{'conditions':[config]},
                              _history_seed=lambda:data,
                              history=lambda after=None:dict(previous=data[0], rows=data[1:], last=data[-1][0]))
    indexes = []
    def create():
        index = OccurrenceIndex(runtime);indexes.append(index)
        return index
    yield config, data, store, runtime, create
    for index in indexes:
        index.executor.shutdown(wait=True)


@pytest.mark.parametrize('legs',[1,2,3])
def test_custom_sums_count_overlapping_windows_without_changing_catalog(source, legs):
    original, data, store, runtime, create=source
    data[:]=rows(['0+0+0']*65+['1+0+0'])
    key=','.join(['sum']*legs)+':'+ '|'.join(['0']*legs)
    index=create()
    index.request(key,50,window=50,compact=True)
    for future in list(index.jobs.values()):future.result()
    result=index.request(key,50,window=50,compact=True)
    assert result['ready'] and result['total']==66-legs and result['current']==1
    assert result['observation']==dict(window=50,samples=50,intervals=50,sum=50,maximum=1)
    assert result['chartHits'][-1]['gap']==1
    detail=index.detail(key,result['hits'][0]['end'][0])
    assert len(detail['draws'])==legs and all(r[3]==0 for r in detail['draws'])
    assert runtime.conditions()['conditions']==[original]


@pytest.mark.parametrize('key',['sum:28','sum:01','sum:-1','sum:0|1','sum,sum:0',
                                  'sum,sum,sum,sum:0|0|0|0','p0:0','sum:0:1'])
def test_custom_sums_reject_invalid_selections(key):
    assert custom_sum_config(key) is None


def test_nonoverlap_recent_selection_keeps_preceding_gap_and_partial_restart(source):
    c, data, store, runtime, create = source
    index = create();index.build(c)
    result = index.result(c, 2)
    assert result['total'] == 3
    assert [r['end'][0] for r in result['hits']] == [104,106]
    assert [r['gap'] for r in result['hits']] == [2,2]
    assert result['average'] == 2 and result['current'] == 1
    # A partial first leg at 107 survives process restart and completes at 108.
    data.append(rows(['1+0+0'], 108)[0])
    restarted = create();restarted.build(c);restarted.build(c)
    result = restarted.result(c, 100)
    assert result['total'] == 4 and result['limited']
    assert result['hits'][-1]['start'][0] == 107
    assert result['hits'][-1]['end'][0] == 108 and result['current'] == 0


def test_missing_draw_rejected_then_backfill_recovers(source):
    c, data, store, runtime, create = source
    missing = data.pop(3)
    index = create()
    with pytest.raises(ValueError, match='不连续'):
        index.build(c)
    data.insert(3,missing)
    index.build(c)
    assert index.result(c,0)['total'] == 3


def test_production_rejects_partial_cache_instead_of_wrong_lifetime_ordinals(source):
    c, data, store, runtime, create = source
    runtime.requires_full_occurrence_history = True
    index = create()
    with pytest.raises(ValueError, match='全量历史'):
        index.build(c)
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM occurrence_hits').fetchone()[0] == 0
    # Once the genuine missing prefix is supplied, every condition is eligible.
    data[:0] = rows(['0+0+0']*99,1)
    index.build(c)
    assert index.result(c,0)['first'] == 2
    assert index.result(c,0)['total'] == 3


def test_triple_latest_completion_survives_append_and_restart(source):
    c, data, store, runtime, create = source
    c.update(key='triple:902',types=['triple'],seq=['902'],theory=.001)
    data[:] = rows(['0+0+0','9+0+2']+['0+0+0']*166)
    index=create();index.build(c)
    assert index.result(c,0)['current'] == 166
    data.append(rows(['9+0+2'],268)[0])
    restarted=create();restarted.build(c)
    result=restarted.result(c,0)
    assert result['total'] == 2 and result['current'] == 0
    assert result['hits'][-1]['index'] == 2
    assert result['hits'][-1]['gap'] == 167
    assert result['lastHit'] == data[-1]


def test_revised_draw_rejected_and_previous_hits_preserved(source):
    c, data, store, runtime, create = source
    index = create();index.build(c)
    data[3][2:] = ['2+0+0',2]
    with pytest.raises(ValueError, match='修订'):
        create().build(c)
    assert index.result(c,0)['total'] == 3


def test_archive_backfill_realigns_rounds_without_duplicates(source, tmp_path):
    c, data, store, runtime, create = source
    index = create();index.build(c)
    archive = tmp_path/'archive.sqlite3'
    store.full_history_path = archive
    with sqlite3.connect(archive) as db:
        db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)', rows(['0+0+0','1+0+0'],98)+data)
    index.build(c)
    result = index.result(c,0)
    assert result['first'] == 99 and result['total'] == 3
    # Older data is retained after the external archive is temporarily absent.
    store.full_history_path = None
    create().build(c)
    assert create().result(c,0)['first'] == 99


def test_all_supported_families_match_original_browser_replay(source):
    c, data, store, runtime, create = source
    rng = random.Random(17)
    data[:] = rows(['+'.join(str(rng.randrange(10)) for _ in range(3)) for _ in range(4000)])
    source_root = Path(__file__).resolve().parents[2]
    model = json.loads((source_root/'webapp/combination_model.json').read_text(encoding='utf-8'))
    # Cover each distinct family, including expanded routes and positional triples.
    configs = {tuple(r['config']['types']):r['config'] for r in model['routes']}
    index = create()
    script = """require('./webapp/combination_assets/roll-rules.js');
require('./webapp/combination_assets/condition-analysis-core.js');
let text='';process.stdin.on('data',s=>text+=s);process.stdin.on('end',()=>{
const d=JSON.parse(text);console.log(JSON.stringify(d.configs.map(condition=>{
const r=ConditionAnalysis.analyze({rows:d.rows.slice(1),previous:d.rows[0],condition,count:d.rows.length});
return r.hits.map(h=>[h.start[0],h.end[0],h.gap]);})));});"""
    expected = json.loads(subprocess.run(['node','-e',script], input=json.dumps(dict(rows=data,configs=list(configs.values()))),
                                        text=True,capture_output=True,check=True,cwd=source_root).stdout)
    for config, hits in zip(configs.values(),expected):
        index.build(config)
        actual = index.result(config,0)
        assert [[h['start'][0],h['end'][0],h['gap']] for h in actual['hits']] == hits


def test_asynchronous_request_and_bad_key(source):
    c, data, store, runtime, create = source
    index = create()
    with pytest.raises(ValueError,match='当前组合池'):
        index.request('unknown',100)
    first = index.request(c['key'],100)
    if not first['ready']:
        index.jobs[c['key']].result(timeout=10)
        assert index.request(c['key'],100)['total'] == 3


def test_background_retains_raw_history_without_eager_strategy_replay(source):
    c, data, store, runtime, create = source
    index = create();index.sync_in_background();index.sync_job.result(timeout=10)
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM occurrence_draws').fetchone()[0] == 8
        assert db.execute('SELECT count(*) FROM occurrence_hits').fetchone()[0] == 0
    # The hot cache can roll forward; retained raw history still spans all draws.
    data[:] = data[-2:]+rows(['1+0+0'],108)
    index.sync_in_background();index.sync_job.result(timeout=10)
    restarted = create();restarted.build(c)
    result = restarted.result(c,0)
    assert result['first'] == 101 and result['total'] == 4


def test_interrupted_batch_resumes_from_atomic_checkpoint(source, monkeypatch):
    from contextlib import contextmanager
    c, data, store, runtime, create = source
    data[:] = rows(['0+0+0']+['1+0+0']*6000)
    original = store.connect
    @contextmanager
    def interrupted():
        with original() as db:
            def checkpoint(sql):
                if sql.startswith('INSERT OR REPLACE INTO occurrence_checkpoints') and '6100' in sql:
                    # Authorizer exceptions are swallowed; interrupt the query.
                    db.interrupt()
            db.set_trace_callback(checkpoint)
            yield db
    monkeypatch.setattr(store,'connect',interrupted)
    with pytest.raises(sqlite3.OperationalError,match='interrupt'):
        create().build(c)
    with store.connect() as db:
        state = json.loads(db.execute('SELECT state FROM occurrence_checkpoints').fetchone()[0])
        assert state['last'][0] == 5100 and state['hits'] == 2500
        assert db.execute('SELECT count(*) FROM occurrence_hits').fetchone()[0] == 2500
    monkeypatch.setattr(store,'connect',original)
    index = create();index.build(c)
    assert index.result(c,0)['total'] == 3000


def test_occurrence_endpoint_parameters_and_async_payload(source):
    from fastapi import HTTPException
    from webapp.combinations import response
    c, data, store, runtime, create = source
    runtime.lock = threading.RLock()
    runtime.occurrence_index = create()
    def call(**params):
        request = SimpleNamespace(query_params=params)
        return response('occurrences.json',store.root,runtime=runtime,request=request)
    for limit in ('5000','-1','100.0'):
        with pytest.raises(HTTPException) as caught:
            call(key=c['key'],limit=limit)
        assert caught.value.status_code == 422
    with pytest.raises(HTTPException) as caught:
        call(key='unknown',limit='100')
    assert caught.value.status_code == 409
    result = call(key=c['key'],limit='100')
    payload = json.loads(result.body)
    if not payload['ready']:
        runtime.occurrence_index.jobs[c['key']].result(timeout=10)
        result = call(key=c['key'],limit='100')
        payload = json.loads(result.body)
    assert result.headers['cache-control'] == 'no-store'
    assert payload['ready'] and payload['total'] == 3 and payload['limited']


@pytest.mark.parametrize('window',[500,1000,0])
def test_occurrence_endpoint_accepts_large_and_all_history_windows(source,window):
    from webapp.combinations import response
    c,data,store,runtime,create=source
    runtime.lock=threading.RLock()
    runtime.occurrence_index=create()
    runtime.occurrence_index.build(c)
    request=SimpleNamespace(query_params=dict(key=c['key'],limit='0',window=str(window)))
    result=response('occurrences.json',store.root,runtime=runtime,request=request)
    payload=json.loads(result.body)
    assert payload['ready'] and payload['observation']['window']==window
    assert len(payload['hits'])==2
    assert payload['observation']['samples']==2


@pytest.mark.parametrize('window',[500,1000,0])
def test_compact_occurrence_payload_pages_details_and_bounds_chart(source,window):
    from webapp.combinations import response
    c,data,store,runtime,create=source
    data[:]=rows(['0+0+0']+['1+0+0']*5000)
    index=create();index.build(c)
    runtime.lock=threading.RLock();runtime.occurrence_index=index
    def call(page):
        request=SimpleNamespace(query_params=dict(key=c['key'],limit='0',window=str(window),compact='1',page=str(page)))
        return json.loads(response('occurrences.json',store.root,runtime=runtime,request=request).body)
    first=call(1);second=call(2)
    assert first['ready'] and first['total']==2500
    expected=min(window,2499) if window else 2499
    assert first['recordCount']==expected and first['pages']==(expected+19)//20
    assert len(first['hits'])==20 and len(second['hits'])==20
    assert first['hits'][0]['index']>second['hits'][0]['index']
    assert len(first['chartHits'])<=600
    assert first['observation']['samples']==(expected-1 if window==0 else expected)
    assert first['observation']['sum'] is not None
    assert first['observation']['maximum']==2
    assert second['observation']['maximum']==first['observation']['maximum']


@pytest.mark.parametrize('types,seq',[
    (['triple'],['902']),(['sum'],['1']),(['pattern'],['豹子']),
    (['triple','triple'],['111','222']),
    (['sum','pattern','triple'],['0','豹子','222']),
    (['p0','p1','p2'],['1','2','2']),
    (['shape','shape','shape'],['小单','小双','大单']),
    (['pattern','triple'],['','902']),
])
def test_sparse_number_lookup_matches_every_round_including_skipped_failures(source,types,seq):
    from webapp.combination_runtime import features
    c,data,store,runtime,create=source
    c.update(key=','.join(types)+':'+('|'.join(seq)),types=types,seq=seq)
    rng=random.Random(124)
    choices=['9+0+2','0+0+0','0+0+1','1+1+1','2+2+2','9+9+9','4+5+6']
    data[:]=rows([choices[rng.randrange(len(choices))] for _ in range(15000)],1)
    leg=0;start=None;previous=None;expected=[]
    for row in data[1:]:
        if leg==0:start=row
        hit=features(row)[types[leg]]==seq[leg]
        if hit and leg==len(types)-1:
            expected.append(dict(index=len(expected)+1,start=start,end=row,gap=row[0]-previous[0] if previous else None))
            previous=row;leg=0
        elif hit:leg+=1
        else:leg=0
    index=create();index.build(c)
    report=index.result(c,0)
    assert report['hits']==expected and report['last']==data[-1]
    with store.connect() as db:
        checkpoint=json.loads(db.execute('SELECT state FROM occurrence_checkpoints WHERE key=?',(c['key'],)).fetchone()[0])
        assert checkpoint['leg']==leg and checkpoint['start']==start
    # Append only misses: head/current must advance even with no candidates.
    data.extend(rows(['4+5+6']*40,data[-1][0]+1));index.build(c)
    assert index.result(c,0)['hits']==expected
    assert index.result(c,0)['last']==data[-1]


def test_requested_warm_index_returns_ready_without_an_extra_poll(source):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    assert index.request(c['key'],100)['ready']
    assert index.request(c['key'],200)['ready']
    data.append(rows(['1+0+0'],108)[0])
    assert index.request(c['key'],100)['total']==4


def test_current_result_bypasses_busy_replay_queue_and_releases_finished_job(source):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    completed=index.executor.submit(lambda:None);completed.result(timeout=2)
    index.jobs[c['key']]=completed
    entered=threading.Event();release=threading.Event()
    def blocked():entered.set();release.wait(10)
    pending=index.executor.submit(blocked)
    try:
        assert entered.wait(2)
        for count in (50,100,200):
            actual=index.request(c['key'],max(100,count),window=count)
            assert actual==index.result(c,max(100,count),window=count)
            assert actual['ready'] and not pending.done()
        assert c['key'] not in index.jobs
    finally:release.set();pending.result(timeout=10)


@pytest.mark.parametrize('change',['restart','append','config','checkpoint','backfill','archive','source_error'])
def test_current_result_requires_validated_current_source_and_checkpoint(source,tmp_path,change):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    assert index.current_result(c,100)['ready']
    if change=='restart':index=create()
    elif change=='append':data.append(rows(['1+0+0'],108)[0])
    elif change=='config':c['seq']=['2','2']
    elif change=='checkpoint':
        with store.connect() as db:
            state=json.loads(db.execute('SELECT state FROM occurrence_checkpoints').fetchone()[0])
            state['last']=data[-2]
            db.execute('UPDATE occurrence_checkpoints SET state=?',(json.dumps(state),))
    elif change=='backfill':
        with store.connect() as db:db.execute('INSERT INTO occurrence_draws VALUES(?,?,?,?)',rows(['0+0+0'],99)[0])
    elif change=='archive':
        store.full_history_path=tmp_path/'new-archive.sqlite3'
        with sqlite3.connect(store.full_history_path) as db:
            db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
    else:runtime.history=lambda after=None:dict(error='历史尚未同步')
    assert index.current_result(c,100) is None


@pytest.mark.parametrize('change',['raw_gap','hit_ordinal','source_head','full_origin'])
def test_current_result_keeps_history_integrity_guards(source,change):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    with store.connect() as db:
        if change=='raw_gap':db.execute('DELETE FROM occurrence_draws WHERE issue=103')
        elif change=='hit_ordinal':db.execute('UPDATE occurrence_hits SET ordinal=99 WHERE issue=102')
        elif change=='source_head':db.execute("UPDATE occurrence_draws SET number='2+0+0',total=2 WHERE issue=107")
        else:runtime.requires_full_occurrence_history=True
    with pytest.raises(ValueError):index.request(c['key'],100)


@pytest.mark.parametrize('batch_size',[1,2,5,5000])
def test_first_leg_replay_matches_dense_replay_across_batches_and_restart(source,monkeypatch,batch_size):
    from webapp.combination_runtime import features
    c,data,store,runtime,create=source
    c.update(key='p2,dragon,sum:6|龙|17',types=['p2','dragon','sum'],seq=['6','龙','17'],research1086=True)
    rng=random.Random(20261121)
    choices=['0+0+6','9+0+6','8+3+6','9+0+1','2+7+8','0+0+0']
    all_rows=rows([rng.choice(choices) for _ in range(400)]+['0+0+6','9+0+1','2+7+8'],1)
    for right in (401,402,403):
        data[:]=all_rows[:right]
        index=create();original=index.replay_batches
        def small_batches(*args,**kwargs):
            kwargs['batch_size']=batch_size
            return original(*args,**kwargs)
        monkeypatch.setattr(index,'replay_batches',small_batches)
        index.build(c)
        leg=0;start=None;previous=None;expected=[]
        for row in data[1:]:
            if leg==0:start=row
            hit=features(row)[c['types'][leg]]==c['seq'][leg]
            if hit and leg==2:
                expected.append(dict(index=len(expected)+1,start=start,end=row,gap=row[0]-previous[0] if previous else None))
                previous=row;leg=0
            elif hit:leg+=1
            else:leg=0
        assert index.result(c,0)['hits']==expected
        with store.connect() as db:
            state=json.loads(db.execute('SELECT state FROM occurrence_checkpoints WHERE key=?',(c['key'],)).fetchone()[0])
        assert state['leg']==leg and state['previous']==previous


def test_slow_builds_share_one_job_without_holding_request_lock(source,monkeypatch):
    c,data,store,runtime,create=source
    index=create();entered=threading.Event();release=threading.Event();calls=[]
    original=index.build
    def blocked(config):
        calls.append(config['key']);entered.set();release.wait(10)
        return original(config)
    monkeypatch.setattr(index,'build',blocked)
    try:
        assert not index.request(c['key'],100)['ready']
        assert entered.wait(2)
        assert not index.request(c['key'],100)['ready']
        assert calls==[c['key']]
    finally:release.set()
    index.jobs[c['key']].result(timeout=10)
    assert index.request(c['key'],100)['ready']


def test_sparse_lookup_never_hides_a_missing_raw_period(source):
    c,data,store,runtime,create=source
    c.update(key='triple:902',types=['triple'],seq=['902'])
    index=create();index.build(c)
    with store.connect() as db:db.execute('DELETE FROM occurrence_draws WHERE issue=103')
    with pytest.raises(ValueError,match='缺期'):index.build(c)


@pytest.mark.parametrize('change', ['number','invalid_time','missing_cache_row'])
def test_restart_full_archive_comparison_checks_older_rows_outside_recent_overlap(source,tmp_path,change):
    from contextlib import closing
    c,data,store,runtime,create=source
    data[:]=rows(['0+0+0']*12000,1)
    archive=tmp_path/'archive.sqlite3';store.full_history_path=archive
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)',data)
    index=create();index.build(c)
    if change=='missing_cache_row':
        with store.connect() as db:db.execute('DELETE FROM occurrence_draws WHERE issue=10')
        restarted=create();restarted.build(c)
        assert restarted.result(c,0)==index.result(c,0)
        with store.connect() as db:assert db.execute('SELECT count(*) FROM occurrence_draws').fetchone()[0]==12000
    else:
        with closing(sqlite3.connect(archive)) as db, db:
            if change=='number':db.execute("UPDATE draws SET number='1+0+0',total=1 WHERE issue=10")
            else:db.execute("UPDATE draws SET draw_time='not a date' WHERE issue=10")
        with pytest.raises(ValueError):create().build(c)
        with store.connect() as db:
            assert list(db.execute('SELECT * FROM occurrence_draws WHERE issue=10').fetchone())==data[9]
