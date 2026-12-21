"""Ranges keep their preceding draw; bundles retain cache and update semantics."""
import gzip
import hashlib
import json
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI,HTTPException
from starlette.testclient import TestClient

from webapp.assets import VersionedStaticFiles
from webapp.combinations import response
from .test_combination_runtime import runtime


def test_retired_task_dependencies_are_not_registered_in_the_shell():
    from pathlib import Path
    from html.parser import HTMLParser
    from webapp.combinations import bundles

    class Scripts(HTMLParser):
        def __init__(self):
            super().__init__();self.template=False;self.lazy={};self.eager=[]
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs)
            if tag=='template' and attrs.get('id')=='page-module-assets':self.template=True
            if tag=='script' and attrs.get('src'):
                if self.template:self.lazy[attrs.get('data-module')]=attrs['src']
                else:self.eager.append(attrs['src'])
        def handle_endtag(self,tag):
            if tag=='template':self.template=False

    static=VersionedStaticFiles(Path(__file__).parents[1]/'static')
    parser=Scripts();parser.feed(static.home().body.decode())
    for name in ('roll-rules','combination-ids'):
        assert name not in parser.lazy
        assert not any('/combination/'+name+'.js' in src for src in parser.eager)


def test_every_history_range_is_exact_suffix_with_reference_and_delta(runtime):
    runner,store,_,_=runtime
    runner.refresh()
    rows=[[i,'2026-11-12 00:00:00','1+2+3',6] for i in range(1,100002)]
    with store.connect() as db:
        db.execute('DELETE FROM combination_history')
        db.executemany('INSERT INTO combination_history VALUES(?,?,?,?)',rows)
    for count in (5000,10000,20000,50000,100000):
        result=runner.history(count=count)
        assert result['rows']==rows[-count:]
        assert result['previous']==rows[-count-1]
        assert result['first']==rows[-count][0] and result['available']==100000
        delta=runner.history(after=100000,count=count)
        assert delta['delta'] and delta['previous']==rows[-2] and delta['rows']==rows[-1:]
        assert runner.history(after=100001,count=count)['rows']==[]
        fallback=runner.history(after=1,count=count)
        if count<100000:
            assert not fallback['delta'] and fallback['rows']==rows[-count:]
    with pytest.raises(ValueError):runner.history(count=4999)


def test_history_range_api_validates_and_compresses_without_changing_data():
    calls=[]
    payload={'ready':True,'rows':[[i,'time','1+2+3',6] for i in range(5000)]}
    def history(after,**kw):calls.append((after,kw));return payload
    runner=SimpleNamespace(history=history)
    for bad in ('0','-1','5001','５０００','1000000','5000.0'):
        with pytest.raises(HTTPException) as error:
            response('history.json',None,runtime=runner,request=SimpleNamespace(query_params={'count':bad}))
        assert error.value.status_code==422
    result=response('history.json',None,runtime=runner,request=SimpleNamespace(
        query_params={'count':'5000','after':'100'},headers={'accept-encoding':'gzip'}))
    assert calls==[(100,{'count':5000})]
    assert json.loads(gzip.decompress(result.body))==payload
    assert len(result.body)<len(json.dumps(payload))/5


def test_stylesheet_bundle_preserves_order_compression_revalidation_and_live_update(tmp_path):
    assets=tmp_path/'static';assets.mkdir()
    (assets/'index.html').write_text('<link rel="stylesheet" href="/static/style.css?v=old"><link rel="stylesheet" href="/static/theme.css">')
    (assets/'style.css').write_text('/* first */'+'.a{color:red}'*100)
    (assets/'theme.css').write_text('.a{color:blue}')
    manifest=tmp_path/'source-manifest.json';manifest.write_text('{}')
    static=VersionedStaticFiles(assets);app=FastAPI();app.get('/')(static.home);app.mount('/static',static)
    with TestClient(app) as client:
        html=client.get('/').text
        assert html.count('rel="stylesheet"')==1
        url=re.search('href="([^"]+)"',html)[1]
        result=client.get(url)
        assert result.text==(assets/'style.css').read_text()+'\n'+(assets/'theme.css').read_text()
        assert result.headers['content-encoding']=='gzip'
        assert 'immutable' in result.headers['cache-control']
        assert client.get(url,headers={'If-None-Match':result.headers['etag']}).status_code==304
        assert 'immutable' not in client.get('/static/site.css?v=old').headers['cache-control']
        (assets/'theme.css').write_text('.a{color:green}')
        # Old URL continues serving its original bytes until the manifest commits.
        assert client.get(url).content==result.content
        manifest.write_text('{"committed":true}')
        fresh=re.search('href="([^"]+)"',client.get('/').text)[1]
        assert fresh!=url and client.get(fresh).text.endswith('.a{color:green}')
        assert 'immutable' not in client.get(url).headers['cache-control']


