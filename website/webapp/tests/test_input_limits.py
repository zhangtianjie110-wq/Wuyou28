"""Boundary, account isolation and transaction checks for user input policy."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from webapp import limits
from webapp.server import AccountProfile, Password, Register
from webapp.store import WebStore, password_hash
from .samples import PASSWORD
from .test_website import site, login


@pytest.mark.parametrize('validator,maximum', [
    (limits.nickname, 8), (limits.algorithm_name, 6),
    (limits.scheme_name, 6), (limits.remark, 50),
])
def test_text_boundaries_and_graphemes(validator, maximum):
    family = '👨‍👩‍👧‍👦'
    assert validator(' 名 ') == '名'
    assert validator(family * maximum) == family * maximum
    assert limits.text_length(family) == 1
    assert validator('e\u0301') == 'é'
    assert validator('❤️') == '❤️'
    assert validator('1️⃣') == '1️⃣'
    with pytest.raises(ValueError):
        validator('名' * (maximum + 1))
    for value in ('a\nb', 'a\tb', 'a\u200bb', 'a\u202eb', '\u0301', 'a\u200db', 'a\u034f', 'a\ufe0f'):
        with pytest.raises(ValueError):
            validator(value)
    if validator is limits.remark:
        assert validator('  ') == ''
    else:
        with pytest.raises(ValueError):
            validator('  ')


def test_api_models_enforce_lengths_without_truncating_or_changing_password():
    assert AccountProfile(nickname='字'*8).nickname == '字'*8
    for model, body in ((AccountProfile, {'nickname':'字'*9}),):
        with pytest.raises(ValidationError):
            model(**body)
    for size in (10,20,64):
        value='é'*(size-1)+'!'
        assert Password(current_password='legacy',new_password=value).new_password == value
    decomposed='e\u0301'*10
    assert limits.password(decomposed) == decomposed
    for value in ('x'*9,'x'*65,' '+'x'*10,'x'*10+' ', 'x'*10+'\n'):
        with pytest.raises(ValueError):
            limits.password(value)
    for name in ('abcde','a23456789012'):
        assert Register(username=name,password=PASSWORD,confirm_password=PASSWORD,invitation='test').username == name
    for name in ('abcd','a234567890123'):
        with pytest.raises(ValidationError):
            Register(username=name,password=PASSWORD,confirm_password=PASSWORD,invitation='test')


def test_invalid_api_writes_leave_saved_values_and_legacy_login_usable(site):
    app, client = site
    headers = login(client)
    store = app.state.store
    store.put('account_profile:1', {'nickname':'旧昵称长度超过八个字','avatar_image':''})
    original = client.get('/api/account').json()['profile']
    assert client.post('/api/account/profile',json={'nickname':'x'*9},headers=headers).status_code == 422
    assert client.get('/api/account').json()['profile'] == original
    assert client.post('/api/combination-tasks',json={'key':'invalid','amount':-1},headers=headers).status_code == 404
    assert store.schemes() == [] and store.tasks() == []
    legacy = 'Legacy-password-longer-than-twenty!'
    salt = 'b'*32
    with store.connect() as db:
        db.execute('UPDATE users SET salt=?,password_hash=? WHERE id=1',(salt,password_hash(legacy,salt)))
    assert client.post('/api/login',json={'username':'admin','password':legacy}).status_code == 200


def attempt(call):
    try:
        return call()
    except ValueError:
        return None


def test_concurrent_scheme_cap_duplicate_names_and_idempotent_attach(tmp_path):
    store = WebStore(tmp_path/'schemes')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda name: attempt(lambda:store.add_scheme_task(name=name,selection=['sum:0'])),
                              [' Café ', 'Cafe\u0301']))
    assert sum(result is not None for result in results) == 1
    for i in range(48):
        store.save_scheme('S'+str(i), ['sum:0'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda name: attempt(lambda:store.save_scheme(name,['sum:1'])),['last1','last2']))
    assert sum(result is not None for result in results) == 1
    assert len(store.schemes()) == 50
    saved = store.schemes()[0]
    assert store.save_scheme('改名', ['sum:2'], saved['id'])['name'] == '改名'
    attached = store.add_scheme_task(saved['id'])
    assert store.add_scheme_task(saved['id']) == attached
    with pytest.raises(ValueError,match='50'):
        store.add_scheme_task(name='第51个',selection=['sum:0'])
    assert len(store.schemes()) == 50
    assert WebStore(tmp_path/'other-account').save_scheme('改名',['sum:0'])


def test_running_scheme_is_immutable_and_paused_scheme_is_editable(tmp_path):
    store = WebStore(tmp_path/'running')
    ids = store.add_scheme_task(name='原名',selection=['sum:0'])
    with store.connect() as db:
        db.execute("UPDATE tasks SET state='running' WHERE id=?",(ids['id'],))
    for operation in (lambda:store.save_scheme('新名',['sum:1'],ids['scheme_id']),
                      lambda:store.save_scheme_settings(ids['scheme_id'],{'amount':20}),
                      lambda:store.task_settings(ids['id'],{'strategy_name':'新名'})):
        with pytest.raises(ValueError,match='停止'):
            operation()
    assert store.schemes()[0]['name'] == '原名'
    assert store.get('scheme_settings:'+str(ids['scheme_id'])) is None
    store.set_task_state(ids['id'],'paused')
    assert store.save_scheme('新名',['sum:1'],ids['scheme_id'])['name'] == '新名'
    assert store.save_scheme_settings(ids['scheme_id'],{'amount':20}) == {'amount':20}


def test_running_limit_is_atomic_for_concurrent_creates(tmp_path):
    store=WebStore(tmp_path/'running-cap')
    def watch(n):
        return dict(algorithm_id=n,name='算法',min_rate=0,window=20)
    for i in range(19):
        store.create_task(watch(i+1))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda n:attempt(lambda:store.create_task(watch(n))),[100,101]))
    assert sum(result is not None for result in results) == 1
    assert len([t for t in store.tasks() if t['state']=='running']) == 20
    with pytest.raises(ValueError, match='最多同时运行20个任务'):
        store.create_task(watch(102))
    # Capacity belongs to one account, not the whole website.
    other = WebStore(tmp_path/'other-running-cap')
    assert other.create_task(watch(1))


