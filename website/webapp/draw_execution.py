"""Durable decisions from exact website draws and authenticated wager details."""
import json
import re

from .time_utils import now, parse_time
from app.simflight.modes import settle_mode, validate_legs, PAYOUT_LIMIT


def wager_snapshot(rows):
    return [(r['id'],r['run_id'],r['amount'],r['legs'],r['delivery'],r['acceptance'],
             r['actual_rule'],r['settlement_rule'],r['message_id'],r['bot_receipt_id'],
             r['account_id'],r['chat_id'],r['issue'],r['created_at']) for r in rows]


def issue_cohort(db,row):
    return [dict(item) for item in db.execute(
        "SELECT * FROM web_task_orders WHERE account_id=? AND chat_id=? AND issue=? AND delivery!='NOT_SENT' AND acceptance!='CANCELLED' ORDER BY id",
        (row['account_id'],row['chat_id'],row['issue'])) if not refund_evidence(dict(item))]


def recovery_held(db,row):
    from .draw_accounting import HELD
    found=db.execute('SELECT value FROM config WHERE key=?',
        ('web_order_recovery:'+row['account_id']+':'+row['chat_id']+':'+row['issue'],)).fetchone()
    return bool(found and json.loads(found[0]).get('status') in HELD)


def order_select():
    return ("SELECT web_task_orders.*, " + ', '.join(
        '(SELECT '+field+' FROM web_task_draw_results WHERE order_id=web_task_orders.id) AS strategy_'+field
        for field in ('outcome','pnl','actual')) +
        ", (SELECT json_extract(value,'$.source') FROM config WHERE key='web_draw_accounting:' || web_task_orders.id) AS settlement_source "
        ", (SELECT json_extract(details,'$.continuation_from_issue') FROM web_task_checks "
        "WHERE run_id=web_task_orders.run_id AND issue=web_task_orders.issue "
        "AND code IN ('rate_limit_resumed','execution_recovered') "
        "AND json_extract(details,'$.continuation_from_issue') IS NOT NULL "
        "ORDER BY id DESC LIMIT 1) AS continuation_from_issue FROM web_task_orders ")


def evaluate(store, draw_store, run, *, issue=None, include_frozen=False):
    """Compute eligible exact-draw decisions without modifying any ledger."""
    decisions=[]
    with store.connect() as db:
        rows=[dict(row) for row in db.execute(order_select()+
            "WHERE run_id=? AND delivery='SENT' AND acceptance='ACCEPTED' AND pnl IS NULL "
            "AND message_id>0 AND actual_rule=settlement_rule AND (bot_receipt_id>0 OR EXISTS "
            "(SELECT 1 FROM config WHERE key='web_recent_accept:' || web_task_orders.id)) "+
            ("" if include_frozen else "AND NOT EXISTS(SELECT 1 FROM web_task_draw_results WHERE order_id=web_task_orders.id)")+
            (' AND issue=?' if issue is not None else '')+' ORDER BY id',
            (run['run_id'],issue) if issue is not None else (run['run_id'],))]
    for row in rows:
        if row['strategy_outcome'] is not None and not include_frozen:continue
        draws=draw_store.draws(issue=row['issue'],page_size=1)['items']
        if len(draws)!=1 or draws[0]['nbr']!=row['issue']:continue
        draw=draws[0]
        try:
            stamp=parse_time(draw['time'])
            # Never use a future draw or a result dated before the wager.
            if stamp>now() or stamp<parse_time(row['created_at']):continue
            legs=json.loads(row['legs'])
            with store.connect() as db:
                if recovery_held(db,row):continue
                cohort=issue_cohort(db,row)
            if wager_snapshot([item for item in cohort if item['id']==row['id']])!=wager_snapshot([row]):continue
            if any(item['delivery']!='SENT' or item['acceptance']!='ACCEPTED' or
                   item['actual_rule']!=row['settlement_rule'] for item in cohort):continue
            for item in cohort:
                detail=json.loads(item['legs'])
                validate_legs(detail)
                if type(item['amount']) is not int or sum(stake for _,stake in detail)!=item['amount']:
                    raise ValueError('Order amount differs from its wager details')
            total=sum(item['amount'] for item in cohort)
            outcomes=[settle_mode(json.loads(item['legs']),{'display':draw['number']},row['settlement_rule'],
                                 issue_total=total,cap=False) for item in cohort]
            # A shared payout cap has no verified per-order allocation rule.
            if len(cohort)>1 and sum(item['amount']+result[1] for item,result in zip(cohort,outcomes))>PAYOUT_LIMIT:continue
            outcome,pnl=settle_mode(legs,{'display':draw['number']},row['settlement_rule'],issue_total=total,cap=len(cohort)==1)
        except (ValueError,TypeError,KeyError):continue
        decisions.append(dict(order_id=row['id'],run_id=run['run_id'],outcome=outcome,pnl=pnl,
                              actual=''.join(draw['number'].split()),draw_time=draw['time'],
                              cohort=wager_snapshot(cohort)))
    return decisions




