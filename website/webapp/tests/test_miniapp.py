"""Synthetic signed launches and isolated accounts. No live bot or order operations."""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from webapp.miniapp import MiniAppSettings, validate_init_data
from .samples import PASSWORD
from .test_website import login, site

TOKEN = '123456789:' + 'a' * 35


def launch(identity=12345678, *, stamp=None, nonce='first', token=TOKEN, **fields):
    data = {'user':json.dumps({'id':identity, 'first_name':'测试 <身份>'}, ensure_ascii=False),
            'auth_date':str(int(time.time()) if stamp is None else stamp), 'query_id':nonce, **fields}
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    text = '\n'.join(f'{key}={value}' for key, value in sorted(data.items()))
    data['hash'] = hmac.new(secret, text.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


@pytest.fixture
def mini_site(monkeypatch, request):
    monkeypatch.setenv('WUYOU28_MINIAPP_BOT_TOKEN', TOKEN)
    return request.getfixturevalue('site')


def test_signed_identity_original_fields_and_signature():
    raw = launch(signature='new+signature/=', start_param='hello\nworld')
    assert validate_init_data(raw, TOKEN)[0] == '12345678'
    for changed in [raw.replace('12345678','87654321'), raw+'&user=%7B%7D', raw+'&hash=abc',
                    raw.replace('auth_date=','auth_date=0'), launch(token=TOKEN+'x')]:
        with pytest.raises(HTTPException):
            validate_init_data(changed, TOKEN)


@pytest.mark.parametrize('identity', [True, False, 0, -1, 2**52, '123', None])
def test_invalid_signed_user_ids(identity):
    with pytest.raises(HTTPException):
        validate_init_data(launch(identity), TOKEN)


@pytest.mark.parametrize('delta', [-301, 31, -99999])
def test_expired_and_future_signed_launches(delta):
    now = int(time.time())
    with pytest.raises(HTTPException):
        validate_init_data(launch(stamp=now+delta), TOKEN, now=now)


def test_disabled_default_is_non_mutating_and_no_secret_in_pages(site):
    app, client = site
    config = client.get('/api/miniapp/config').json()
    assert config == {'enabled':False,'bot_username':'Wuyou28Bot','entry_path':'/mini-app/'}
    assert client.post('/api/miniapp/auth',json={'init_data':launch()}).status_code == 503
    with app.state.store.connect() as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'telegram_miniapp_%'").fetchall()
    home = client.get('/')
    entry = client.get('/mini-app/')
    assert 'data-miniapp="1"' not in home.text and 'data-miniapp="1"' in entry.text
    assert 'frame-ancestors \'none\'' in home.headers['content-security-policy']
    assert 'https://web.telegram.org' in entry.headers['content-security-policy']
    assert 'x-frame-options' not in entry.headers
    assert 'https://telegram.org/js/telegram-web-app.js' not in home.headers['content-security-policy']
    for resource in ('miniapp.js','miniapp.css'):
        assert client.get('/static/'+resource).status_code == 200


def test_link_login_csrf_replay_logout_and_private_account(mini_site):
    app, client = mini_site
    user = app.state.store.register('mini_member',PASSWORD)
    headers = {'x-csrf-token':client.post('/api/login',json={'username':user['username'],'password':PASSWORD}).json()['csrf']}
    binding = {'password':PASSWORD,'init_data':launch(nonce='binding')}
    assert client.post('/api/account/miniapp',json=binding).status_code == 403
    assert client.post('/api/account/miniapp',json=binding,headers=headers).status_code == 200
    fresh = TestClient(app)
    assert fresh.get('/api/account/miniapp').status_code == 401
    signed = launch(nonce='login')
    auth = fresh.post('/api/miniapp/auth',json={'init_data':signed})
    assert auth.status_code == 200, auth.text
    assert auth.json()['user']['id'] == user['id']
    assert auth.json()['user']['role'] == 'user' and not auth.json()['user']['is_vip']
    assert fresh.get('/api/account').json()['user']['id'] == user['id']
    assert fresh.get('/api/admin/users').status_code == 403
    assert fresh.get('/api/auto-simulation').status_code == 403  # VIP remains required.
    assert fresh.post('/api/miniapp/auth',json={'init_data':signed}).status_code == 200
    csrf = {'x-csrf-token':auth.json()['csrf']}
    assert fresh.post('/api/logout',json={},headers=csrf).status_code == 200
    assert fresh.post('/api/miniapp/auth',json={'init_data':launch(nonce='after-logout')}).status_code == 401
    assert fresh.post('/api/miniapp/auth',json={'init_data':signed,'interactive':True}).status_code == 409
    assert TestClient(app).post('/api/miniapp/auth',json={'init_data':signed}).status_code == 409
    assert TestClient(app).post('/api/miniapp/auth',json={'init_data':launch(nonce='new-open')}).status_code == 200


def test_binding_conflicts_password_reset_disable_and_unlink(mini_site):
    app, client = mini_site
    headers = login(client)
    assert client.post('/api/account/miniapp',json={'password':'wrong','init_data':launch()},headers=headers).status_code == 400
    assert client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch()},headers=headers).status_code == 200
    assert client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch(999)},headers=headers).status_code == 409
    other = app.state.store.register('mini_other',PASSWORD)
    second = TestClient(app)
    auth = second.post('/api/login',json={'username':other['username'],'password':PASSWORD}).json()
    assert second.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch()},
                       headers={'x-csrf-token':auth['csrf']}).status_code == 409
    fresh = TestClient(app)
    assert fresh.post('/api/miniapp/auth',json={'init_data':launch(nonce='session')}).status_code == 200
    assert client.request('DELETE','/api/account/miniapp',json={'password':PASSWORD},headers=headers).status_code == 200
    assert fresh.get('/api/session').status_code == 401
    assert client.get('/api/session').status_code == 200  # Ordinary password session survives.
    assert fresh.post('/api/miniapp/auth',json={'init_data':launch(nonce='unlinked')}).status_code == 404
    assert client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch(nonce='rebind')},headers=headers).status_code == 200
    app.state.store.set_password('Changed-Pass-2026!')
    assert fresh.post('/api/miniapp/auth',json={'init_data':launch(nonce='changed-password')}).status_code == 401


