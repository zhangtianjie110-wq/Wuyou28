"""The website's source files, with every local module they import (release tests and fingerprints)."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL_PACKAGES = {'app', 'webapp'}
EXCLUDED = {'tests', '__pycache__'}


def source_paths(root=ROOT):
    """Include transitive local imports, including imports inside runtime methods."""
    root = Path(root).resolve()
    paths = {p for p in (root/'webapp').rglob('*') if p.is_file()
             and not (set(p.relative_to(root/'webapp').parts) & EXCLUDED)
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
            if (not candidate.is_file()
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
