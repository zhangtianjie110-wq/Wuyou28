"""Read-only reconstruction of one saved run's strategy decision, never a sender."""
import json
import time

from .combination_execution import progress
from .draw_execution import evaluate,order_select,comparison_problem,refund_evidence
from .draw_schedule import draw_status
from .service import age_seconds


def verify_task(store,draw_store,identity):
    with store.connect() as db:
        task=db.execute('SELECT id,state FROM tasks WHERE id=?',(identity,)).fetchone()
        if task is None:raise ValueError('任务不存在')
        run=db.execute('SELECT * FROM web_task_runs WHERE task_id=?',(identity,)).fetchone()
        if run is None:
            return dict(task_id=identity,read_only=True,execution_allowed=False,decision='not_started',task_state=task['state'])
        run=dict(run);settings=json.loads(run['settings'])
        if not settings.get('combination'):raise ValueError('此验证仅支持组合任务')
        orders=[dict(row) for row in db.execute(order_select()+"WHERE run_id=? AND delivery!='NOT_SENT' ORDER BY id",(run['run_id'],))]
    decisions=evaluate(store,draw_store,run)
    by_id={item['order_id']:item for item in decisions}
    projected=[]
    for row in orders:
        item=dict(row)
        if row['id'] in by_id:
            proof=by_id[row['id']]
            item.update(strategy_outcome=proof['outcome'],strategy_pnl=proof['pnl'],strategy_actual=proof['actual'])
        projected.append(item)
    result=dict(task_id=identity,read_only=True,execution_allowed=False,checked_at=time.time(),
                scope='saved_run_draw_progression',checks_not_performed=['live_mode','balance','entry_signal','transport'],
                task_state=task['state'],armed=bool(run['armed']),evaluated_decisions=decisions,
                orders_in_saved_run=len(orders),
                comparison_problems=[problem for row in projected if (problem:=comparison_problem(row))],
                recorded_refunds=[proof for row in projected if (proof:=refund_evidence(row))],
                pending_financial_settlements=sum(row['pnl'] is None and row['acceptance']=='ACCEPTED' for row in orders))
    latest=draw_store.draws(page_size=1)['items']
    _,stamp=draw_store.cached('kj',limit=1)
    result['source']=dict(last_issue=latest[0]['nbr'] if latest else None,cache_fresh=age_seconds(stamp)<=30,
                          scheduled_wait=draw_status(latest[0] if latest else None,timestamp=time.time())['expected'])
    try:
        state=progress(settings['combination'],projected)
        result.update(decision='stop' if state.get('stop') else 'wait' if state['wait'] else 'continue',
                      reason=state.get('stop') or state.get('note',''),progress=state)
    except ValueError as error:
        result.update(decision='review',reason=str(error))
    return result
