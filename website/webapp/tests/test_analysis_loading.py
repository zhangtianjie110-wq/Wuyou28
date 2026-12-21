"""Protected-page transfer, cache invalidation and dependency-order contracts."""
import gzip
import hashlib
from pathlib import Path
import re
import shutil

from starlette.requests import Request

from webapp import combinations
from .test_combination_pages import site, login


def request(encoding='identity', **headers):
    return Request(dict(type='http', method='GET', path='/', query_string=b'',
                        headers=[(k.lower().encode(), v.encode()) for k, v in
                                 {'accept-encoding': encoding, **headers}.items()]))


def test_analysis_bundle_preserves_dependencies_cascade_and_compression():
    assets = combinations.bundles()
    script = assets['condition-analysis.js'][0].decode()
    assert assets['condition-analysis.js'][0].startswith((combinations.STATIC/'performance.js').read_bytes())
    assert assets['condition-analysis.js'][0].endswith((combinations.STATIC/'stability.js').read_bytes())
    assert 'let conditions=[]' in script and 'globalThis.ConditionAnalysis' not in script
    assert (combinations.ASSETS/'condition-analysis-core.js').read_bytes() not in assets['condition-analysis.js'][0]
    html = assets['condition-analysis.html'][0].decode()
    assert html.index('src="roll-rules.js?') < html.index('src="combination-ids.js?') < html.index('src="condition-analysis.js?')
    assert (combinations.ASSETS/'roll-rules.js').read_bytes() not in assets['condition-analysis.js'][0]
    css = assets['condition-analysis.css'][0].decode().replace('\r\n', '\n')
    assert '@import' not in css
    # Compare the full unmodified source sections, except versioned URLs.
    for name in ('condition-analysis.css', 'embedded.css'):
        original = (combinations.ASSETS / name).read_text(encoding='utf-8')
        if name == 'embedded.css':
            original = re.sub(r"@import url\('[^']*'\);", '', original).strip()
        assert original in css
    for name in ('condition-analysis.js', 'condition-analysis.css', 'condition-analysis.html'):
        plain = combinations.response(name, Path('.'), request=request())
        zipped = combinations.response(name, Path('.'), request=request('gzip'))
        assert gzip.decompress(zipped.body) == plain.body
        assert len(zipped.body) < len(plain.body) * .5
        assert zipped.headers['vary'] == 'Accept-Encoding'
        assert zipped.headers['etag'].startswith('W/')
        assert combinations.response(name, Path('.'), request=request('gzip;q=0')).body == plain.body
        cached = combinations.response(name, Path('.'), request=request('gzip', **{'if-none-match': zipped.headers['etag']}))
        assert cached.status_code == 304 and not cached.body
        assert cached.headers['vary'] == 'Accept-Encoding'


def test_condition_analysis_has_no_all_prefix_selector_or_matching_list():
    script = (combinations.ASSETS / 'condition-analysis.js').read_text(encoding='utf-8')
    html = (combinations.ASSETS / 'condition-analysis.html').read_text(encoding='utf-8')
    css = (combinations.ASSETS / 'condition-analysis.css').read_text(encoding='utf-8')
    assert "new Option('全部','*')" not in script
    assert 'showMatchingConditions' not in script
    assert 'condition-list' not in script + html + css
    assert "event.preventDefault();selectAnalysis();" in script
    # The unrelated history-window option remains available.
    assert '<option value="0">全部</option>' in html


def test_shared_script_urls_match_shell_cache_and_remain_protected(site):
    app, client = site
    login(client)
    shell = client.get('/').text
    analysis = client.get('/combination/condition-analysis.html?embed=1').text
    bundle = client.get(re.search(r'/static/site\.js\?v=[a-f0-9]{20}', shell)[0]).content
    protected = combinations.bundles()['condition-analysis.js'][0]
    for name in ('performance.js', 'selects.js', 'mobile-init.js', 'mobile-layout.js', 'stability.js'):
        pattern = r'/static/' + re.escape(name) + r'\?v=[a-f0-9]{20}'
        if name == 'mobile-init.js':
            url = re.search(pattern, analysis)[0]
            assert re.search(pattern, shell)[0] == url
            assert 'immutable' in client.get(url).headers['cache-control']
        else:
            original=(combinations.STATIC/name).read_bytes()
            assert original in bundle and original in protected
            assert not re.search(pattern, analysis)
    assert len(re.findall(r'<link rel="stylesheet"', analysis)) == 1
    assert len(re.findall(r'<script ', analysis)) == 5
    url = '/combination/condition-analysis.js?v=' + combinations.bundles()['condition-analysis.js'][1]
    assert client.get(url).status_code == 200
    # The version URL is a cache hint, never permission to fetch privately.
    client.cookies.clear()
    app.state.store.put('local_auto_login', False)
    assert client.get(url).status_code == 401


