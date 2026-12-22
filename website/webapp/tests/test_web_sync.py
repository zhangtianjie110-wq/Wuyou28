"""R100: batch draw times, the shared condition filter, and closed public sign-up."""
from types import SimpleNamespace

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


def captcha(client, purpose):
    challenge = client.get('/api/auth/captcha', params={'purpose': purpose})
    assert challenge.status_code == 200
    return challenge.json()['id']


def sign_in(app, client, name='member01', password='secret1234567'):
    app.state.store.register(name, password)
    r = client.post('/api/login', json={'username': name, 'password': password, 'remember': True,
                                        'captcha_id': captcha(client, 'login'), 'captcha_code': '8'})
    assert r.status_code == 200, r.text
    return {'x-csrf-token': r.json()['csrf']}


def history(times=(1734739200, 1734739410, 1734739620)):
    # 2024-12-21 08:00:00 +08:00 and the next two draws, 210 s apart.
    from webapp.next_draw_history import NextDrawHistory
    source = NextDrawHistory.__new__(NextDrawHistory)
    source.values = [123, 456, 999][:len(times)]
    source.times = list(times)
    return source


# ---------- draw times ----------

def test_draw_times_in_request_order(site, monkeypatch):
    _, c = site
    monkeypatch.setattr('webapp.next_draw_history.history', lambda store: history())
    r = c.get('/api/public/draw-times', params={'issues': '3,1,3,9'})
    assert r.status_code == 200
    body = r.json()
    assert body['last'] == 3
    assert body['items'] == [
        {'issue': 3, 'time': '2024-12-21 08:07:00', 'digits': [9, 9, 9], 'sum': 27},
        {'issue': 1, 'time': '2024-12-21 08:00:00', 'digits': [1, 2, 3], 'sum': 6},
    ]


@pytest.mark.parametrize('bad', ['', '0', '-1', 'a', '1,,2', '1.5', '１'])
def test_draw_times_rejects_bad_issues(site, monkeypatch, bad):
    _, c = site
    monkeypatch.setattr('webapp.next_draw_history.history', lambda store: history())
    assert c.get('/api/public/draw-times', params={'issues': bad}).status_code == 422


def test_draw_times_limit(site, monkeypatch):
    _, c = site
    monkeypatch.setattr('webapp.next_draw_history.history', lambda store: history())
    ok = ','.join(str(i) for i in range(1, 501))
    assert c.get('/api/public/draw-times', params={'issues': ok}).status_code == 200
    too_many = ','.join(str(i) for i in range(1, 502))
    assert c.get('/api/public/draw-times', params={'issues': too_many}).status_code == 422


def test_draw_times_unavailable_history(site, monkeypatch):
    _, c = site

    def broken(store):
        raise OSError('archive missing')
    monkeypatch.setattr('webapp.next_draw_history.history', broken)
    assert c.get('/api/public/draw-times', params={'issues': '1'}).status_code == 503


# ---------- condition filter ----------

def test_condition_filter_needs_login(site):
    _, c = site
    assert c.get('/api/app/condition-filter').status_code == 401
    assert c.put('/api/app/condition-filter', json={'filter': None}).status_code == 401


def test_condition_filter_round_trip_and_isolation(site):
    app, c = site
    h = sign_in(app, c)
    assert c.get('/api/app/condition-filter').json() == {'filter': None, 'sort': 'desc', 'updated': None}
    wanted = {'curLo': 1.5, 'curHi': None, 'lastLo': 0, 'lastHi': 3, 'oddLo': 1000, 'oddHi': 9000,
              'shareK': 2.5, 'shareP': 60, 'shareN': 200}
    assert c.put('/api/app/condition-filter', json={'filter': wanted}).status_code == 403  # no CSRF
    r = c.put('/api/app/condition-filter', json={'filter': wanted, 'sort': 'asc'}, headers=h)
    assert r.status_code == 200, r.text
    saved = c.get('/api/app/condition-filter').json()
    assert saved['filter'] == wanted and saved['sort'] == 'asc' and isinstance(saved['updated'], int)
    # The app does not know shareN: saving there keeps the website's choice.
    c.put('/api/app/condition-filter', json={'filter': {'shareP': 70}}, headers=h)
    saved = c.get('/api/app/condition-filter').json()['filter']
    assert (saved['shareP'], saved['shareN']) == (70, 200)
    c.put('/api/app/condition-filter', json={'filter': {'shareP': 70, 'shareN': None}}, headers=h)
    # Partial input gets the app's defaults.
    c.put('/api/app/condition-filter', json={'filter': {'curLo': 2}}, headers=h)
    assert c.get('/api/app/condition-filter').json()['filter'] == {
        'curLo': 2, 'curHi': None, 'lastLo': 0, 'lastHi': None, 'oddLo': 100, 'oddHi': None,
        'shareK': 2.5, 'shareP': None, 'shareN': None}
    # Clearing.
    c.put('/api/app/condition-filter', json={'filter': None}, headers=h)
    assert c.get('/api/app/condition-filter').json()['filter'] is None
    # Another account sees its own (empty) filter.
    c.put('/api/app/condition-filter', json={'filter': wanted}, headers=h)
    c.post('/api/logout', headers=h)
    sign_in(app, c, 'member02', 'secret7654321')
    assert c.get('/api/app/condition-filter').json()['filter'] is None


@pytest.mark.parametrize('bad', [
    {'filter': {'curLo': -1}},
    {'filter': {'curLo': 3, 'curHi': 2}},
    {'filter': {'oddLo': 50}},
    {'filter': {'oddLo': 5000, 'oddHi': 1000}},
    {'filter': {'shareK': 0}},
    {'filter': {'shareP': 101}},
    {'filter': {'shareN': 0}},
    {'filter': {'shareN': 10001}},
    {'filter': {'shareN': 1.5}},
    {'filter': {'extra': 1}},
    {'filter': None, 'sort': 'sideways'},
])
def test_condition_filter_rejects_bad_input(site, bad):
    app, c = site
    h = sign_in(app, c)
    assert c.put('/api/app/condition-filter', json=bad, headers=h).status_code in (400, 422)
    assert c.get('/api/app/condition-filter').json()['filter'] is None


# ---------- registration ----------

def register(client, **extra):
    body = {'username': 'newbie1', 'password': 'secret1234567', 'confirm_password': 'secret1234567',
            'captcha_id': captcha(client, 'register'), 'captcha_code': '8', **extra}
    return client.post('/api/register', json=body)


def test_public_registration_closed_by_default(site, monkeypatch):
    app, c = site
    monkeypatch.delenv('WUYOU28_PUBLIC_REGISTRATION', raising=False)
    r = register(c)
    assert r.status_code == 403 and '邀请码' in r.json()['detail']
    assert not any(u['username'] == 'newbie1' for u in app.state.store.users())


def test_invitation_still_registers(site, monkeypatch):
    app, c = site
    monkeypatch.delenv('WUYOU28_PUBLIC_REGISTRATION', raising=False)
    code = app.state.store.invite(1)['code']
    r = register(c, invitation=code)
    assert r.status_code == 200, r.text
    assert r.json()['user']['username'] == 'newbie1'


def test_bad_invitation_rejected(site, monkeypatch):
    _, c = site
    monkeypatch.delenv('WUYOU28_PUBLIC_REGISTRATION', raising=False)
    assert register(c, invitation='not-a-real-code').status_code == 400


def test_operator_can_reopen(site, monkeypatch):
    app, c = site
    monkeypatch.delenv('WUYOU28_PUBLIC_REGISTRATION', raising=False)
    app.state.store.put('public_registration', True)
    assert register(c).status_code == 200
