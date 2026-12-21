from contextlib import closing
from datetime import datetime,timedelta
import sqlite3

import pytest

from webapp.tests.real_history_source import RealHistorySource


def make_sources(tmp_path, archive_issues=range(1,9), cache_issues=range(6,11)):
    archive,cache = tmp_path/'archive.sqlite3',tmp_path/'cache.sqlite3'
    def row(i):
        return i,(datetime(2026,11,14)+timedelta(minutes=i)).isoformat(' '),'1+2+3',6
    with closing(sqlite3.connect(archive)) as db,db:
        db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)',[row(i) for i in archive_issues])
    with closing(sqlite3.connect(cache)) as db,db:
        db.execute('CREATE TABLE draws(nbr TEXT PRIMARY KEY,time TEXT,number TEXT,result INTEGER)')
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)',[(str(i),t,n+'='+str(v),v) for i,t,n,v in map(row,cache_issues)])
    return archive,cache


def test_real_history_merges_continuously_without_changing_sources_or_times(tmp_path):
    archive,cache = make_sources(tmp_path)
    before = archive.read_bytes(),cache.read_bytes()
    source = RealHistorySource(archive,cache,limit=7)
    assert [r[0] for r in source.rows] == list(range(4,11))
    assert source.rows[-1][1] == '2026-11-14 00:10:00'
    assert source.first == 1 and source.archive_count == 8
    assert '10' in source.label() and '2026-11-14 00:10' in source.label()
    assert before == (archive.read_bytes(),cache.read_bytes())


@pytest.mark.parametrize('archive_issues,cache_issues',[(range(1,9),range(10,12)),([1,2,4],range(5,7))])
def test_real_history_rejects_archive_and_tail_gaps(tmp_path,archive_issues,cache_issues):
    archive,cache = make_sources(tmp_path,archive_issues,cache_issues)
    with pytest.raises(ValueError,match='缺期'):
        RealHistorySource(archive,cache)


def test_real_history_rejects_different_real_numbers_on_overlap(tmp_path):
    archive,cache = make_sources(tmp_path)
    with closing(sqlite3.connect(cache)) as db,db:
        db.execute("UPDATE draws SET number='2+2+3=7',result=7 WHERE nbr='7'")
    with pytest.raises(ValueError,match='不一致'):
        RealHistorySource(archive,cache)


def test_website_store_uses_shared_archive_discovery(tmp_path,monkeypatch):
    from webapp.full_history_analytics import archive_path
    from webapp.store import WebStore
    archive,cache = make_sources(tmp_path)
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB',str(archive))
    store = WebStore(tmp_path/'web')
    assert store.full_history_path == archive_path() == archive
    assert store._full_history_ready()
