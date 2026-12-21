import hashlib, json, sys, tempfile
from pathlib import Path
payload = Path(sys.argv[1]); keys = dict(json.load(open('/tmp/r99/release.json'))['http_assets'], **{'/web/': ''})
sys.path.insert(0, str(payload))
from fastapi.testclient import TestClient
from webapp.server import create_app
from webapp.vault import MemoryVault
tmp = Path(tempfile.mkdtemp())
app = create_app(tmp/'site', vault=MemoryVault(b'k'*32), background=False, legacy_history=tmp/'legacy.db',
                 account_vault_factory=lambda root, identity: MemoryVault())
out = {}
with TestClient(app) as c:
    for path in keys:
        r = c.get(path, headers={'Accept-Encoding': 'identity'})
        assert r.status_code == 200, (path, r.status_code)
        out[path] = hashlib.sha256(r.content).hexdigest()
diff = [k for k in keys if keys[k] != out[k]]
print('differs from R99:', diff)
json.dump(out, open(sys.argv[2], 'w'), indent=2)
