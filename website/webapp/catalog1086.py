"""Frozen catalog adapter. No databases, network calls, or execution side effects."""
from decimal import Decimal


def pair(option):
    p=option.split(':');kind=p[0]
    if kind=='digit':return 'p'+p[1],p[2]
    if kind in ('ballsize','ballparity','ballcombo'):
        suffix={'ballsize':'size','ballparity':'parity','ballcombo':'shape'}[kind]
        value=(('小','大')[int(p[2])] if kind=='ballsize' else ('双','单')[int(p[2])] if kind=='ballparity'
               else ('小','大')[int(p[2][0])]+('双','单')[int(p[2][1])])
        return 'p'+p[1]+suffix,value
    if kind=='combo':return 'shape',('小','大')[int(p[1][0])]+('双','单')[int(p[1][1])]
    if kind=='size':return kind,('小','大')[int(p[1])]
    if kind=='parity':return kind,('双','单')[int(p[1])]
    if kind=='pattern':return kind,('对子','顺子','豹子')[int(p[1])]
    if kind=='extreme':return kind,'极小' if p[1]=='small' else '极大'
    if kind in ('dragon','tiger','tie'):return 'dragon',{'dragon':'龙','tiger':'虎','tie':'合'}[kind]
    if kind=='edge':return ('edge','边') if len(p)==1 else ('side','大边' if p[1]=='large' else '小边')
    if kind=='middle':return kind,'中'
    if kind=='triple':return kind,p[1].zfill(3)
    if kind in ('ab','ac','bc'):return kind,p[1].zfill(2)
    if kind=='sum':return kind,str(int(p[1]))
    raise ValueError('未知研究玩法')


def feature_fields(balls,total):
    out={'size':'大' if total>=14 else '小','parity':'单' if total%2 else '双',
         'extreme':'极小' if total<=5 else '极大' if total>=22 else '',
         'dragon':'龙' if balls[0]>balls[2] else '虎' if balls[0]<balls[2] else '合',
         'edge':'边' if total<=9 or total>=18 else '',
         'side':'小边' if total<=9 else '大边' if total>=18 else '',
         'middle':'中' if 10<=total<=17 else ''}
    for i,n in enumerate(balls):
        size='大' if n>=5 else '小';parity='单' if n%2 else '双'
        out.update({f'p{i}size':size,f'p{i}parity':parity,f'p{i}shape':size+parity})
    return out


def item(kind,value):
    if kind[:2] in ('p0','p1','p2') and len(kind)>2:return 'abc'[int(kind[1])]+value
    if kind in ('extreme','dragon','edge','side','middle'):return value
    return None


def price(kind,value):
    if kind[:2] in ('p0','p1','p2') and len(kind)>2:
        return 1990 if kind.endswith(('size','parity')) else 4980 if value in ('大双','小单') else 3320
    return {'extreme':17800,'dragon':9980 if value=='合' else 2200,'edge':2269,'side':4538,'middle':1780}[kind]




def progress(config,orders,markets,base_amount,limit):
    """Replay only newly frozen1086 runs; old runs keep their original engine."""
    from app.simflight.modes import selection_limit, validate_legs
    items=markets(config['key']);leg=config.get('_entry_leg',0);stake=base_amount(0);wallet=0;rounds=0;fresh=0;pnl=0;last=None;done=False
    if type(leg) is not int or not 0<=leg<len(items):raise ValueError('入场关卡无效，请核对记录')
    from .mean_period_stop import RULE
    timed=config.get('_stop_rule')==RULE
    deadline=config.get('_period_round',{}).get('end_issue') if timed else None
    cap=None if timed else config['_principal_limit'];attempts=0;last_outcome=None
    for order in orders:
        if order['delivery']=='NOT_SENT':continue
        if order['acceptance']!='ACCEPTED' or order['pnl'] is None:
            return dict(wait=True,stop='',note='等待机器人回执或开奖',leg=leg,stake=stake,rounds=rounds,pnl=pnl,
                        pending_issue=order['issue'],last=last,last_outcome=last_outcome,
                        attempt_count=attempts,attempt_limit=limit,fresh_principal=fresh,principal_limit=cap,
                stop_rule=config.get('_stop_rule'),period_round=config.get('_period_round'))
        if deadline is not None and int(order['issue'])>deadline:raise ValueError('订单超过冻结止损期限，请核对记录')
        import json
        if json.loads(order['legs'])!=[[items[leg],stake]]:raise ValueError('逐关订单与组合账本不一致，请核对记录')
        if last is not None and leg and int(order['issue'])!=int(last)+1 and order.get('continuation_from_issue')!=str(last):raise ValueError('组合跨期不连续，已停止')
        topup=max(0,stake-wallet)
        if cap is not None and fresh+topup>cap:raise ValueError('历史订单已超过冻结本金上限，请核对记录')
        fresh+=topup;attempts+=int((leg==0 or last is None) and topup>0)
        returned=stake+order['pnl'];pnl+=order['pnl'];wallet=returned;last=order['issue'];last_outcome=order['outcome']
        if last_outcome=='REFUND':
            if returned!=stake:raise ValueError('返本金额不一致')
        elif last_outcome=='MISS':
            if returned:raise ValueError('未中回执金额不一致')
            rounds+=1;leg=0;stake=base_amount(rounds)
        elif last_outcome=='HIT' and returned>0:
            if leg==len(items)-1:done=True;rounds+=1;break
            leg+=1;stake=min((returned+50)//100*100,selection_limit(items[leg]))
        else:raise ValueError('回执结果无法推进关卡')
    stop='组合全部关卡已命中，自动暂停' if done else ''
    if not stop and not timed and config.get('_current_round') and limit is not None and attempts>=limit and leg==0:
        stop='已达到本轮剩余投注次数上限'
    if not stop and cap is not None and (fresh>=cap or fresh+max(0,stake-wallet)>cap):stop='已达到本次条件入场的新增本金上限'
    if not stop and deadline is not None and last is not None and int(last)>=deadline:stop='已达到冻结平均间隔止损期限'
    if config.get('profit') and pnl>=int(Decimal(str(config['profit']))*100):stop='已达到累计止盈'
    if config.get('loss') and -pnl>=int(Decimal(str(config['loss']))*100):stop='已达到累计止损'
    if not stop:validate_legs([(items[leg],stake)])
    return dict(wait=False,stop=stop,leg=leg,stake=stake,rounds=rounds,pnl=pnl,last=last,market=items[leg],last_outcome=last_outcome,
                attempt_count=attempts,attempt_limit=limit,fresh_principal=fresh,principal_limit=cap,
                stop_rule=config.get('_stop_rule'),period_round=config.get('_period_round'))
