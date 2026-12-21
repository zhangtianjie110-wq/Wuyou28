"""Protected combination resources, live history, and managed paper reports."""
from functools import lru_cache
import gzip
import hashlib
import json
import mimetypes
from pathlib import Path, PurePosixPath
import re

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from .stylesheets import read_stylesheet

ASSETS = Path(__file__).parent / 'combination_assets'
STATIC = Path(__file__).parent / 'static'
PUBLIC_STATIC = Path(__file__).parent / 'public-static.json'
REPORTS = {'batch-forward-status.json', 'batch-forward-details.json'}
REFERENCES = re.compile(r'''(['"])([\w./-]+\.(?:js|css|json|png|svg|webp))(?:\?[^'"<>]*)?\1''')
ANALYSIS_SCRIPTS = ('condition-analysis.js', 'combination-favorites.js')
ANALYSIS_STYLES = ('beach-glass.css', 'mobile-layout.css', 'mobile-home.css', 'reference-buttons.css')
CENTER_SCRIPTS = ('combination-favorites.js', 'auto-simulation.js')
ANALYSIS_SHARED = ('performance.js', 'selects.js')
SHARED_SCRIPTS = ('mobile-layout.js', 'stability.js')


@lru_cache(maxsize=2)
def _bundles(signature):
    allowed = json.loads((ASSETS / 'manifest.json').read_text(encoding='utf-8'))
    public = frozenset(json.loads(PUBLIC_STATIC.read_text(encoding='utf-8')))
    built = {}
    def render(name, chain=()):
        if name in built:return built[name]
        raw = (ASSETS / name).read_bytes()
        if name in ('condition-analysis.js','auto-simulation.js'):
            # These scripts already execute in this order in the same document.
            # Keep their source files shared with the catalog and worker.
            scripts=ANALYSIS_SCRIPTS if name=='condition-analysis.js' else CENTER_SCRIPTS
            prefix=ANALYSIS_SHARED
            raw = b'\n;\n'.join([(STATIC / part).read_bytes() for part in prefix]
                                   + [(ASSETS / part).read_bytes() for part in scripts]
                                   + [(STATIC / part).read_bytes() for part in SHARED_SCRIPTS])
        elif name in ('condition-analysis.css','auto-simulation.css'):
            embedded = read_stylesheet(ASSETS / 'embedded.css', STATIC)
            # Preserve each document's original cascade: center imports its
            # embedded foundation before its own CSS; analysis does the reverse.
            foundation=[raw,embedded.encode('utf-8')] if name=='condition-analysis.css' else [embedded.encode('utf-8'),raw]
            raw = b'\n'.join(foundation
                            + [read_stylesheet(STATIC / part, STATIC).encode('utf-8') for part in ANALYSIS_STYLES])
        elif name in ('condition-analysis.html','auto-simulation.html'):
            document = raw.decode('utf-8')
            document = re.sub(r'<script src="(?:condition-analysis-core|combination-favorites)\.js" defer></script>', '', document)
            document = re.sub(r'<link rel="stylesheet" href="(?:embedded\.css|/static/(?:beach-glass|mobile-layout|mobile-home|reference-buttons)\.css)(?:\?[^"<>]*)?">', '', document)
            document = re.sub(r'<script src="/static/(?:performance|selects|mobile-layout|stability)\.js(?:\?[^"<>]*)?" defer></script>', '', document)
            raw = document.encode('utf-8')
        if name.endswith(('.js', '.html', '.css')):
            def replace(match):
                if match[2].startswith('/static/'):
                    static_name = match[2][len('/static/'):]
                    if static_name in public and (STATIC / static_name).is_file():
                        digest = hashlib.sha256((STATIC / static_name).read_bytes()).hexdigest()[:20]
                        return match[1]+match[2]+'?v='+digest+match[1]
                target = str(PurePosixPath(name).parent / match[2])
                if match[2].startswith('/') or target not in allowed or target in chain:return match[0]
                _, digest = render(target, chain+(name,))
                return match[1]+match[2]+'?v='+digest+match[1]
            raw = REFERENCES.sub(replace, raw.decode('utf-8')).encode('utf-8')
        built[name] = raw, hashlib.sha256(raw).hexdigest()[:20]
        return built[name]
    for name in allowed:render(name)
    return built


def bundles():
    # Installed versions are immutable and the manifest is the commit marker.
    # Development copies without one retain immediate per-file invalidation.
    manifest=ASSETS.parent/'source-manifest.json'
    if STATIC.parent==ASSETS.parent:
        try:
            stat=manifest.stat()
            return _bundles((str(ASSETS),str(STATIC),str(manifest),stat.st_mtime_ns,stat.st_size,stat.st_ino))
        except FileNotFoundError:pass
    files = json.loads((ASSETS / 'manifest.json').read_text(encoding='utf-8'))
    public = json.loads(PUBLIC_STATIC.read_text(encoding='utf-8'))
    def revision(path):
        stat=path.stat()
        return stat.st_mtime_ns,stat.st_size
    signature = (str(ASSETS), str(STATIC),
                 tuple((name,*revision(ASSETS/name)) for name in files),
                 tuple((name,*revision(STATIC/name))
                       for name in public if (STATIC/name).is_file()))
    return _bundles(signature)


