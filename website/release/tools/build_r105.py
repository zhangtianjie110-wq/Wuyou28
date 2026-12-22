"""Build the R105 package from the R104 package plus this repository's webapp/app sources.

usage: python build_r105.py <unpacked R104 package> <unpacked R103 package> <output directory>

R105 installs on top of R103 or R104: both manifests are accepted, and rollback returns to whichever was installed.
"""
import hashlib, json, re, shutil, subprocess, sys
from pathlib import Path

base, r103, out = (Path(a).resolve() for a in sys.argv[1:4])
repo = Path(__file__).resolve().parents[3]
here = repo / 'website/release/r105'
sha = lambda b: hashlib.sha256(b).hexdigest()
dump = lambda v, **k: (json.dumps(v, indent=2, **k) + '\n').encode()
if out.exists(): raise SystemExit('output exists: %s' % out)
shutil.copytree(base, out, ignore=shutil.ignore_patterns('__pycache__', 'R104*.md', 'README.md', 'SHA256SUMS.txt'))
old, older = (json.loads((p / 'release.json').read_bytes()) for p in (base, r103))
assert old['id'].startswith('wuyou28-web-r104-') and older['id'].startswith('wuyou28-web-r103-')

# payload: every tracked source, plus the data files that only live in the package
tracked = subprocess.run(['git', '-c', 'core.quotepath=off', 'ls-files', 'website/webapp', 'website/app'], cwd=repo,
                         capture_output=True, text=True, check=True).stdout.split('\n')
rel = [n[len('website/'):] for n in tracked if n]
rel = [n for n in rel if not n.startswith('webapp/tests/') and n != 'webapp/source-manifest.json']
for n in rel:
    (out / 'payload' / n).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(repo / 'website' / n, out / 'payload' / n)
package_only = {'webapp/combination_model.json', 'webapp/simulation-history-v1/times.bin',
                'webapp/simulation-history-v1/triples.bin', 'webapp/combination_assets/history.js'}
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
urls = ['/'] + re.findall(r'(?:src|href)="(/web/[^"]+)"', page.text)
assets = {u: sha(client.get(u).content) for u in urls}
for u, h in old['http_assets'].items():
    if '?' in u or u in assets: continue
    assets[u] = files['webapp/static/' + u.split('/')[-1]] if u.startswith('/static/') else sha(client.get(u).content)
assert {u.split('?')[0] for u in assets} == {u.split('?')[0] for u in old['http_assets']}
diff = lambda was: dict(changed=sorted(k for k in checked if k in was and was[k] != checked[k]),
    added=sorted(set(checked) - set(was)), removed=sorted(set(was) - set(checked)))
release = dict(id='wuyou28-web-r105-20261222', online_protocol=1, website_reference=old['website_reference'],
    source_manifest=sha(raw), execution_contract=contract(checked), additions=checked, http_assets=assets,
    supported_website_manifests=[old['source_manifest'], older['source_manifest']], supported_execution_contracts=[old['execution_contract']],
    from_r104=diff(old['additions']), from_r103=diff(older['additions']))
(out / 'release.json').write_bytes(dump(release, ensure_ascii=False))

def swap(name, *pairs):
    p = out / name; b = p.read_bytes()
    for a, c in pairs:
        assert a.encode() in b, (name, a); b = b.replace(a.encode(), c.encode())
    p.write_bytes(b)
swap('engine_release.py', ('R104 idle-only engine migration on top of R103: website fixes, percentages use odds everywhere, sign-in tells a disabled account so.',
     'R105 idle-only engine migration on top of R103 or R104: new draw animation (number reels). Website front end only on top of R104.'),
     ('R104 install', 'R105 install'), ('draws added after R104', 'draws added after R105'), ('is not R104', 'is not R105'), ('R104 UPDATE', 'R105 UPDATE'))
tools = [(sha((base / n).read_bytes()), sha((out / n).read_bytes())) for n in ('release.json', 'engine_release.py')]
swap('update.ps1', *tools, ('web-r104-', 'web-r105-'), ('R104 WEB', 'R105 WEB'))
swap('rollback.ps1', *tools, ('web-r104-', 'web-r105-'), ('the R104 update backup', 'the R105 update backup'))
swap('tests/test_engine_e2e.py', ('R103 -> R104', 'R103 or R104 -> R105'), ('web-r104-test', 'web-r105-test'))
for n in ('update.ps1', 'rollback.ps1', 'engine_release.py'): assert b'R104' not in (out / n).read_bytes().replace(b'R103 or R104', b'').replace(b'on top of R104', b''), n
for n in ('README.md', 'R105部署说明.md'): shutil.copyfile(here / n, out / n)
for junk in list(out.rglob('__pycache__')): shutil.rmtree(junk)
names = sorted(p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file())
(out / 'SHA256SUMS.txt').write_bytes(''.join(f'{sha((out / n).read_bytes())}  {n}\n' for n in names).encode())
for n in names + ['SHA256SUMS.txt']:                     # keep the tooling (not the payload) in the repository
    if not n.startswith('payload/'):
        (here / n).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(out / n, here / n) if (here / n) != (out / n) else None
print('from R104', release['from_r104'], 'from R103', release['from_r103'], len(files), 'files')
