"""Batch reads keep per-task bookkeeping from growing into per-task queries."""
import json
import time
from contextlib import contextmanager

from webapp.store import WebStore
from webapp.tests.test_website import site,login
from webapp.tests.legacy_task_fixture import CombinationSettings,save_task,registry,markets


def populate(store,count=50):
    from webapp.condition_universe import active_configurations
    keys=list(active_configurations())[:count]
    for index,key in enumerate(keys):
        config=CombinationSettings(key=key,entry='immediate').model_dump();identity=save_task(store,config)['id']
        with store.connect() as db:
            db.execute("INSERT INTO web_task_runs VALUES(?,?,0,?,'1','2','100',?,'audit')",(identity,'run-'+str(index),json.dumps({'combination':config}),time.time()))
            db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,amount,legs,
                settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,pnl,outcome)
                VALUES(?,?,'101',0,'1','2',100,?,'pan','2026-11-12','2026-11-12',?,'audit','SENT','ACCEPTED',-100,'MISS')''',
                (identity,'run-'+str(index),json.dumps([[markets(key)[0],100]]),10000+index))


def test_task_listing_batches_accounting_queries(tmp_path,monkeypatch):
    store=WebStore(tmp_path/'data');populate(store)
    original=store.connect;queries=[]
    @contextmanager
    def traced():
        with original() as db:
            db.set_trace_callback(queries.append)
            yield db
    monkeypatch.setattr(store,'connect',traced)
    tasks=store.tasks()
    assert len(tasks)==50 and all(task['bet_count']==1 and task['execution_note']=='audit' for task in tasks)
    assert sum(query.lstrip().upper().startswith('SELECT') for query in queries)<=7


