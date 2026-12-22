"""Run a localhost-only visual QA server with synthetic data."""
from pathlib import Path
import tempfile

from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient, detail


if __name__ == '__main__':
    import uvicorn
    root=Path(tempfile.mkdtemp(prefix='w28-web-ui-'))
    app=create_app(root,vault=MemoryVault(KEY),client_factory=SampleClient)
    app.state.store.set_password(PASSWORD)
    for identity,threshold in [(909,70),(910,80),(911,60)]:
        d=detail(identity)
        app.state.store.watch(d,min_rate=threshold,window=20)
        app.state.store.save('sf',{'value':identity},d)
    app.state.store.create_task(app.state.store.watches()[0])
    uvicorn.run(app,host='127.0.0.1',port=8788,access_log=False)
