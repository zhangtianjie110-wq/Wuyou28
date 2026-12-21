"""Online assets and an idle-only backend fence; no automatic run resume."""
import asyncio
import hashlib
import json
import time

import pytest
from starlette.testclient import TestClient
from fastapi import FastAPI

from webapp.assets import VersionedStaticFiles
from webapp.update_guard import FENCE,updating


def test_online_asset_commit_refreshes_home_versions_without_recreating_app(tmp_path):
    assets=tmp_path/'static';assets.mkdir()
    (assets/'index.html').write_text('<html><script src="/static/app.js"></script></html>')
    js=assets/'app.js';js.write_text('old')
    manifest=tmp_path/'source-manifest.json';manifest.write_text('{}')
    static=VersionedStaticFiles(assets)
    app=FastAPI()
    app.get('/')(static.home);app.mount('/static',static)
    digest=lambda value:hashlib.sha256(value.encode()).hexdigest()[:20]
    with TestClient(app) as client:
        assert digest('old') in client.get('/').text
        assert 'immutable' in client.get('/static/app.js?v='+digest('old')).headers.get('cache-control','')
        js.write_text('new')
        # Before the manifest commit, never cache new bytes under the old hash.
        assert 'immutable' not in client.get('/static/app.js?v='+digest('old')).headers.get('cache-control','')
        manifest.write_text('{"committed":true}')
        assert digest('new') in client.get('/').text
        assert 'immutable' in client.get('/static/app.js?v='+digest('new')).headers.get('cache-control','')




def test_expired_deployment_fence_does_not_require_user_to_restart_tasks(tmp_path):
    (tmp_path/FENCE).write_text(json.dumps({'expires_at':time.time()-1}))
    assert not updating(tmp_path)
