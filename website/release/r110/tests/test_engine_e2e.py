"""Real processes: R108 or R109 -> R110 idle engine upgrade, data untouched, then rollback to base."""
import importlib.util, json, os, sys
from pathlib import Path

import httpx
import pytest

from webapp.independent_control import verify_source, website_pointer
from webapp.store import WebStore
from webapp.tests.test_independent_deployment import free_port, supervisor
from webapp.tests.test_independent_simulation import until
from webapp.tests.test_web_simulation import draw
from webapp.tests.test_website import PASSWORD

R95 = Path(os.environ['BASE_PACKAGE']); R96 = Path(os.environ['NEW_PACKAGE'])
spec = importlib.util.spec_from_file_location('new_engine', R96 / 'engine_release.py')
tool = importlib.util.module_from_spec(spec); spec.loader.exec_module(tool)


def dump(private):
    with private.connect() as db:
        return [tuple(r) for r in db.execute("SELECT * FROM web_task_orders ORDER BY run_id")], \
               [tuple(r) for r in db.execute("SELECT * FROM draws ORDER BY nbr")]


def test_upgrade_and_back(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, 'upstream_preflight', lambda: None)  # no internet in the sandbox
    # conftest opens sign-up for the old unit tests; the real server has it closed.
    monkeypatch.delenv('WUYOU28_PUBLIC_REGISTRATION', raising=False)
    install = tmp_path / 'i'; install.mkdir()
    data = tmp_path / 'd'; store = WebStore(data); store.set_password(PASSWORD)
    member = WebStore(data / 'users/2')
    draw(store, 100)
    with member.connect() as db:
        db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
            amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance)
            VALUES(999,'legacy','1',0,'real','old',100,'[]','PAN','','',99,'unresolved','UNKNOWN','AWAITING')''')
    original = [dump(s) for s in (store, member)]
    token, _ = store.create_session(1, True)
    old = json.loads((R95 / 'release.json').read_bytes())
    assert verify_source(R95 / 'payload', old['source_manifest'])[0] == old['additions']
    monkeypatch.setattr(tool.online, 'HERE', R95)
    port = free_port()
    tool.online.provision(install, data, Path(os.environ.get('E2E_PYTHON', sys.executable)), old, web_port=port, worker_port=free_port())
    backup = install / 'release-backups/web-r110-test'
    with supervisor(install) as old_process:
        tool.online.verify_web(install, website_pointer(install), timeout=60)
        assert not tool.installed(install, tool.package())
        tool.prepare(install, tool.package(), backup, 0)
        until(lambda: old_process.poll() is not None)
    monkeypatch.setattr(tool.online, 'HERE', R96)
    tool.activate_stopped(install, tool.package(), backup)
    assert [dump(s) for s in (store, member)] == original
    with supervisor(install) as updated:
        assert not tool.installed(install, tool.package())       # not until the update is verified
        tool.finish(install, tool.package(), backup)
        # Running the package a second time only reports that it is installed.
        monkeypatch.setattr(sys, 'argv', ['engine_release.py', 'installed', '--root', str(install)])
        with pytest.raises(SystemExit) as stop: tool.main()
        assert stop.value.code == tool.INSTALLED == 10 and not (data / tool.FENCE).exists()
        assert tool.online.worker_identity(install)[2]['source_manifest'] == tool.package()['source_manifest']
        with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=15) as client:
            health = client.get('/healthz').json()
            assert health['source_manifest'] == tool.package()['source_manifest']
            assert client.get('/').status_code == 200
            # R99: the iOS app sign-in and favorites routes are live.
            assert client.post('/api/app/login', json={'username': 'nobody1', 'password': 'wrongpass123'}).status_code == 401
            assert client.get('/api/app/favorites').status_code == 401
            # R102: the new web is the main site; /web/ leads to it; old pages, mini app and checkout are gone.
            assert 'app.js' in client.get('/').text
            assert client.get('/web/avatar.jpg').headers['content-type'] == 'image/jpeg'
            assert client.get('/web/').headers['location'] == '/'
            for gone in ('/mini-app/', '/api/miniapp/config', '/api/overview', '/api/trends', '/api/vip/orders/current', '/static/site.js'):
                assert client.get(gone).status_code == 404, gone
            assert client.post('/api/admin/users/2/vip', json={'days': 30}).status_code == 401
            assert client.get('/api/app/condition-filter').status_code == 401
            assert client.get('/api/app/messages').status_code == 401
            # A sign-in from before the update stays valid and is extended; its messages are readable.
            mine = {'cookie': 'wuyou28_session=' + token}
            assert 'Max-Age=2592000' in client.get('/api/session', headers=mine).headers['set-cookie']
            assert client.get('/api/app/messages', headers=mine).status_code in (200, 503)
            assert client.get('/api/public/draw-times', params={'issues': '1,2'}).status_code in (200, 503)
            assert client.post('/api/register', json={'username': 'newuser1', 'password': 'secret1234567',
                'confirm_password': 'secret1234567', 'invitation': '', 'captcha_id': 'x', 'captcha_code': '1'}).status_code == 403
            assert set(client.get('/healthz', headers={'x-forwarded-for': '203.0.113.5'}).json()) == {'ok', 'app'}
        assert tool.draw_report(install) == 0
        member.put('after-update', 'preserve live write')
        tool.rollback_prepare(install, tool.package(), backup, 0)
        until(lambda: updated.poll() is not None)
    tool.activate_stopped(install, tool.package(), backup, rollback=True)
    assert website_pointer(install)['manifest'] == old['source_manifest']
    with supervisor(install):
        tool.finish(install, tool.package(), backup)
        assert tool.online.worker_identity(install)[2]['source_manifest'] == old['source_manifest']
        assert not tool.activity(data)
        assert store.session(token)['expires'] > __import__('time').time() + 29 * 86400     # still signed in after going back
        assert httpx.get(f'http://127.0.0.1:{port}/api/session', headers={'cookie': 'wuyou28_session=' + token}, trust_env=False).status_code == 200
    assert member.get('after-update') == 'preserve live write'
    assert [dump(s) for s in (store, member)] == original
    assert json.loads((backup / 'switch.json').read_text())['state'] == 'rolled-back'


def test_engine_still_starting(monkeypatch, tmp_path):
    """The engine starts later than the website: checks wait for it, and a stop is asked for again."""
    monkeypatch.setattr(tool.time, 'sleep', lambda s: None)
    answers = iter([RuntimeError('starting'), RuntimeError('starting'), ('config', 'files', 'identity')])
    def identity(root):
        value = next(answers)
        if isinstance(value, Exception): raise value
        return value
    monkeypatch.setattr(tool.online, 'worker_identity', identity)
    assert tool.started_worker(tmp_path) == ('config', 'files', 'identity')
    asked = []
    class Engine:
        def __init__(self, *a): pass
        def _request(self, *a):
            asked.append(a)
            if len(asked) < 3: raise RuntimeError('starting')
    from contextlib import nullcontext
    def lock(root):
        if len(asked) < 3: raise OSError('still running')
        return nullcontext()
    for name, value in dict(RemoteSimulation=Engine, load_config=lambda d: None, activity=lambda d: [], idle_lock=lock).items():
        monkeypatch.setattr(tool, name, value)
    tool.stop_all(tmp_path, tmp_path)
    assert len(asked) == 3
