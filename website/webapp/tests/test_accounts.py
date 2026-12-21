from .vip_support import grant_vip
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest

from webapp.store import WebStore, password_hash, digest
from webapp.vault import KeyVault
from .test_website import site, login
from .samples import PASSWORD, KEY, algorithm, detail


def register(client,name='member_one'):
    return client.post('/api/register',json=dict(username=name,password=PASSWORD,
                       confirm_password=PASSWORD,invitation=client.app.state.store.invite(1)['code']))


def test_optional_referrer_persists_by_username_and_padded_id(site):
    app,client=site
    for name,referrer in [('ref_none',''),('ref_name',' ADMIN '),('ref_digit','000001')]:
        response=client.post('/api/register',json={'username':name,'password':PASSWORD,
            'confirm_password':PASSWORD,'referrer':referrer})
        assert response.status_code==200,response.text
        user=response.json()['user']
        assert user['role']=='user' and not user['is_vip']
        reopened=WebStore(app.state.store.root)
        with reopened.connect() as db:
            row=db.execute('SELECT referrer_id FROM users WHERE id=?',(user['id'],)).fetchone()
        assert row['referrer_id']==(1 if referrer else None)
    # Re-running the migration preserves both existing accounts and relationships.
    assert reopened.user(1)['role']=='admin'


@pytest.mark.parametrize('referrer',['missing_usr','999999','ref_self','0','9223372036854775808','1 OR 1=1','１','1'*33])
def test_invalid_referrer_does_not_create_account_or_consume_invitation(site,referrer):
    app,client=site
    invite=app.state.store.invite(1)
    response=client.post('/api/register',json={'username':'ref_self','password':PASSWORD,
        'confirm_password':PASSWORD,'referrer':referrer,'invitation':invite['code']})
    assert response.status_code in (400,422),response.text
    assert len(app.state.store.users())==1
    assert app.state.store.invitations()[0]['used_by'] is None


def test_disabled_referrer_is_rejected(site):
    app,client=site
    referrer=app.state.store.register('ref_disabled',PASSWORD)
    app.state.store.disable_user(referrer['id'],True)
    response=client.post('/api/register',json={'username':'ref_new','password':PASSWORD,
        'confirm_password':PASSWORD,'referrer':str(referrer['id'])})
    assert response.status_code==400
    assert len(app.state.store.users())==2


def test_invitation_registration_roles_and_validation(site):
    app,admin=site
    headers=login(admin)
    member=TestClient(app)
    assert register(member,'x!').status_code in (400,422)
    bad=dict(username='member_one',password=PASSWORD,confirm_password=PASSWORD+'x',invitation=app.state.store.invite(1)['code'])
    assert member.post('/api/register',json=bad).status_code==400
    response=register(member)
    assert response.status_code==200,response.text
    user=response.json()['user']
    assert user['username']=='member_one' and user['role']=='user'
    assert set(user)=={'id','username','role','disabled','created','vip_expires','is_vip'}
    csrf={'x-csrf-token':response.json()['csrf']}
    assert member.get('/api/account').json()['user']==user
    assert member.get('/api/admin/users').status_code==403
    assert member.patch('/api/admin/users/1',json={'disabled':True},headers=csrf).status_code==403
    assert member.get('/api/admin/health').status_code==403
    assert register(TestClient(app),'MEMBER_ONE').status_code==400
    assert admin.get('/api/admin/users').status_code==200
    assert admin.patch('/api/admin/users/2',json={'disabled':True}).status_code==403
    other=TestClient(app)
    assert other.post('/api/login',json={'username':'MEMBER_ONE','password':PASSWORD,'remember':True}).status_code==200
    assert 'Max-Age=604800' in other.post('/api/login',json={'username':'member_one','password':PASSWORD,'remember':True}).headers['set-cookie']
    assert 'Max-Age' not in other.post('/api/login',json={'username':'member_one','password':PASSWORD}).headers['set-cookie']


