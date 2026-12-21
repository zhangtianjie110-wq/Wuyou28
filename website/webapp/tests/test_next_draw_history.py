"""Every hit maps to issue + 1, including repeats and the archive boundary."""
import hashlib
from datetime import datetime, timedelta, timezone
import json
import struct

import pytest

from webapp.next_draw_history import NextDrawHistory
from .test_website import site


@pytest.fixture
def successors(tmp_path):
    raw = struct.pack('<6H', 0, 0, 19, 999, 123, 0)
    (tmp_path / 'triples.bin').write_bytes(raw)
    (tmp_path / 'index.json').write_text(json.dumps(dict(
        first=1, last=6, historyHash=hashlib.sha256(raw).hexdigest())))
    base = int(datetime(2026,12,1,tzinfo=timezone(timedelta(hours=8))).timestamp())
    times = struct.pack('<6I', *(base + i * 210 for i in range(6)))
    (tmp_path / 'times.bin').write_bytes(times)
    (tmp_path / 'times-index.json').write_text(json.dumps(dict(
        first=1, last=6, historyHash=hashlib.sha256(raw).hexdigest(), sha256=hashlib.sha256(times).hexdigest())))
    return NextDrawHistory(tmp_path)


def test_corrupt_time_archive_is_rejected(successors, tmp_path):
    (tmp_path / 'times.bin').write_bytes(b'broken')
    with pytest.raises(ValueError, match='时间校验失败'):
        NextDrawHistory(tmp_path)


def test_corrupt_archive_is_rejected(successors, tmp_path):
    from webapp.draw_archive import archive
    (tmp_path / 'triples.bin').write_bytes(b'broken')
    archive.cache_clear()
    with pytest.raises(ValueError, match='校验失败'):
        NextDrawHistory(tmp_path)


def test_real_tail_updates_successors_and_omissions_without_modifying_source(successors,tmp_path):
    import sqlite3
    from types import SimpleNamespace
    cache=tmp_path/'website.sqlite3'
    with sqlite3.connect(cache) as db:
        db.execute('CREATE TABLE draws(nbr TEXT,time TEXT,number TEXT,result INTEGER)')
        db.executemany('INSERT INTO draws VALUES(?,?,?,?)',[
            ('6','2026-12-01 00:17:30','0+0+0=0',0),
            ('7','2026-12-01 00:21:00','0+0+0=0',0),
            ('8','2026-12-01 00:24:30','1+2+3=6',6)])
    before=cache.read_bytes()
    successors.refresh(SimpleNamespace(path=cache,full_history_path=None))
    summary=successors.summary()
    assert summary['last']==summary['total']==8
    assert summary['dimensions']['sum'][0]==dict(number=0,count=4,current=1,averageInterval=2,maxInterval=4)
    assert summary['dimensions']['tail'][6]['current']==0
    assert cache.read_bytes()==before


@pytest.mark.parametrize('conflict', [False, True])
def test_duplicate_tail_is_idempotent_or_rejected(successors, tmp_path, conflict):
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace
    path = tmp_path/'duplicate.sqlite'
    with closing(sqlite3.connect(path)) as database:
        database.execute('CREATE TABLE draws(nbr TEXT,time TEXT,number TEXT,result INTEGER)')
        for number in ['1+2+3', '3+2+1' if conflict else '1+2+3']:
            database.execute('INSERT INTO draws VALUES(?,?,?,?)', ('7','2026-12-01 00:21:00',number,6))
        database.commit()
    store = SimpleNamespace(path=path, full_history_path=None)
    if conflict:
        with pytest.raises(ValueError):
            successors.refresh(store)
        assert len(successors.values) == 6
    else:
        successors.refresh(store)
        assert len(successors.values) == 7


def test_real_tail_gap_fails_without_partial_publication(successors,tmp_path):
    import sqlite3
    from types import SimpleNamespace
    cache=tmp_path/'website.sqlite3'
    with sqlite3.connect(cache) as db:
        db.execute('CREATE TABLE draws(nbr TEXT,time TEXT,number TEXT,result INTEGER)')
        db.execute('INSERT INTO draws VALUES(?,?,?,?)',('8','2026-12-01 00:24:30','1+2+3=6',6))
    with pytest.raises(ValueError,match='缺期'):
        successors.refresh(SimpleNamespace(path=cache,full_history_path=None))
    assert len(successors.values)==6
    assert successors.summary()['last']==6


def test_public_omissions_uses_same_genuine_history_without_database_mutations(site,successors,monkeypatch):
    from webapp import next_draw_history
    monkeypatch.setattr(next_draw_history,'history',lambda store=None:successors)
    app,client=site
    with app.state.store.connect() as db:before='\n'.join(db.iterdump())
    response=client.get('/api/public/omissions')
    assert response.status_code==200
    result=response.json()
    assert result['last']==result['total']==6
    assert result['dimensions']['sum'][0]['current']==0
    with app.state.store.connect() as db:assert '\n'.join(db.iterdump())==before


def test_incremental_summary_matches_full_scan_after_each_validated_append(successors,tmp_path):
    import sqlite3
    from types import SimpleNamespace
    cache=tmp_path/'updates.sqlite3'
    store=SimpleNamespace(path=cache,full_history_path=None)
    with sqlite3.connect(cache) as db:
        db.execute('CREATE TABLE draws(nbr TEXT,time TEXT,number TEXT,result INTEGER)')
    successors.summary()  # Initialize the interval maxima just once.
    for issue,number in enumerate(('123','123','999','456','000','999','999'),7):
        total=sum(map(int,number))
        with sqlite3.connect(cache) as db:
            db.execute('INSERT INTO draws VALUES(?,?,?,?)',(str(issue),'2026-12-01 01:00:00','+'.join(number),total))
        successors._checked=0
        successors.refresh(store)
        before=cache.read_bytes()
        summary=successors.summary()
        for family,groups in successors.positions.items():
            for value,positions in enumerate(groups):
                full_max=max((b-a for a,b in zip(positions,positions[1:])),default=None)
                assert summary['dimensions'][family][value]['maxInterval']==full_max
        assert cache.read_bytes()==before


def test_interval_cache_is_owned_by_each_store_copy(successors,tmp_path,monkeypatch):
    import sqlite3
    from types import SimpleNamespace
    from webapp import next_draw_history as module
    monkeypatch.setattr(module,'_load',lambda:successors)
    monkeypatch.setattr(module,'_store_histories',{})
    copies=[]
    for label,number in (('first','999'),('second','123')):
        path=tmp_path/(label+'.sqlite3')
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE draws(nbr TEXT,time TEXT,number TEXT,result INTEGER)')
            db.execute('INSERT INTO draws VALUES(?,?,?,?)',('7','2026-12-01 01:00:00','+'.join(number),sum(map(int,number))))
        copies.append(module.history(SimpleNamespace(path=path,full_history_path=None)))
    assert copies[0].summary()['dimensions']['sum'][27]['maxInterval']==3
    assert copies[1].summary()['dimensions']['sum'][27]['maxInterval'] is None
    assert successors._interval_maxima is not None
    assert copies[0]._interval_maxima is not None and copies[1]._interval_maxima is not None
    assert successors.summary()['dimensions']['sum'][27]['maxInterval'] is None
    assert copies[0]._interval_maxima['sum'] is not copies[1]._interval_maxima['sum']


