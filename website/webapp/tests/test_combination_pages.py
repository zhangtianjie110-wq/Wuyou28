"""Five-page navigation data boundaries and protected combination assets."""
import json
import hashlib
import re
import gzip
from types import SimpleNamespace

import pytest

from fastapi.testclient import TestClient

from .samples import draw
from .test_website import site, login
from .test_accounts import register


@pytest.mark.parametrize('accepts,compressed',[
    ('gzip, deflate, br',True),('gzip;q=0.3',True),('GZIP',True),
    ('gzip;q=0',False),('identity',False),('',False),('gzip;q=bad',False),
])
def test_json_compression_negotiation_preserves_every_record(accepts,compressed):
    from webapp.combinations import json_payload
    raw=json.dumps({'hits':list(range(10000))}).encode()
    result=json_payload(raw,SimpleNamespace(headers={'accept-encoding':accepts}))
    assert result.headers.get('content-encoding')==('gzip' if compressed else None)
    assert (gzip.decompress(result.body) if compressed else result.body)==raw
    assert result.headers['vary']=='Accept-Encoding'
    assert result.headers['cache-control']=='no-store'
    assert result.headers['content-type']=='application/json'


def test_catalog_gzip_http_decodes_to_the_identical_protected_payload(site):
    _,client=site
    assert client.get('/combination/conditions.json',headers={'Accept-Encoding':'gzip'}).status_code==401
    login(client)
    plain=client.get('/combination/conditions.json',headers={'Accept-Encoding':'identity'})
    zipped=client.get('/combination/conditions.json',headers={'Accept-Encoding':'gzip'})
    assert plain.status_code==zipped.status_code==200
    assert plain.content==zipped.content
    assert 'content-encoding' not in plain.headers and zipped.headers['content-encoding']=='gzip'
    assert int(zipped.headers['content-length'])<int(plain.headers['content-length'])/2






def test_public_chart_reads_draws_without_account_data(site):
    app, client = site
    app.state.store.save_draws([draw(n) for n in range(1, 102)])
    for limit in (20, 50, 100):
        response = client.get(f'/api/public/trends?limit={limit}')
        assert response.status_code == 200
        assert len(response.json()['items']) == limit
        assert response.json()['items'][0]['nbr'] == '101'
        assert 'user' not in response.json()
        assert response.headers['Cache-Control'] == 'no-store'
    assert client.get('/api/public/trends?limit=21').status_code == 422
    assert client.get('/api/trends').status_code == 401


def test_combination_assets_are_member_only_and_not_an_arbitrary_file_server(site, tmp_path, monkeypatch):
    _, client = site
    for name in ['condition-analysis.html','conditions.json','strategy-status.json','occurrences.json?key=unknown&limit=100','auto-simulation.html','batch-simulation.html','backtest-history.json','history.js','batch-forward-status.json','batch-success-records.json']:
        assert client.get('/combination/'+name).status_code == 401
    login(client)
    document = client.get('/combination/auto-simulation.html?embed=1')
    assert document.status_code == 200
    assert document.headers['X-Frame-Options'] == 'SAMEORIGIN'
    assert "frame-ancestors 'self'" in document.headers['Content-Security-Policy']
    assert {d.split()[0]:d.split()[1:] for d in document.headers["Content-Security-Policy"].split(";") if d.strip()}["script-src"] == ["'self'"]
    assert '<script>' not in document.text
    assert '<style>' not in document.text
    for name in ('roll-worker.js','combination-frequency.js','combination-health.js','combination-families.js'):
        assert client.get('/combination/'+name).status_code == 404
    for name in ['manifest.json','ledger.sqlite3','batch_paper.py','../server.py','%2e%2e%2fserver.py']:
        assert client.get('/combination/'+name).status_code == 404
    assert client.get('/').headers['X-Frame-Options'] == 'DENY'
    reports = tmp_path / 'reports'
    reports.mkdir()
    monkeypatch.setenv('WUYOU28_COMBINATION_REPORTS', str(reports))
    assert client.get('/combination/batch-forward-status.json').status_code == 410
    file = reports / 'batch-forward-status.json'
    file.write_text(json.dumps({'ready': True, 'routes': []}), encoding='utf-8')
    original = file.read_bytes()
    response = client.get('/combination/batch-forward-status.json')
    assert response.status_code == 410
    assert file.read_bytes() == original


def test_nonvip_cannot_open_combination_documents_or_runtime_data(site):
    app, _ = site
    with TestClient(app) as client:
        assert register(client).status_code == 200
        for name in ['condition-analysis.html','conditions.json','strategy-status.json','occurrences.json?key=unknown&limit=100','auto-simulation.html','batch-simulation.html','backtest-history.json','history.js','batch-forward-details.json','batch-success-records.json']:
            response = client.get('/combination/'+name)
            assert response.status_code == 403
            assert response.headers['X-VIP-Required'] == '1'


