"""Real Windows processes: active run survives successful and failed web switches."""
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

import httpx
import pytest

from webapp.deploy.build_bundle import source_paths
from webapp.assets import VersionedStaticFiles
from webapp.independent_control import atomic, contract, sha, verify_source, website_pointer
from webapp.store import WebStore
from webapp.tests.test_independent_simulation import until
from webapp.tests.test_web_simulation import draw, KEY
from webapp.tests.test_website import PASSWORD

SOURCE=Path(__file__).resolve().parents[2]
REPO=SOURCE.parent
TOOL=REPO/'maintenance/website-independent-simulation-20261205-r52/online_release.py'
spec=importlib.util.spec_from_file_location('online_release',TOOL)
tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


def payload(folder):
    files={p.relative_to(SOURCE).as_posix():p.read_bytes() for p in source_paths(SOURCE)}
    manifest={n:sha(b) for n,b in files.items()}
    for name,value in files.items():
        target=folder/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(value)
    atomic(folder/'webapp/source-manifest.json',manifest)
    return manifest


def package(folder):
    files,identity=verify_source(folder)
    return dict(additions=files,source_manifest=identity,execution_contract=contract(files),
        online_protocol=1,http_assets={'/static/site.css':sha(VersionedStaticFiles(folder/'webapp/static').site_css)})


@contextmanager
def supervisor(root):
    # Explicit test injection only: production CLI has no disable-vault/polling
    # switch. Every child here uses MemoryVault, so no personal key is read.
    script='''import sys
from pathlib import Path
import webapp.independent_supervisor as module
original=module.launch
worker_script="""import uvicorn
from webapp.simulation_worker import create_worker
from webapp.simulation_remote import load_config
from webapp.store import default_root
from webapp.vault import MemoryVault
root=default_root();config=load_config(root)
app=create_worker(root,token=config['token'],vault=MemoryVault(),background=False)
server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=PORT,log_level='error',access_log=False))
app.state.request_exit=lambda:setattr(server,'should_exit',True)
server.run()
"""
web_script="""import sys
import webapp.server as server
from webapp.vault import MemoryVault
from webapp.captcha import Captchas
Captchas._new_code=lambda self:'1 + 1'
original=server.create_app
def app(root):return original(root,vault=MemoryVault(),background=False,account_vault_factory=lambda *_:MemoryVault())
server.create_app=app
from webapp.__main__ import main
main()
"""
def launch(python,source,args,data,**extra):
    if args[1]=='webapp.simulation_worker':args=['-c',worker_script.replace('PORT',args[-1])]
    else:args=['-c',web_script,*args[2:]]
    child=original(python,source,args,data,**extra)
    children.append(child.pid)
    (Path(sys.argv[1])/'test-children.json').write_text(__import__('json').dumps(children))
    return child
children=[]
module.launch=launch
module.supervise(Path(sys.argv[1]))
'''
    log=(root/'test-supervisor.log').open('wb')
    process=subprocess.Popen([sys.executable,'-X','utf8','-c',script,str(root)],cwd=SOURCE,
        env={**os.environ,'PYTHONPATH':str(SOURCE)},stdout=log,stderr=subprocess.STDOUT)
    try:yield process
    finally:
        # Test-only teardown of this isolated process tree. Never used by deploy.
        if os.name=='nt':subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True)
        else:
            if (root/'test-children.json').exists():
                import signal
                for pid in json.loads((root/'test-children.json').read_text()):
                    try:os.kill(pid,signal.SIGTERM)
                    except ProcessLookupError:pass
            process.terminate()
        process.wait(timeout=15);log.close()




def test_source_tampering_and_path_escape_rejected(tmp_path):
    payload(tmp_path/'payload');files,identity=verify_source(tmp_path/'payload')
    (tmp_path/'payload/webapp/untracked.py').write_text('pass')
    with pytest.raises(ValueError,match='Untracked'):verify_source(tmp_path/'payload')
    from webapp.independent_control import contained
    with pytest.raises(ValueError):contained(tmp_path,'../outside')


def test_online_backup_contains_all_rows_and_never_mutates_live_data(tmp_path):
    store=WebStore(tmp_path/'data')
    with store.connect() as db:
        db.execute("INSERT INTO config VALUES('web_order_recovery:old','{\"status\":\"CANCEL_UNKNOWN\"}')")
        before=[tuple(r) for r in db.execute('SELECT * FROM config ORDER BY key')]
    tool.snapshot(store.root,tmp_path/'backup')
    with store.connect() as db:assert [tuple(r) for r in db.execute('SELECT * FROM config ORDER BY key')]==before
    with tool.readonly(tmp_path/'backup/website.sqlite3') as db:
        assert db.execute('SELECT * FROM config ORDER BY key').fetchall()==before
