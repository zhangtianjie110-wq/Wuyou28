"""Replay contention, late corrections and bounded account-private read work."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import json
import gzip
import hashlib
from threading import Event

import pytest

from webapp import task_progress
from webapp.execution_checks import page, record
from webapp.store import WebStore
from webapp.tests.test_task_read_performance import populate


def test_execution_page_uses_one_order_query(tmp_path,monkeypatch):
    store=WebStore(tmp_path);populate(store,count=2)
    identity=1;run=dict(task_id=identity,run_id='run-0')
    for issue in range(102,132):record(store,run,issue,'waiting','等待')
    record(store,run,101,'sent','已发送')
    record(store,run,101,'accepted','已接单')
    original=store.connect;queries=[]
    @contextmanager
    def traced():
        with original() as db:
            db.set_trace_callback(queries.append);yield db
    monkeypatch.setattr(store,'connect',traced)
    result=page(store,identity,limit=25)
    assert result['total']==32 and len(result['items'])==25 and result['has_more']
    assert sum(q.lstrip().upper().startswith('SELECT') for q in queries)==3
    assert all(item['orders'][0]['id']==1 for item in result['items'][:2])
    assert all(item['orders']==[] for item in result['items'][2:])


def test_progress_recomputes_only_changed_runs_and_honors_rollback(tmp_path,monkeypatch):
    store=WebStore(tmp_path/'data');populate(store)
    calls=[];original=task_progress.progress
    def counted(config,orders):
        calls.append(config['key']);return original(config,orders)
    monkeypatch.setattr(task_progress,'progress',counted)
    first=task_progress.current(store);assert len(calls)==50
    assert task_progress.current(store)==first and len(calls)==50
    with store.connect() as db:db.execute('UPDATE web_task_orders SET note=note')
    assert task_progress.current(store)==first and len(calls)==50
    with store.connect() as db:
        row=db.execute('SELECT * FROM web_task_orders ORDER BY id LIMIT 1').fetchone()
        identity=row['task_id'];order=row['id']
        db.execute("UPDATE web_task_orders SET outcome='REFUND',pnl=0 WHERE id=?",(order,))
    changed=task_progress.current(store)
    assert len(calls)==51 and changed[identity]['rounds']==0
    assert all(changed[key]==value for key,value in first.items() if key!=identity)
    with pytest.raises(ValueError,match='rollback'):
        with store.connect() as db:
            db.execute("UPDATE web_task_orders SET outcome='MISS',pnl=-100 WHERE id=?",(order,))
            raise ValueError('rollback')
    assert task_progress.current(store)==changed and len(calls)==51
    changed[identity]['rounds']=999
    assert task_progress.current(store)[identity]['rounds']==0
    with store.connect() as db:
        run=db.execute('SELECT * FROM web_task_runs WHERE task_id=?',(identity,)).fetchone()
        settings=json.loads(run['settings']);settings['combination']['loss']=1
        db.execute('UPDATE web_task_runs SET settings=? WHERE task_id=?',(json.dumps(settings),identity))
    task_progress.current(store);assert len(calls)==52
    with store.connect() as db:db.execute('DELETE FROM web_task_orders WHERE id=?',(order,))
    assert task_progress.current(store)[identity]['rounds']==0 and len(calls)==53


def test_draw_corrections_invalidate_progress_without_crossing_accounts(tmp_path):
    first=WebStore(tmp_path/'first');second=WebStore(tmp_path/'second')
    populate(first,count=1);populate(second,count=1)
    original=task_progress.current(first);assert task_progress.current(second)==original
    with first.connect() as db:
        row=db.execute('SELECT * FROM web_task_orders').fetchone()
        db.execute("UPDATE web_task_orders SET actual_rule='pan' WHERE id=?",(row['id'],))
        db.execute("INSERT INTO web_task_draw_results VALUES(?,'MISS',-100,'000','2026-11-12',0)",(row['id'],))
    assert 'note' in task_progress.current(first)[row['task_id']]
    assert task_progress.current(second)==original
    with first.connect() as db:
        db.execute("UPDATE web_task_orders SET actual='000' WHERE id=?",(row['id'],))
    assert task_progress.current(first)[row['task_id']]['pnl']==-100
    with first.connect() as db:
        db.execute("UPDATE web_task_draw_results SET pnl=0,outcome='REFUND' WHERE order_id=?",(row['id'],))
    assert 'note' in task_progress.current(first)[row['task_id']]
    with first.connect() as db:db.execute('DELETE FROM web_task_draw_results WHERE order_id=?',(row['id'],))
    assert task_progress.current(first)[row['task_id']]['pnl']==-100
    assert task_progress.current(WebStore(first.root))==task_progress.current(first)
