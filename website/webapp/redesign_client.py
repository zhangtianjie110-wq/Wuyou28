"""Redirect retired presentations; their APIs cannot mutate current account data."""
from fastapi import Depends, HTTPException
from fastapi.responses import RedirectResponse


def mount_client(app, authorized):
    @app.get('/selected/')
    @app.get('/client')
    @app.get('/client/{legacy_path:path}')
    def retired_client(legacy_path=''):
        return RedirectResponse('/#trends', status_code=307, headers={'Cache-Control':'no-store'})

    @app.api_route('/api/client/{legacy_path:path}',methods=['GET','POST','PATCH','DELETE'],dependencies=[Depends(authorized)])
    def retired_client_api(legacy_path: str):
        raise HTTPException(410, '旧独立界面接口已停用，请使用主站；已有数据原样保留')

    return app
