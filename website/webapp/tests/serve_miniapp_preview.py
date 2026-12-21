"""Loopback-only Mini App page preview with synthetic draws and no bot credentials."""
from pathlib import Path
import os

import uvicorn
from fastapi.responses import HTMLResponse

from webapp.miniapp import MiniAppSettings
from webapp.server import create_app
from webapp.vault import MemoryVault
from .samples import PASSWORD, SampleClient, draw


def main():
    root = Path('C:/w28-miniapp-preview-isolated-r1')
    os.environ['WUYOU28_FULL_HISTORY_DB'] = str(root/'unconfigured-archive.sqlite3')
    app = create_app(root, vault=MemoryVault(), client_factory=SampleClient, background=False,
                     legacy_history=root/'absent.sqlite3',account_vault_factory=lambda *_:MemoryVault(),
                     miniapp_settings=MiniAppSettings())
    if not app.state.store.get('admin'):
        app.state.store.set_password(PASSWORD)
    app.state.store.save_draws([draw(n) for n in range(1,42)])
    app.state.captchas._new_code = lambda:'6 + 2'
    @app.get('/__miniapp_preview__/')
    async def phone_frame():
        return HTMLResponse('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1"><title>无忧28小程序 · 手机预览</title>
        <style>html,body{margin:0;height:100%;background:#dadfdc;font:13px system-ui;color:#3f4b57}
        body{display:grid;grid-template-rows:40px 1fr;justify-items:center}
        p{margin:0;line-height:40px}iframe{width:min(100vw,390px);height:100%;border:0;background:#e9e5dc;box-shadow:0 0 36px #27354922}</style>
        <p>手机网页接入预览 · 示例数据 · 机器人尚未配置</p><iframe title="无忧28手机预览" src="/mini-app/#trends"></iframe></html>''')

    @app.middleware('http')
    async def preview_only_framing(request,call_next):
        response = await call_next(request)
        if request.url.path == '/__miniapp_preview__/':
            response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'none'; frame-ancestors 'none'"
        elif request.url.path == '/mini-app/':
            # Only this disposable preview permits the local sizing frame.
            response.headers['Content-Security-Policy'] = response.headers['Content-Security-Policy'].replace(
                'frame-ancestors https://web.telegram.org', "frame-ancestors 'self' https://web.telegram.org")
        return response
    print('Isolated synthetic page preview only; no Telegram bot or live task connection.',flush=True)
    uvicorn.run(app,host='127.0.0.1',port=8919,access_log=False,log_level='warning')


if __name__ == '__main__':
    main()
