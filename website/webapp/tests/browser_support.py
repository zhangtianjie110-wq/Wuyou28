"""Disposable browser server shared by current desktop acceptance scripts."""
from contextlib import contextmanager
from pathlib import Path
import socket
import tempfile
import threading
import time

import uvicorn

from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient


@contextmanager
def isolated_server(factory=None):
    with tempfile.TemporaryDirectory(prefix='w28-browser-') as root:
        app=factory(Path(root)) if factory else create_app(Path(root),vault=MemoryVault(KEY),
            client_factory=SampleClient,background=False,legacy_history=Path(root)/'absent.sqlite3',
            account_vault_factory=lambda *_:MemoryVault())
        app.state.store.set_password(PASSWORD)
        listener=socket.socket();listener.bind(('127.0.0.1',0))
        # Browser navigation can leave cancelled keep-alive reads on Windows.
        # Bound shutdown of this disposable test server so cleanup releases its
        # diagnostic files; production service/task shutdown is unaffected.
        server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False,timeout_graceful_shutdown=5))
        thread=threading.Thread(target=server.run,kwargs={'sockets':[listener]},daemon=True);thread.start()
        try:
            deadline=time.monotonic()+15
            while not server.started and thread.is_alive() and time.monotonic()<deadline:time.sleep(.02)
            assert server.started,'Isolated browser server did not start'
            yield app,f'http://127.0.0.1:{listener.getsockname()[1]}'
        finally:
            server.should_exit=True;thread.join(timeout=15);listener.close()
            assert not thread.is_alive(),'Isolated browser server did not stop'
