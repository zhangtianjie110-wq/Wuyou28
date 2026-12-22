"""R108: remembered sign-ins extend themselves while used; signing out still ends them at once."""
import re
import time

from fastapi.testclient import TestClient
import pytest

from webapp import login_sessions
from webapp.server import create_app
from webapp.tests.samples import KEY, PASSWORD, SampleClient
from webapp.vault import MemoryVault

DAY = 86400


@pytest.fixture
def site(tmp_path, monkeypatch):
    app = create_app(tmp_path/'site', vault=MemoryVault(KEY), client_factory=SampleClient, background=False,
                     legacy_history=tmp_path/'legacy.db', account_vault_factory=lambda root, identity: MemoryVault())
    app.state.store.set_password(PASSWORD)
    app.state.store.register('member01', 'secret1234567')
    clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    return app, clock


def sign_in(app, remember=True, name='member01', password='secret1234567'):
    client = TestClient(app)
    reply = client.post('/api/app/login', json={'username': name, 'password': password, 'remember': remember})
    assert reply.status_code == 200, reply.text
    client.headers['x-csrf-token'] = reply.json()['csrf']
    # The test client's own cookie clock is not the one moved here: keep the token by hand.
    token = re.search('wuyou28_session=([^;]+)', reply.headers['set-cookie'])[1]
    client.cookies.clear()
    client.headers['cookie'] = 'wuyou28_session=' + token
    return client, reply


def age(reply):
    found = re.search(r'wuyou28_session=[^;]+;.*?Max-Age=(\d+)', reply.headers.get('set-cookie', ''))
    return int(found[1]) if found else None


def test_used_every_week_stays_signed_in_until_the_longest_allowed(site):
    app, clock = site
    client, reply = sign_in(app)
    assert age(reply) == 30 * DAY
    begun = clock[0]
    assert age(client.get('/api/account')) is None          # nothing to do on the same day
    while clock[0] < begun + 170 * DAY:
        clock[0] += 7 * DAY
        reply = client.get('/api/account')
        assert reply.status_code == 200
        if clock[0] < begun + 150 * DAY:
            assert age(reply) == 30 * DAY
        assert age(client.get('/api/account')) is None      # once is enough
    clock[0] = begun + 180 * DAY + 60
    assert client.get('/api/account').status_code == 401


def test_the_cookie_keeps_the_same_token_and_csrf(site):
    app, clock = site
    client, first = sign_in(app)
    clock[0] += 5 * DAY
    reply = client.get('/api/session')
    assert reply.json()['csrf'] == first.json()['csrf'] and age(reply) == 30 * DAY
    assert re.search('wuyou28_session=([^;]+)', reply.headers['set-cookie'])[1] in client.headers['cookie']
    for flag in ('HttpOnly', 'SameSite=strict', 'Path=/'):
        assert flag in reply.headers['set-cookie']


def test_unused_for_a_month_has_to_sign_in_again(site):
    app, clock = site
    client, _ = sign_in(app)
    clock[0] += 30 * DAY + 1
    assert client.get('/api/account').status_code == 401


def test_not_remembered_ends_after_a_day(site):
    app, clock = site
    client, reply = sign_in(app, remember=False)
    assert age(reply) is None
    clock[0] += DAY - 60
    reply = client.get('/api/account')
    assert reply.status_code == 200 and age(reply) is None
    clock[0] += 120
    assert client.get('/api/account').status_code == 401


def test_sign_ins_from_before_the_update_are_extended_too(site):
    app, clock = site
    store = app.state.store
    token, csrf = store.create_session(2, True)             # what R107 did: seven days, no other record
    client = TestClient(app, headers={'cookie': 'wuyou28_session=' + token, 'x-csrf-token': csrf})
    begun = clock[0]
    clock[0] += 3 * DAY
    assert age(client.get('/api/account')) == 30 * DAY
    with store.connect() as db:
        assert db.execute('SELECT created FROM remembered_sessions').fetchone()[0] == pytest.approx(begun)
    # R107 session of a day must not be mistaken for a remembered one.
    token, _ = store.create_session(2, False)
    assert login_sessions.renew(store, store.session(token)) is None


@pytest.mark.parametrize('how', ['logout', 'password', 'reset', 'disable'])
def test_an_extended_sign_in_ends_at_once(site, how):
    app, clock = site
    client, _ = sign_in(app)
    clock[0] += 10 * DAY
    assert age(client.get('/api/account')) == 30 * DAY
    clock[0] += 2 * DAY                                     # due for another extension
    if how == 'logout':
        reply = client.post('/api/logout')
        assert age(reply) == 0 or 'wuyou28_session=""' in reply.headers['set-cookie']
        assert 'Max-Age=2592000' not in reply.headers['set-cookie']
    elif how == 'password':
        assert client.post('/api/settings/password', json={'current_password': 'secret1234567',
                                                           'new_password': 'another1234567'}).status_code == 200
    else:
        admin, _ = sign_in(app, name='admin', password=PASSWORD)
        reply = (admin.patch('/api/admin/users/2', json={'disabled': True}) if how == 'disable' else
                 admin.post('/api/admin/users/2/password', json={'password': 'another1234567'}))
        assert reply.status_code == 200
    assert client.get('/api/account').status_code == 401
    sign_in(app, name='admin', password=PASSWORD)
    with app.state.store.connect() as db:                   # leftovers go with the next sign-in
        assert db.execute('SELECT count(*) FROM remembered_sessions WHERE token NOT IN (SELECT token FROM sessions)').fetchone()[0] == 0
