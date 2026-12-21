"""R99: the iOS app signs in with a website account and shares its favorites."""
import json

from fastapi.testclient import TestClient
import pytest

from webapp.server import create_app
from webapp.tests.samples import KEY, PASSWORD, SampleClient
from webapp.vault import MemoryVault


@pytest.fixture
def site(tmp_path):
    app = create_app(tmp_path/'site', vault=MemoryVault(KEY), client_factory=SampleClient, background=False,
                     legacy_history=tmp_path/'legacy.db', account_vault_factory=lambda root, identity: MemoryVault())
    app.state.store.set_password(PASSWORD)
    with TestClient(app) as client:
        yield app, client


def app_login(client, username, password):
    # Exactly what the app does: fetch the image, user types the answer.
    challenge = client.get('/api/auth/captcha', params={'purpose': 'login'})
    assert challenge.status_code == 200 and challenge.json()['image'].startswith('data:image/png;base64,')
    r = client.post('/api/login', json={'username': username, 'password': password, 'remember': True,
                                        'captcha_id': challenge.json()['id'], 'captcha_code': '8'})
    return r


def member(app, client):
    app.state.store.register('member01', 'secret1234567')
    r = app_login(client, 'member01', 'secret1234567')
    assert r.status_code == 200, r.text
    assert r.json()['user']['username'] == 'member01'
    return {'x-csrf-token': r.json()['csrf']}


def test_web_account_login_wrong_password_and_session(site):
    app, c = site
    app.state.store.register('member01', 'secret1234567')
    assert app_login(c, 'member01', 'wrongpass123').status_code == 401
    assert app_login(c, 'member01', 'secret1234567').status_code == 200
    session = c.get('/api/session').json()
    assert session['user']['username'] == 'member01' and session['csrf']


def test_accounts_are_separate_and_input_checked(site):
    app, c = site
    h = member(app, c)
    c.patch('/api/app/favorites', json={'key': '05', 'saved': True}, headers=h)
    assert c.patch('/api/app/favorites', json={'key': '05', 'saved': True}).status_code == 403  # no CSRF
    for bad in ('28', '1', '01  02', '01 02 03 04', 'a', '05 1', '-1', '尾1', '尾100', 'sum,sum:0|13'):
        r = c.patch('/api/app/favorites', json={'key': bad, 'saved': True}, headers=h)
        assert r.status_code in (400, 422), bad
    c.post('/api/logout', headers=h)
    assert c.get('/api/app/favorites').status_code == 401
    app.state.store.register('member02', 'secret1234567')
    assert app_login(c, 'member02', 'secret1234567').status_code == 200
    assert c.get('/api/app/favorites').json() == {'keys': [], 'starts': {}}


def test_app_login_without_image_challenge(site):
    app, c = site
    app.state.store.register('member01', 'secret1234567')
    r = c.post('/api/app/login', json={'username': 'Member01', 'password': 'secret1234567'})
    assert r.status_code == 200, r.text
    h = {'x-csrf-token': r.json()['csrf']}
    assert r.json()['user']['username'] == 'member01'
    assert c.patch('/api/app/favorites', json={'key': '05', 'saved': True}, headers=h).status_code == 200
    # Browsers always send these; a web page cannot use the app endpoint.
    assert c.post('/api/app/login', json={'username': 'member01', 'password': 'secret1234567'},
                  headers={'origin': 'http://testserver'}).status_code == 403
    assert c.post('/api/app/login', json={'username': 'member01', 'password': 'secret1234567'},
                  headers={'sec-fetch-site': 'same-origin'}).status_code == 403
    # Website login still needs the challenge.
    assert c.post('/api/login', json={'username': 'member01', 'password': 'secret1234567', 'captcha_id': 'x', 'captcha_code': '1'}).status_code == 400


def test_app_login_attempt_limit(site):
    app, c = site
    app.state.store.register('member01', 'secret1234567')
    codes = [c.post('/api/app/login', json={'username': 'member01', 'password': 'wrongpass123'}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    assert c.post('/api/app/login', json={'username': 'member01', 'password': 'secret1234567'}).status_code == 429
