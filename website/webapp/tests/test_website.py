import asyncio
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
import pytest

from app.yu28 import YU28Error
from webapp.server import COOKIE, create_app
from webapp.service import RainService
from webapp.store import WebStore
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient, algorithm, detail, draw


@pytest.fixture
def site(tmp_path,monkeypatch):
    # Business tests must not read/migrate the host's Windows application identity.
    SampleClient.calls=[]
    SampleClient.failure=None
    app=create_app(tmp_path/'site',vault=MemoryVault(KEY),client_factory=SampleClient,background=False,
                   legacy_history=tmp_path/'legacy.db',account_vault_factory=lambda root,identity:MemoryVault())
    app.state.store.set_password(PASSWORD)
    with TestClient(app) as client:
        yield app,client
    SampleClient.failure=None


def login(client):
    r=client.post('/api/login',json={'password':PASSWORD})
    assert r.status_code==200,r.text
    return {'x-csrf-token':r.json()['csrf']}


def test_home_overview_and_history_use_synced_draws(site):
    app,c=site;login(c)
    assert c.get('/api/overview').json()['draws']['items']==[]
    asyncio.run(app.state.service.fetch('kj',{'limit':100}))
    response=asyncio.run(app.state.service.fetch('kj',{'limit':1}))
    overview=c.get('/api/overview').json()
    assert overview['countdown']==response['payload']['countdown']=='02:40'
    assert overview['countdown_at']==response['captured_at']
    assert overview['status']['state']=='online' and overview['draws']['total']==100
    assert len(overview['draws']['items'])==12
    for limit in (20,50,100):
        rows=c.get(f'/api/draws?page_size={limit}').json()['items']
        assert len(rows)==limit and rows[:12]==overview['draws']['items']
        assert all(int(a['nbr'])>int(b['nbr']) for a,b in zip(rows,rows[1:]))


def test_compact_overview_keeps_auth_and_skips_task_and_admin_aggregation(site,monkeypatch):
    app,client=site
    assert client.get('/api/overview?compact=true').status_code==401
    login(client)
    baseline=client.get('/api/overview').json()
    calls=[]
    monkeypatch.setattr(app.state.store,'tasks',lambda:calls.append('tasks') or [])
    compact=client.get('/api/overview?compact=true').json()
    assert not calls and 'operations' not in compact
    for field in ('user','draws','countdown','countdown_at'):
        assert compact[field]==baseline[field]
    assert client.get('/api/overview').status_code==200
    assert calls==['tasks']






def test_authentication_session_csrf_and_logout(site):
    app,c=site
    assert c.get('/api/overview').status_code==401
    assert c.get('/').status_code==200
    assert c.post('/api/login',json={'password':'wrong'}).status_code==401
    headers=login(c)
    assert c.get('/api/session').json()['csrf']==headers['x-csrf-token']
    assert 'HttpOnly' in c.cookies.jar._cookies['testserver.local']['/'][COOKIE]._rest
    assert c.post('/api/account/profile',json={'nickname':'新昵称'}).status_code==403
    assert c.post('/api/account/profile',json={'nickname':'新昵称'},headers=headers).status_code==200
    assert c.post('/api/logout',json={},headers=headers).status_code==200
    assert c.get('/api/account').status_code==401


def test_cross_origin_and_host_rejected(site):
    app,c=site
    headers=login(c)
    r=c.post('/api/account/profile',json={'nickname':'新昵称'},headers=dict(headers,origin='https://other.example'))
    assert r.status_code==403
    assert c.post('/api/login',json={'password':PASSWORD},headers={'Sec-Fetch-Site':'cross-site'}).status_code==403
    assert c.get('/',headers={'Host':'evil.example'}).status_code==400
    assert c.get('/api/overview',headers={'Origin':'https://other.example'}).headers.get('access-control-allow-origin') is None


