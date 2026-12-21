"""Retiring simulation closes every entry without mutating historical ledgers."""
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from webapp.simulation_worker import create_worker
from webapp.store import WebStore
from .test_website import site,login

WEB=Path(__file__).parents[1]
PATHS=('/api/tasks','/api/tasks/1','/api/tasks/1/records',
       '/api/tasks/1/timeline','/api/tasks/1/verification',
       '/api/combination-tasks','/api/combination-tasks/0/records',
       '/api/combination-tasks/1/checks','/api/funds/status','/api/funds/history','/api/funds/refresh',
       '/api/combination-entry','/api/auto-simulation/records',
       '/api/auto-simulation/steps','/api/auto-simulation/details',
       '/api/auto-simulation/observation')

def dump(path):
    with sqlite3.connect(path) as db:return list(db.iterdump())

def populate(store):
    with store.connect() as db:
        db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(1,'historical',0,20,'running',0)")
        db.execute("INSERT INTO web_task_runs VALUES(1,'retired',0,'{}','website-simulation','local','100',0,'preserve')")
        for i,(delivery,account) in enumerate((('LOCAL','website-simulation'),('UNKNOWN','real'))):
            db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
                amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance)
                VALUES(1,'retired','100',?,?,'local',100,'[]','PAN','','',?,'preserve',?,'AWAITING')''',
                (i,account,i+1,delivery))
    store.put('web_order_recovery:real:local:100',{'status':'CANCEL_UNKNOWN'})

def test_all_simulation_api_methods_absent_and_all_account_rows_unchanged(site):
    app,client=site
    central=app.state.store;member=WebStore(central.root/'users/2')
    for selected in (central,member):populate(selected)
    assert not hasattr(app.state,'hangup_context')
    for signed_in in (False,True):
        headers=login(client) if signed_in else {}
        before=[dump(s.path) for s in (central,member)]
        for path in PATHS:
            for method in ('GET','POST','PATCH','DELETE'):
                result=client.request(method,path,headers=headers,json={} if method!='GET' else None)
                assert result.status_code in (404,405),(method,path,result.text)
        assert [dump(s.path) for s in (central,member)]==before

def test_retired_worker_owns_no_execution_or_database_writes(tmp_path):
    store=WebStore(tmp_path);populate(store)
    member=WebStore(tmp_path/'users/2');populate(member)
    before=[dump(s.path) for s in (store,member)]
    app=create_worker(tmp_path,token='t'*64,background=True)
    assert not hasattr(app.state,'runner') and not hasattr(app.state,'service')
    with TestClient(app) as client:
        assert client.post('/command',json={'action':'start','user_id':1,'task_id':1}).status_code==401
        headers={'Authorization':'Bearer '+'t'*64}
        assert client.get('/health',headers=headers).json()['retired'] is True
        for action in ('start','save','pause','delete'):
            assert client.post('/command',json={'action':action,'user_id':1,'task_id':1},headers=headers).status_code==410
        assert client.post('/shutdown-migration',headers=headers).status_code==400
    assert [dump(s.path) for s in (store,member)]==before

@pytest.mark.parametrize('name',('combination-betting.js','combination-betting.css',
    'funds-overview.js','funds-overview.css','simulation-centered.css'))
def test_old_simulation_assets_are_not_public_even_if_left_on_server(site,name):
    _,client=site
    assert client.get('/static/'+name).status_code==404
    assert not (WEB/'static'/name).exists()

def test_removed_execution_is_not_shipped_and_shared_analysis_remains(site):
    app,client=site;login(client)
    from webapp.deploy.build_bundle import source_paths
    names={p.relative_to(WEB.parent).as_posix() for p in source_paths(WEB.parent)}
    assert not names&{'webapp/simulation.py','webapp/simulation_runtime.py','webapp/simulation_cleanup.py'}
    for path in ('/combination/auto-simulation.html','/combination/condition-analysis.html',
                 '/api/auto-simulation/conditions','/api/combination-favorites'):
        assert client.get(path).status_code==200,path
    catalog=client.get('/combination/auto-simulation.html').text
    assert '>操作<' not in catalog and 'condition-filter-view' in catalog
    analysis=client.get('/combination/condition-analysis.html').text
    assert 'condition-view-tabs' not in analysis and 'condition-filter-view' not in analysis
    assert client.get('/selected/',follow_redirects=False).headers['location']=='/#trends'