def refund_evidence(row):
    """Recognize the durable full-cancellation record written by apply_receipts.

    Legacy orders store this receipt reference in the exact application note.
    This is recorded evidence, not a fresh read of the bot or an inferred loss.
    Any later conflict replaces that note and requires review again.
    """
    match=re.fullmatch(r'机器人确认取消并全额退款；回执 ([1-9][0-9]*)',row.get('note') or '')
    if (not match or row.get('outcome')!='REFUND' or row.get('pnl')!=0 or
            row.get('actual') not in ('',None) or not row.get('settled_at') or
            row.get('delivery')!='SENT' or row.get('acceptance')!='ACCEPTED' or
            not row.get('settlement_rule') or row.get('actual_rule')!=row['settlement_rule'] or
            not row.get('amount') or row['amount']<=0):return None
    sent=row.get('message_id') or 0;accepted=row.get('bot_receipt_id') or 0
    receipt=int(match[1])
    if not sent or not accepted or receipt<=max(sent,accepted):return None
    return dict(order_id=row['id'],issue=row['issue'],receipt_id=receipt,
                evidence='recorded_full_cancellation',refund_cents=row['amount'],
                financial=dict(outcome='REFUND',pnl_cents=0,actual=row.get('actual')),
                draw=dict(outcome=row.get('strategy_outcome'),pnl_cents=row.get('strategy_pnl'),
                          actual=row.get('strategy_actual')))


def comparison_problem(row):
    """Identify a disagreement without changing either source of evidence."""
    if row.get('strategy_outcome') is None:return None
    if refund_evidence(row):return None
    fields=[]
    if row['delivery']!='SENT' and not (row['delivery']=='LOCAL' and row.get('settlement_source')=='website_simulation'):
        fields.append('delivery')
    if row['acceptance']!='ACCEPTED':fields.append('acceptance')
    if row['actual_rule']!=row['settlement_rule']:fields.append('rule')
    invalid=bool(fields)
    if row['pnl'] is not None:
        if row['pnl']!=row['strategy_pnl']:fields.append('pnl')
        if row['outcome']!=row['strategy_outcome']:fields.append('outcome')
        if ''.join(str(row.get('actual') or '').split())!=row['strategy_actual']:fields.append('actual')
    if not fields:return None
    refund=row.get('outcome')=='REFUND' and row.get('pnl')==0
    return dict(order_id=row['id'],issue=row['issue'],
        category='acceptance_changed' if invalid else 'refund_after_draw' if refund else 'settlement_mismatch',
        fields=fields,amount_cents=row['amount'],
        delivery=row['delivery'],acceptance=row['acceptance'],
        expected_rule=row['settlement_rule'],actual_rule=row['actual_rule'],
        financial=dict(outcome=row.get('outcome'),pnl_cents=row.get('pnl'),actual=row.get('actual')),
        draw=dict(outcome=row['strategy_outcome'],pnl_cents=row['strategy_pnl'],actual=row['strategy_actual']))


def strategy_orders(orders):
    """Copies for progression only. Never expose theoretical profit as cash."""
    output=[]
    for row in orders:
        item=dict(row)
        if row.get('strategy_outcome') is not None:
            problem=comparison_problem(row)
            if problem and problem['category']=='acceptance_changed':
                raise ValueError('已推进订单的接单状态变化，请核对记录')
            if problem:
                raise ValueError('机器人结算与开奖计算不一致，请核对记录')
            # A positively recorded whole-order refund voids the wager. Keep
            # its money at zero; the frozen draw remains historical evidence.
            if not refund_evidence(row):
                item.update(outcome=row['strategy_outcome'],pnl=row['strategy_pnl'],actual=row['strategy_actual'])
        output.append(item)
    return output
