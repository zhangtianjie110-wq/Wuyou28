"""R102: administrators grant, extend and end VIP membership from user management."""
import time

from starlette.testclient import TestClient

from .test_website import site, login, PASSWORD


def member(app):
    invite = app.state.store.invite(1)
    return app.state.store.register('vipmember', PASSWORD, invite['code'])


def test_admin_grants_extends_and_ends_membership(site):
    app, admin = site
    headers = login(admin)
    user = member(app)
    url = f"/api/admin/users/{user['id']}/vip"
    row = lambda: next(u for u in admin.get('/api/admin/users').json()['items'] if u['id'] == user['id'])
    assert row()['vip_expires'] == 0
    first = admin.post(url, json={'days': 30}, headers=headers).json()['vip_expires']
    assert abs(first - time.time() - 30 * 86400) < 60
    assert app.state.store.user(user['id'])['is_vip']
    second = admin.post(url, json={'days': 10}, headers=headers).json()['vip_expires']
    assert abs(second - first - 10 * 86400) < 1
    assert row()['vip_expires'] == second
    assert admin.post(url, json={'days': 0}, headers=headers).json()['vip_expires'] == 0
    assert not app.state.store.user(user['id'])['is_vip'] and row()['vip_expires'] == 0


def test_vip_grant_is_admin_only_and_validated(site):
    app, admin = site
    headers = login(admin)
    user = member(app)
    url = f"/api/admin/users/{user['id']}/vip"
    for days in (-1, 3651, '30', 1.5):
        assert admin.post(url, json={'days': days}, headers=headers).status_code == 422, days
    assert admin.post(url, json={'days': 30}).status_code == 403  # no CSRF token
    assert admin.post('/api/admin/users/1/vip', json={'days': 30}, headers=headers).status_code == 400
    assert admin.post('/api/admin/users/9999/vip', json={'days': 30}, headers=headers).status_code == 400
    guest = TestClient(app)
    assert guest.post(url, json={'days': 30}).status_code == 401
    r = guest.post('/api/login', json={'username': 'vipmember', 'password': PASSWORD})
    assert r.status_code == 200, r.text
    assert guest.post(url, json={'days': 30}, headers={'x-csrf-token': r.json()['csrf']}).status_code == 403
    assert not app.state.store.user(user['id'])['is_vip']
