"""R100/R102: the new front end is the main site at / with versioned, cacheable assets under /web/."""
import importlib.util
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from webapp.server import create_app
from webapp.tests.samples import KEY, SampleClient
from webapp.vault import MemoryVault

WEB = Path(__file__).parents[1] / 'web'


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / 'site', vault=MemoryVault(KEY), client_factory=SampleClient, background=False,
                     legacy_history=tmp_path / 'legacy.db', account_vault_factory=lambda root, identity: MemoryVault())
    with TestClient(app) as c:
        yield c


def test_web_index_versions_every_asset(client):
    # R102: the new front end is the main site; /web/ only redirects there.
    for path in ('/web', '/web/'):
        assert client.get(path, follow_redirects=False).headers['location'] == '/'
    r = client.get('/')
    assert r.status_code == 200 and r.headers['cache-control'] == 'no-cache'
    for name in ('desktop.css', 'conditions.js', 'core.js', 'base.js', 'home.js', 'account.js', 'app.js'):
        assert re.search('/web/' + re.escape(name) + r'\?v=[0-9a-f]{20}"', r.text), name
    assert 'mobile' not in r.text and 'loader.js' not in r.text
    # Pages render with inline style attributes; scripts stay same-origin only.
    csp = r.headers['content-security-policy']
    assert "style-src 'self' 'unsafe-inline'" in csp and "script-src 'self';" in csp
    assert "'unsafe-inline'" not in client.get('/api/session').headers['content-security-policy']


def test_old_site_pages_are_retired(client):
    for path in ('/mini-app/', '/api/miniapp/config', '/api/account/miniapp', '/vip/checkout/abc', '/api/vip/orders/current'):
        assert client.get(path).status_code == 404, path
    for path in ('/static/index.html', '/static/app.js', '/static/site.css'):
        assert client.get(path).status_code == 404, path
    icon = client.get('/static/wuyou28-icon.png')
    assert icon.status_code == 200 and icon.headers['content-type'] == 'image/png'
    assert 'W28Account' in client.get('/web/account.js').text


def test_web_assets_cache_and_compress(client):
    index = client.get('/').text
    url = re.search(r'core\.js\?v=[0-9a-f]{20}', index)[0]
    r = client.get('/web/' + url, headers={'accept-encoding': 'gzip'})
    assert r.status_code == 200 and r.headers['content-encoding'] == 'gzip'
    assert r.headers['cache-control'] == 'public, max-age=31536000, immutable'
    assert r.headers['content-type'].startswith('text/javascript') and 'const W28' in r.text
    assert client.get('/web/core.js?v=stale').headers['cache-control'] == 'no-cache'
    again = client.get('/web/core.js', headers={'if-none-match': r.headers['etag']})
    assert again.status_code == 304
    css = client.get(re.search(r'/web/desktop\.css\?v=[0-9a-f]{20}', index)[0]).text
    font = client.get(re.search(r'/web/noto-ui-400\.woff2\?v=[0-9a-f]{20}', css)[0])
    assert font.headers['cache-control'] == 'public, max-age=31536000, immutable'
    assert font.status_code == 200 and font.headers['content-type'] == 'font/woff2'
    avatar = client.get('/web/avatar.jpg')
    assert avatar.status_code == 200 and avatar.headers['content-type'] == 'image/jpeg'


@pytest.mark.parametrize('path', ['/web/index.html', '/web/missing.js', '/web/..%2Fserver.py', '/web/.hidden', '/web/web_client.py'])
def test_web_rejects_unknown_files(client, path):
    assert client.get(path).status_code == 404


def test_every_page_script_is_loaded_and_every_file_is_used():
    index = (WEB / 'index.html').read_text(encoding='utf-8')
    scripts = re.findall(r'<script src="([\w.-]+)"', index)
    assert sorted(scripts) == sorted(p.name for p in WEB.glob('*.js'))
    css = (WEB / 'desktop.css').read_text(encoding='utf-8')
    assert {p.name for p in WEB.glob('*.woff2')} | {'avatar.jpg'} == set(re.findall(r'url\(([\w.-]+)\)', css))


def test_chinese_fonts_cover_every_character_the_site_shows():
    ttlib = pytest.importorskip('fontTools.ttLib')
    tool = Path(__file__).parents[2] / 'release/tools/subset_fonts.py'
    if not tool.exists():
        pytest.skip('release tools are not part of the installed site')
    spec = importlib.util.spec_from_file_location('subset_fonts', tool)
    subset_fonts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(subset_fonts)
    wanted = {ord(c) for c in subset_fonts.characters()}
    for weight in (400, 500, 700, 800):
        full = next(subset_fonts.FULL.glob(f'*-{weight}-normal.woff2'))
        with ttlib.TTFont(full) as complete, ttlib.TTFont(WEB / f'noto-ui-{weight}.woff2') as served:
            missing = (wanted & set(complete.getBestCmap())) - set(served.getBestCmap())
        assert not missing, 'run release/tools/subset_fonts.py: ' + ''.join(map(chr, missing))
