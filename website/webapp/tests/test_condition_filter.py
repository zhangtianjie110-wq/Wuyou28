"""Filter validation, full-result sorting and selectable history statistics."""
import pytest

from webapp.condition_universe import universe
from webapp.catalog_history_stats import HISTORY_WINDOWS
from .test_website import site, login

URL='/api/auto-simulation/filter'


def test_favorites_ignore_all_tab_thresholds_and_keep_unknown_metrics(site,monkeypatch):
    from webapp.mobile import FAVORITES
    app,client=site;login(client)
    _,snapshot=install_statistics(app,monkeypatch)
    keys=list(universe)[:2]
    app.state.store.put(FAVORITES,keys)
    for key in keys:
        snapshot[key].update(intervalShare=None,previousMultiple=None,currentMultiple=None)
    params=dict(low=20000,high=20000,share=100,previous=100000,current=100000,window=50000)
    result=client.get(URL,params=dict(params,filter='favorites'))
    assert result.status_code==200,result.text
    data=result.json()
    assert data['total']==2 and {row['key'] for row in data['items']}==set(keys)
    assert data['query']['window']==0
    assert client.get(URL,params=params).json()['total']==len(universe)


def install_statistics(app,monkeypatch):
    catalog=app.state.auto_simulation
    snapshot={key:dict(averageOmission=i+1,appearanceCount=i+2,currentOmission=i,
        intervalShare=80+(i%97)/5,previousMultiple=(i%97)/10,currentMultiple=(i%59)/20)
        for i,key in enumerate(universe)}
    engine=catalog.history_stats
    engine.snapshot=snapshot;engine.signature=(1,123,123)
    monkeypatch.setattr(engine,'request',lambda:snapshot)
    monkeypatch.setattr(catalog.runtime,'analysis_status',lambda:dict(historyThrough=123))
    return engine,snapshot


