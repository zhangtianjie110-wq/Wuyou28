"""Build R101 payload: tracked webapp/app sources (no tests) + R99 data assets."""
import hashlib, json, shutil, subprocess, sys
from pathlib import Path
repo = Path('/home/user/wuyou28'); r99 = Path('/tmp/r99/payload'); out = Path(sys.argv[1])
if out.exists(): shutil.rmtree(out)
tracked = subprocess.run(['git','ls-files','website/webapp','website/app'],cwd=repo,capture_output=True,text=True,check=True).stdout.split('\n')
files = {}
for name in filter(None, tracked):
    rel = name[len('website/'):]
    if rel.startswith('webapp/tests/') or rel == 'webapp/source-manifest.json': continue
    files[rel] = repo/name
for rel in ['webapp/combination_model.json','webapp/simulation-history-v1/times.bin','webapp/simulation-history-v1/triples.bin','webapp/combination_assets/history.js']:
    files[rel] = r99/rel
for rel, src in files.items():
    dst = out/rel; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(src, dst)
manifest = {rel: hashlib.sha256((out/rel).read_bytes()).hexdigest() for rel in sorted(files)}
(out/'webapp/source-manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True)+'\n', encoding='utf-8')
old = json.loads((r99/'webapp/source-manifest.json').read_text())
print('files', len(manifest), 'r99', len(old))
print('changed', sorted(k for k in manifest if k in old and old[k]!=manifest[k]))
print('added', sorted(set(manifest)-set(old)))
print('removed', sorted(set(old)-set(manifest)))
