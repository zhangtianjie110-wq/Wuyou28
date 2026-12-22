"""Complete real challenge verification in existing account/business tests."""
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
import pytest

from webapp.captcha import Captchas


@pytest.fixture(autouse=True)
def public_registration_for_older_tests(monkeypatch):
    # R100 closes public sign-up by default; earlier account tests register
    # freely, so they run with it opened. test_web_sync.py covers the default.
    monkeypatch.setenv('WUYOU28_PUBLIC_REGISTRATION', '1')


@pytest.fixture(autouse=True)
def isolated_history_archive(monkeypatch, tmp_path):
    # Never let a machine/registry archive or repository data affect isolated tests.
    # Archive-specific fixtures/tests may explicitly replace this path afterwards.
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB', str(tmp_path / 'unconfigured-archive.sqlite3'))
    monkeypatch.setenv('WUYOU28_HISTORY_FALLBACK', 'off')


@pytest.fixture(autouse=True)
def auth_challenges(monkeypatch, request):
    if request.module.__name__.endswith('test_captcha'):
        return
    monkeypatch.setattr(Captchas, '_new_code', lambda self: '6 + 2')
    original = TestClient.request

    def authenticated_request(self, method, url, **kwargs):
        path = urlsplit(str(url)).path
        body = kwargs.get('json')
        if method.upper() == 'POST' and path in ('/api/login','/api/register') and isinstance(body, dict) and 'captcha_id' not in body:
            purpose = path.rsplit('/',1)[-1]
            challenge = original(self, 'GET', '/api/auth/captcha', params={'purpose':purpose})
            assert challenge.status_code == 200, challenge.text
            kwargs['json'] = {**body, 'captcha_id':challenge.json()['id'], 'captcha_code':'8'}
        return original(self, method, url, **kwargs)

    monkeypatch.setattr(TestClient, 'request', authenticated_request)
