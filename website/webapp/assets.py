"""Content versions for public assets; HTML and private APIs stay revalidated."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import gzip

from fastapi.responses import HTMLResponse, Response
from starlette.exceptions import HTTPException
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import QueryParams
from starlette.requests import Request
from .stylesheets import read_stylesheet


class VersionedStaticFiles(StaticFiles):
    def __init__(self, directory):
        super().__init__(directory=directory)
        self.public_files = frozenset(json.loads((Path(__file__).parent/'public-static.json').read_text(encoding='utf-8')))
        self.directory=Path(directory)
        self.manifest=self.directory.parent/'source-manifest.json'
        self.manifest_revision=None
        self._compressed={}
        self._asset_cache={}
        self._load()

    def _load(self):
        self._compressed.clear()
        self._asset_cache.clear()
        directory=self.directory
        self.versions = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:20]
                         for p in directory.iterdir() if p.is_file() and p.suffix != '.html'}
        source = (directory / 'index.html').read_text(encoding='utf-8')
        # Preserve the established cascade while replacing 29 round trips with one.
        pattern=r'<link rel="stylesheet" href="/static/([\w.-]+\.css)(?:\?[^"<>]*)?">'
        names=re.findall(pattern,source)
        self.site_css='\n'.join(read_stylesheet(directory/name,directory) for name in names).encode('utf-8')
        self.site_css_gzip=gzip.compress(self.site_css,compresslevel=6,mtime=0)
        self.versions['site.css']=hashlib.sha256(self.site_css).hexdigest()[:20]
        first=True
        def stylesheet(match):
            nonlocal first
            if not first:return ''
            first=False
            return '<link rel="stylesheet" href="/static/site.css">'
        source=re.sub(pattern,stylesheet,source)
        # Classic deferred scripts share one ordered bundle. Keep optional
        # module templates inert and the early responsive initializer in place.
        script_pattern=r'<script\b(?=[^>]*\bdefer\b)[^>]*\bsrc="/static/([\w.-]+\.js)(?:\?[^"<>]*)?"[^>]*></script>'
        sections=re.split(r'(<template\b[^>]*>[\s\S]*?</template>)',source)
        names=[name for section in sections[::2] for name in re.findall(script_pattern,section)]
        self.site_js=b'\n;\n'.join((directory/name).read_bytes() for name in names)
        self.site_js_gzip=gzip.compress(self.site_js,compresslevel=6,mtime=0)
        self.versions['site.js']=hashlib.sha256(self.site_js).hexdigest()[:20]
        first=True
        def script(match):
            nonlocal first
            if not first:return ''
            first=False
            return '<script src="/static/site.js" defer></script>'
        sections[::2]=[re.sub(script_pattern,script,section) for section in sections[::2]]
        source=''.join(sections)
        self.index = re.sub(r'/static/([\w.-]+)(?:\?v=[^"\s<>]+)?', self._version, source)
        checkout=directory/'vip-checkout.html'
        self.checkout_html=(re.sub(r'/static/([\w.-]+)(?:\?v=[^"\s<>]+)?',self._version,
                                  checkout.read_text(encoding='utf-8')) if checkout.is_file() else None)

    def refresh(self):
        try:
            stat=self.manifest.stat()
            revision=(stat.st_mtime_ns,stat.st_size,stat.st_ino)
        except FileNotFoundError:return
        if revision!=self.manifest_revision:
            self._load()
            self.manifest_revision=revision

    def _version(self, match):
        name = match[1]
        return '/static/' + name + ('?v=' + self.versions[name] if name in self.versions else '')

    def _asset(self, path):
        """Reuse bytes and their gzip form until the file's stat changes."""
        current=self.directory/path
        stat=current.stat()
        signature=(stat.st_mtime_ns,stat.st_size,stat.st_ino)
        cached=self._asset_cache.get(path)
        if cached is None or cached[0]!=signature:
            raw=current.read_bytes()
            cached=(signature,raw,hashlib.sha256(raw).digest(),None)
            self._asset_cache[path]=cached
            self._compressed.pop(path,None)
        return cached

    def home(self):
        self.refresh()
        return HTMLResponse(self.index)

    def checkout(self):
        self.refresh()
        return HTMLResponse(self.checkout_html,headers={'Cache-Control':'no-cache'})

    async def get_response(self, path, scope):
        self.refresh()
        path = path.replace('\\', '/')
        if path in {'site.css','site.js'}:
            query=QueryParams(scope.get('query_string',b'').decode('latin-1'))
            headers={'Cache-Control':'public, max-age=31536000, immutable' if query.get('v')==self.versions[path] else 'no-cache',
                     'Vary':'Accept-Encoding','ETag':'W/"'+self.versions[path]+'"'}
            incoming=dict(scope.get('headers',[]))
            if incoming.get(b'if-none-match',b'').decode('latin-1')==headers['ETag']:
                return Response(status_code=304,headers=headers)
            from .combinations import json_payload
            raw,compressed=(self.site_css,self.site_css_gzip) if path=='site.css' else (self.site_js,self.site_js_gzip)
            response=json_payload(raw,Request(scope),compressed=compressed)
            response.headers.update(headers)
            response.headers['Content-Type']=('text/css' if path=='site.css' else 'text/javascript')+'; charset=utf-8'
            return response
        parts = PurePosixPath(path).parts
        # Keep only the retirement page and worker needed to release old clients.
        # Stale PWA files remain closed even if an older installer left them on disk.
        if parts and parts[0]=='mobile-monitor-app':
            if path not in {'mobile-monitor-app/index.html','mobile-monitor-app/login.html','mobile-monitor-app/sw.js'}:
                raise HTTPException(404)
            response = await super().get_response(path, scope)
            response.headers['Cache-Control'] = 'no-store'
            return response
        if path not in self.public_files:
            raise HTTPException(404)
        response = await super().get_response(path, scope)
        version = QueryParams(scope.get('query_string', b'').decode('latin-1')).get('v')
        current=(self.directory/path) if path in self.public_files else None
        raw=None
        if (response.status_code in (200, 304) and version and version == self.versions.get(path) and
                current):
            cached=self._asset(path)
            raw=cached[1]
            if cached[2].hex()[:20]==version:
                response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        # Images are already compressed. Keep range requests on FileResponse;
        # ordinary text responses reuse one gzip representation per public file.
        if current.suffix in {'.js','.css','.json','.svg'} and b'range' not in dict(scope.get('headers',[])):
            response.headers['Vary']='Accept-Encoding'
            if 'etag' in response.headers:
                response.headers['ETag']='W/'+response.headers['etag'].removeprefix('W/')
            if response.status_code==200:
                cached=self._asset(path)
                raw=cached[1]
                compressed=self._compressed.get(path)
                if compressed is None or compressed[0]!=cached[2]:
                    compressed=(cached[2],gzip.compress(raw,compresslevel=6,mtime=0))
                    self._compressed[path]=compressed
                from .combinations import json_payload
                result=json_payload(raw,Request(scope),compressed=compressed[1])
                result.headers.update({k:v for k,v in response.headers.items() if k not in {'content-length','accept-ranges'}})
                result.headers['Cache-Control']=response.headers.get('Cache-Control','no-cache')
                return result
        return response
