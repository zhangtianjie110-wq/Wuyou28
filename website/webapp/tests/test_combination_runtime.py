"""Managed history, prospective paper decisions, and shared freshness rules."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from webapp.combination_runtime import CombinationRuntime, ZONE
from webapp.store import WebStore


@pytest.fixture
def runtime(tmp_path):
    clock=[datetime.now(ZONE).replace(microsecond=0)]
    def row(issue,number='1+2+3'):
        return [issue,(clock[0]+timedelta(seconds=(issue-100)*210)).strftime('%Y-%m-%d %H:%M:%S'),number,sum(map(int,number.split('+')))]
    config=dict(id=0,key='p0,p1:1|2',label='1 → 2',types=['p0','p1'],seq=['1','2'],
                theory=.01,odds=100,rule={'id':'blend','lift':1.15},enabled=[True]*24,probabilities=[.1]*24,
                steps=[{'stake':100,'returned':998},{'stake':1000,'returned':9980}])
    seed=dict(manifestHash='fixed-training',last=row(100),routes=[dict(config=config,
        virtual=dict(completed=0,previous=-1,maximum=0,sum=0,gaps=0,leg=0))])
    store=WebStore(tmp_path/'data')
    store.save_draws([dict(nbr=str(i),time=row(i)[1],number=row(i)[2]+'='+str(row(i)[3]),result=row(i)[3],combination='小双') for i in range(98,101)])
    store.save('kj',{'limit':1},{'data':[]})
    runner=CombinationRuntime(store,seed=seed,history_seed=[row(i) for i in range(98,101)],clock=lambda:clock[0])
    def append(issue,number='1+2+3'):
        # Preserve timestamps relative to original issue 100 while moving the clock.
        stamp=datetime.fromisoformat(seed['last'][1]).replace(tzinfo=ZONE)+timedelta(seconds=(issue-100)*210)
        clock[0]=stamp
        total=sum(map(int,number.split('+')))
        store.save_draws([dict(nbr=str(issue),time=stamp.strftime('%Y-%m-%d %H:%M:%S'),number=number+'='+str(total),result=total,combination=('大' if total>=14 else '小')+('单' if total%2 else '双'))])
    return runner,store,clock,append


def test_public_catalog_encoding_is_cached_and_invalidated_by_model_version(runtime,monkeypatch):
    import gzip
    runner,_,_,_=runtime
    original=runner.conditions;calls=[]
    def catalog():
        calls.append(True)
        return original()
    monkeypatch.setattr(runner,'conditions',catalog)
    raw,compressed=runner.conditions_payload()
    assert gzip.decompress(compressed)==raw
    assert json.loads(raw)==original()
    assert set(json.loads(raw)['conditions'][0])=={'key','label','types','seq','theory','odds'}
    assert runner.conditions_payload()[0] is raw
    assert len(calls)==1
    runner.seed['routes'][0]['config']['label']='updated catalog'
    revised,zipped=runner.conditions_payload()
    assert json.loads(revised)['conditions'][0]['label']=='updated catalog'
    assert gzip.decompress(zipped)==revised and len(calls)==2


def test_history_delta_and_missing_reference_fall_back_to_full(runtime):
    runner,_,_,append=runtime
    runner.refresh()
    history=runner.history()
    assert history['previous'][0]==98 and history['first']==99 and history['last']==100
    append(101);runner.refresh()
    delta=runner.history(after=100)
    assert delta['delta'] and delta['previous'][0]==100 and [r[0] for r in delta['rows']]==[101]
    assert runner.history(after=101)['rows']==[]
    assert not runner.history(after=97)['delta']






