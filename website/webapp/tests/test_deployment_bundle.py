"""The source release must run without importing modules from the checkout."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile
import pytest

from webapp.deploy.build_bundle import build


def test_extracted_bundle_is_complete_and_runs_in_isolation(tmp_path):
    archive = tmp_path/'release.zip'
    build(archive)
    sealed_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        build(archive)
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == sealed_hash
    destination = tmp_path/'unpacked'
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        assert 'webapp/time_utils.py' in names
        assert 'app/simflight/core.py' not in names
        assert 'app/simflight/modes.py' in names
        assert 'app/simflight/api_protocol.py' not in names
        assert 'app/simflight/telegram.py' not in names
        assert not any(set(Path(name).parts) & {'tests', '__pycache__', 'previews'} for name in names)
        assert not any(Path(name).suffix in {'.sqlite3', '.db', '.log', '.pyc'} for name in names)
        bundle.extractall(destination)
    manifest = json.loads((destination/'webapp/source-manifest.json').read_text())
    for name, digest in manifest.items():
        assert hashlib.sha256((destination/name).read_bytes()).hexdigest() == digest
    script = '''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from fastapi.testclient import TestClient
from webapp.server import create_app
from webapp.vault import MemoryVault
from app.simflight.modes import PAN
app=create_app(Path(sys.argv[2]),vault=MemoryVault(),background=False)
app.state.store.set_password('Bundle-Test-2026!')
with TestClient(app) as client:
    assert client.get('/').status_code==200
    app.state.captchas._new_code=lambda:'6 + 2'
    challenge=client.get('/api/auth/captcha').json()
    assert client.post('/api/login',json={'password':'Bundle-Test-2026!',
        'captcha_id':challenge['id'],'captcha_code':'8'}).status_code==200
    assert client.get('/api/watches').status_code==404
    assert client.get('/api/tasks').status_code==404
    assert client.get('/api/backtest/local-d1').status_code==404
    assert client.get('/combination/batch-simulation.html').status_code==404
    assert client.get('/static/free-prediction.js').status_code==404
    assert client.get('/static/telegram.js').status_code==404
    assert client.get('/mini-app/').status_code==404
    assert client.get('/selected/',follow_redirects=False).headers['location']=='/'
    assert client.get('/static/wuyou28-icon.png').status_code==200
    for name in ('desktop.js','desktop.css','core.js','account.js'):
        assert client.get('/web/'+name).status_code==200
root=Path(sys.argv[1]).resolve()
assert not any(name.startswith(('telethon','app.simflight.telegram','app.simflight.api_protocol','app.simflight.core')) for name in sys.modules)
for name,module in list(sys.modules.items()):
    if name.split('.')[0] in {'app','webapp','strategy_lab'} and getattr(module,'__file__',None):
        assert Path(module.__file__).resolve().is_relative_to(root), name
print('isolated bundle startup and retired-surface checks passed')
'''
    env = {key: value for key, value in os.environ.items()
           if key not in {'PYTHONPATH', 'WUYOU28_WEB_ORIGIN', 'WUYOU28_WEB_HOME', 'WUYOU28_API_KEY'}}
    result = subprocess.run([sys.executable, '-I', '-c', script, str(destination), str(tmp_path/'data')],
                            cwd=destination, env=env, capture_output=True, text=True, timeout=40)
    assert result.returncode == 0, result.stdout+result.stderr
    assert 'isolated bundle startup and retired-surface checks passed' in result.stdout
