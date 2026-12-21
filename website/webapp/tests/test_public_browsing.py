"""Guests can browse shared draws without reaching private workspaces."""
import json

from fastapi.testclient import TestClient
import pytest

from .samples import SampleClient, draw
from .test_website import site, login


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


@pytest.mark.parametrize('path', ['/api/account','/api/app/favorites',
    '/api/admin/users','/api/vip/orders/current'])
def test_guest_browsing_does_not_open_private_or_premium_apis(site, path):
    _, client = site
    assert client.get(path).status_code == 401
