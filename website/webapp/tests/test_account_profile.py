import base64
import io

from fastapi.testclient import TestClient
from PIL import Image

from webapp.store import WebStore
from .test_website import site, login
from .test_accounts import register
from .samples import PASSWORD


def avatar():
    image = Image.effect_noise((256, 256), 90).convert('RGB')
    output = io.BytesIO()
    image.save(output, format='JPEG', quality=90)
    return 'data:image/jpeg;base64,'+base64.b64encode(output.getvalue()).decode('ascii')


def test_profile_avatar_nickname_persist_without_changing_login(site):
    app, client = site
    value = {'nickname':'  无忧用户  ', 'avatar_image':avatar()}
    assert len(value['avatar_image']) > 16384
    assert client.post('/api/account/profile', json=value).status_code == 401
    headers = login(client)
    assert client.post('/api/account/profile', json=value).status_code == 403
    result = client.post('/api/account/profile', json=value, headers=headers)
    assert result.status_code == 200, result.text
    profile = result.json()['profile']
    assert profile['nickname'] == '无忧用户'
    image = Image.open(io.BytesIO(base64.b64decode(profile['avatar_image'].split(',')[1])))
    assert image.format == 'JPEG' and image.size == (256, 256)
    assert WebStore(app.state.store.root).account_profile(1) == profile
    account = client.get('/api/account').json()
    assert account['user']['username'] == 'admin' and account['profile'] == profile
    assert client.post('/api/account/profile', json={'nickname':'新昵称'}, headers=headers).json()['profile']['avatar_image'] == profile['avatar_image']
    assert client.post('/api/login', json={'username':'admin','password':PASSWORD}).status_code == 200
    headers = login(client)
    reset = client.post('/api/account/profile', json={'nickname':'新昵称','avatar_image':''}, headers=headers)
    assert reset.json()['profile'] == {'nickname':'新昵称','avatar_image':''}


def test_profiles_are_scoped_to_the_current_account(site):
    app, admin = site
    admin_headers = login(admin)
    admin.post('/api/account/profile', json={'nickname':'管理员昵称'}, headers=admin_headers)
    member = TestClient(app)
    response = register(member)
    assert response.status_code == 200
    headers = {'x-csrf-token':response.json()['csrf']}
    assert member.get('/api/account').json()['profile']['nickname'] == 'member_one'
    value = {'nickname':'普通用户昵称','avatar_image':avatar()}
    assert member.post('/api/account/profile', json={**value,'user_id':1}, headers=headers).status_code == 422
    assert member.post('/api/account/profile', json=value, headers=headers).status_code == 200
    assert admin.get('/api/account').json()['profile'] == {'nickname':'管理员昵称','avatar_image':''}
    assert member.get('/api/account').json()['profile']['nickname'] == '普通用户昵称'


def test_invalid_profile_uploads_cannot_replace_saved_profile(site):
    _, client = site
    headers = login(client)
    original = client.get('/api/account').json()['profile']
    for body in ({'nickname':' '}, {'nickname':'a\nb'}, {'nickname':'x'*25},
                 {'nickname':'正常','avatar_image':'data:image/svg+xml;base64,PHN2Zy8+'},
                 {'nickname':'正常','avatar_image':'data:image/png;base64,bm90LWFuLWltYWdl'},
                 {'nickname':'正常','avatar_image':'https://example.com/avatar.png'}):
        assert client.post('/api/account/profile', json=body, headers=headers).status_code in (400,422)
    assert client.post('/api/account/profile', json={'nickname':'正常','avatar_image':'x'*210000}, headers=headers).status_code == 413
    assert client.get('/api/account').json()['profile'] == original
