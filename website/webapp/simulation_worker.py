"""Retired worker health/shutdown handshake for installation compatibility."""
import argparse
import hmac
import os
from pathlib import Path
import secrets
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .simulation_remote import PROTOCOL, load_config
from .store import default_root
from .independent_control import verify_source


def create_worker(root, *, token, vault=None, background=True):
    instance=secrets.token_hex(16)
    started=time.time()
    source=Path(__file__).resolve().parents[1]
    manifest=source/'webapp/source-manifest.json'
    source_hash=verify_source(source)[1] if manifest.exists() else 'development'

    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)

    @app.middleware('http')
    async def authorize(request:Request,call_next):
        if not hmac.compare_digest(request.headers.get('authorization',''),'Bearer '+token):
            return JSONResponse({'detail':'Unauthorized'},status_code=401)
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def bad_value(request,error):return JSONResponse({'detail':str(error)},status_code=400)

    @app.get('/health')
    async def health():
        return dict(ok=True,app='wuyou28-simulation',protocol=PROTOCOL,pid=os.getpid(),
                    instance=instance,started=started,source_manifest=source_hash,retired=True)

    @app.post('/shutdown-migration')
    async def shutdown_migration():
        # Only the one-time fenced migration can shut down an idle engine for
        # source rollback. Ordinary online website updates never use this API.
        from .update_guard import updating
        from contextlib import closing
        import sqlite3
        if not updating(Path(root)):raise ValueError('Migration maintenance fence is required')
        paths=[Path(root)/'website.sqlite3',*[p for p in (Path(root)/'users').glob('*/website.sqlite3') if p.parent.name.isdecimal()]]
        for path in paths:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                if db.execute('SELECT EXISTS(SELECT 1 FROM web_task_runs WHERE armed=1)').fetchone()[0]:
                    raise ValueError('Executing simulations cannot be interrupted')
        request_exit=getattr(app.state,'request_exit',None)
        if request_exit is None:raise ValueError('Graceful shutdown is unavailable')
        request_exit()
        return {'ok':True}

    @app.post('/command')
    async def retired_command():
        raise HTTPException(410,'自动模拟已移除，已有数据原样保留')

    return app


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8789)
    args=parser.parse_args()
    root=default_root();config=load_config(root)
    if config is None:parser.error('Independent simulation configuration is required')
    from urllib.parse import urlsplit
    if urlsplit(config['endpoint']).port!=args.port:parser.error('Worker port differs from configured endpoint')
    lock=open(root/'simulation-worker.lock','a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:parser.error('Simulation worker is already running')
    import uvicorn
    from .runtime_logs import log_config
    logging=log_config(root)
    logging['handlers']['file']['filename']=str(root/'logs/simulation-worker.log')
    app=create_worker(root,token=config['token'])
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=args.port,
                    access_log=False,server_header=False,log_config=logging,timeout_graceful_shutdown=30))
    app.state.request_exit=lambda:setattr(server,'should_exit',True)
    try:server.run()
    finally:lock.close()


if __name__=='__main__':main()
