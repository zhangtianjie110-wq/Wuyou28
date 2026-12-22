"""Build the R109 package from the R108 package plus this repository's webapp/app sources.

usage: python build_r109.py <unpacked R108 package> <unpacked R107 package> <output directory>

R109 installs on top of R107, R108 or an earlier R109 build (replaced the same day): all are accepted, and rollback returns to whichever was installed.
"""
import hashlib, json, re, shutil, subprocess, sys
from pathlib import Path

base, older_base, out = (Path(a).resolve() for a in sys.argv[1:4])
repo = Path(__file__).resolve().parents[3]
here = repo / 'website/release/r109'
sha = lambda b: hashlib.sha256(b).hexdigest()
EARLIER_BUILDS = ['b245e020ff4de9694b5144e1203951b26b46ad97d6e194a07163c0b0d4dee64d',
                  '4504e397d08c3b6b1aeec677e5fed5581b03cb39b398c3b2c10b678ed1e8d3ad',
                  'b6433d0bd6d64ffe752067e398a80c9b356cbf37f8576a59fd21da74feec56f1']
dump = lambda v, **k: (json.dumps(v, indent=2, **k) + '\n').encode()
if out.exists(): raise SystemExit('output exists: %s' % out)
shutil.copytree(base, out, ignore=shutil.ignore_patterns('__pycache__', 'R108*.md', 'README.md', 'SHA256SUMS.txt'))
old, older = (json.loads((p / 'release.json').read_bytes()) for p in (base, older_base))
assert old['id'].startswith('wuyou28-web-r108-') and older['id'].startswith('wuyou28-web-r107-')

# payload: every tracked source, plus the data files that only live in the package
tracked = subprocess.run(['git', '-c', 'core.quotepath=off', 'ls-files', 'website/webapp', 'website/app'], cwd=repo,
                         capture_output=True, text=True, check=True).stdout.split('\n')
rel = [n[len('website/'):] for n in tracked if n]
rel = [n for n in rel if not n.startswith('webapp/tests/') and n != 'webapp/source-manifest.json']
shutil.rmtree(out / 'payload')          # start empty: removed files must not stay
for n in rel:
    (out / 'payload' / n).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(repo / 'website' / n, out / 'payload' / n)
package_only = {'webapp/combination_model.json', 'webapp/simulation-history-v1/times.bin', 'webapp/simulation-history-v1/triples.bin'}
for n in package_only: shutil.copyfile(base / 'payload' / n, out / 'payload' / n)
files = {n: sha((out / 'payload' / n).read_bytes()) for n in sorted(set(rel) | package_only)}
present = {p.relative_to(out / 'payload').as_posix() for p in (out / 'payload').rglob('*') if p.is_file()}
assert present - {'webapp/source-manifest.json'} == set(files), present ^ set(files)
raw = dump(files, sort_keys=True)
(out / 'payload/webapp/source-manifest.json').write_bytes(raw)

sys.path.insert(0, str(out / 'payload')); sys.dont_write_bytecode = True
from webapp.independent_control import contract, verify_source
from webapp.web_client import mount_web
from fastapi import FastAPI
from fastapi.testclient import TestClient
checked, _ = verify_source(out / 'payload', sha(raw))
assert contract(checked) == old['execution_contract'] == older['execution_contract'], 'execution contract changed'
app = FastAPI(); mount_web(app); client = TestClient(app)
page = client.get('/')
css = client.get(re.search(r'/web/desktop\.css\?v=\w+', page.text)[0]).text
urls = ['/'] + re.findall(r'(?:src|href)="(/web/[^"]+)"', page.text) + re.findall(r'url\((/web/[^)]+)\)', css)
assert {u.split('?')[0][5:] for u in urls[1:]} == {n[11:] for n in files if n.startswith('webapp/web/')} - {'index.html'}
assets = {u: sha(client.get(u).content) for u in urls}
assets.update({u: files['webapp/static/' + u.split('/')[-1]] for u in old['http_assets'] if 'webapp/static/' + u.split('/')[-1] in files})
diff = lambda was: dict(changed=sorted(k for k in checked if k in was and was[k] != checked[k]),
    added=sorted(set(checked) - set(was)), removed=sorted(set(was) - set(checked)))
release = dict(id='wuyou28-web-r109-20261223', online_protocol=1, website_reference=old['website_reference'],
    source_manifest=sha(raw), execution_contract=contract(checked), additions=checked, http_assets=assets,
    supported_website_manifests=[old['source_manifest'], older['source_manifest'], *EARLIER_BUILDS], supported_execution_contracts=[old['execution_contract']],
    from_r108=diff(old['additions']), from_r107=diff(older['additions']))
(out / 'release.json').write_bytes(dump(release, ensure_ascii=False))

# The scripts are kept in release/r109; only the checksums of what they run are filled in here.
for n in ('engine_release.py', 'online_release.py', 'tests/test_engine_e2e.py', 'tests/test_interrupted.py', 'README.md', 'R109部署说明.md'):
    shutil.copyfile(here / n, out / n)
for n in ('update.ps1', 'rollback.ps1'):
    text = (here / n).read_bytes().decode()
    for name in ('release.json', 'engine_release.py', 'online_release.py'):
        text, found = re.subn(r"('%s' = ')[0-9a-f]{64}'" % re.escape(name), lambda m: m[1] + sha((out / name).read_bytes()) + "'", text)
        assert found == 1, (n, name)
    (out / n).write_bytes(text.encode())
for junk in list(out.rglob('__pycache__')): shutil.rmtree(junk)
names = sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file())
(out / 'SHA256SUMS.txt').write_bytes(''.join(f'{sha((out / n).read_bytes())}  {n}\n' for n in names).encode())
for n in names + ['SHA256SUMS.txt']:                     # keep the tooling (not the payload) in the repository
    if not n.startswith('payload/'):
        (here / n).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(out / n, here / n) if (here / n) != (out / n) else None
print('from R108', release['from_r108'], len(files), 'files')
