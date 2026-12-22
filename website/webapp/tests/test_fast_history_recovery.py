"""Historical recovery immediately resumes existing analysis, without execution."""
import asyncio

import pytest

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
