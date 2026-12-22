from fastapi.testclient import TestClient
import pytest

from webapp.server import COOKIE
from .test_website import site
from .test_accounts import register


def local_client(app, address='127.0.0.1', base_url='http://127.0.0.1:8787'):
    return TestClient(app, base_url=base_url, client=(address, 54321))


def test_local_entry_requires_opt_in_and_keeps_csrf(site):
    app, _ = site
    client = local_client(app)
    assert client.get('/api/session').status_code == 401
    app.state.store.put('local_auto_login', True)
    response = client.get('/api/session', headers={'sec-fetch-site': 'same-origin'})
    assert response.status_code == 200
    data = response.json()
    assert data['auto_login'] is True and data['user']['id'] == 1
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie and 'SameSite=strict' in cookie and 'Max-Age=2592000' in cookie
    assert client.get('/api/account').json()['user']['id'] == 1
    assert client.post('/api/account/profile', json={'nickname': '测试昵称'}).status_code == 403
    assert client.post('/api/account/profile', json={'nickname': '测试昵称'},
                       headers={'x-csrf-token': data['csrf']}).status_code == 200
    assert 'auto_login' not in client.get('/api/session').json()
    client.cookies.clear()
    assert client.get('/api/session').json()['auto_login'] is True
    token = client.cookies.get(COOKIE)
    app.state.store.logout(token)
    assert client.get('/api/session').json()['auto_login'] is True


@pytest.mark.parametrize('address,base_url,headers', [
    ('203.0.113.5', 'http://127.0.0.1:8787', {}),
    ('127.0.0.1', 'http://testserver', {}),
    *[('127.0.0.1', 'http://127.0.0.1:8787', {name: '127.0.0.1'}) for name in
      ('forwarded', 'x-forwarded-for', 'x-forwarded-host', 'x-forwarded-proto', 'x-real-ip')],
    ('127.0.0.1', 'http://127.0.0.1:8787', {'sec-fetch-site': 'cross-site'}),
    ('127.0.0.1', 'http://127.0.0.1:8787', {'origin': 'https://other.example'}),
])
def test_local_entry_rejects_remote_proxy_and_cross_origin(site, address, base_url, headers):
    app, _ = site
    app.state.store.put('local_auto_login', True)
    client = local_client(app, address, base_url)
    response = client.get('/api/session', headers=headers)
    assert response.status_code == 401
    assert 'set-cookie' not in response.headers
    assert client.get('/api/account').status_code == 401


def test_local_entry_preserves_signed_in_member(site):
    app, _ = site
    app.state.store.put('local_auto_login', True)
    client = local_client(app)
    member = register(client).json()['user']
    response = client.get('/api/session')
    assert response.json()['user'] == member and member['id'] != 1
    assert 'auto_login' not in response.json()


def test_local_entry_rejects_disabled_admin(site):
    app, _ = site
    app.state.store.put('local_auto_login', True)
    with app.state.store.connect() as db:
        db.execute('UPDATE users SET disabled=1 WHERE id=1')
    assert local_client(app).get('/api/session').status_code == 401


def test_explicit_logout_suppresses_local_auto_login_until_manual_login(site):
    from .samples import PASSWORD
    app,_=site
    app.state.store.put('local_auto_login',True)
    client=local_client(app)
    session=client.get('/api/session').json()
    assert session['auto_login'] is True
    response=client.post('/api/logout',json={},headers={'x-csrf-token':session['csrf']})
    assert response.status_code==200
    assert 'HttpOnly' in response.headers['set-cookie']
    assert client.get('/api/session').status_code==401
    assert client.get('/api/account').status_code==401
    assert client.post('/api/login',json={'username':'admin','password':PASSWORD}).status_code==200
    assert client.get('/api/session').json()['user']['role']=='admin'
    assert client.cookies.get('wuyou28_signed_out') is None
