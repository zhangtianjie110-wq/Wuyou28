import sqlite3
from concurrent.futures import ThreadPoolExecutor

from webapp.store import WebStore
from .samples import draw


def test_retention_new_duplicate_out_of_order_and_restart(tmp_path):
    store=WebStore(tmp_path)
    store.save_draws([draw(n) for n in range(1,50004)])
    assert store.draws()['total']==50000
    assert store.draws(issue='3')['total']==0
    assert store.draws(issue='4')['total']==1
    store.save_draws([draw(50004),draw(50004),draw(2)])
    assert store.draws()['total']==50000
    assert store.draws(issue='4')['total']==0
    assert store.draws(issue='5')['total']==1
    assert WebStore(tmp_path).draws()['total']==50000


def test_retention_import_startup_and_concurrent_sync(tmp_path):
    store=WebStore(tmp_path/'web')
    source=tmp_path/'source.sqlite3'
    with sqlite3.connect(source) as db:
        db.execute('CREATE TABLE yu28_draws(nbr TEXT,draw_time TEXT,number TEXT,combination TEXT)')
        db.executemany('INSERT INTO yu28_draws VALUES(?,?,?,?)',[(str(n),'2026-11-10 10:00:00','1+2+3=6','小双') for n in range(1,50004)])
    store.import_history(source)
    assert store.draws()['total']==50000
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda n:store.save_draws([draw(n)]),range(50004,50014)))
    assert store.draws()['total']==50000
    assert store.draws(issue='13')['total']==0 and store.draws(issue='14')['total']==1
    # Existing installations over the cap are trimmed when opening the store.
    with store.connect() as db:db.execute("INSERT INTO draws VALUES('1','','1+2+3=6','小双',6)")
    assert WebStore(tmp_path/'web').draws()['total']==50000
    with sqlite3.connect(source) as db:assert db.execute('SELECT count(*) FROM yu28_draws').fetchone()[0]==50003