def test_private_workspaces_keys_tasks_and_records(site,monkeypatch):
    app,admin=site
    headers=login(admin)
    admin_store=app.state.store
    admin_store.watch(detail(909),min_rate=0,window=20)
    task=admin_store.create_task(admin_store.watches()[0])
    with admin_store.connect() as db:
        db.execute('INSERT INTO task_records(task_id,issue,prediction,captured) VALUES(?,?,?,?)',(task,'123','大',time.time()))
    member=TestClient(app)
    response=register(member)
    csrf={'x-csrf-token':response.json()['csrf']}
    identity=response.json()['user']['id']
    grant_vip(app, identity)
    assert app.state.account_context(identity)[0].watches()==[]
    assert member.get('/api/tasks').status_code==404
    assert member.get('/api/tasks/'+str(task)+'/records').status_code==404
    assert member.delete('/api/tasks/'+str(task),headers=csrf).status_code==404
    assert member.patch('/api/tasks/'+str(task),json={'state':'paused'},headers=csrf).status_code==404
    overview=member.get('/api/overview').json()
    assert overview['watches']==[] and overview['tasks']==[]
    assert app.state.account_context(identity)[2].load()==''
    app.state.account_context(identity)[2].save(KEY)
    assert app.state.account_context(identity)[2].load()==KEY
    from webapp.tests.legacy_task_fixture import CombinationSettings
    from .test_web_simulation import KEY as COMBO_KEY
    own=member.post('/api/combination-tasks',json=CombinationSettings(key=COMBO_KEY).model_dump(),headers=csrf)
    assert own.status_code==404,own.text
    assert app.state.account_context(identity)[0].tasks()==[]
    assert admin_store.tasks()[0]['id']==task and admin_store.tasks()[0]['state']=='running'
    app.state.account_context(identity)[0].put('sync_enabled',False)
    assert admin_store.get('sync_enabled',True) is True
    assert app.state.account_context(identity)[0].get('sync_enabled') is False
    assert admin_store.task_records(task)[0]['issue']=='123'
    assert member.get('/api/draws').json()==admin.get('/api/draws').json()
    assert WebStore(admin_store.root).users()[1]['username']=='member_one'


def test_disable_reset_and_own_password_only_revoke_own_sessions(site):
    app,admin=site
    headers=login(admin)
    member=TestClient(app)
    result=register(member).json()
    identity=result['user']['id'];csrf={'x-csrf-token':result['csrf']}
    new='New-Member-2026!'
    assert member.post('/api/settings/password',json={'current_password':PASSWORD,'new_password':new},headers=csrf).status_code==200
    assert member.get('/api/session').status_code==401
    assert admin.get('/api/session').status_code==200
    assert member.post('/api/login',json={'username':'member_one','password':PASSWORD}).status_code==401
    assert member.post('/api/login',json={'username':'member_one','password':new}).status_code==200
    assert admin.patch('/api/admin/users/'+str(identity),json={'disabled':True},headers=headers).status_code==200
    assert member.get('/api/session').status_code==401
    assert member.post('/api/login',json={'username':'member_one','password':new}).status_code==401
    assert admin.patch('/api/admin/users/1',json={'disabled':True},headers=headers).status_code==400
    assert admin.patch('/api/admin/users/'+str(identity),json={'disabled':False},headers=headers).status_code==200
    assert admin.post('/api/admin/users/'+str(identity)+'/password',json={'password':PASSWORD},headers=headers).status_code==200
    assert member.post('/api/login',json={'username':'member_one','password':PASSWORD}).status_code==200
    assert admin.get('/api/session').status_code==200


def test_legacy_migration_preserves_hash_session_and_data(tmp_path):
    root=tmp_path/'legacy';root.mkdir()
    salt='a'*32;encoded=password_hash(PASSWORD,salt)
    with sqlite3.connect(root/'website.sqlite3') as db:
        db.execute('CREATE TABLE config(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        db.execute('INSERT INTO config VALUES(?,?)',('admin',json.dumps({'salt':salt,'hash':encoded})))
        db.execute('CREATE TABLE sessions(token TEXT PRIMARY KEY,csrf TEXT NOT NULL,expires REAL NOT NULL)')
        db.execute('INSERT INTO sessions VALUES(?,?,?)',(digest('old-token'),'old-csrf',time.time()+1000))
    store=WebStore(root)
    assert store.authenticate(PASSWORD)
    assert store.user(1)['username']=='admin'
    assert store.session('old-token')['user_id']==1
    with store.connect() as db:
        assert db.execute('SELECT password_hash FROM users WHERE id=1').fetchone()[0]==encoded
    assert len(WebStore(root).users())==1


def test_registration_atomic_duplicate_username_and_rate_limit(site):
    app,client=site;store=app.state.store
    code=store.invite(1)['code']
    def attempt(name):
        try:return store.register(name,PASSWORD,code)['id']
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,['racer_one','RACER_ONE']))
    assert sum(r is not None for r in results)==1
    for _ in range(10):
        assert client.post('/api/register',json=dict(username='bad!!',password=PASSWORD,confirm_password=PASSWORD,invitation=code)).status_code==400
    assert register(client).status_code==429


def test_private_vault_never_uses_admin_environment(tmp_path,monkeypatch):
    monkeypatch.setenv('YU28_API_KEY',KEY)
    from app import secure_store
    monkeypatch.setattr(secure_store,'_load_credential',lambda target:'')
    monkeypatch.setattr(secure_store,'load_yu28_api_key',lambda:pytest.fail('private key fell back to administrator'))
    vault=KeyVault(tmp_path,user_id=2)
    assert vault.load()==''
    assert vault.target!=KeyVault(tmp_path/'another',user_id=2).target