def test_dependency_change_invalidates_bundle_document_and_shared_url(tmp_path, monkeypatch):
    assets = tmp_path / 'combination_assets'
    static = tmp_path / 'static'
    shutil.copytree(combinations.ASSETS, assets)
    static.mkdir()
    for name in ('selects.css', 'beach-materials.css', *combinations.ANALYSIS_STYLES, *combinations.ANALYSIS_SHARED, *combinations.SHARED_SCRIPTS):
        shutil.copyfile(combinations.STATIC / name, static / name)
    monkeypatch.setattr(combinations, 'ASSETS', assets)
    monkeypatch.setattr(combinations, 'STATIC', static)
    before = combinations.bundles()
    (assets / 'roll-rules.js').write_text((assets / 'roll-rules.js').read_text(encoding='utf-8') + '\n// different rules revision\n', encoding='utf-8')
    rules = combinations.bundles()
    assert rules['condition-analysis.js'][1] == before['condition-analysis.js'][1]
    assert rules['roll-rules.js'][1] != before['roll-rules.js'][1]
    assert rules['condition-analysis.html'][1] != before['condition-analysis.html'][1]
    (static / 'selects.css').write_text('/* new shared control styles */', encoding='utf-8')
    styles = combinations.bundles()
    assert styles['condition-analysis.css'][1] != rules['condition-analysis.css'][1]
    assert styles['condition-analysis.html'][1] != rules['condition-analysis.html'][1]
    (static / 'beach-materials.css').write_text('body{--beach-paper:#fff}', encoding='utf-8')
    materials = combinations.bundles()
    assert materials['condition-analysis.css'][1] != styles['condition-analysis.css'][1]
    assert materials['condition-analysis.html'][1] != styles['condition-analysis.html'][1]
    (static / 'performance.js').write_text('/* new shared script */', encoding='utf-8')
    final = combinations.bundles()
    assert (static/'performance.js').read_bytes() in final['condition-analysis.js'][0]
    assert final['condition-analysis.js'][1] != styles['condition-analysis.js'][1]
    assert final['condition-analysis.html'][1] != styles['condition-analysis.html'][1]


def test_center_bundle_preserves_dependencies_and_cascade():
    assets=combinations.bundles()
    script=assets['auto-simulation.js'][0]
    previous=-1
    for name in combinations.CENTER_SCRIPTS:
        original=(combinations.ASSETS/name).read_bytes()
        position=script.index(original)
        assert position>previous
        previous=position
    css=assets['auto-simulation.css'][0].decode().replace('\r\n','\n')
    assert '@import' not in css
    own=(combinations.ASSETS/'auto-simulation.css').read_text(encoding='utf-8')
    from webapp.stylesheets import read_stylesheet
    foundation=read_stylesheet(combinations.ASSETS/'embedded.css',combinations.STATIC).replace('\r\n','\n')
    assert css.startswith(foundation+'\n'+own)
    html=assets['auto-simulation.html'][0].decode()
    assert 'src="roll-rules.js?' in html and 'src="combination-favorites.js' not in html
    assert 'href="embedded.css' not in html


def test_installed_assets_follow_manifest_commit_without_scanning_files(tmp_path, monkeypatch):
    assets=tmp_path/'combination_assets';static=tmp_path/'static'
    shutil.copytree(combinations.ASSETS,assets);shutil.copytree(combinations.STATIC,static)
    monkeypatch.setattr(combinations,'ASSETS',assets);monkeypatch.setattr(combinations,'STATIC',static)
    manifest=tmp_path/'source-manifest.json';manifest.write_text('{}')
    before=combinations.bundles()
    # Installed immutable assets change only when the release marker commits.
    path=assets/'roll-rules.js';path.write_bytes(path.read_bytes()+b'\n// revision two\n')
    original=Path.stat
    calls=[]
    def checked(path,*args,**kw):
        calls.append(path)
        return original(path,*args,**kw)
    monkeypatch.setattr(Path,'stat',checked)
    assert combinations.bundles() is before
    assert calls==[manifest]
    manifest.write_text('{"commit":2}')
    after=combinations.bundles()
    for name in ('roll-rules.js','condition-analysis.html','auto-simulation.html'):
        assert after[name][1]!=before[name][1]
    for name in ('condition-analysis.js','auto-simulation.js'):
        assert after[name][1]==before[name][1]


def test_protected_compression_is_reused_for_repeated_requests(monkeypatch):
    combinations.compressed_asset.cache_clear()
    original=gzip.compress;calls=[]
    def compress(raw,**kwargs):
        calls.append(len(raw))
        return original(raw,**kwargs)
    monkeypatch.setattr(combinations.gzip,'compress',compress)
    responses=[combinations.response('condition-analysis.js',None,request=request('gzip')) for _ in range(3)]
    assert len(calls)==1
    assert all(r.body==responses[0].body and r.headers['content-encoding']=='gzip' for r in responses)
    assert gzip.decompress(responses[0].body)==combinations.bundles()['condition-analysis.js'][0]
