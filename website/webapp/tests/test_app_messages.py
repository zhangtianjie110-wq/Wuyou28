"""R108: "a favorite came up" messages live on the account, the same on every device."""
from types import SimpleNamespace

import pytest

from webapp import app_messages, app_sync
from webapp.store import WebStore


class Draws:
    """Draw history with the given sums (issue 1 first)."""
    def __init__(self, sums):
        self.values = [self.value(s) for s in sums]

    @staticmethod
    def value(total):
        digits = [min(9, total), min(9, max(0, total - 9)), max(0, total - 18)]
        return digits[0] * 100 + digits[1] * 10 + digits[2]

    def add(self, *sums):
        self.values += [self.value(s) for s in sums]

    def draw(self, offset):
        return dict(time=f'2026-12-22 {offset // 60 % 24:02d}:{offset % 60:02d}:00')


@pytest.fixture
def account(tmp_path):
    return WebStore(tmp_path/'account')


def names(view):
    return [m['id'] for m in view['items']]


def test_every_kind_of_favorite_is_found_once(account):
    draws = Draws([1, 2, 3])
    for key in ('13', '03 15', '03 15 27', '尾57', '00'):
        app_sync.change(account, key, True, 3)
    assert names(app_messages.state(account, draws)) == []
    draws.add(15, 27, 13, 3, 15)
    view = app_messages.state(account, draws)
    # 15 then 27 is 尾5 then 尾7; the newest comes first.
    assert set(names(view)) == {'4:03 15', '5:03 15 27', '5:尾57', '6:13', '8:03 15'}
    assert [m['issue'] for m in view['items']] == sorted((m['issue'] for m in view['items']), reverse=True)
    assert view['unread'] == 5 and view['last'] == 8
    assert view['items'][0]['time'] == '2026-12-22 00:07:00'
    assert app_messages.state(account, draws) == view


def test_first_time_shows_recent_ones_as_read_and_respects_the_start(account):
    draws = Draws([13] * 600)
    app_sync.change(account, '13', True, 590)
    app_sync.change(account, '13 13', True)          # no start: counts from now
    view = app_messages.state(account, draws)
    assert [m['issue'] for m in view['items']] == list(range(600, 590, -1)) and view['unread'] == 0
    draws.add(13)
    view = app_messages.state(account, draws)
    assert set(names(view)[:2]) == {'601:13', '601:13 13'} and view['unread'] == 2


def test_read_and_delete_can_repeat_and_ignore_unknown_messages(account):
    draws = Draws([1])
    app_sync.change(account, '13', True, 1)
    app_messages.state(account, draws)
    draws.add(13, 13, 13)
    view = app_messages.read(account, draws, ids=['3:13', '999:13', 'nonsense'])
    assert [(m['issue'], m['read']) for m in view['items']] == [(4, False), (3, True), (2, False)]
    assert app_messages.read(account, draws, ids=['3:13']) == view
    view = app_messages.delete(account, draws, ids=['4:13', '999:13'])
    assert names(view) == ['3:13', '2:13'] == names(app_messages.delete(account, draws, ids=['4:13']))
    draws.add(13)
    view = app_messages.delete(account, draws, through=3)
    assert names(view) == ['5:13'] and view['unread'] == 1       # the one that just came up stays
    for wrong in ({}, dict(ids=['5:13'], through=5)):
        with pytest.raises(ValueError):
            app_messages.read(account, draws, **wrong)


def test_removing_a_favorite_keeps_its_messages(account):
    draws = Draws([1])
    app_sync.change(account, '13', True, 1)
    app_messages.state(account, draws)
    draws.add(13)
    app_messages.state(account, draws)
    app_sync.change(account, '13', False)
    draws.add(13)
    assert names(app_messages.state(account, draws)) == ['2:13']


