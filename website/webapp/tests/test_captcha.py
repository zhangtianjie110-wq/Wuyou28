import base64
from concurrent.futures import ThreadPoolExecutor
import io
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from webapp.captcha import Captchas, CaptchaLimit
from .test_website import site
from .samples import PASSWORD


def challenge(app, client, purpose='login'):
    app.state.captchas._new_code = lambda: '6 + 2'
    response = client.get('/api/auth/captcha', params={'purpose':purpose})
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {'id','image','expires_in'}
    assert response.headers['cache-control'] == 'no-store'
    assert 'HttpOnly' in response.headers['set-cookie']
    image = Image.open(io.BytesIO(base64.b64decode(data['image'].split(',')[1])))
    assert image.format == 'PNG' and image.size == (240,104)
    return {'captcha_id':data['id'], 'captcha_code':'8'}


@pytest.mark.parametrize('expression,answer', [('1 + 1','2'), ('6 + 2','8'), ('9 + 9','18')])
def test_arithmetic_requires_result_instead_of_operands_or_letters(expression, answer):
    service = Captchas()
    service._new_code = lambda: expression
    for wrong in (expression, expression.split(' + ')[0], 'AB', '99'):
        identity = service.issue('browser','ip','login')['id']
        with pytest.raises(ValueError, match='验证码不正确'):
            service.verify('browser',identity,wrong,'login')
    identity = service.issue('browser','ip','login')['id']
    service.verify('browser',identity,answer,'login')


def test_generated_challenges_only_use_single_digit_addition():
    service = Captchas()
    for _ in range(50):
        left, right = service._new_code().split(' + ')
        assert len(left) == len(right) == 1
        assert 1 <= int(left) <= 9 and 1 <= int(right) <= 9


def test_login_requires_one_time_challenge_bound_to_browser(site):
    app, client = site
    body = {'password':PASSWORD}
    assert client.post('/api/login',json=body).status_code == 400
    proof = challenge(app, client)
    other = TestClient(app)
    assert other.post('/api/login',json={**body,**proof}).status_code == 400
    # A different browser cannot consume this browser's challenge.
    response = client.post('/api/login',json={**body,**proof})
    assert response.status_code == 200
    assert client.post('/api/login',json={**body,**proof}).status_code == 400


def test_wrong_expired_refreshed_and_cross_form_challenges_are_rejected(site):
    app, client = site
    body = {'password':PASSWORD}
    proof = challenge(app, client)
    assert client.post('/api/login',json={**body,**proof,'captcha_code':'7'}).status_code == 400
    assert client.post('/api/login',json={**body,**proof}).status_code == 400
    old = challenge(app, client)
    fresh = challenge(app, client)
    assert old['captcha_id'] != fresh['captcha_id']
    assert client.post('/api/login',json={**body,**old}).status_code == 400
    app.state.captchas._items[fresh['captcha_id']] = (time.monotonic()-1,*app.state.captchas._items[fresh['captcha_id']][1:])
    assert client.post('/api/login',json={**body,**fresh}).status_code == 400
    proof = challenge(app, client,'register')
    assert client.post('/api/login',json={**body,**proof}).status_code == 400


def test_public_registration_also_requires_challenge_and_does_not_grant_vip(site):
    app, client = site
    body = {'username':'captcha_usr','password':PASSWORD,'confirm_password':PASSWORD}
    assert client.post('/api/register',json=body).status_code == 400
    proof = challenge(app,client,'register')
    response = client.post('/api/register',json={**body,**proof})
    assert response.status_code == 200, response.text
    assert response.json()['user']['role'] == 'user'
    assert response.json()['user']['is_vip'] is False
    assert client.get('/combination/omission.html').status_code == 403


def test_challenge_is_consumed_before_wrong_password_and_rate_limits_persist(site):
    app, client = site
    for _ in range(10):
        proof = challenge(app, client)
        assert client.post('/api/login',json={'password':'wrong',**proof}).status_code == 401
    proof = challenge(app,client)
    assert client.post('/api/login',json={'password':PASSWORD,**proof}).status_code == 429


def test_image_endpoint_rate_and_memory_bounds(site):
    app, client = site
    for _ in range(30):
        assert client.get('/api/auth/captcha').status_code == 200
    assert client.get('/api/auth/captcha').status_code == 429
    service = Captchas()
    service.capacity = 3
    for index in range(8):
        service.issue(str(index),str(index),'login')
    assert len(service._items) == len(service._rates) == 3


def test_simultaneous_replay_only_verifies_once():
    service = Captchas()
    service._new_code = lambda:'6 + 2'
    identity = service.issue('browser','ip','login')['id']
    def verify(_):
        try:
            service.verify('browser',identity,'8','login')
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(verify,range(8))) == 1