def test_static_scripts_reuse_compression_and_do_not_cache_new_bytes_under_old_version(tmp_path,monkeypatch):
    from pathlib import Path
    assets=tmp_path/'static';assets.mkdir()
    (assets/'index.html').write_text('<script src="/static/app.js"></script>')
    script=assets/'app.js';script.write_text('/* first */'+"const text='value';"*100)
    manifest=tmp_path/'source-manifest.json';manifest.write_text('{}')
    static=VersionedStaticFiles(assets);app=FastAPI();app.mount('/static',static)
    static.refresh()
    import webapp.assets as module
    original=module.gzip.compress;calls=[]
    def compressed(raw,**kw):calls.append(len(raw));return original(raw,**kw)
    monkeypatch.setattr(module.gzip,'compress',compressed)
    original_read=Path.read_bytes;reads=[]
    def read(path):
        if path==script:reads.append(path)
        return original_read(path)
    monkeypatch.setattr(Path,'read_bytes',read)
    with TestClient(app) as client:
        version=static.versions['app.js'];url='/static/app.js?v='+version
        first=client.get(url,headers={'Accept-Encoding':'gzip'})
        assert first.headers['content-encoding']=='gzip'
        assert first.content==original_read(script) and int(first.headers['content-length'])<len(first.content)//2
        assert first.headers['vary']=='Accept-Encoding' and first.headers['etag'].startswith('W/')
        assert 'immutable' in first.headers['cache-control']
        assert len(reads)==1
        assert client.get(url).content==first.content and len(calls)==1
        assert len(reads)==1
        cached=client.get(url,headers={'If-None-Match':first.headers['etag']})
        assert cached.status_code==304 and cached.headers['vary']=='Accept-Encoding'
        for encoding in ('identity','gzip;q=0'):
            plain=client.get(url,headers={'Accept-Encoding':encoding})
            assert plain.content==first.content and 'content-encoding' not in plain.headers
        partial=client.get(url,headers={'Range':'bytes=0-9'})
        assert partial.status_code==206 and partial.content==first.content[:10]
        script.write_text('/* next */'+"const text='changed';"*100)
        changed=client.get(url)
        assert changed.content==original_read(script) and changed.content!=first.content
        assert 'immutable' not in changed.headers['cache-control'] and len(calls)==2 and len(reads)==2
        manifest.write_text('{"committed":true}')
        static.refresh()
        fresh=client.get('/static/app.js?v='+static.versions['app.js'])
        assert fresh.content==changed.content and 'immutable' in fresh.headers['cache-control']


def test_shell_script_bundle_preserves_order_lazy_boundary_and_commit(tmp_path):
    assets=tmp_path/'static';assets.mkdir()
    (assets/'index.html').write_text('''<script src="/static/mobile-init.js"></script>
<script src="/static/app.js" defer></script>
<template id="page-module-assets"><script src="/static/account.js" defer></script></template>
<script defer src="/static/network.js"></script>''')
    for name in ('mobile-init.js','app.js','account.js','network.js'):
        (assets/name).write_text('// '+name+'\n'+('window.order.push("'+name+'");')*50)
    manifest=tmp_path/'source-manifest.json';manifest.write_text('{}')
    static=VersionedStaticFiles(assets);app=FastAPI();app.get('/')(static.home);app.mount('/static',static)
    with TestClient(app) as client:
        html=client.get('/').text
        url=re.search(r'/static/site\.js\?v=[a-f0-9]{20}',html)[0]
        first=client.get(url)
        assert first.content==b'\n;\n'.join((assets/n).read_bytes() for n in ('app.js','network.js'))
        assert b'account.js' not in first.content and b'mobile-init.js' not in first.content
        assert re.search(r'<template[^>]*><script src="/static/account.js\?v=',html)
        assert re.search(r'<script src="/static/mobile-init.js\?v=[^"]+"></script>',html)
        assert first.headers['content-encoding']=='gzip' and 'immutable' in first.headers['cache-control']
        cached=client.get(url,headers={'If-None-Match':first.headers['etag']})
        assert cached.status_code==304 and cached.headers['vary']=='Accept-Encoding'
        assert 'immutable' not in client.get('/static/site.js?v=wrong').headers['cache-control']
        (assets/'app.js').write_text('window.order.push("new revision");')
        assert client.get(url).content==first.content
        manifest.write_text('{"commit":2}')
        fresh=re.search(r'/static/site\.js\?v=[a-f0-9]{20}',client.get('/').text)[0]
        assert fresh!=url and b'new revision' in client.get(fresh).content
        assert 'immutable' not in client.get(url).headers['cache-control']