def test_password_rotation_revokes_all_sessions(site):
    app,c=site
    headers=login(c)
    token=c.cookies.get(COOKIE)
    new='Changed-Pass-2026!'
    assert c.post('/api/settings/password',json={'current_password':'wrong','new_password':new},headers=headers).status_code==400
    assert c.post('/api/settings/password',json={'current_password':PASSWORD,'new_password':new},headers=headers).status_code==200
    assert c.get('/api/session').status_code==401
    assert app.state.store.session(token) is None
    assert app.state.store.authenticate(new)


def test_rate_limit_persists(site):
    app,c=site
    for _ in range(10):
        assert c.post('/api/login',json={'password':'wrong'}).status_code==401
    assert c.post('/api/login',json={'password':PASSWORD}).status_code==429
    with app.state.store.connect() as db:
        assert db.execute('select count(*) from login_attempts').fetchone()[0]==10


@pytest.mark.parametrize('endpoint,params',[
    ('kj',{'limit':20}),('qh',{'issue':'99'}),('keno',{'limit':20}),('yk',{}),('yl',{}),('cl',{}),('dt',{}),('sf',{'value':909})])
def test_upstream_adapter_cache_remains_internal(site,endpoint,params):
    app,_=site
    async def exercise():
        result=await app.state.service.fetch(endpoint,params)
        assert result['payload'] and not result['stale']
        count=len(SampleClient.calls)
        assert (await app.state.service.fetch(endpoint,params))['payload']==result['payload']
        assert len(SampleClient.calls)==count
    asyncio.run(exercise())


@pytest.mark.parametrize('path',[
    '/api/data/ds','/api/data/dx','/api/data/sz','/api/data/sha','/api/data/bff',
    '/api/data/kj?limit=101','/api/data/kj?limit=-1','/api/data/kj?api_key=secret',
    '/api/data/kj?limit=1&limit=2','/api/data/sf','/api/data/qh',
    '/api/data/sf?value=uuid','/api/data/dt?sort=unknown','/api/data/yk?start=2026-01-01&end=2026-03-01'])
def test_unselected_and_invalid_queries(site,path):
    app,c=site
    login(c)
    assert c.get(path).status_code in (400,404,422)
    assert SampleClient.calls==[]


def test_secrets_not_exposed_and_static_isolation(site):
    app,c=site
    headers=login(c)
    for path in ['/api/account','/api/overview','/api/session','/','/static/app.js']:
        r=c.get(path)
        assert KEY not in r.text and PASSWORD not in r.text
    for path in ['/website.sqlite3','/web-access.txt','/.env','/static/%2e%2e/website.sqlite3']:
        assert c.get(path).status_code==404
    assert PASSWORD not in app.state.store.path.read_bytes().decode('latin1')


def test_stale_cache_on_transient_failure(site):
    app,_=site
    async def exercise():
        first=await app.state.service.fetch('sf',{'value':909})
        with app.state.store.connect() as db:db.execute("UPDATE responses SET captured_at='2020-01-01T00:00:00+00:00'")
        SampleClient.failure=YU28Error('暂时离线',503)
        result=await app.state.service.fetch('sf',{'value':909})
        assert result['stale'] and result['payload']==first['payload']
        assert not app.state.service.blocked
    asyncio.run(exercise())


def test_auth_failure_stops_upstream_until_reconfigured(site):
    app,_=site
    async def exercise():
        worker=app.state.service;SampleClient.failure=YU28Error('无效密钥 '+KEY,401)
        with pytest.raises(YU28Error):await worker.fetch('sf',{'value':909})
        assert worker.blocked
        SampleClient.failure=None
        with pytest.raises(ValueError):await worker.fetch('sf',{'value':909})
        worker.reconfigure()
        assert (await worker.fetch('sf',{'value':909}))['payload']
    asyncio.run(exercise())


