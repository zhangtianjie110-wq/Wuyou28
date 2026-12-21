"""Notification evidence must stay read-only and refer to the exact current run."""
from webapp.store import WebStore
from webapp.execution_checks import record
from webapp.execution_state import current


def test_current_run_stop_evidence_is_stable_and_read_only(tmp_path):
    store=WebStore(tmp_path/'data')
    with store.connect() as db:
        db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(1,'synthetic',0,1,'paused',1000)")
        db.execute("INSERT INTO web_task_runs VALUES(1,'run-one',0,'{}','1','2','100',1000,'已达到止盈条件')")
    record(store,{'task_id':1,'run_id':'run-one'},'','stopped','已达到止盈条件')
    with store.connect() as db:
        before=list(db.iterdump())
    first=current(store)[1]
    assert first['run_id']=='run-one' and first['started_at']==1000
    assert first['stop_event']['note']=='已达到止盈条件'
    assert first['stop_event']['id']>0 and first['stop_event']['created']>0
    assert current(store)[1]['stop_event']==first['stop_event']
    with store.connect() as db:
        assert list(db.iterdump())==before
    # A later diagnostic check must not replace durable stop evidence.
    record(store,{'task_id':1,'run_id':'run-one'},'','checked','已核对历史回执')
    assert current(store)[1]['stop_event']==first['stop_event']
    with store.connect() as db:
        db.execute("UPDATE web_task_runs SET run_id='run-two',armed=1,note='' WHERE task_id=1")
        db.execute("UPDATE tasks SET state='running' WHERE id=1")
    second=current(store)[1]
    assert second['run_id']=='run-two' and second['stop_event'] is None
