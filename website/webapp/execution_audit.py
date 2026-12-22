"""Transactional execution evidence; readers never send commands or arm tasks."""
import json
import time


STAMP="(julianday('now')-2440587.5)*86400.0"


def install(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS web_execution_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL,
            run_id TEXT NOT NULL, order_id INTEGER, issue TEXT,
            event TEXT NOT NULL, observed_at REAL NOT NULL, detail TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS execution_task_page ON web_execution_events(task_id,id);
        CREATE TABLE IF NOT EXISTS web_draw_observations(
            issue TEXT PRIMARY KEY, draw_time TEXT NOT NULL, observed_at REAL NOT NULL);
    ''')
    db.execute('INSERT OR IGNORE INTO config VALUES(?,?)',('execution_audit_started_at',json.dumps(time.time())))
    # Triggers share the ledger transaction. A rollback cannot leave a success
    # event, and repeated receipt polls do not create duplicate transitions.
    triggers={
        'order_created':("AFTER INSERT ON web_task_orders",'',
            "NEW.task_id,NEW.run_id,NEW.id,NEW.issue,'ORDER_'||NEW.delivery,"+STAMP+",''"),
        'order_delivery':("AFTER UPDATE OF delivery ON web_task_orders","NEW.delivery IS NOT OLD.delivery",
            "NEW.task_id,NEW.run_id,NEW.id,NEW.issue,'ORDER_'||NEW.delivery,"+STAMP+",''"),
        'order_acceptance':("AFTER UPDATE OF acceptance,bot_receipt_id,actual_rule ON web_task_orders",
            'NEW.acceptance IS NOT OLD.acceptance OR NEW.bot_receipt_id IS NOT OLD.bot_receipt_id OR NEW.actual_rule IS NOT OLD.actual_rule',
            "NEW.task_id,NEW.run_id,NEW.id,NEW.issue,'ACCEPTANCE_'||NEW.acceptance,"+STAMP+",NEW.actual_rule"),
        'order_settlement':("AFTER UPDATE OF pnl,outcome ON web_task_orders",
            'NEW.pnl IS NOT NULL AND (NEW.pnl IS NOT OLD.pnl OR NEW.outcome IS NOT OLD.outcome)',
            "NEW.task_id,NEW.run_id,NEW.id,NEW.issue,'FINANCIAL_SETTLED',"+STAMP+",coalesce(NEW.outcome,'')"),
        'run_created':("AFTER INSERT ON web_task_runs",'NEW.armed=1',
            "NEW.task_id,NEW.run_id,NULL,NULL,'TASK_STARTED',"+STAMP+",''"),
        'run_armed':("AFTER UPDATE OF armed,run_id ON web_task_runs",
            'NEW.armed IS NOT OLD.armed OR (NEW.armed=1 AND NEW.run_id IS NOT OLD.run_id)',
            "NEW.task_id,NEW.run_id,NULL,NULL,CASE WHEN NEW.armed=1 THEN 'TASK_STARTED' ELSE 'TASK_STOPPED' END,"+STAMP+",substr(NEW.note,1,200)"),
    }
    for name,(on,when,values) in triggers.items():
        db.execute('CREATE TRIGGER IF NOT EXISTS audit_'+name+' '+on+(' WHEN '+when if when else '')+
                   ' BEGIN INSERT INTO web_execution_events(task_id,run_id,order_id,issue,event,observed_at,detail) VALUES('+values+'); END')
    db.execute('''CREATE TRIGGER IF NOT EXISTS audit_draw_verified AFTER INSERT ON web_task_draw_results
        BEGIN INSERT INTO web_execution_events(task_id,run_id,order_id,issue,event,observed_at,detail)
        SELECT task_id,run_id,id,issue,'DRAW_VERIFIED',NEW.recorded_at,NEW.outcome
        FROM web_task_orders WHERE id=NEW.order_id; END''')


def timeline(store,draw_store,identity,*,before=None,limit=100):
    """Own-workspace evidence only. No invented timestamps for pre-upgrade ACKs."""
    with store.connect() as db:
        if db.execute('SELECT 1 FROM tasks WHERE id=?',(identity,)).fetchone() is None:
            raise ValueError('任务不存在')
        clause=' AND id<?' if before is not None else ''
        params=(identity,before,limit+1) if before is not None else (identity,limit+1)
        rows=[dict(row) for row in db.execute('SELECT * FROM web_execution_events WHERE task_id=?'+clause+' ORDER BY id DESC LIMIT ?',params)]
        started=db.execute("SELECT value FROM config WHERE key='execution_audit_started_at'").fetchone()
    more=len(rows)>limit;items=rows[:limit]
    issues=list(dict.fromkeys(row['issue'] for row in items if row['issue']))
    observations=[]
    if issues:
        with draw_store.connect() as db:
            observations=[dict(row) for row in db.execute('SELECT * FROM web_draw_observations WHERE issue IN ('+','.join('?' for _ in issues)+')',issues)]
    return dict(items=list(reversed(items)),draw_observations=observations,
                recording_started_at=json.loads(started[0]) if started else None,
                has_more=more,next_before=items[-1]['id'] if more else None)