def test_history_import_is_read_only_and_idempotent(site,tmp_path):
    app,c=site;path=tmp_path/'legacy.db'
    with sqlite3.connect(path) as db:
        db.execute('create table yu28_draws(nbr text,draw_time text,number text,combination text)')
        d=draw();db.execute('insert into yu28_draws values(?,?,?,?)',(d['nbr'],d['time'],d['number'],d['combination']))
    before=hashlib.sha256(path.read_bytes()).hexdigest()
    assert app.state.store.import_history(path)==1
    assert app.state.store.import_history(path)==0
    assert hashlib.sha256(path.read_bytes()).hexdigest()==before
    login(c);assert c.get('/api/draws').json()['total']==1






def test_observations_do_not_backfill_revise_or_duplicate_tasks(tmp_path):
    s=WebStore(tmp_path)
    d=detail()
    s.watch(d,min_rate=70,window=20)
    identity=s.create_task(s.watches()[0])
    s.save('sf',{'value':909},d)
    s.capture_tasks(d,'101')
    s.capture_tasks(d,'101')
    records=s.task_records(identity)
    assert len(records)==1 and records[0]['issue']=='102' and records[0]['hit'] is None
    # Historical issue101 never becomes a prospective task record.
    changed=detail()
    changed['predict']='小'
    s.save('sf',{'value':909},changed)
    s.capture_tasks(changed,'101')
    assert s.task_records(identity)[0]['prediction']=='大'
    settled=detail()
    settled['records']=[dict(nbr='102',time='2026-11-08 10:02:00',predict='小',number='1+2+3=6',hit=True)]
    s.capture_tasks(settled,'102')
    assert s.task_records(identity)[0]['hit'] is None
    settled['records'][0]['predict']='大'
    settled['records'][0]['hit']=False
    s.capture_tasks(settled,'102')
    assert s.task_records(identity)[0]['hit']==0
    assert s.tasks()[0]['misses']==1


def test_disabled_watch_slots_reusable(tmp_path):
    s=WebStore(tmp_path)
    for i in range(32):
        s.watch(algorithm(i+1))
    with pytest.raises(ValueError):
        s.watch(algorithm(33))
    s.unwatch(1)
    s.watch(algorithm(33))
    with pytest.raises(ValueError):
        s.watch(algorithm(1))
    assert sum(w['enabled'] for w in s.watches())==32


def test_background_updates_without_browser_and_no_legacy_runtime(tmp_path):
    SampleClient.failure=None
    SampleClient.calls=[]
    app=create_app(tmp_path,vault=MemoryVault(KEY),client_factory=SampleClient)
    with TestClient(app):
        deadline=time.monotonic()+3
        while app.state.store.draws(page_size=1)['total']<100 and time.monotonic()<deadline:
            time.sleep(.02)
        assert app.state.store.draws(page_size=1)['total']==100
    assert any(endpoint=='kj' for endpoint,_ in SampleClient.calls)
    # The web executor shares headless protocol/core and strategy utilities;
    # importing desktop widgets or Qt remains forbidden.
    assert not any(name.startswith(('PySide6','app.ui')) for name in sys.modules)


def test_concurrent_requests_share_one_fetch(tmp_path):
    async def exercise():
        SampleClient.calls=[]
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=SampleClient)
        try:
            results=await asyncio.gather(*(service.fetch('sf',{'value':909}) for _ in range(10)))
            assert len(results)==10
            assert len(SampleClient.calls)==1
        finally:
            await service.close()
    asyncio.run(exercise())


