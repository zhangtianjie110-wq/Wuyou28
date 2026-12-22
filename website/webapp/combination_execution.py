"""Historical combination identifiers and read-only ledger interpretation."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR
from functools import lru_cache
import json
from pathlib import Path

from app.simflight.modes import PAN, odds_for, validate_legs, PAYOUT_LIMIT
from . import simulation_pricing, tail_pricing


@lru_cache(maxsize=1)
def registry():
    source=(Path(__file__).parent/'combination_assets'/'combination-ids.js').read_text(encoding='utf-8')
    keys=json.loads(source.split('const keys=',1)[1].split(';',1)[0])
    class Names(dict):
        # Legacy IDs remain decodable for saved orders/tasks. New conditions
        # are validated lazily rather than inserted into a huge dictionary.
        def __contains__(self,key):
            from .condition_universe import all_configurations, active_configurations, historical_digit_number, historical_catalog_number
            return dict.__contains__(self,key) or key in active_configurations() or historical_digit_number(key) is not None or historical_catalog_number(key) is not None or key in all_configurations()
        def __getitem__(self,key):
            from .condition_universe import all_configurations, active_configurations, historical_digit_number, historical_catalog_number
            if key in active_configurations():return active_configurations()[key]['number']
            historical=historical_catalog_number(key) or historical_digit_number(key)
            if historical is not None:return historical
            if key in all_configurations():return all_configurations()[key]['number']
            return dict.__getitem__(self,key)
        def get(self,key,default=None):
            try:return self[key]
            except KeyError:return default
    return Names({key:'S'+str(index+1).zfill(4) for index,key in enumerate(keys)})


def markets(key):
    if key not in registry(): raise ValueError('组合不存在，请从策略中心重新选择')
    types,values=key.split(':');types,values=types.split(','),values.split('|')
    result=[]
    for kind,value in zip(types,values,strict=True):
        if kind=='tail':
            tail_pricing.selections(value);result.append('tail'+value);continue
        if kind in ('p0','p1','p2'): item='abc'[int(kind[1])]+value
        elif kind=='triple': item='abc'+value
        elif kind in ('ab','ac','bc'): item=kind+value
        elif kind=='army': item='三军'+value
        elif kind in ('shape','pattern','size','parity','sum'): item=value
        else:
            from .catalog1086 import item as extra_item
            item=extra_item(kind,value)
            if item is None:raise ValueError('此组合玩法尚无已验证的机器人执行协议')
        validate_legs([(item,100)]);result.append(item)
    if not result:raise ValueError('组合关数无效')
    return result


def check_paths(items,amount,*,capped=False):
    stakes={amount*100};prices=odds_for(PAN)
    for index,item in enumerate(items):
        next_stakes=set();returns=[]
        for stake in stakes:
            validate_legs([(item,stake)])
            rates=('3.3','6.6','15') if item.startswith('三军') else ('1.97','1.99') if item in ('大','小','单','双') else (prices[item],)
            for rate in rates:
                returned=int((Decimal(stake)*Decimal(rate)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
                if capped:returned=min(returned,PAYOUT_LIMIT)
                elif returned>PAYOUT_LIMIT:raise ValueError(f'第{index+1}关返还超过封顶')
                returns.append(returned)
                next_stake=(returned+50)//100*100
                if capped and index<len(items)-1:
                    from app.simflight.modes import selection_limit
                    next_stake=min(next_stake,selection_limit(items[index+1]))
                next_stakes.add(next_stake)
        stakes=next_stakes
    return min(returns)


@lru_cache(maxsize=8192)
def attempt_limit(key, research=False):
    """Use the lowest complete one-yuan return, including intermediate rounding."""
    from .condition_universe import configurations
    selected=configurations().get(key)
    if research and selected and selected.get('research1086'):return int(selected['odds'])
    returned=check_paths(markets(key),1)
    return int((Decimal(returned)*Decimal('.008')).to_integral_value(rounding=ROUND_FLOOR))


def progress(config,orders):
    from .draw_execution import strategy_orders
    orders=[row for row in orders if row.get('acceptance')!='CANCELLED']
    confirmed_pnl=sum(row['pnl'] for row in orders if row.get('pnl') is not None)
    pending=sum(row.get('strategy_outcome') is not None and row.get('pnl') is None for row in orders)
    virtual=bool(orders) and all(row.get('delivery')=='LOCAL' for row in orders)
    pnl_basis='simulation' if virtual else 'draw' if pending or any(row.get('settlement_source')=='website_draw_pan' for row in orders) else 'bot'
    orders=strategy_orders(orders)
    bet_count=sum(row.get('delivery')!='NOT_SENT' and row.get('acceptance')=='ACCEPTED' and row.get('outcome')!='REFUND' for row in orders)
    def base_amount(rounds):
        amount=config['amount']
        for change in config.get('_amount_changes',[]):
            if change['round']<=rounds:amount=change['amount']
        return amount*100
    if config.get('_research1086'):
        from .catalog1086 import progress as selected_progress
        state=selected_progress(config,orders,markets,base_amount,config.get('_attempt_limit'))
        return dict(pending_settlements=pending,confirmed_pnl=confirmed_pnl,pnl_basis=pnl_basis,bet_count=bet_count,budget_mode=config.get('budget_mode'),bet_limit=None,**state)
    items=markets(config['key']);leg=0;stake=base_amount(0);rounds=0;pnl=0;last=None;boundary=True;completed=False;fresh=0;attempts=0
    principal=config.get('budget_mode')=='principal'
    limit=config.get('_attempt_limit',attempt_limit(config['key'])) if principal else None
    principal_limit=config.get('_principal_limit',limit*config['amount']*100 if principal else None)
    # A single-leg confirmed win completes the strategy even when an older
    # version left an earlier unacknowledged wager. Stop exposure, but retain
    # the unknown order and partial progression for reconciliation. Multi-leg
    # combinations still require proof of the entire consecutive sequence.
    known_completion=len(items)==1 and any(
        row['delivery'] in ('SENT','LOCAL') and row['acceptance']=='ACCEPTED' and
        row.get('outcome')=='HIT' and row.get('pnl') is not None and
        row.get('amount',0)>0 and row['amount']+row['pnl']>0 and
        json.loads(row['legs'])==[[items[0],row['amount']]] for row in orders)
    repeated_prefixes=();reappeared_complete=False
    for order in orders:
        if order['delivery']=='NOT_SENT':continue
        if boundary:stake=base_amount(rounds)
        if leg==0 and order['acceptance']=='ACCEPTED' and order.get('outcome')!='REFUND':
            attempts+=1;fresh+=stake
        if order['acceptance']!='ACCEPTED' or order['pnl'] is None:return dict(wait=True,stop=('已达到累计止损' if config.get('entry')=='immediate' and config.get('loss') and -pnl>=int(Decimal(str(config['loss']))*100) else '组合全部关卡已命中，自动暂停' if known_completion else ''),note='等待模拟开奖' if virtual else '等待机器人回执或开奖',leg=leg,stake=stake,rounds=rounds,pnl=pnl,pending_issue=order['issue'],
            pending_settlements=pending,confirmed_pnl=confirmed_pnl,pnl_basis=pnl_basis,bet_count=bet_count,
            attempt_count=attempts,attempt_limit=limit,budget_mode=config.get('budget_mode','legacy'),bet_limit=config.get('bet_limit'),fresh_principal=fresh,principal_limit=principal_limit)
        expected=(tail_pricing.expand_mixed(items[leg],stake) if config.get('_simulation_rule')==tail_pricing.MIXED_RULE else
                  tail_pricing.expand(items[leg],stake) if config.get('_simulation_rule')==tail_pricing.RULE else [(items[leg],stake)])
        if json.loads(order['legs'])!=[list(v) for v in expected]:raise ValueError('逐关订单与组合账本不一致，请核对记录')
        if (last is not None and leg>0 and int(order['issue'])!=int(last)+1
                and order.get('continuation_from_issue')!=str(last)):
            raise ValueError('组合跨期不连续，已停止')
        from .condition_reappearance import advance as observe_reappearance
        repeated_prefixes,reappeared_complete=observe_reappearance(config,order,leg,repeated_prefixes)
        returned=stake+order['pnl'];pnl+=order['pnl'];last=order['issue']
        if order['outcome']=='REFUND':
            if returned!=stake:raise ValueError('返本金额不一致，请核对回执')
            boundary=False
        elif order['outcome']=='MISS':
            if returned!=0:raise ValueError('未中回执金额不一致')
            rounds+=1;leg=0;boundary=True
        elif order['outcome']=='HIT' and returned>0:
            if leg==len(items)-1:
                rounds+=1;leg=0;boundary=True;completed=True
                # A delayed win must still stop a run containing a later
                # unacknowledged order. Never let that order mask completion.
                break
            else:
                leg+=1;stake=(returned+50)//100*100;boundary=False
                if config.get('entry')=='immediate' and config.get('_simulation_rule') not in (simulation_pricing.RULE,tail_pricing.RULE,tail_pricing.MIXED_RULE):
                    from app.simflight.modes import selection_limit
                    stake=min(stake,selection_limit(items[leg]))
        else:raise ValueError('回执结果无法推进关卡')
        if reappeared_complete:break
    if boundary:stake=base_amount(rounds)
    stop='组合全部关卡已命中，自动暂停' if completed else ''
    if config.get('profit') and pnl>=int(Decimal(str(config['profit']))*100):stop='已达到累计止盈'
    if config.get('loss') and -pnl>=int(Decimal(str(config['loss']))*100):stop='已达到累计止损'
    if reappeared_complete:
        from .condition_reappearance import STOP_REASON
        stop=STOP_REASON
    if not stop and not principal and config.get('bet_limit') and bet_count>=config['bet_limit']:stop='已达到设置的投注次数'
    if not stop and boundary and principal and attempts>=limit:stop='已达到投注上限'
    if not stop and boundary and principal_limit is not None and fresh+stake>principal_limit:
        stop='已达到本次条件入场的新增本金上限'
    if config.get('_simulation_rule')==tail_pricing.MIXED_RULE:tail_pricing.expand_mixed(items[leg],stake)
    elif config.get('_simulation_rule')==tail_pricing.RULE:tail_pricing.expand(items[leg],stake)
    else:(simulation_pricing.validate if config.get('_simulation_rule')==simulation_pricing.RULE else validate_legs)([(items[leg],stake)])
    return dict(wait=False,stop=stop,leg=leg,stake=stake,rounds=rounds,pnl=pnl,last=last,market=items[leg],
                last_outcome=orders[-1]['outcome'] if orders else None,pending_settlements=pending,
                confirmed_pnl=confirmed_pnl,pnl_basis=pnl_basis,bet_count=bet_count,fresh_principal=fresh,
                principal_limit=principal_limit,attempt_count=attempts,attempt_limit=limit,budget_mode=config.get('budget_mode','legacy'),bet_limit=config.get('bet_limit'))