def test_filter_sorts_all_matches_before_pagination_in_both_directions(site,monkeypatch):
    app,client=site;login(client)
    _,snapshot=install_statistics(app,monkeypatch)
    metrics=dict(odds='odds',average='averageOmission',share='intervalShare',previous='previousMultiple',current='currentMultiple')
    expected=[dict(c,**snapshot[k]) for k,c in universe.items()]
    assert len(expected)>25
    for sort,field in metrics.items():
        for direction in ('asc','desc'):
            ordered=sorted(sorted(expected,key=lambda c:c['number']),key=lambda c:c[field],reverse=direction=='desc')
            for page in (1,2,(len(expected)+24)//25):
                response=client.get(URL,params=dict(page=page,sort=sort,direction=direction,low=2000,high=2500,share=80,previous=2,current=1))
                assert response.status_code==200,response.text
                data=response.json()
                assert data['total']==len(expected) and data['statisticsReady']
                assert [c['key'] for c in data['items']]==[c['key'] for c in ordered[(page-1)*25:page*25]]


def test_filter_share_sort_cache_respects_multiple(site,monkeypatch):
    app,client=site;login(client)
    engine,snapshot=install_statistics(app,monkeypatch)
    alternative={key:dict(value,intervalShare=100-value['intervalShare']) for key,value in snapshot.items()}
    monkeypatch.setattr(engine,'with_multiple',lambda stats,multiple:stats if multiple==2.5 else alternative)
    for multiple,statistics in ((2.5,snapshot),(3,alternative),(2.5,snapshot)):
        expected=sorted(sorted(universe.values(),key=lambda c:c['number']),
                        key=lambda c:snapshot[c['key']]['intervalShare'],reverse=True)
        response=client.get(URL,params=dict(sort='share',multiple=multiple,share=0,previous=0,current=0))
        assert response.status_code==200,response.text
        assert [c['key'] for c in response.json()['items']]==[c['key'] for c in expected[:25]]


def test_filter_window_routes_to_separate_engine_and_validates_parameters(site,monkeypatch):
    app,client=site
    assert client.get(URL).status_code==401
    login(client)
    engine,_=install_statistics(app,monkeypatch)
    for window in HISTORY_WINDOWS:
        app.state.auto_simulation.window_stats[window]=engine
        response=client.get(URL,params=dict(window=window))
        assert response.status_code==200,response.text
        assert response.json()['query']['window']==0
    for params in (dict(sort='label'),dict(direction='up'),dict(page=0),dict(filter='invalid')):
        assert client.get(URL,params=params).status_code==422,params
    monkeypatch.setattr(engine,'request',lambda:None)
    data=client.get(URL).json()
    assert not data['statisticsReady'] and len(data['items'])==25
    assert all(row['intervalShare'] is None for row in data['items'])


def test_multiple_changes_share_using_all_gap_counts(site,monkeypatch):
    app,client=site;login(client)
    engine,snapshot=install_statistics(app,monkeypatch)
    # 160 completed gaps: 120*2 + 20*50 + 20*100, mean 20.25.
    for value in snapshot.values():value.update(averageOmission=20.25,intervalShare=87.5)
    size=28**2+28**3
    engine.state=dict(counts=[161]*size,gaps=[{'2':120,'50':20,'100':20}]*size)
    at_two=client.get(URL,params=dict(multiple=2,share=80)).json()
    at_two_half=client.get(URL,params=dict(multiple=2.5,share=80)).json()
    assert at_two['total']==len(universe)
    assert at_two_half['total']==len(universe)
    assert all(c['intervalShare']==87.5 for c in at_two_half['items'])
    first=engine.with_multiple(snapshot,2)
    assert engine.with_multiple(snapshot,2) is first
    replacement={k:dict(v) for k,v in snapshot.items()}
    engine.snapshot=replacement
    assert engine.with_multiple(snapshot,2) is None
    assert engine.with_multiple(replacement,2) is not first
    for multiple in range(3,30):engine.with_multiple(replacement,multiple)
    assert len(engine._share_cache)==16


def test_filter_projects_rows_but_preserves_general_condition_contract(site,monkeypatch):
    app,client=site;login(client)
    install_statistics(app,monkeypatch)
    filtered=client.get(URL).json()['items'][0]
    assert set(filtered)=={'key','number','seq','odds','averageOmission','intervalShare','previousMultiple','currentMultiple'}
    general=client.get('/api/auto-simulation/conditions').json()['items'][0]
    assert 'historicalPerformance' in general and 'saved' in general and 'simulation' in general


def test_filter_cache_reuses_full_selection_but_refreshes_history_and_thresholds(site,monkeypatch):
    app,_=site
    engine,snapshot=install_statistics(app,monkeypatch)
    class Counted(dict):
        reads=0
        def __getitem__(self,key):
            self.reads+=1
            return super().__getitem__(key)
    counted=Counted(snapshot);engine.snapshot=counted
    monkeypatch.setattr(engine,'request',lambda:engine.snapshot)
    catalog=app.state.auto_simulation
    criteria=(2000,20000,80,2,1,2.5)
    first=catalog.conditions(sort='share',criteria=criteria)
    counted.reads=0
    second=catalog.conditions(sort='share',criteria=criteria,page=2)
    assert counted.reads<=25 and second['total']==first['total']>25
    assert second['items'][0]['key']!=first['items'][0]['key']
    # A returned response is not the cache: mutating it cannot poison later reads.
    first['items'][0]['intervalShare']=-999
    assert catalog.conditions(sort='share',criteria=criteria)['items'][0]['intervalShare']>=80
    assert catalog.conditions(sort='share',criteria=(2000,20000,101,2,1,2.5))['total']==0
    # Same issue range with a repaired historical snapshot has a new generation.
    engine.snapshot={k:dict(v,intervalShare=0) for k,v in snapshot.items()}
    engine.generation+=1
    assert catalog.conditions(sort='share',criteria=criteria)['total']==0
    engine.snapshot=counted;engine.generation+=1
    assert catalog.conditions(sort='share',criteria=criteria)['total']==second['total']
    monkeypatch.setattr(catalog.runtime,'analysis_status',lambda:dict(historyThrough=123,historicalOnly=True))
    assert catalog.conditions(sort='share',criteria=criteria)['total']==0
    monkeypatch.setattr(engine,'request',lambda:None)
    unavailable=catalog.conditions(sort='share',criteria=criteria)
    assert unavailable['items']==[] and not unavailable['statisticsReady']
    assert len(catalog._universe_order_cache)<=16


def test_cached_reference_results_never_cache_account_favorites(site,monkeypatch):
    app,_=site;install_statistics(app,monkeypatch)
    catalog=app.state.auto_simulation
    first=catalog.conditions(sort='average')
    key=first['items'][0]['key']
    saved=catalog.conditions(sort='average',favorites=[key])
    assert saved['items'][0]['saved'] and saved['counts']['favorites']==1
    assert not catalog.conditions(sort='average')['items'][0]['saved']
    assert catalog.conditions(sort='average',filter='favorites',favorites=[key])['total']==1
    assert catalog.conditions(sort='average',filter='favorites')['total']==0
    for threshold in range(25):
        catalog.conditions(sort='average',criteria=(2000,20000,threshold,0,0,2.5))
    assert len(catalog._universe_order_cache)==16


def test_filter_favorites_ignore_criteria_and_stay_account_scoped(site,monkeypatch):
    from fastapi.testclient import TestClient
    from .test_accounts import register
    from .vip_support import grant_vip
    app,admin=site
    admin_headers=login(admin)
    _,snapshot=install_statistics(app,monkeypatch)
    keys=list(universe)[:2]
    for key in keys:snapshot[key].update(intervalShare=95,previousMultiple=3,currentMultiple=1)
    member=TestClient(app)
    registration=register(member,'filter_user')
    assert registration.status_code==200
    grant_vip(app,registration.json()['user']['id'])
    member_headers={'x-csrf-token':registration.json()['csrf']}
    for client,headers,key in ((admin,admin_headers,keys[0]),(member,member_headers,keys[1])):
        assert client.patch('/api/combination-favorites',headers=headers,json=dict(key=key,saved=True)).status_code==200
    params=dict(filter='favorites',share=90,previous=2,current=0.5)
    for client,key in ((admin,keys[0]),(member,keys[1]),(admin,keys[0])):
        data=client.get(URL,params=params).json()
        assert data['total']==1 and [row['key'] for row in data['items']]==[key]
        assert client.get(URL,params=dict(params,previous=4)).json()['total']==1
    assert admin.get(URL,params=dict(filter='invalid')).status_code==422
