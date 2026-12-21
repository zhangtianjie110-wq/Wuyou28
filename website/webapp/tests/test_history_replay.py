from .vip_support import grant_vip
import asyncio
from copy import deepcopy

from webapp.backtest import replay
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient, detail, draw
from .test_website import site, login


def test_no_lookahead_and_no_follow_across_missing_issue(tmp_path):
    store=WebStore(tmp_path)
    store.save_draws([draw(n) for n in (101,102,103,106,107)])
    data=replay(store,store,rule='follow',dimension='odd_even',limit=10000)
    assert [r['nbr'] for r in data['items']]==['107','103','102']
    assert [r['prediction'] for r in data['items']]==['双','双','单']
    assert data['wins']==0 and data['losses']==3
    assert data['max_loss']==2 and data['skipped']==2
    reverse=replay(store,store,rule='reverse',dimension='odd_even')
    assert reverse['wins']==3 and reverse['max_win']==2
    fixed=replay(store,store,rule='fixed',dimension='big_small',target='小')
    assert fixed['total']==5 and fixed['wins']==3
    # Adding later outcomes cannot change a replay anchored at the old issue.
    store.save_draws([draw(108)])
    anchored=replay(store,store,rule='follow',dimension='odd_even',end_issue=data['end_issue'])
    assert anchored['items']==data['items']


def test_archive_survives_cache_eviction_restart_settlement_and_conflicts(tmp_path):
    store=WebStore(tmp_path)
    original=detail()
    store.save('sf',{'value':909},original)
    version=store.archive_algorithms()[0]['version']
    update=deepcopy(original)
    update['records'][0].update(time=draw(102)['time'],number=draw(102)['number'],hit=False)
    store.save('sf',{'value':909},update)
    store.save('sf',{'value':909},update)
    with store.connect() as db:
        db.execute('DELETE FROM responses')
    store=WebStore(tmp_path)
    data=replay(store,store,source='rain',algorithm_id=909,version=version)
    assert data['total']==2 and data['losses']==2
    with store.connect() as db:
        row=db.execute("SELECT origin FROM algorithm_history WHERE issue='102'").fetchone()
        assert row['origin']=='pending_seen'
    # A correction is preserved as a conflict, never silently replacing evidence.
    update['records'][0]['hit']=True
    store.save('sf',{'value':909},update)
    data=replay(store,store,source='rain',algorithm_id=909,version=version)
    assert data['total']==1 and data['conflicts']==1
    renamed=deepcopy(original);renamed['name']='新算法版本'
    store.save('sf',{'value':909},renamed)
    assert len(store.archive_algorithms())==2


def test_cached_details_seed_once(tmp_path):
    store=WebStore(tmp_path)
    store.save('sf',{'value':909},detail())
    with store.connect() as db:
        db.execute('DELETE FROM algorithm_history')
        db.execute('DELETE FROM archive_algorithms')
        db.execute("DELETE FROM config WHERE key='archive_seed_v1'")
    store=WebStore(tmp_path)
    assert store.archive_algorithms()[0]['total']==1






def test_gap_fill_and_failed_issue_backoff(tmp_path):
    async def scenario():
        SampleClient.failure=None
        SampleClient.calls=[]
        store=WebStore(tmp_path)
        store.save_draws([draw(n) for n in (101,103,105)])
        assert store.history_quality()['missing_issues']==2
        service=RainService(store,MemoryVault(KEY),client_factory=SampleClient)
        try:
            assert await service.repair_one()
            assert store.history_quality()['missing_issues']==1
            assert store.next_history_gap()=='102'
            from app.yu28 import YU28Error
            SampleClient.failure=YU28Error('历史暂不可用',404)
            await service.repair_one()
            assert store.history_quality()['missing_issues']==1
            assert store.next_history_gap() is None
            assert store.history_quality()['retry_waiting']==1
            SampleClient.failure=None
            with store.connect() as db:
                db.execute('UPDATE history_repairs SET retry_at=0')
            await service.repair_one()
            assert store.history_quality()['missing_issues']==0
            assert store.next_history_gap() is None
        finally:
            SampleClient.failure=None
            await service.close()
    asyncio.run(scenario())