def test_import_adds_only_genuine_messages_and_never_revives_deleted_ones(account):
    draws = Draws([13, 5, 13, 5, 13])
    app_messages.state(account, draws)
    items = [dict(issue=i, key='13', read=i != 5) for i in (1, 2, 3, 5, 99)] + [dict(issue=4, key='13 05', read=True)]
    view = app_messages.merge(account, draws, items)
    assert [(m['id'], m['read']) for m in view['items']] == [('5:13', False), ('4:13 05', True), ('3:13', True), ('1:13', True)]
    app_messages.read(account, draws, ids=['5:13'])
    app_messages.delete(account, draws, ids=['3:13'])
    view = app_messages.merge(account, draws, items)
    assert names(view) == ['5:13', '4:13 05', '1:13'] and view['unread'] == 0
    app_messages.delete(account, draws, through=5)
    assert names(app_messages.merge(account, draws, items)) == []
    with pytest.raises(ValueError):
        app_messages.merge(account, draws, [dict(issue=1, key='<b>', read=True)])


def test_only_the_newest_are_kept(account, monkeypatch):
    monkeypatch.setattr(app_messages, 'LIMIT', 5)
    draws = Draws([1])
    app_sync.change(account, '13', True, 1)
    app_messages.state(account, draws)
    draws.add(*[13] * 9)
    assert names(app_messages.state(account, draws)) == [f'{i}:13' for i in range(10, 5, -1)]


def test_long_absence_is_quick(account):
    import time
    draws = Draws([1])
    for i in range(28):
        app_sync.change(account, f'{i:02d}', True, 1)
    app_messages.state(account, draws)
    draws.add(*(i * 7 % 28 for i in range(150_000)))
    began = time.perf_counter()
    assert len(app_messages.state(account, draws)['items']) == 500
    assert time.perf_counter() - began < 5


def test_routes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from webapp import next_draw_history
    from webapp.server import create_app
    from webapp.tests.samples import KEY, SampleClient
    from webapp.vault import MemoryVault
    draws = Draws([1])
    monkeypatch.setattr(next_draw_history, 'history', lambda store=None: draws)
    app = create_app(tmp_path/'site', vault=MemoryVault(KEY), client_factory=SampleClient, background=False,
                     legacy_history=tmp_path/'legacy.db', account_vault_factory=lambda root, identity: MemoryVault())
    for name in ('member01', 'member02'):
        app.state.store.register(name, 'secret1234567')

    def device(name):
        client = TestClient(app)
        reply = client.post('/api/app/login', json={'username': name, 'password': 'secret1234567'})
        return SimpleNamespace(get=lambda: client.get('/api/app/messages').json(), client=client, post=lambda path, body: client.post(
            '/api/app/messages/' + path, json=body, headers={'x-csrf-token': reply.json()['csrf']}), headers={'x-csrf-token': reply.json()['csrf']})
    phone, other, stranger = device('member01'), device('member01'), device('member02')
    draws.add(13, 13)
    # Starred without a start: the two draws that already happened do not count.
    assert phone.client.patch('/api/app/favorites', json={'key': '13', 'saved': True}, headers=phone.headers).status_code == 200
    draws.add(13)
    assert names(phone.get()) == names(other.get()) == ['4:13'] and stranger.get()['items'] == []
    assert phone.post('read', {'through': 4}).json()['unread'] == 0 == other.get()['unread']
    assert other.post('delete', {'ids': ['4:13']}).json()['items'] == [] == phone.get()['items']
    assert phone.post('import', {'items': [{'issue': 3, 'key': '13', 'read': True}, {'issue': 4, 'key': '13'}]}).status_code == 200
    assert names(other.get()) == ['3:13']
    assert phone.post('read', {}).status_code == 400
    assert phone.post('read', {'ids': ['1:13'] * 501}).status_code == 422
    assert phone.post('import', {'items': [{'issue': 0, 'key': '13'}]}).status_code == 422
    assert phone.client.post('/api/app/messages/read', json={'through': 4}).status_code == 403
    assert TestClient(app).get('/api/app/messages').status_code == 401
