"""Complete localhost development site, with disposable storage and sample clients.

Run: .venv-web/Scripts/python.exe -m webapp.tests.serve_condition_preview
With --real-history, read the genuine archive and local website draws read-only.
Writes use disposable storage; credentials and Telegram remain isolated.
"""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
import json
import os
import re
from pathlib import Path
import tempfile

from fastapi.responses import JSONResponse, Response
import uvicorn

from webapp.server import create_app
from webapp.combination_runtime import packaged_model, ZONE
from webapp.vault import MemoryVault
from .samples import KEY, PASSWORD, SampleClient, detail


def build_preview(real_history=False):
    real_source = None
    if real_history:
        from webapp.full_history_analytics import archive_path
        from .real_history_source import RealHistorySource
        cache_root = Path(os.environ.get('WUYOU28_WEB_HOME') or Path.home()/'AppData/Local/Wuyou28Web')
        real_source = RealHistorySource(archive_path(),cache_root/'website.sqlite3')
    # These overrides affect this isolated development process only.
    for name in ('WUYOU28_COMBINATION_REPORTS', 'WUYOU28_FULL_HISTORY_DB',
                 'WUYOU28_WEB_BACKUP_MIRROR', 'WUYOU28_PUBLIC_ORIGIN'):
        os.environ.pop(name, None)
    if real_source:
        # All history readers must use the same read-only source in this process.
        os.environ['WUYOU28_FULL_HISTORY_DB']=str(real_source.archive)
    configured_preview=os.environ.get('WUYOU28_CONDITION_PREVIEW_HOME')
    root=Path(configured_preview).resolve() if configured_preview else Path(tempfile.mkdtemp(prefix='w28-condition-preview-'))
    now=datetime.now(ZONE).replace(microsecond=0)
    if real_source:
        rows=real_source.rows
        print(real_source.label(),flush=True)
    else:
        source=Path(__file__).parents[1]/'combination_assets'/'history.js'
        before,raw=source.read_text(encoding='utf-8').split(';window.HISTORY=',1)
        rows=[json.loads(before.split('=',1)[1])]+json.loads(raw.rstrip(';\r\n '))
        # Genuine continuation through the packaged model boundary. It was
        # exported from the independent triples fixture, not invented numbers.
        extension=json.loads((Path(__file__).parent/'fixtures/preview-history-continuation.json').read_text(encoding='utf-8'))
        assert extension[0][0]==rows[-1][0]+1
        rows=(rows+extension)[-100001:]
        assert rows[-1]==packaged_model()[0]['last']
        # The sample-only mode moves timestamps for layout tests. Real mode
        # always preserves genuine draw times and reads originals without writes.
        # Reusing an isolated preview must preserve its frozen draw timestamps.
        # Moving them on every restart conflicts with the existing draw ledger.
        existing=root/'website.sqlite3'
        if configured_preview and existing.is_file():
            from contextlib import closing
            import sqlite3
            with closing(sqlite3.connect(existing.as_uri()+'?mode=ro',uri=True)) as db:
                latest=db.execute('SELECT nbr,time FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT 1').fetchone()
            if latest and int(latest[0])==rows[-1][0]:
                now=datetime.fromisoformat(latest[1]).replace(tzinfo=ZONE)+timedelta(seconds=20)
        delta=now-timedelta(seconds=20)-datetime.fromisoformat(rows[-1][1]).replace(tzinfo=ZONE)
        rows=[[r[0],(datetime.fromisoformat(r[1]).replace(tzinfo=ZONE)+delta).strftime('%Y-%m-%d %H:%M:%S'),r[2],r[3]] for r in rows]
    draws=[dict(nbr=str(r[0]),time=r[1],number=r[2]+'='+str(r[3]),
                combination=('大' if r[3]>=14 else '小')+('单' if r[3]%2 else '双')) for r in rows[-50000 if real_source else -1000:]]

    class PreviewClient(SampleClient):
        def _request_json(self,url):
            from urllib.parse import parse_qs,urlsplit
            parsed=urlsplit(url);endpoint=parsed.path.split('/')[-1].split('.')[0]
            params=parse_qs(parsed.query)
            if endpoint=='kj':
                return dict(countdown='真实历史快照' if real_source else '预览样本',data=list(reversed(draws[-int(params.get('nbr',['1'])[0]):])))
            if endpoint=='qh':
                return dict(data=[d for d in draws if d['nbr']==params.get('nbr',[''])[0]])
            return super()._request_json(url)

    app=create_app(root,vault=MemoryVault(KEY),client_factory=PreviewClient,background=False,
                   legacy_history=root/'no-legacy.db',account_vault_factory=lambda root,identity:MemoryVault())
    app.state.preview_history_source=real_source
    app.state.preview_history_draws=draws
    store=app.state.store;store.full_history_path=real_source.archive if real_source else None;store.set_password(PASSWORD);store.put('local_auto_login',True)
    store.save_account_profile(1,'开发预览')
    store.save_draws(draws)
    payload=dict(countdown='真实历史快照' if real_source else '02:40',data=list(reversed(draws[-100:])))
    store.save('kj',{'limit':1},payload);store.save('kj',{'limit':100},payload)
    for identity in (909,910):
        sample=detail(identity);store.watch(sample,min_rate=0,window=20);store.save('sf',{'value':identity},sample)
    runtime=app.state.combination_runtime
    runtime.seed=deepcopy(packaged_model()[0])
    if rows[-1][0]<runtime.seed['last'][0]:
        raise ValueError('预览历史早于固定模型边界，请使用完整历史')
    if not real_source:
        runtime.seed['last']=rows[-1]
    runtime.history_seed=rows
    runtime.clock=(lambda:datetime.fromisoformat(rows[-1][1]).replace(tzinfo=ZONE)+timedelta(seconds=20)) if real_source else (lambda:now)
    report=runtime.refresh()
    assert report['ready'] and report['state']=='history-only',report.get('error')
    original_history=runtime.history
    def preview_history(after=None,count=None):
        value=original_history(after,count=count);value['source']=real_source.label() if real_source else '开发预览 · 冻结历史样本';return value
    runtime.history=preview_history
    # Display and analyze the editable current catalog, even though the preview
    # keeps its immutable historical model boundary for archive validation.
    from webapp.condition_universe import universe
    from webapp.combination_occurrences import OccurrenceIndex
    runtime.conditions=lambda:dict(universe.metadata(),conditions=list(universe.values()))
    runtime.occurrence_index=OccurrenceIndex(runtime)
    runtime.occurrence_index.configs=universe
    app.state.auto_simulation.refresh()

    @app.get('/__preview__/notice.css')
    async def notice_css():
        # The persistent banner identifies this frozen fixture. Hide the generic
        # live-sync toast here, so it does not obscure the layouts being reviewed.
        return Response('.development-preview{padding:8px 18px;text-align:center;background:#edf2fa;color:#52627b;font:12px/1.6 "Microsoft YaHei",sans-serif;border-bottom:1px solid #dae3f0}#service-notice{display:none!important}',media_type='text/css')

    @app.middleware('http')
    async def label_preview(request,call_next):
        if real_source and (request.url.path.startswith('/api/') or request.url.path in ('/combination/occurrences.json','/combination/history.json')):
            try:
                refreshed=await asyncio.to_thread(real_source.sync,store,runtime,draws)
                if refreshed:await asyncio.to_thread(app.state.auto_simulation.refresh)
            except ValueError as error:
                return JSONResponse({'detail':str(error)},status_code=409)
        response=await call_next(request)
        if request.url.path=='/' and response.status_code==200:
            raw=b''.join([chunk async for chunk in response.body_iterator]).decode('utf-8')
            raw=raw.replace('</head>','<link rel="stylesheet" href="/__preview__/notice.css"></head>')
            notice=('无忧28 · 本地开发预览 · '+real_source.label()) if real_source else '无忧28 · 完整开发预览 · 独立数据 · 历史样本用于页面验证'
            raw=re.sub(r'(<body[^>]*>)',lambda match:match[1]+'<div class="development-preview">'+notice+'</div>',raw,count=1)
            headers=dict(response.headers);headers.pop('content-length',None)
            return Response(raw,headers=headers,media_type='text/html')
        return response
    print('Complete preview: http://127.0.0.1:8898/#combination-analysis',flush=True)
    return app


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--real-history',action='store_true')
    args=parser.parse_args()
    uvicorn.run(build_preview(real_history=args.real_history),host='127.0.0.1',port=8898,access_log=False)
