"""Disposable multi-account QA server, using synthetic data and in-memory keys."""
from pathlib import Path
import tempfile
import uvicorn
from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import KEY,PASSWORD,SampleClient,detail,draw

if __name__=='__main__':
    root=Path(tempfile.mkdtemp(prefix='w28-accounts-qa-'))
    app=create_app(root,vault=MemoryVault(KEY),client_factory=SampleClient,background=False,
                   account_vault_factory=lambda root,identity:MemoryVault())
    app.state.store.set_password(PASSWORD)
    app.state.store.save_draws([draw(101-i) for i in range(40)])
    app.state.store.watch(detail(),min_rate=0,window=20)
    app.state.store.create_task(app.state.store.watches()[0])
    uvicorn.run(app,host='127.0.0.1',port=8797,access_log=False)
