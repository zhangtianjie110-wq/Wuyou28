"""Bounded-memory, incremental omission summaries for the complete archive.

The archive sync is append-only. Replacing it, filling gaps or changing its
record count unexpectedly rebuilds the snapshot. After an in-place historical
correction accompanying an append, delete all-omission-v1.json to force a rebuild.
Neither source database is modified.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from functools import lru_cache
from itertools import product
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import RLock

from .statistics import _omission_distribution, _omission_names

DIMENSIONS = ('number', 'shape', 'tail')
_lock = RLock()
_memo = {}


@lru_cache(maxsize=1)
def categories():
    return [(dimension, name, frequency) for dimension in DIMENSIONS
            for name, frequency in _omission_distribution(dimension).items()]


@lru_cache(maxsize=1)
def lookup():
    indices = {(dimension, name): index for index, (dimension, name, _) in enumerate(categories())}
    return {'+'.join(map(str, digits)): tuple(indices[dimension, name]
            for dimension in DIMENSIONS for name in _omission_names(sum(digits), digits, dimension))
            for digits in product(range(10), repeat=3)}


def empty():
    # Category slots: hits, last hit in this segment, maximum, gap sum, gap count.
    return dict(total=0, latest=None, first=None, segment=None, missing=0,
                slots=[[0, None, 0, 0, 0] for _ in categories()])


def finish_segment(state):
    last = int(state['latest']['nbr'])
    for slot in state['slots']:
        trailing = last - (slot[1] if slot[1] is not None else state['segment'] - 1)
        slot[2] = max(slot[2], trailing)


def append(state, rows):
    matches = lookup()
    for issue, stamp, expression in rows:
        issue = int(issue)
        previous = int(state['latest']['nbr']) if state['latest'] else None
        if previous is not None and issue <= previous:
            raise ValueError('History must be ordered by increasing issue')
        if previous is None or issue != previous + 1:
            if previous is not None:
                finish_segment(state)
                state['missing'] += issue - previous - 1
                for slot in state['slots']:
                    slot[1] = None
            state['segment'] = issue
        if state['first'] is None:
            state['first'] = issue
        key = expression.split('=')[0].replace(' ', '')
        for index in matches[key]:
            slot = state['slots'][index]
            gap = issue - (slot[1] if slot[1] is not None else state['segment'] - 1) - 1
            slot[2] = max(slot[2], gap)
            if slot[1] is not None:
                slot[3] += gap
                slot[4] += 1
            slot[0] += 1
            slot[1] = issue
        state['total'] += 1
        state['latest'] = dict(nbr=str(issue), time=stamp)
    return state


def summarize(state):
    dimensions = {dimension: [] for dimension in DIMENSIONS}
    for (dimension, name, frequency), slot in zip(categories(), state['slots']):
        current = (int(state['latest']['nbr']) -
                   (slot[1] if slot[1] is not None else state['segment'] - 1)) if state['total'] else None
        standard = 1000 / frequency
        dimensions[dimension].append(dict(
            name=name, current=current, current_lower_bound=bool(state['total'] and slot[1] is None),
            max_gap=max(slot[2], current) if current is not None else None,
            average_gap=round(slot[3] / slot[4], 1) if slot[4] else None,
            standard_interval=round(standard, 2),
            interval_multiple=round(current / standard, 2) if current is not None else None,
            hit_count=slot[0]))
    return dict(total=state['total'], limit=0, latest=state['latest'],
                missing_issues=state['missing'], dimensions=dimensions)


def fingerprint(path):
    result = []
    for candidate in (Path(path), Path(str(path) + '-wal')):
        try:
            info = candidate.stat()
            result.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
        except FileNotFoundError:
            result.append(None)
    return result


def connect(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=30)


def save(path, payload):
    descriptor, temporary = tempfile.mkstemp(prefix='.all-omission-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(payload, stream, ensure_ascii=False)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def archive_state(archive, snapshot):
    signature = fingerprint(archive)
    saved = None
    try:
        saved = json.loads(snapshot.read_text(encoding='utf-8'))
        if (saved['version'] != 1 or saved['archive'] != str(archive) or
                len(saved['state']['slots']) != len(categories())):
            saved = None
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if saved and saved['signature'] == json.loads(json.dumps(signature)):
        return saved['state']
    with closing(connect(archive)) as db:
        db.execute('BEGIN')
        first, last, count = db.execute('SELECT MIN(issue), MAX(issue), COUNT(*) FROM draws').fetchone()
        state = empty()
        if saved and saved['signature'][0][:2] == list(signature[0][:2]):
            prior = saved['state']
            previous = int(prior['latest']['nbr']) if prior['latest'] else 0
            # A contiguous append can be processed in O(new draws).
            if (first == prior['first'] and last is not None and last > previous and
                    count - prior['total'] == last - previous):
                state = prior
        after = int(state['latest']['nbr']) if state['latest'] else 0
        append(state, db.execute('SELECT issue,draw_time,number FROM draws WHERE issue>? ORDER BY issue', (after,)))
    save(snapshot, dict(version=1, archive=str(archive), signature=signature, state=state))
    return state


def merged_rows(db, recent):
    """Cache wins overlaps, without materializing the archive in memory."""
    cache = iter(sorted(recent.items()))
    pending = next(cache, None)
    for issue, stamp, number in db.execute('SELECT issue,draw_time,number FROM draws ORDER BY issue'):
        while pending and pending[0] < issue:
            yield pending[1]
            pending = next(cache, None)
        if pending and pending[0] == issue:
            yield pending[1]
            pending = next(cache, None)
        else:
            yield issue, stamp, number
    while pending:
        yield pending[1]
        pending = next(cache, None)


def all_omission(store):
    from .full_history_analytics import archive_path
    archive = archive_path()
    if not archive.is_file():
        raise FileNotFoundError('完整历史库未找到，无法统计全部期数')
    snapshot = Path(store.path).parent / 'all-omission-v1.json'
    key = (str(archive), str(Path(store.path).resolve()))
    with _lock:
        signatures = (fingerprint(archive), fingerprint(store.path))
        if key in _memo and _memo[key][0] == signatures:
            return deepcopy(_memo[key][1])
        with closing(connect(store.path)) as db:
            recent = {int(issue): (int(issue), stamp, expression) for issue, stamp, expression
                      in db.execute('SELECT nbr,time,number FROM draws')}
        if archive.is_file():
            state = deepcopy(archive_state(archive, snapshot))
            last = int(state['latest']['nbr']) if state['latest'] else 0
            overlap = {issue: row for issue, row in recent.items() if issue <= last}
            with closing(connect(archive)) as db:
                db.execute('BEGIN')
                historic = {issue: expression.split('=')[0].replace(' ', '')
                            for issue, stamp, expression in db.execute(
                                'SELECT issue,draw_time,number FROM draws WHERE issue>=? AND issue<=?',
                                (min(overlap, default=last), last))}
                differs = any(historic.get(issue) != row[2].split('=')[0].replace(' ', '')
                              for issue, row in overlap.items())
                if differs:
                    state = append(empty(), merged_rows(db, recent))
                else:
                    if last in recent:
                        state['latest']['time'] = recent[last][1]
                    append(state, (recent[issue] for issue in sorted(recent) if issue > last))
        result = summarize(state)
        # Usually one website per process. Bound the memo if used by tooling.
        if len(_memo) >= 4:
            _memo.clear()
        _memo[key] = signatures, result
        return deepcopy(result)
