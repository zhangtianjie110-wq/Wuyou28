"""Disposable profile QA server with synthetic Telegram; no production credentials."""
from pathlib import Path
import tempfile

from fastapi import HTTPException, Request
import uvicorn

from webapp.server import COOKIE, create_app
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient, detail, draw


if __name__=='__main__':
    root=Path(tempfile.mkdtemp(prefix='w28-profile-qa-'))
    app=create_app(root,vault=MemoryVault(KEY),client_factory=SampleClient,background=False,
                   account_vault_factory=lambda root,identity:MemoryVault())
    app.state.store.set_password(PASSWORD)
    app.state.store.save_draws([draw(101-i) for i in range(40)])
    app.state.store.watch(detail(),min_rate=0,window=20)
    app.state.store.create_task(app.state.store.watches()[0])

    @app.post('/__qa__/telegram-approve')
    async def approve(request: Request):
        session=app.state.store.session(request.cookies.get(COOKIE,''))
        if not session or request.headers.get('x-csrf-token')!=session['csrf']:
            raise HTTPException(403)
        connection=app.state.telegram_context(session['user_id'])
        connection.client.qr.two_factor=True
        connection.client.qr.event.set()
        await connection.waiter
        return {'ok':True}

    @app.post('/__qa__/telegram-expire')
    async def expire(request: Request):
        session=app.state.store.session(request.cookies.get(COOKIE,''))
        if not session or request.headers.get('x-csrf-token')!=session['csrf']:
            raise HTTPException(403)
        connection=app.state.telegram_context(session['user_id'])
        await connection._cancel_waiter()
        connection.state='expired'
        await connection._disconnect()
        return {'ok':True}

    uvicorn.run(app,host='127.0.0.1',port=8801,access_log=False)
