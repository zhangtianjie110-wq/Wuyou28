"""Verified public original results fill real gaps without touching wager evidence."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from app.yu28 import YU28Error
from webapp.catalog_history_stats import CatalogHistoryStats
from webapp.combination_occurrences import OccurrenceIndex
from webapp.combination_runtime import CombinationRuntime
from webapp.history_fallback import PublicHistoryClient, parse_history, verified_repair
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient
from .test_history_recovery import draw


class MissingClient(SampleClient):
    def fetch_draw_by_issue(self, issue):
        raise YU28Error('missing',404)


def test_real_nineteen_results_recover_offline_and_existing_statistics_match_replay(tmp_path,monkeypatch):
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK','on')
    monkeypatch.setattr(PublicHistoryClient,'fetch',lambda _:pytest.fail('Bundled original evidence needs no network'))
    source,fingerprint=PublicHistoryClient().snapshot()
    complete=[source[str(i)] for i in range(3512374,3512435)]
    store=WebStore(tmp_path/'recovered')
    store.save_draws([r for r in complete if not 3512395<=int(r['nbr'])<=3512413])
    store.put('account-sentinel',dict(balance=123456))
    store.put('web_order_recovery:unknown',dict(status='UNKNOWN',nonce=123))
    with store.connect() as db:
        db.execute("INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,pnl) VALUES(1,'keep','3512395',0,'1','2',100,'[]','PAN','','',123,'keep','UNKNOWN','AWAITING',NULL)")
        protected={t:[tuple(r) for r in db.execute('SELECT * FROM '+t)] for t in ('web_task_orders','web_task_runs','tasks','task_records','schemes','users')}
    async def recover():
        service=RainService(store,MemoryVault(KEY),client_factory=MissingClient)
        notifications=[]
        service.history_listeners.add(lambda:notifications.append(True))
        service.draw_listeners.add(lambda:pytest.fail('Recovery cannot execute historical bets'))
        try:
            assert await service.repair_one()
            assert notifications==[True]
        finally:await service.close()
    asyncio.run(recover())
    assert store.history_quality()['missing_issues']==0
    assert store.history_quality()['recovery']['fallback']['payload_sha256']==fingerprint
    assert len(store.history_quality()['recovery']['fallback']['recovered_issues'])==19
    assert store.draws(issue='3512395')['items'][0]['number']=='2+3+1=6'
    assert store.draws(issue='3512413')['items'][0]['number']=='5+5+0=10'
    assert store.get('account-sentinel')==dict(balance=123456)
    assert store.get('web_order_recovery:unknown')==dict(status='UNKNOWN',nonce=123)
    with store.connect() as db:
        for t,rows in protected.items():assert [tuple(r) for r in db.execute('SELECT * FROM '+t)]==rows
    fresh=WebStore(tmp_path/'fresh');fresh.save_draws(complete)
    config=dict(key='p0,p0:1|1',types=['p0','p0'],seq=['1','1'],theory=.01)
    def replay(db):
        first=complete[0]
        runtime=CombinationRuntime(db,seed=dict(routes=[dict(config=config)]),
            history_seed=[[int(first['nbr']),first['time'],first['number'].split('=')[0],sum(map(int,first['number'].split('=')[0].split('+')))]])
        index=OccurrenceIndex(runtime);runtime.occurrence_index=index
        stats=CatalogHistoryStats(SimpleNamespace(store=db,runtime=runtime))
        try:
            runtime.refresh();assert runtime.report['ready']
            index.build(config);stats._scan()
            return index.result(config,0),deepcopy(stats.snapshot)
        finally:stats.close();asyncio.run(runtime.close())
    assert replay(store)==replay(fresh)


def future_rows():
    return {str(i):draw(i) for i in range(4000100,4000109)}


def test_future_gap_uses_public_history_and_throttles_reads(tmp_path,monkeypatch):
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK','on')
    rows=future_rows();calls=[]
    monkeypatch.setattr(PublicHistoryClient,'fetch',lambda _:(calls.append(1) or (rows,'future-proof')))
    store=WebStore(tmp_path)
    store.save_draws([r for i,r in rows.items() if int(i) not in range(4000103,4000106)])
    service=RainService(store,MemoryVault(KEY),client_factory=MissingClient)
    try:
        assert service._restore_public_history('4000105')
        assert store.history_quality()['missing_issues']==0
        assert calls==[1]
        assert not service._restore_public_history('4000108')
        assert calls==[1]
    finally:asyncio.run(service.close())


@pytest.mark.parametrize('kind',['number-conflict','time-conflict','internal-gap','time-order','too-few-anchors'])
def test_bad_fallback_never_changes_originals(tmp_path,kind):
    rows=future_rows();store=WebStore(tmp_path)
    known=[r for i,r in rows.items() if int(i) not in range(4000103,4000106)]
    if kind=='too-few-anchors':known=[rows['4000102'],rows['4000106']]
    store.save_draws(known)
    changed=deepcopy(rows)
    if kind=='number-conflict':changed['4000102']=dict(changed['4000102'],number='9+9+9=27')
    if kind=='time-conflict':changed['4000106']['time']='2026-11-29 12:00:00'
    if kind=='internal-gap':changed.pop('4000104')
    if kind=='time-order':changed['4000104']['time']=changed['4000105']['time']
    with store.connect() as db:before=[tuple(r) for r in db.execute('SELECT * FROM draws')]
    with pytest.raises(ValueError):verified_repair(store,changed,'4000105')
    with store.connect() as db:assert [tuple(r) for r in db.execute('SELECT * FROM draws')]==before


@pytest.mark.parametrize('change',[dict(expect=True),dict(expect='0001'),dict(opencode='10+1+2'),dict(opencode='1+2+3=6'),dict(opentime='2026-02-30 01:00:00')])
def test_parser_rejects_invalid_original_records(change):
    row=dict(expect=1,opentime='2026-11-29 12:00:00',opencode='1+2+3')
    with pytest.raises((ValueError,YU28Error)):
        parse_history(json.dumps(dict(status=1,total=1,data=[dict(row,**change)])).encode())


def test_duplicate_issues_rejected():
    row=dict(expect=1,opentime='2026-11-29 12:00:00',opencode='1+2+3')
    with pytest.raises(ValueError):parse_history(json.dumps(dict(status=1,total=2,data=[row,row])).encode())


def test_fallback_transport_has_no_credentials_and_does_not_follow_redirects(monkeypatch):
    calls=[]
    class Connection:
        def __init__(self,host,timeout):calls.append((host,timeout))
        def request(self,method,path,headers):calls.append((method,path,headers))
        def getresponse(self):return SimpleNamespace(status=302,read=lambda n:b'{}')
        def close(self):calls.append('closed')
    monkeypatch.setattr('webapp.history_fallback.http.client.HTTPSConnection',Connection)
    with pytest.raises(ValueError):PublicHistoryClient().fetch()
    assert calls[0]==('pc2868.com',8)
    assert calls[-1]=='closed'
    assert calls[1][2]=={'Accept':'application/json','User-Agent':'Wuyou28/2.0'}