def test_retired_success_records_do_not_read_or_modify_old_ledgers(site,monkeypatch):
    app,client=site;login(client)
    calls=[]
    monkeypatch.setattr(app.state.combination_runtime,'success_records',lambda *args,**kw:calls.append(args),raising=False)
    assert client.get('/combination/strategy-status.json').status_code==410
    for params in ({},{'key':'p0,p1:1|2','run':'a'*32,'before':'101'}):
        assert client.get('/combination/batch-success-records.json',params=params).status_code==410
    assert calls==[]


def test_combination_versions_are_immutable_only_for_matching_hash(site):
    _, client=site;login(client)
    html=client.get('/combination/auto-simulation.html').text
    assert 'src="history.js' not in html and 'combination-health.js?v=' not in html
    assert 'omission-trigger.js' not in html and 'omission-trigger.css' not in html
    name,version=re.search(r'src="(auto-simulation.js)\?v=([a-f0-9]{20})"',html).groups()
    script=client.get(f'/combination/{name}?v={version}')
    assert 'immutable' in script.headers['cache-control']
    assert hashlib.sha256(script.content).hexdigest().startswith(version)
    from webapp.combinations import bundles
    rules_version=bundles()['roll-rules.js'][1]
    rules=client.get('/combination/roll-rules.js?v='+rules_version)
    assert hashlib.sha256(rules.content).hexdigest().startswith(rules_version)
    assert 'immutable' in rules.headers['cache-control']
    assert client.get('/combination/roll-rules.js?v=old').headers['cache-control']=='no-cache'
    assert client.get(f'/combination/{name}?v={version}',headers={'If-None-Match':script.headers['etag']}).status_code==304


def test_changing_rules_also_changes_worker_and_parent_script_hash(tmp_path,monkeypatch):
    from webapp import combinations as module
    assets=tmp_path/'assets';assets.mkdir()
    files={'parent.js':"new Worker('worker.js?v=old');",'worker.js':"importScripts('rules.js?v=old');",'rules.js':'const price=1;'}
    for name,text in files.items():(assets/name).write_text(text,encoding='utf-8')
    (assets/'manifest.json').write_text(json.dumps({name:'' for name in files}),encoding='utf-8')
    monkeypatch.setattr(module,'ASSETS',assets)
    before=module.bundles()
    (assets/'rules.js').write_text('const price=222;',encoding='utf-8')
    after=module.bundles()
    assert all(before[name][1]!=after[name][1] for name in files)


def test_condition_analysis_uses_protected_fixed_model_and_occurrence_index(site):
    app,client=site;login(client)
    catalog=client.get('/combination/conditions.json')
    assert catalog.status_code==200 and catalog.headers['cache-control']=='no-store'
    payload=catalog.json()
    from webapp.condition_universe import universe
    assert payload['total']==len(universe) and payload['oddsBasis']=='actual-product'
    assert [c['key'] for c in payload['conditions']]==[c['key'] for c in universe.page()]
    assert all({'key','label','types','seq','theory','odds'}<=set(c) for c in payload['conditions'])
    document=client.get('/combination/condition-analysis.html?embed=1')
    assert document.headers['X-Frame-Options']=='SAMEORIGIN'
    assert {d.split()[0]:d.split()[1:] for d in document.headers["Content-Security-Policy"].split(";") if d.strip()}["script-src"] == ["'self'"]
    assert '<script>' not in document.text
    name,version=re.search(r'src="(condition-analysis.js)\?v=([a-f0-9]{20})"',document.text).groups()
    script=client.get(f'/combination/{name}?v={version}')
    assert 'immutable' in script.headers['cache-control']
    assert hashlib.sha256(script.content).hexdigest().startswith(version)
    assert 'occurrences.json?key=' in script.text and 'new Worker(' not in script.text
    assert 'id="number-1"' in document.text and 'id="number-2"' in document.text and 'id="number-3"' in document.text
    assert '统计组合' in document.text and 'id="condition"' not in document.text
    assert 'id="history"' in document.text and 'id="leg-count"' in document.text
    assert "read('conditions.json')" in script.text and "&window='+limit" in script.text
    assert '出现记录' in document.text
    assert 'condition-analysis-core.js' not in document.text
    assert document.text.index('src="roll-rules.js?') < document.text.index('src="combination-ids.js?') < document.text.index('src="condition-analysis.js?')
    assert 'globalThis.ConditionAnalysis' not in script.text
    assert 'globalThis.RollRules' in client.get('/combination/roll-rules.js').text
