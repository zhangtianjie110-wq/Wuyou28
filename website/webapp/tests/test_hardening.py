"""Server review, first batch: login lockout per address, cached public
history, quieter /healthz, longer passwords and a harder image challenge."""
from array import array
from base64 import b64decode
import io

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from webapp import limits
from webapp.captcha import Captchas
from webapp.public_history import TOTALS, snapshot
from webapp.server import create_app
from webapp.store import WebStore
from webapp.tests.samples import KEY, PASSWORD, SampleClient
from webapp.vault import MemoryVault


@pytest.fixture
def site(tmp_path):
    app = create_app(tmp_path/'site', vault=MemoryVault(KEY), client_factory=SampleClient, background=False,
                     legacy_history=tmp_path/'legacy.db', account_vault_factory=lambda root, identity: MemoryVault())
    app.state.store.set_password(PASSWORD)
    with TestClient(app) as client:
        yield app, client


def test_failed_logins_only_hold_back_the_failing_address(tmp_path):
    from webapp.login_guard import admit_login
    store = WebStore(tmp_path/'store')
    # Many strangers, each below their own limit, used to trip a site-wide cap of 100.
    for stranger in range(30):
        for _ in range(9):
            assert admit_login(store, f'203.0.113.{stranger}')
    assert admit_login(store, '198.51.100.7')  # the owner can still sign in
    for _ in range(9):
        admit_login(store, '203.0.113.250')
    admit_login(store, '203.0.113.250')
    assert not admit_login(store, '203.0.113.250')  # the 11th try from one address is refused


class History:
    def __init__(self, values, times):
        self.values, self.times = array('H', values), array('I', times)


def expected(values):
    return bytes(TOTALS[v] for v in values)


def test_public_history_cache_matches_a_fresh_encoding_as_draws_arrive():
    values = [(i * 37) % 1000 for i in range(5000)]
    source = History(values, [1_700_000_000 + 210 * i for i in range(5000)])
    first = snapshot(source, 0, None, None)
    assert b64decode(first['sums']) == expected(values)
    assert snapshot(source, 0, None, None)['sums'] is first['sums']  # served from cache
    assert b64decode(snapshot(source, 4990, None, None)['sums']) == expected(values[4990:])
    for value in (123, 456, 789):
        source.values.append(value)
        source.times.append(source.times[-1] + 210)
    grown = snapshot(source, 0, None, None)
    assert grown['last'] == 5003 and b64decode(grown['sums']) == expected(list(source.values))
    assert b64decode(snapshot(source, 4000, None, None)['sums']) == expected(list(source.values)[4000:])
    audit = snapshot(source, 5000, None, None, audit=100)['audit']
    assert audit['start'] == 100 and audit['end'] == 5000


def test_public_history_cache_rebuilds_when_history_is_replaced():
    source = History([111] * 50, list(range(50)))
    snapshot(source, 0, None, None)
    source.values = array('H', [999] * 40)
    source.times = array('I', range(40))
    assert b64decode(snapshot(source, 0, None, None)['sums']) == bytes([27] * 40)


def test_public_health_hides_process_details(site):
    app, client = site
    assert client.get('/healthz').json() == {'ok': True, 'app': 'wuyou28-web'}
    proxied = client.get('/healthz', headers={'x-forwarded-for': '203.0.113.5'}).json()
    assert set(proxied) == {'ok', 'app'}


def test_passwords_up_to_64_characters():
    assert limits.password('x' * 64) == 'x' * 64
    with pytest.raises(ValueError):
        limits.password('x' * 65)


def test_image_challenge_is_noisy_and_random():
    captchas = Captchas()
    issued = captchas.issue('browser-1', '203.0.113.9', 'login')
    image = Image.open(io.BytesIO(b64decode(issued['image'].split(',', 1)[1]))).convert('L')
    assert image.size == (240, 104)
    # Speckles and crossing curves: many mid-grey pixels, not just ink on white.
    grey = sum(1 for p in image.tobytes() if 60 < p < 230)
    assert grey > 150
    first = Captchas._image('3 + 4')
    assert first != Captchas._image('3 + 4')  # random layout each time
