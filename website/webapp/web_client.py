"""The website front end (desktop only; phones use the App): R100 served it under /web/,
R102 makes it the main site at '/' (and /web/ redirects there).

The pages are static files in ``webapp/web/``; every request for data goes to
the existing public/app APIs.  index.html is rewritten so each asset URL
carries a content hash (``?v=...``); a request with the current hash may be
cached for a year, anything else is revalidated.  Scripts and stylesheets are
gzip-compressed once per file version.
"""
import gzip
import hashlib
import re
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

WEB = Path(__file__).with_name('web')
PREFIX = '/web'
TYPES = {'.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.woff2': 'font/woff2', '.jpg': 'image/jpeg', '.html': 'text/html; charset=utf-8'}
NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')


class WebClient:
    def __init__(self, directory=WEB):
        self.directory = Path(directory)
        self._signature = None
        self._files = {}
        self._index = b''

    def _load(self):
        entries = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                         for p in self.directory.iterdir() if p.is_file() and p.suffix in TYPES)
        if entries == self._signature:
            return
        files = {}
        for name, _, _ in entries:
            raw = (self.directory / name).read_bytes()
            version = hashlib.sha256(raw).hexdigest()[:20]
            packed = gzip.compress(raw, compresslevel=6, mtime=0) if name.endswith(('.js', '.css')) else None
            files[name] = (raw, version, packed)
        source = files['index.html'][0].decode('utf-8')

        def versioned(match):
            name = match[2]
            if name in files and name != 'index.html':
                return f'{match[1]}{PREFIX}/{name}?v={files[name][1]}"'
            return match[0]
        self._index = re.sub(r'((?:src|href)=")([\w.-]+)"', versioned, source).encode('utf-8')
        self._files, self._signature = files, entries

    def index(self):
        self._load()
        return HTMLResponse(self._index, headers={'Cache-Control': 'no-cache'})

    def asset(self, name, request: Request):
        self._load()
        if not NAME.match(name) or name == 'index.html' or name not in self._files:
            raise HTTPException(404)
        raw, version, packed = self._files[name]
        etag = f'W/"{version}"'
        if name.endswith(('.woff2', '.jpg')):
            cache = 'public, max-age=604800'
        else:
            cache = 'public, max-age=31536000, immutable' if request.query_params.get('v') == version else 'no-cache'
        headers = {'Cache-Control': cache, 'ETag': etag, 'Vary': 'Accept-Encoding'}
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304, headers=headers)
        body = raw
        if packed is not None and 'gzip' in request.headers.get('accept-encoding', ''):
            body, headers['Content-Encoding'] = packed, 'gzip'
        return Response(body, media_type=TYPES[Path(name).suffix], headers=headers)


def mount_web(app, client=None):
    client = client or WebClient()

    @app.get('/', include_in_schema=False)
    def web_index():
        return client.index()

    @app.get(PREFIX, include_in_schema=False)
    @app.get(PREFIX + '/', include_in_schema=False)
    def web_redirect():
        return RedirectResponse('/', status_code=307)

    @app.get(PREFIX + '/{name}', include_in_schema=False)
    def web_asset(name: str, request: Request):
        return client.asset(name, request)

    return app