def test_hall_serves_stale_directory_while_refresh_runs_in_background(tmp_path):
    entered, release = threading.Event(), threading.Event()
    params=dict(page=1,page_size=20,sort='rate20_desc',window=20,category='',query='')
    initial={'items':[algorithm(909+i) for i in range(20)],'page':1,'pageSize':20,
             'total':82,'category':'','sort':'rate20_desc'}

    class SlowHallClient(SampleClient):
        def fetch_hall(self, **kwargs):
            entered.set()
            assert release.wait(3),'background hall refresh did not finish'
            return super().fetch_hall(**kwargs)

    async def exercise():
        SampleClient.calls=[]
        service=RainService(WebStore(tmp_path),MemoryVault(KEY),client_factory=SlowHallClient)
        service.store.save('dt',params,initial)
        with service.store.connect() as db:
            db.execute("UPDATE responses SET captured_at='2020-01-01T00:00:00+00:00' WHERE key LIKE 'dt:%'")
        try:
            started=time.monotonic()
            result=await asyncio.wait_for(service.fetch('dt',params),.25)
            assert time.monotonic()-started<.25
            assert result['stale'] and result['payload']==initial
            assert await asyncio.to_thread(entered.wait,1)
            assert len(service.background_refreshes)==1
            release.set()
            deadline=time.monotonic()+2
            while service.background_refreshes and time.monotonic()<deadline:
                await asyncio.sleep(.01)
            refreshed,stamp=service.store.cached('dt',**params)
            assert refreshed['total']==82 and age_seconds(stamp)<2
        finally:
            release.set()
            await service.close()

    from webapp.service import age_seconds
    asyncio.run(exercise())


def test_hall_predictions_load_in_parallel_without_blocking_draws_or_cache(tmp_path):
    ready, release = threading.Event(), threading.Event()
    guard = threading.Lock()
    active = peak = 0
    clients = []

    class SlowClient(SampleClient):
        failure = None

        def __init__(self, *args):
            super().__init__(*args)
            self.in_use = self.closed = False
            clients.append(self)

        def fetch_algorithm(self, value):
            nonlocal active, peak
            assert not self.in_use and not self.closed
            self.in_use = True
            with guard:
                active += 1
                peak = max(peak, active)
                if active == 6:
                    ready.set()
            try:
                assert release.wait(5), 'prediction reads were not released'
                return super().fetch_algorithm(value)
            finally:
                with guard:
                    active -= 1
                self.in_use = False

        def close(self):
            assert not self.in_use
            self.closed = True
            super().close()

    async def exercise():
        service = RainService(WebStore(tmp_path), MemoryVault(KEY), client_factory=SlowClient)
        # This cached ID deliberately shares a lock stripe with an active read.
        service.store.save('sf', {'value': 1064}, detail(1064))
        reads = [asyncio.create_task(service.fetch('sf', {'value': identity}))
                 for identity in range(1000, 1020)]
        try:
            assert await asyncio.to_thread(ready.wait, 3), 'predictions still load serially'
            cached = await asyncio.wait_for(service.fetch('sf', {'value': 1064}), 1)
            draw_result = await asyncio.wait_for(service.fetch('kj', {'limit': 1}), 1)
            assert cached['payload']['id'] == 1064 and not cached['stale']
            assert draw_result['payload']['data'][0]['nbr'] == '101'
        finally:
            release.set()
            results = await asyncio.gather(*reads)
            await service.close()
        assert [result['payload']['id'] for result in results] == list(range(1000, 1020))
        assert peak == 6
        assert clients and all(client.closed for client in clients)

    asyncio.run(exercise())


def test_body_size_and_security_headers(site):
    app,c=site
    assert c.post('/api/login',content=b'x'*17000).status_code==413
    response=c.get('/')
    assert response.headers['x-frame-options']=='DENY'
    assert "script-src 'self'" in response.headers['content-security-policy']
    assert c.get('/api/overview').headers['cache-control']=='no-store'
    r=c.post('/api/login',json={'password':PASSWORD,'api_key':KEY})
    assert r.status_code==422 and KEY not in r.text and PASSWORD not in r.text


def test_secure_cookie_with_public_origin(tmp_path,monkeypatch):
    monkeypatch.setenv('WUYOU28_WEB_ORIGIN','https://personal.example')
    app=create_app(tmp_path,vault=MemoryVault(KEY),client_factory=SampleClient,background=False)
    app.state.store.set_password(PASSWORD)
    with TestClient(app,base_url='https://personal.example') as c:
        r=c.post('/api/login',json={'password':PASSWORD},headers={'Origin':'https://personal.example'})
        assert 'Secure' in r.headers['set-cookie']
        assert r.headers['strict-transport-security']
        assert c.get('/api/overview').status_code==200
