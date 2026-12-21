"""Create a minimal source deployment ZIP; never package runtime data or secrets."""
from pathlib import Path
import argparse
import ast
import hashlib
import json
import zipfile

ROOT = Path(__file__).resolve().parents[2]
LOCAL_PACKAGES = {'app', 'strategy_lab', 'webapp'}
EXCLUDED = {'tests', '__pycache__', 'previews'}
DEVELOPMENT_ONLY = {'redesign_sandbox.py', 'live_client_preview.py'}


def source_paths(root=ROOT):
    """Include transitive local imports, including imports inside runtime methods."""
    root = Path(root).resolve()
    paths = {p for p in (root/'webapp').rglob('*') if p.is_file()
             and not (set(p.relative_to(root/'webapp').parts) & EXCLUDED)
             and p.name not in DEVELOPMENT_ONLY
             and p.suffix not in {'.pyc', '.sqlite3', '.db', '.log', '.zip'}
             and p.name != 'source-manifest.json'}
    pending = [p for p in paths if p.suffix == '.py']
    scanned = set()

    def include(module):
        parts = module.split('.')
        if parts[0] not in LOCAL_PACKAGES:
            return
        target = root.joinpath(*parts)
        candidates = [target.with_suffix('.py'), target/'__init__.py']
        for candidate in candidates:
            if (not candidate.is_file() or candidate.name in DEVELOPMENT_ONLY
                    or set(candidate.relative_to(root).parts) & EXCLUDED):
                continue
            if candidate not in paths:
                paths.add(candidate)
                pending.append(candidate)
            for parent in candidate.relative_to(root).parents:
                init = root/parent/'__init__.py'
                if parent != Path('.') and init.is_file() and init not in paths:
                    paths.add(init)
                    pending.append(init)

    while pending:
        path = pending.pop()
        if path in scanned:
            continue
        scanned.add(path)
        package = path.relative_to(root).with_suffix('').parts[:-1]
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    include(alias.name)
            elif isinstance(node, ast.ImportFrom):
                base = '.'.join(package[:len(package)-node.level+1]) if node.level else ''
                module = '.'.join(part for part in (base, node.module) if part)
                include(module)
                for alias in node.names:
                    include(module+'.'+alias.name)
    return sorted(paths)


def build(output, *, root=ROOT):
    root = Path(root).resolve()
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    paths=source_paths(root)
    manifest={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    with zipfile.ZipFile(output,'x',zipfile.ZIP_DEFLATED) as archive:
        for p in paths:
            archive.write(p,p.relative_to(root).as_posix())
        archive.writestr('webapp/source-manifest.json',json.dumps(manifest,indent=2,ensure_ascii=False))
    report=dict(path=str(output),files=len(paths),bytes=output.stat().st_size,
                sha256=hashlib.sha256(output.read_bytes()).hexdigest())
    print(json.dumps(report,indent=2))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path,help='new ZIP path; existing files are never overwritten')
    build(parser.parse_args().output)
