"""Read-only appearance details use archived draws, with existing account gates."""
from types import SimpleNamespace
import pytest
from webapp.combination_occurrences import OccurrenceIndex
from webapp.tests.test_combination_occurrences import source, rows
from webapp.tests.test_website import site, login


def test_detail_reads_exact_historical_sequence_without_ledger_change(source):
    c,data,store,runtime,create=source
    index=create();index.build(c)
    with store.connect() as db:
        before={t:[tuple(r) for r in db.execute('SELECT * FROM '+t)] for t in ('tasks','web_task_orders','occurrence_hits','occurrence_draws')}
    assert index.detail(c['key'],106)==dict(index=3,key=c['key'],issue=106,draws=data[5:7])
    with store.connect() as db:
        for t,records in before.items():assert [tuple(r) for r in db.execute('SELECT * FROM '+t)]==records
    with pytest.raises(ValueError,match='已更新'):index.detail(c['key'],105)
    with pytest.raises(ValueError,match='组合池'):index.detail('unknown',106)


@pytest.mark.parametrize('fault',['missing','revised','range'])
def test_detail_does_not_fabricate_missing_or_inconsistent_draws(source,fault):
    c,data,store,runtime,create=source
    c['types']=['p0']*3;c['seq']=['1']*3
    index=create();index.build(c)
    with store.connect() as db:
        if fault=='missing':db.execute('DELETE FROM occurrence_draws WHERE issue=102')
        elif fault=='revised':db.execute("UPDATE occurrence_draws SET number='9+0+0' WHERE issue=102")
        else:db.execute("UPDATE occurrence_hits SET start='[100,\"\",\"0+0+0\",0]' WHERE issue=103")
    with pytest.raises(ValueError):index.detail(c['key'],103)


def test_detail_endpoint_is_protected_validated_and_read_only(site):
    app,client=site
    endpoint='/combination/occurrence-detail.json'
    assert client.get(endpoint+'?key=valid&issue=106').status_code==401
    login(client)
    calls=[]
    app.state.combination_runtime.occurrence_index=SimpleNamespace(close=lambda:None,detail=lambda key,issue:(calls.append((key,issue)) or dict(key=key,issue=issue,draws=[])))
    for query in ('key=valid','key=valid&issue=-1','key=valid&issue=0','key=valid&issue=1%20OR%201','key=valid&issue=1234567890123','issue=106'):
        assert client.get(endpoint+'?'+query).status_code==422
    assert not calls
    response=client.get(endpoint+'?key=valid&issue=106')
    assert response.status_code==200 and calls==[('valid',106)]
    assert response.headers['cache-control']=='no-store'
    assert client.post(endpoint+'?key=valid&issue=106').status_code==405
