"""Historical recovery immediately resumes existing analysis, without execution."""
import asyncio
import threading

import pytest

from webapp.combination_runtime import CombinationRuntime
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, SampleClient
from .test_history_recovery import draw
from .test_website import site


def test_durable_evidence_survives_response_expiry_and_restart(tmp_path):
    async def scenario():
        store=WebStore(tmp_path)
        # Original saved evidence remains after an incomplete draw cache is restored.
        store.save_draws([draw(3512395)],source='rain:qh')
        with store.connect() as db:
            db.execute('DELETE FROM draws')
            db.execute('DELETE FROM responses')
        store.save_draws([draw(3512394),draw(3512396)])
        restarted=WebStore(tmp_path)
        service=RainService(restarted,MemoryVault(KEY))
        service._call=lambda *_:pytest.fail('Durable evidence must recover without network')
        try:
            assert await service.repair_one()
            assert restarted.history_quality()['missing_issues']==0
            assert restarted.draws(issue='3512395')['items'][0]['number']=='1+2+3=6'
        finally:
            await service.close()
    asyncio.run(scenario())


def test_rejected_batch_evidence_is_never_reimported(tmp_path):
    store=WebStore(tmp_path)
    store.save_draws([draw(3512394),draw(3512396)])
    with pytest.raises(ValueError,match='冲突'):
        store.save_draws([dict(draw(3512394),number='2+2+3=7',combination='小单'),
                          draw(3512395)],source='rain:kj')
    assert store.cached_history_draws('3512395')==[]
    assert store.history_quality()['missing_issues']==1


def test_recovery_wakes_runtime_at_same_latest_issue_without_live_execution(tmp_path):
    async def scenario():
        store=WebStore(tmp_path)
        store.save_draws([draw(3512394),draw(3512396)])
        store.save('kj',dict(limit=100),dict(data=[draw(3512395)]))
        runtime=CombinationRuntime(store,seed=dict(routes=[]),
            history_seed=[[3512394,draw(3512394)['time'],'1+2+3',6]])
        gap_seen=threading.Event();resumed=threading.Event()
        refresh=runtime.refresh
        def observed_refresh():
            result=refresh()
            (resumed if result['ready'] else gap_seen).set()
            return result
        runtime.refresh=observed_refresh
        service=RainService(store,MemoryVault(KEY),client_factory=SampleClient)
        service.history_listeners.add(runtime.wake.set)
        service.draw_listeners.add(lambda:pytest.fail('Historical recovery must not trigger execution'))
        try:
            await runtime.start()
            assert await asyncio.to_thread(gap_seen.wait,2)
            assert await service.repair_one()
            # The normal runtime poll is ten seconds; the recovery event bypasses it.
            assert await asyncio.to_thread(resumed.wait,2)
            assert runtime.history_version=='3512396'
            assert runtime.history_error is None
            with store.connect() as db:
                assert db.execute('SELECT count(*) FROM combination_history').fetchone()[0]==3
        finally:
            await service.close()
            await runtime.close()
    asyncio.run(scenario())


def test_server_registers_only_analysis_for_history_recovery(site):
    app,_=site
    service=app.state.service
    runtime=app.state.combination_runtime
    assert runtime.wake.set in service.history_listeners
    assert app.state.auto_simulation.wake.set in service.history_listeners


def test_individual_retry_is_bounded_to_one_minute_and_fair(tmp_path):
    import time
    store=WebStore(tmp_path)
    store.save_draws([draw(3512394),draw(3512414)])
    for issue in range(3512395,3512414):
        store.history_repair_result(str(issue),'404')
    with store.connect() as db:
        assert all(0<row[0]-time.time()<=60 for row in db.execute('SELECT retry_at FROM history_repairs'))
        assert all(row[0]==1 for row in db.execute('SELECT attempts FROM history_repairs'))
        db.execute('UPDATE history_repairs SET retry_at=0')
    chosen=[]
    for _ in range(19):
        issue=store.next_history_gap();chosen.append(issue)
        store.history_repair_result(issue,'404')
    assert len(set(chosen))==19
