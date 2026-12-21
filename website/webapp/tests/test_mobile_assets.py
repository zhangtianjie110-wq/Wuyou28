"""Current PWA retirement contract, replacing two pre-retirement tests."""
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webapp.assets import VersionedStaticFiles

def test_retired_mobile_package_contains_only_current_retirement_files():
    mobile=Path(__file__).parents[1]/'static/mobile-monitor-app'
    assert {p.name for p in mobile.iterdir() if p.is_file()}=={'index.html','login.html','sw.js'}
    worker=(mobile/'sw.js').read_text(encoding='utf-8')
    assert 'self.registration.unregister()' in worker
    assert "name.startsWith('w28-monitor-')" in worker
    assert "addEventListener('fetch'" not in worker
    for name in ('index.html','login.html'):
        text=(mobile/name).read_text(encoding='utf-8')
        assert 'href="/"' in text and 'localStorage.clear' not in text

def test_stale_mobile_files_stay_closed_even_when_left_on_disk(tmp_path):
    static=tmp_path/'static';phone=static/'mobile-monitor-app';phone.mkdir(parents=True)
    (static/'index.html').write_text('desktop',encoding='utf-8');(static/'app.js').write_text('desktop script',encoding='utf-8')
    names=['index.html','login.html','sw.js','live.js','old-preview.html','old-manager.js','assets.json','offline.html']
    for name in names:(phone/name).write_text(name,encoding='utf-8')
    app=FastAPI();app.mount('/static',VersionedStaticFiles(static))
    with TestClient(app) as client:
        for name in names:
            response=client.get('/static/mobile-monitor-app/'+name)
            assert response.status_code==(200 if name in ('index.html','login.html','sw.js') else 404)
            if response.status_code==200:assert response.headers['cache-control']=='no-store'
        assert client.get('/static/app.js').text=='desktop script'
        assert (phone/'old-manager.js').read_text(encoding='utf-8')=='old-manager.js'