@lru_cache(maxsize=32)
def compressed_asset(raw):
    """Reuse gzip bytes for protected static assets, never account/API data."""
    return gzip.compress(raw,compresslevel=6,mtime=0)


def json_payload(raw,request,*,compressed=None):
    headers={'Cache-Control':'no-store','Vary':'Accept-Encoding'}
    accepts=getattr(request,'headers',{}).get('accept-encoding','') if request is not None else ''
    for value in accepts.split(','):
        parts=value.strip().split(';')
        if parts[0].strip().lower()!='gzip':continue
        try:quality=next((float(p.strip()[2:]) for p in parts[1:] if p.strip().startswith('q=')),1)
        except ValueError:continue
        if 0<quality<=1 and len(raw)>=1024:
            raw=compressed if compressed is not None else gzip.compress(raw,compresslevel=6,mtime=0)
            headers['Content-Encoding']='gzip'
            break
    return Response(raw,media_type='application/json',headers=headers)




def response(name, data_root, *, runtime=None, store=None, request=None):
    if name == 'conditions.json':
        if runtime is None:raise HTTPException(503, '组合条件尚未接入')
        if hasattr(runtime,'conditions_payload'):
            raw,compressed=runtime.conditions_payload()
            return json_payload(raw,request,compressed=compressed)
        return JSONResponse(runtime.conditions(), headers={'Cache-Control':'no-store'})
    if name in REPORTS or name in ('strategy-status.json', 'batch-success-records.json'):
        raise HTTPException(410,'旧触发模拟入口已移除；原记录已保留')
    if name in ('occurrences.json', 'occurrence-detail.json'):
        if runtime is None:raise HTTPException(503, '出现记录尚未接入')
        from .combination_occurrences import OccurrenceIndex
        params=request.query_params if request else {}
        key=params.get('key','');limit=params.get('limit','100')
        window=params.get('window')
        compact=params.get('compact','0')
        page=params.get('page','1')
        if (not key or len(key)>200 or limit not in ('50','100','200','500','1000','2000','0')
                or window is not None and window not in ('0','50','100','200','500','1000','2000')
                or compact not in ('0','1') or not page.isascii() or not page.isdecimal()
                or len(page)>7 or int(page)<1 or int(page)>1_000_000):
            raise HTTPException(422, '出现记录参数无效')
        with runtime.lock:
            if not hasattr(runtime, 'occurrence_index'):
                runtime.occurrence_index=OccurrenceIndex(runtime)
            index=runtime.occurrence_index
        issue=params.get('issue','')
        if name == 'occurrence-detail.json' and (not issue.isascii() or not issue.isdecimal() or len(issue)>12 or int(issue)<1):
            raise HTTPException(422, '期号无效')
        try:
            if name == 'occurrence-detail.json':
                payload=index.detail(key,int(issue))
            else:
                payload=index.request(key,int(limit),**({'window':int(window)} if window is not None else {}),
                                      page=int(page),compact=compact=='1')
        except ValueError as error:raise HTTPException(409,str(error),headers={'X-Wuyou-History-Invalid':'1'})
        raw=json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
        return json_payload(raw,request)
    if name == 'history.json':
        if runtime is None:raise HTTPException(503, '组合历史尚未接入')
        after = request.query_params.get('after') if request else None
        count = request.query_params.get('count') if request else None
        if count is not None and count not in ('5000','10000','20000','50000','100000'):
            raise HTTPException(422, '历史范围无效')
        if after is not None and (not after.isascii() or not after.isdecimal() or len(after)>12):
            raise HTTPException(422, '期号无效')
        try:
            args={} if count is None else {'count':int(count)}
            payload = runtime.history(int(after) if after is not None else None,**args)
        except ValueError as error:raise HTTPException(503, str(error))
        raw=json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf-8')
        return json_payload(raw,request)
    assets = bundles()
    if name not in assets:raise HTTPException(404, '文件不存在')
    raw, digest = assets[name]
    valid = request is not None and request.query_params.get('v') == digest and not name.endswith('.html')
    headers = {'Cache-Control':'private, max-age=31536000, immutable' if valid else 'no-cache', 'ETag':'"'+digest+'"'}
    if name.endswith(('.html', '.js', '.css', '.json')):
        headers.update({'ETag':'W/"'+digest+'"', 'Vary':'Accept-Encoding'})
    if request is not None and request.headers.get('if-none-match') == headers['ETag']:
        return Response(status_code=304, headers=headers)
    media_type = mimetypes.guess_type(name)[0] or 'application/octet-stream'
    if name.endswith(('.html', '.js', '.css', '.json')):
        result = json_payload(raw, request,compressed=compressed_asset(raw))
        result.headers.update(headers)
        result.headers['Content-Type'] = media_type + '; charset=utf-8'
        return result
    return Response(raw, media_type=media_type, headers=headers)
