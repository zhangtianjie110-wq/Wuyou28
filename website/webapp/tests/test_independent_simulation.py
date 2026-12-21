"""A real separate executor survives website lifecycle and keeps the same run."""
from contextlib import contextmanager
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from webapp.server import create_app
from webapp.simulation_remote import load_config, RemoteSimulation, SimulationUnavailable
from webapp.simulation_worker import create_worker
from webapp.store import WebStore
from webapp.tests.test_web_simulation import draw, KEY
from webapp.tests.test_website import login, PASSWORD
from webapp.vault import MemoryVault


def configure(root,port):
    root.mkdir(exist_ok=True,parents=True)
    (root/'simulation-worker.key').write_text(secrets.token_hex(32),encoding='utf-8')
    (root/'simulation-worker.json').write_text(json.dumps(dict(protocol=1,
        endpoint='http://127.0.0.1:'+str(port),token_file='simulation-worker.key')),encoding='utf-8')
    return load_config(root)


@contextmanager
def worker_process(root):
    listener=socket.socket();listener.bind(('127.0.0.1',0));port=listener.getsockname()[1];listener.close()
    config=configure(root,port)
    script="""import os,uvicorn
from pathlib import Path
from webapp.simulation_worker import create_worker
from webapp.simulation_remote import load_config
from webapp.vault import MemoryVault
root=Path(os.environ['WUYOU28_WEB_HOME']); config=load_config(root)
uvicorn.run(create_worker(root,token=config['token'],vault=MemoryVault(),background=False),
            host='127.0.0.1',port=int(os.environ['TEST_WORKER_PORT']),log_level='error',access_log=False)
"""
    env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[2]),
        'WUYOU28_WEB_HOME':str(root),'TEST_WORKER_PORT':str(port),'PYTHONIOENCODING':'utf-8'}
    process=subprocess.Popen([sys.executable,'-X','utf8','-c',script],env=env,
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    remote=RemoteSimulation(config,1)
    try:
        deadline=time.monotonic()+30
        while time.monotonic()<deadline and process.poll() is None:
            try:remote._request('/health');break
            except Exception:time.sleep(.05)
        else:raise AssertionError('Executor failed to start')
        yield remote,process
    finally:
        process.terminate()
        try:process.communicate(timeout=10)
        except subprocess.TimeoutExpired:process.kill();process.communicate()


@contextmanager
def website(root):
    app=create_app(root,vault=MemoryVault(),background=False,legacy_history=root/'absent.sqlite3',
                   account_vault_factory=lambda *_:MemoryVault())
    with TestClient(app) as client:
        app.state.test_headers=login(client)
        yield app,client


def until(predicate):
    deadline=time.monotonic()+8
    while time.monotonic()<deadline:
        value=predicate()
        if value:return value
        time.sleep(.05)
    raise AssertionError('Expected independent execution did not progress')
















