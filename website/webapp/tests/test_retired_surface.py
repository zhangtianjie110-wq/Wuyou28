"""The four-function release must not leave reachable legacy web features."""
import json
from pathlib import Path

from fastapi.testclient import TestClient
from fastapi import FastAPI

from webapp.assets import VersionedStaticFiles
from webapp import combinations
from .test_website import site,login
from .samples import SampleClient,detail

ROOT=Path(__file__).parents[1]
RETIRED_GETS=[
    '/api/data/kj','/api/data/qh?issue=99','/api/data/dt','/api/data/sf?value=909',
    '/api/statistics','/api/omission','/api/history/quality','/api/hall/recent50',
    '/api/hall/history','/api/hall/history/909','/api/local-algorithms',
    '/api/local-algorithms/big_small-follow-1','/api/backtest/algorithms',
    '/api/backtest/settlement','/api/backtest/local-d1','/api/backtest','/api/analysis',
    '/api/export/draws.csv','/api/watches','/api/schemes','/api/scheme-task-settings',
    '/api/schemes/1/settings','/api/flight/settings','/api/tasks/1/settings','/api/settings',
]
RETIRED_WRITES=[
    ('POST','/api/auto-simulation/versions'),('PATCH','/api/auto-simulation/plan'),
    ('POST','/api/watches'),('DELETE','/api/watches/909'),('POST','/api/schemes'),
    ('PUT','/api/schemes/1'),('POST','/api/scheme-tasks'),('POST','/api/schemes/1/tasks'),
    ('POST','/api/scheme-task-settings'),('POST','/api/schemes/1/settings'),
    ('POST','/api/flight/settings'),('POST','/api/tasks'),('POST','/api/tasks/1/settings'),
    ('POST','/api/settings/key'),('POST','/api/settings/sync'),('POST','/api/history/import'),
]


def test_retired_routes_are_unregistered_for_guests_and_admin_and_never_call_upstream(site):
    app,client=site
    routes={(route.path,method) for route in app.routes for method in getattr(route,'methods',())}
    for signed_in in (False,True):
        headers=login(client) if signed_in else {}
        for method,path in [('GET',p) for p in RETIRED_GETS]+RETIRED_WRITES:
            assert (path.split('?')[0],method) not in routes
            result=client.request(method,path,json={} if method!='GET' else None,headers=headers)
            assert result.status_code in (404,405),(method,path,result.text)
            assert 'X-VIP-Required' not in result.headers
    assert SampleClient.calls==[] and app.state.store.tasks()==[]




def test_all_shipped_root_assets_and_combination_resources_resolve(site):
    _,client=site;login(client)
    names=json.loads((ROOT/'public-static.json').read_text(encoding='utf-8'))
    assert len(names)==len(set(names)) and all('/' not in name for name in names)
    for name in ('mobile-draw-card-options.css','segments.css','omissions-snapshot.json'):
        assert name not in names
        assert client.get('/static/'+name).status_code==404
    for name in ('number-association.css','number-association.js','history-dialog.css','history-dialog.js'):
        assert name not in names
        assert client.get('/static/'+name).status_code==404,name
    for name in names:
        assert client.get('/static/'+name).status_code==200,name
    for name in json.loads((ROOT/'combination_assets/manifest.json').read_text(encoding='utf-8')):
        assert client.get('/combination/'+name).status_code==200,name
    for name in ['batch-probability.html','backtest-history.js','completion-summary.js','batch-simulation.html','backtest-history.json','condition-analysis-worker.js','combination-icons/combination-5.svg','robot-odds.css']:
        assert client.get('/combination/'+name).status_code==404,name
        assert name not in combinations.bundles()


def test_leftover_files_from_previous_installs_are_not_served(tmp_path):
    # Simulate files left outside a previous source manifest on the remote host.
    directory=tmp_path/'static';directory.mkdir()
    (directory/'index.html').write_text('<html></html>')
    (directory/'mobile-preview.html').write_text('old hidden feature')
    (directory/'previews').mkdir();(directory/'previews/a.html').write_text('old preview')
    mobile=directory/'mobile-monitor-app';mobile.mkdir();(mobile/'index.html').write_text('independent mobile')
    app=FastAPI();app.mount('/static',VersionedStaticFiles(directory))
    with TestClient(app) as client:
        for path in ['/static/mobile-preview.html','/static/previews/a.html','/static/mobile-monitor-app/../mobile-preview.html']:
            assert client.get(path).status_code==404,path
        assert client.get('/static/mobile-monitor-app/index.html').text=='independent mobile'


def test_account_and_navigation_have_no_old_feature_links():
    source=(ROOT/'static/account.js').read_text(encoding='utf-8')
    assert '/api/watches' not in source and "screen('watches'" not in source and '#hall' not in source
    app=(ROOT/'static/app.js').read_text(encoding='utf-8')
    assert "['trends','omissions','combination-analysis','combination-backtest']" in app
    assert 'number-association' not in app


def test_number_association_page_and_apis_are_retired(site):
    app,client=site
    routes={(route.path,method) for route in app.routes for method in getattr(route,'methods',())}
    for path in ('/api/public/next-draw-history','/api/public/next-draw-association'):
        assert (path,'GET') not in routes
        assert client.get(path).status_code==404
