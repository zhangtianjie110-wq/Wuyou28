from contextlib import closing
import json
import random
import sqlite3
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest

from webapp import all_omission as module
from webapp.full_history_analytics import omission, rows
from webapp.statistics import summarize_omission


def record(issue, rng):
    digits = [rng.randrange(10) for _ in range(3)]
    return issue, '2026-11-12 02:00:00', '+'.join(map(str, digits)), sum(digits)


@pytest.fixture
def history(tmp_path, monkeypatch):
    archive, cache = tmp_path/'archive.sqlite3', tmp_path/'website.sqlite3'
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
    with closing(sqlite3.connect(cache)) as db, db:
        db.execute('CREATE TABLE draws(nbr TEXT PRIMARY KEY,time TEXT,number TEXT,result INTEGER)')
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB', str(archive))
    module._memo.clear()
    return archive, SimpleNamespace(path=cache)


def add(archive, store, issues, cache_issues=()):
    rng = random.Random(177)
    with closing(sqlite3.connect(archive)) as db, db:
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)', [record(i, rng) for i in issues])
    with closing(sqlite3.connect(store.path)) as db, db:
        db.executemany('INSERT OR REPLACE INTO draws VALUES(?,?,?,?)',
                       [(str(i), t, f'{n}={v}', v) for i,t,n,v in [record(i,rng) for i in cache_issues]])


def assert_matches(store):
    actual = omission(store, 0, 'all')
    expected_rows = rows(store)
    for dimension in module.DIMENSIONS:
        expected = summarize_omission(expected_rows, None, dimension)
        assert actual['dimensions'][dimension] == expected['items']
        for key in ('total','latest','missing_issues'):
            assert actual[key] == expected[key]
        assert omission(store, 0, dimension)['items'] == expected['items']
    return actual


@pytest.mark.parametrize('issues,cache', [([],[]), ([1],[]), (range(1,300),range(295,311)),
                                        ([1,2,5,6,7,11],[3,8,12,15])])
def test_streaming_matches_existing_semantics(history, issues, cache):
    archive, store = history
    add(archive, store, issues, cache)
    before = archive.read_bytes(), store.path.read_bytes()
    assert_matches(store)
    assert before == (archive.read_bytes(), store.path.read_bytes())


def test_archive_append_uses_saved_aggregate_and_newest_cache(history, monkeypatch):
    archive, store = history
    add(archive, store, range(1,151), range(151,157))
    assert_matches(store)
    module._memo.clear()  # Exercise the on-disk snapshot, as after a restart.
    with closing(sqlite3.connect(store.path)) as cache, closing(sqlite3.connect(archive)) as db, db:
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)',
                       [(int(i),t,n.split('=')[0],v) for i,t,n,v in cache.execute('SELECT * FROM draws')])
    add(archive, store, [], range(157,160))
    original = module.append
    visited = []
    def tracked(state, source):
        def observe():
            for row in source:
                visited.append(int(row[0]))
                yield row
        return original(state, observe())
    monkeypatch.setattr(module, 'append', tracked)
    result = assert_matches(store)
    assert result['total'] == 159
    assert visited == list(range(151,160))


def test_gap_fill_and_archive_replacement_rebuild(history):
    archive, store = history
    add(archive, store, [1,2,4,5])
    assert assert_matches(store)['missing_issues'] == 1
    add(archive, store, [3,6])
    assert assert_matches(store)['missing_issues'] == 0
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute('DELETE FROM draws WHERE issue>2')
    assert assert_matches(store)['total'] == 2


def test_corrupt_snapshot_rebuild_and_cache_results_cannot_be_mutated(history):
    archive, store = history
    add(archive, store, range(1,10))
    result = assert_matches(store)
    result['dimensions']['number'].clear()
    assert len(omission(store,0,'all')['dimensions']['number']) == 28
    snapshot = store.path.parent/'all-omission-v1.json'
    snapshot.write_text('{broken',encoding='utf-8')
    module._memo.clear()
    assert_matches(store)
    assert json.loads(snapshot.read_text(encoding='utf-8'))['state']['total'] == 9


def test_parallel_first_requests_and_snapshot_have_no_open_file_locks(history):
    archive, store = history
    add(archive, store, range(1,301), range(301,304))
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: omission(store,0,'all'),range(3)))
    assert results[0] == results[1] == results[2]
    assert_matches(store)
    archive.rename(archive.with_suffix('.moved'))
    store.path.rename(store.path.with_suffix('.moved'))


def test_accumulator_random_segments_all_categories():
    rng = random.Random(195)
    for _ in range(20):
        source = [record(i,rng) for i in range(1,400) if rng.random() > .06]
        state = module.empty()
        split = len(source)//2
        module.append(state, (source_row[:3] for source_row in source[:split]))
        module.append(state, (source_row[:3] for source_row in source[split:]))
        actual = module.summarize(state)
        expected_rows = [dict(nbr=str(i),time=t,number=n,result=v) for i,t,n,v in reversed(source)]
        for dimension in module.DIMENSIONS:
            assert actual['dimensions'][dimension] == summarize_omission(expected_rows,None,dimension)['items']
