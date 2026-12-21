"""Local visual QA only: synthetic history and temporary, isolated account."""
from pathlib import Path
import tempfile

from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import PASSWORD
from .test_local_algorithms import NOW, draw
from datetime import timedelta


if __name__ == '__main__':
    import uvicorn
    app = create_app(Path(tempfile.mkdtemp(prefix='w28-local-rules-qa-')),
                     vault=MemoryVault(), background=False,
                     account_vault_factory=lambda *_: MemoryVault())
    store = app.state.store
    store.set_password(PASSWORD)
    store.put('local_auto_login', True)
    store.put('sync_enabled', False)
    store.save_draws([draw(n, ((n*3)%10, (n*7)%10, (n*11)%10)) for n in range(1, 122)])
    store.capture_local_forecasts(dict(countdown='03:00', data=[draw(121, (3, 7, 1))]),
                                  now=NOW+timedelta(seconds=20))
    store.save_draws([draw(122, (2, 4, 8))])
    uvicorn.run(app, host='127.0.0.1', port=8793, access_log=False)
