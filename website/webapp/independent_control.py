"""Version pointers and process locks. No database or task mutations."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile

PROTOCOL = 1
MANIFEST = 'webapp/source-manifest.json'
# Shared persistence and execution semantics cannot change underneath a pinned
# worker. Such releases need a separate engine migration, not an online UI update.
CONTRACT_FILES = (
    'app/yu28_store.py', 'app/simflight/modes.py', 'webapp/store.py',
    'webapp/accounts.py', 'webapp/history.py', 'webapp/local_algorithms.py',
    'webapp/simulation_worker.py', 'webapp/simulation_remote.py',
    'webapp/combination_execution.py', 'webapp/service.py', 'webapp/balance_history.py',
    'webapp/execution_audit.py', 'webapp/task_progress.py', 'webapp/execution_checks.py',
    'webapp/draw_execution.py',
    'webapp/simulation_pricing.py', 'webapp/tail_pricing.py', 'webapp/access.py',
    'webapp/condition_universe.py', 'webapp/update_guard.py', 'webapp/limits.py',
    'webapp/full_history_analytics.py', 'webapp/condition_selection.json',
    'webapp/condition_legacy_selection.json', 'webapp/combination_model.json',
    'webapp/combination_assets/combination-ids.js',
)


def sha(content):
    return hashlib.sha256(content).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def atomic(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.pointer-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            json.dump(value, stream, indent=2)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def contained(root, name):
    if not isinstance(name, str) or '\\' in name:
        raise ValueError('Invalid source path')
    path = (Path(root)/name).resolve()
    if not path.is_relative_to(Path(root).resolve()) or path == Path(root).resolve():
        raise ValueError('Source path escapes installation')
    return path


def verify_source(source, expected=None):
    source = Path(source)
    raw = (source/MANIFEST).read_bytes()
    if expected is not None and sha(raw) != expected:
        raise ValueError('Source manifest identity mismatch')
    files = json.loads(raw)
    if not isinstance(files, dict) or 'webapp/server.py' not in files:
        raise ValueError('Incomplete source manifest')
    for name, digest in files.items():
        path = contained(source, name)
        if not path.is_file() or sha(path.read_bytes()) != digest:
            raise ValueError('Source checksum mismatch: '+name)
    # Do not let an untracked Python file override a manifested import.
    for package in ('webapp', 'app', 'strategy_lab'):
        for path in (source/package).rglob('*.py'):
            if path.relative_to(source).as_posix() not in files:
                raise ValueError('Untracked Python source: '+str(path))
    return files, sha(raw)


def contract(files):
    missing = set(CONTRACT_FILES)-files.keys()
    if missing: raise ValueError('Incomplete execution contract: '+str(sorted(missing)))
    return {name:files[name] for name in CONTRACT_FILES}


def runtime(root):
    value = read(Path(root)/'independent/runtime.json')
    if value.get('protocol') != PROTOCOL:
        raise ValueError('Unsupported independent runtime protocol')
    value['worker_path'] = contained(root, value['worker_source'])
    return value


def website_pointer(root):
    value = read(Path(root)/'independent/website.json')
    if value.get('protocol') != PROTOCOL or not isinstance(value.get('generation'), str) or not value['generation']:
        raise ValueError('Invalid website pointer')
    contained(root, value['source'])
    return value


@contextmanager
def process_lock(path):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open('a+b')
    try:
        stream.seek(0); stream.write(b'0'); stream.flush(); stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        stream.close()