def test_cross_origin_errors_no_token_or_raw_initdata(mini_site):
    app, client = mini_site
    assert client.post('/api/miniapp/auth',json={'init_data':launch()},headers={'origin':'https://evil.example'}).status_code == 403
    for raw in ('invalid', 'user='+TOKEN, launch(stamp=1)):
        response = client.post('/api/miniapp/auth',json={'init_data':raw})
        assert response.status_code == 401
        assert TOKEN not in response.text and raw not in response.text
    assert TOKEN not in repr(MiniAppSettings(TOKEN))
    for path in ('/', '/mini-app/', '/api/miniapp/config', '/static/miniapp.js'):
        response = client.get(path)
        assert TOKEN not in response.text


def test_secure_telegram_web_cookie_is_partitioned(mini_site):
    app, client = mini_site
    headers = login(client)
    client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch()},headers=headers)
    with TestClient(app, base_url='https://testserver') as fresh:
        response = fresh.post('/api/miniapp/auth',json={'init_data':launch(nonce='web')},headers={'X-Wuyou-Miniapp':'1'})
        assert response.status_code == 200
        cookie = response.headers['set-cookie']
        assert 'HttpOnly' in cookie and 'Secure' in cookie and 'SameSite=none' in cookie and 'Partitioned' in cookie
        assert fresh.get('/api/session').status_code == 200
        response = fresh.post('/api/logout',json={},headers={'x-csrf-token':response.json()['csrf'],'X-Wuyou-Miniapp':'1'})
        assert response.status_code == 200
        assert all('Partitioned' in value for value in response.headers.get_list('set-cookie'))


def test_miniapp_never_uses_local_admin_auto_login(site):
    app, _ = site
    app.state.store.put('local_auto_login',True)
    with TestClient(app, client=('127.0.0.1',12345),base_url='http://127.0.0.1') as client:
        assert client.get('/api/session',headers={'x-wuyou-miniapp':'1'}).status_code == 401
        assert client.get('/api/session').status_code == 200


def test_disabled_account_cannot_use_signed_login(mini_site):
    app, client = mini_site
    member = app.state.store.register('mini_blocked', PASSWORD)
    auth = client.post('/api/login',json={'username':member['username'],'password':PASSWORD}).json()
    assert client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch()},
                       headers={'x-csrf-token':auth['csrf']}).status_code == 200
    app.state.store.disable_user(member['id'],True)
    assert TestClient(app).post('/api/miniapp/auth',json={'init_data':launch(nonce='blocked')}).status_code == 401


def test_link_auth_unlink_preserve_all_business_rows(mini_site):
    app, client = mini_site
    headers = login(client)
    with app.state.store.connect() as db:
        db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(99,'preserve',0,20,'paused',1)")
        db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
                      amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery)
                      VALUES(99,'historic','123',0,'a','b',100,'[]','{}','old','old',123,'preserve','UNKNOWN')''')
    def business_rows():
        with app.state.store.connect() as db:
            names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                     if not r[0].startswith(('sqlite_', 'telegram_miniapp_')) and r[0] not in ('sessions','login_attempts')]
            return {name: sorted([tuple(r) for r in db.execute('SELECT * FROM "'+name+'"')],key=repr) for name in names}
    before = business_rows()
    assert client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch()},headers=headers).status_code == 200
    assert TestClient(app).post('/api/miniapp/auth',json={'init_data':launch(nonce='business')}).status_code == 200
    assert client.request('DELETE','/api/account/miniapp',json={'password':PASSWORD},headers=headers).status_code == 200
    assert business_rows() == before


def test_unbind_during_login_cannot_create_a_new_session(mini_site):
    app, _ = mini_site
    identity = app.state.miniapp
    identity.bind(1,PASSWORD,launch(nonce='race-bind'))
    user, _ = identity.authenticate(launch(nonce='race-auth'))
    identity.unbind(1,PASSWORD)
    token, _ = app.state.store.create_session(user['id'])
    with pytest.raises(HTTPException):
        identity.record_session(token,user['id'])
    assert app.state.store.session(token) is None
