"""Guests can browse shared draws without reaching private workspaces."""
import json

from fastapi.testclient import TestClient
import pytest

from .samples import SampleClient, draw
from .test_website import site, login


def test_guest_home_reads_cached_draws_without_private_or_configuration_data(site):
    app, client = site
    app.state.store.save_draws([draw(n) for n in range(1, 102)])
    app.state.store.save('kj', {'limit':1}, {'countdown':'02:40','data':[draw(101)]})
    app.state.service.last_error = 'private upstream detail yu28_private_secret'
    response = client.get('/api/public/overview')
    assert response.status_code == 200
    data = response.json()
    assert data['draws']['items'][0]['nbr'] == '101'
    assert data['draws']['total'] == 101
    assert data['countdown'] == '02:40' and data['countdown_at']
    assert data['user'] is None and data['tasks'] == data['watches'] == []
    assert set(data['status']) == {'state','error','draw_status','captured_at'}
    assert set(data['status']['draw_status']) == {'expected','state','cycleWaiting','message','startsAt','opensAt','until','lastAt'}
    assert 'yu28_private_secret' not in json.dumps(data)
    assert response.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in response.headers
    assert SampleClient.calls == []


def test_guest_draw_history_filters_and_limits(site):
    app, client = site
    app.state.store.save_draws([draw(n) for n in range(1, 102)])
    rows = client.get('/api/public/draws?page=2&page_size=20').json()
    assert rows['total'] == 101 and len(rows['items']) == 20
    assert rows['items'][0]['nbr'] == '81'
    selected = client.get('/api/public/draws?issue=42').json()
    assert [row['nbr'] for row in selected['items']] == ['42']
    assert client.get('/api/public/draws?page_size=101').status_code == 422
    assert client.get('/api/public/draws?issue=bad').status_code == 400
    assert SampleClient.calls == []


@pytest.mark.parametrize('path', ['/api/overview','/api/draws','/api/account',
    '/api/trends',
    '/api/admin/users','/api/vip/orders/current','/combination/auto-simulation.html'])
def test_guest_browsing_does_not_open_private_or_premium_apis(site, path):
    _, client = site
    assert client.get(path).status_code == 401


def test_public_data_remains_public_after_login_and_logout(site):
    app, client = site
    app.state.store.save_draws([draw(101)])
    headers = login(client)
    assert client.get('/api/overview').json()['user']['role'] == 'admin'
    assert client.get('/api/public/overview').json()['user'] is None
    assert client.post('/api/logout', json={}, headers=headers).status_code == 200
    assert client.get('/api/public/overview').status_code == 200
    assert client.get('/api/public/draws').json()['items'][0]['nbr'] == '101'
    assert client.get('/api/account').status_code == 401