def test_invitation_security_expiration_and_atomic_use(site):
    app,admin=site;store=app.state.store
    headers=login(admin)
    anonymous=TestClient(app)
    assert anonymous.get('/api/admin/invitations').status_code==401
    assert admin.post('/api/admin/invitations',json={}).status_code==403
    invite=admin.post('/api/admin/invitations',json={},headers=headers).json()
    assert set(store.invitations()[0])=={'id','created','expires','used_by','used_at'}
    body=dict(username='invited_one',password=PASSWORD,confirm_password=PASSWORD)
    assert anonymous.post('/api/register',json={**body,'username':'open_user'}).status_code==200
    assert anonymous.post('/api/register',json={**body,'invitation':'invalid-code'}).status_code==400
    assert anonymous.post('/api/register',json={**body,'invitation':invite['code'],'role':'admin'}).status_code==422
    assert anonymous.post('/api/register',json={**body,'invitation':invite['code']}).status_code==200
    assert anonymous.post('/api/admin/invitations',json={}).status_code==403
    assert TestClient(app).post('/api/register',json={**body,'username':'invited_two','invitation':invite['code']}).status_code==400
    assert store.invitations()[0]['used_by']=='invited_one'
    spare=store.invite(1)
    with pytest.raises(ValueError,match='已被注册'):store.register('invited_one',PASSWORD,spare['code'])
    assert store.register('invited_two',PASSWORD,spare['code'])['role']=='user'
    expired=store.invite(1)
    with store.connect() as db:db.execute('UPDATE invitations SET expires=0 WHERE id=?',(expired['id'],))
    with pytest.raises(ValueError,match='已过期'):store.register('expired_one',PASSWORD,expired['code'])
    single=store.invite(1)
    def attempt(name):
        try:return store.register(name,PASSWORD,single['code'])['id']
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,['single_one','single_two']))
    assert sum(result is not None for result in results)==1


def test_public_registration_session_validation_and_permissions(site):
    app, _ = site
    member=TestClient(app)
    body=dict(username='public_user',password=PASSWORD,confirm_password=PASSWORD)
    for patch in ({'confirm_password':'Different-Pass!'}, {'username':'12345'},
                  {'username':'bad!!'}, {'role':'admin'}, {'is_vip':True}):
        assert member.post('/api/register',json={**body,**patch}).status_code in (400,422)
    response=member.post('/api/register',json=body)
    assert response.status_code==200,response.text
    result=response.json()
    assert result['user']['role']=='user' and result['user']['is_vip'] is False
    assert app.state.store.invitations()==[]
    assert member.get('/api/session').json()['user']==result['user']
    assert member.get('/api/account').status_code==200
    assert member.get('/combination/omission.html').status_code==403
    assert member.get('/api/admin/users').status_code==403
    assert TestClient(app).post('/api/register',json={**body,'username':'PUBLIC_USER'}).status_code==400
    headers={'x-csrf-token':result['csrf']}
    assert member.post('/api/logout',json={},headers=headers).status_code==200
    assert member.get('/api/session').status_code==401
    assert member.post('/api/login',json={'username':body['username'],'password':PASSWORD,'remember':True}).status_code==200
    assert member.get('/api/overview').json()['tasks']==[]


def test_public_registration_duplicate_is_atomic_without_invitations(tmp_path):
    store=WebStore(tmp_path/'public-signup')
    def attempt(_):
        try:return store.register('public_race',PASSWORD)['id']
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,range(2)))
    assert sum(item is not None for item in results)==1
    assert store.invitations()==[]


def test_revoke_invitation_permissions_persistence_and_registration(site):
    app,admin=site;headers=login(admin)
    invite=admin.post('/api/admin/invitations',json={},headers=headers).json()
    path='/api/admin/invitations/'+str(invite['id'])
    assert admin.delete(path).status_code==403
    assert admin.delete(path,headers=headers).status_code==200
    assert WebStore(app.state.store.root).invitations()[0]['expires']==0
    assert admin.delete(path,headers=headers).status_code==400
    member=TestClient(app)
    assert member.post('/api/register',json={'username':'revoked_user','password':PASSWORD,
                       'confirm_password':PASSWORD,'invitation':invite['code']}).status_code==400
    member_result=register(member).json()
    assert member.delete(path,headers={'x-csrf-token':member_result['csrf']}).status_code==403
    assert admin.delete('/api/admin/invitations/999999',headers=headers).status_code==400
