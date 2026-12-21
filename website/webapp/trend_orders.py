"""Private accepted order totals for completed draw rows, amounts in cents."""
import json


def totals(store, issues):
    result = {issue:dict(amount=0,returned=None,count=0,pnl=0) for issue in issues}
    if not issues:return result
    with store.connect() as db:
        rows = db.execute('SELECT issue,amount,pnl,outcome,legs FROM web_task_orders '
                          "WHERE acceptance='ACCEPTED' AND delivery!='NOT_SENT' AND issue IN ("+
                          ','.join('?' for _ in issues)+')', issues).fetchall()
    pending = set()
    for row in rows:
        item=result[row['issue']]
        item['amount']+=row['amount'];item['count']+=len(json.loads(row['legs']))
        if row['pnl'] is None:pending.add(row['issue'])
        else:
            item['pnl']+=row['pnl']
            item['returned']=(item['returned'] or 0)+(row['amount']+row['pnl'] if row['outcome']=='HIT' else 0)
    for issue in pending:
        result[issue]['returned']=None
        result[issue]['pnl']=None
    return result
