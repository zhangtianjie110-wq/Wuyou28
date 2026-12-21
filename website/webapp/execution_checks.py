"""Account-local decision evidence. No protocol or financial writes."""
from contextlib import nullcontext
import json
import time


def record(store, run, issue, code, note, details=None, *, db=None):
    payload=json.dumps(details or {},ensure_ascii=False,sort_keys=True)
    with (store.connect() if db is None else nullcontext(db)) as db:
        # Keep a change of reason, without one duplicate every polling second.
        previous=db.execute('SELECT code,note,details FROM web_task_checks WHERE run_id=? AND issue=? ORDER BY id DESC LIMIT 1',
                            (run['run_id'],str(issue))).fetchone()
        if previous and tuple(previous)==(code,note,payload):return
        db.execute('INSERT INTO web_task_checks(task_id,run_id,issue,code,note,details,created) VALUES(?,?,?,?,?,?,?)',
                   (run['task_id'],run['run_id'],str(issue),code,note,payload,time.time()))


def page(store, identity, *, before=None, limit=25):
    with store.connect() as db:
        total=db.execute('SELECT count(*) FROM web_task_checks WHERE task_id=?',(identity,)).fetchone()[0]
        clause=' AND id<?' if before is not None else ''
        values=(identity,before,limit+1) if before is not None else (identity,limit+1)
        rows=db.execute('SELECT * FROM web_task_checks WHERE task_id=?'+clause+' ORDER BY id DESC LIMIT ?',values).fetchall()
        selected=rows[:limit]
        pairs=list(dict.fromkeys((row['run_id'],row['issue']) for row in selected))
        orders={}
        if pairs:
            query=' OR '.join('(run_id=? AND issue=?)' for _ in pairs)
            for order in db.execute('SELECT run_id,issue,id,delivery,acceptance,outcome,pnl,note, '
                                    "(SELECT json_extract(value,'$.source') FROM config WHERE key='web_draw_accounting:' || web_task_orders.id) AS settlement_source, "
                                    '(SELECT outcome FROM web_task_draw_results WHERE order_id=web_task_orders.id) AS strategy_outcome '
                                    'FROM web_task_orders WHERE '+query+' ORDER BY id',
                                    [value for pair in pairs for value in pair]):
                item=dict(order)
                pair=(item.pop('run_id'),item.pop('issue'))
                orders.setdefault(pair,[]).append(item)
        items=[]
        for row in selected:
            item=dict(row);item['details']=json.loads(item['details'])
            # Current delivery/receipt evidence is separate from the earlier decision.
            item['orders']=orders.get((row['run_id'],row['issue']),[])
            items.append(item)
    more=len(rows)>limit
    return dict(items=items,total=total,has_more=more,next_before=items[-1]['id'] if more else None)
