"""Typed number filtering before paging, with immutable historical records."""
import pytest

from webapp.condition_universe import universe
from webapp.mobile import FAVORITES
from .test_website import site, login

ENDPOINT='/api/auto-simulation/conditions'


def expected(**picks):
    return {k for k,c in universe.items() if all(
        any(t==kind and int(n)==value for t,n in zip(c['types'],c['seq']))
        for kind,value in picks.items())}


def collect(client, **params):
    keys=[];odds=[];page=1
    while True:
        response=client.get(ENDPOINT,params=dict(sort='odds',direction='asc',**params,page=page))
        assert response.status_code==200,response.text
        data=response.json()
        for key,value in params.items():assert data['query'][key]==value
        keys.extend(c['key'] for c in data['items']);odds.extend(c['odds'] for c in data['items'])
        if page*25>=data['total']:break
        page+=1
    assert len(keys)==len(set(keys))==data['total']
    assert odds==sorted(odds)
    return set(keys)


def test_all_numbers_exact_types_both_positions_paging_and_cache(site):
    app,client=site;login(client)
    for n in range(28):
        assert collect(client,sum_value=n)==expected(sum=n)
    for n in range(10):
        assert collect(client,tail_value=n)==expected(tail=n)
    for s,t in ((27,7),(0,0),(7,7),(4,9)):
        assert collect(client,sum_value=s,tail_value=t)==expected(sum=s,tail=t)
    assert expected(sum=27,tail=7)==set()
    assert collect(client,sum_value=27)==expected(sum=27)
    assert collect(client)==set(universe)
    assert collect(client,tail_value=7)!=collect(client,sum_value=7)


def test_number_filters_compose_with_favorites_categories_and_odds(site):
    app,client=site;login(client)
    saved=[*sorted(expected(sum=27))[:2],'tail,sum:0|0']
    app.state.store.put(FAVORITES,saved)
    assert collect(client,filter='favorites',sum_value=27)==set(saved[:2])
    assert collect(client,category='sum',sum_value=27)=={k for k in expected(sum=27) if universe[k]['family']=='sum'}
    assert collect(client,sum_value=27,odds_band='6500-9000')=={k for k in expected(sum=27) if 6500<=universe[k]['odds']<9000}
    for field in ('omission','average','appearances'):
        # Reuse a stable statistics epoch to exercise both sorted cache paths.
        catalog=app.state.auto_simulation
        snapshot={k:dict(currentOmission=i,averageOmission=i+.5,appearanceCount=i+1) for i,k in enumerate(universe)}
        catalog.history_stats.snapshot=snapshot
        catalog.history_stats.signature=(1,None)
        catalog.history_stats.request=lambda:snapshot
        for picks in ({'sum_value':27},{'tail_value':0},{'sum_value':27}):
            response=client.get(ENDPOINT,params=dict(sort=field,direction='desc',**picks)).json()
            eligible=expected(**{k.removesuffix('_value'):v for k,v in picks.items()})
            assert response['total']==len(eligible)
            assert {c['key'] for c in response['items']}<=eligible
            metric={'omission':'currentOmission','average':'averageOmission','appearances':'appearanceCount'}[field]
            values=[c[metric] for c in response['items']]
            assert values==sorted(values,reverse=True)


def test_invalid_numbers_and_anonymous_access(site):
    app,client=site
    assert client.get(ENDPOINT,params={'sum_value':27}).status_code==401
    login(client)
    for params in ({'sum_value':-1},{'sum_value':28},{'tail_value':-1},{'tail_value':10},{'sum_value':'7x'},{'tail_value':'1.5'}):
        assert client.get(ENDPOINT,params=params).status_code==422
    for params in ({'sum_value':28},{'tail_value':10},{'sum_value':True}):
        with pytest.raises(ValueError):app.state.auto_simulation.conditions(**params)


def test_filter_reads_preserve_pending_order_and_recovery_rows(site):
    app,client=site;login(client);store=app.state.store
    with store.connect() as db:
        db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
            amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery)
            VALUES(991,'number-filter-legacy','101',0,'123','456',100,'[]','PAN','','',990001,'old','UNKNOWN')''')
    store.put('web_order_recovery:number-filter',dict(status='CANCEL_UNKNOWN',nonce=990001))
    client.get(ENDPOINT)
    with store.connect() as db:before=list(db.iterdump())
    for picks in ({'sum_value':0},{'tail_value':9},{'sum_value':27,'tail_value':7},{}):
        assert client.get(ENDPOINT,params=picks).status_code==200
    with store.connect() as db:assert list(db.iterdump())==before
