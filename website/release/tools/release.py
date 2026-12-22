import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, '/tmp/r101/payload')
from webapp.independent_control import verify_source, contract, sha
pkg = Path('/tmp/r101'); r99 = json.load(open('/tmp/r99/release.json'))
raw = (pkg/'payload/webapp/source-manifest.json').read_bytes()
files, _ = verify_source(pkg/'payload', sha(raw))
old = r99['additions']
rel = dict(id='wuyou28-web-r101-20261221', online_protocol=1, website_reference=r99['website_reference'],
    source_manifest=sha(raw), execution_contract=contract(files), additions=files,
    http_assets=json.load(open('/tmp/build/assets_r101.json')),
    supported_website_manifests=[r99['source_manifest']],
    supported_execution_contracts=[r99['execution_contract']],
    changed_from_r99=sorted(k for k in files if k in old and old[k]!=files[k]),
    added_from_r99=sorted(set(files)-set(old)), removed_from_r99=sorted(set(old)-set(files)))
(pkg/'release.json').write_text(json.dumps(rel, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
cc = [k for k in rel['execution_contract'] if rel['execution_contract'][k] != r99['execution_contract'][k]]
print('manifest', rel['source_manifest']); print('contract changes', cc)
