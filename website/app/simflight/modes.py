"""Versioned receiver rules supplied by the operator on 2026-11-06.

Prices include stake. Keep the old CA_FULL_20261104 rules in core untouched.
Only markets already supported by the task picker can be submitted.
"""
from decimal import Decimal, ROUND_HALF_UP
import re


PAN = 'CA_PAN_20261106'
FULL20 = 'CA_20_20261106'
FULL28 = 'CA_28_20261106'
FULL32 = 'CA_32_20261106'
MODES = {PAN: '满赔网盘模式', FULL20: '满赔2.0模式',
         FULL28: '满赔2.8模式', FULL32: '满赔3.2模式'}
BASIC = frozenset(('大', '小', '单', '双'))
COMBINATIONS = frozenset(('大单', '大双', '小单', '小双'))
SHAPES = frozenset(('对子', '顺子', '豹子'))
COMBINATION_MARKETS = frozenset(
    [f'{ball}{digit}' for ball in 'abc' for digit in range(10)]
    + [f'三军{digit}' for digit in range(10)]
    + [f'abc{number:03d}' for number in range(1000)]
    + [f'{positions}{number:02d}' for positions in ('ab','ac','bc') for number in range(100)])
EXTRA_MARKETS = frozenset(('极大','极小','龙','虎','合','边','大边','小边','中')) | frozenset(ball+v for ball in 'abc' for v in ('大','小','单','双','大双','小单','小双','大单'))
COMBINATION_MARKETS = COMBINATION_MARKETS | EXTRA_MARKETS
ISSUE_LIMIT = 2_000_000  # cents
PAYOUT_LIMIT = 8_888_800
THRESHOLD20 = 200_100


def mode_label(rule):
    return MODES.get(rule, '旧版规则（历史兼容）' if rule == 'CA_FULL_20261104' else '未指定模式')


def odds_for(rule):
    if rule not in MODES:
        raise ValueError('赔率模式无效')
    basic, low, high, pair, straight = {
        PAN: ('1.99', '3.71', '4.32', '3.6', '20'),
        FULL20: ('2', '4.76', '4.32', '3.69', '20'),
        FULL28: ('2.84', '6.77', '6.33', '3.69', '16'),
        FULL32: ('3.2', '7', '6.5', '3.69', '16'),
    }[rule]
    values = {**dict.fromkeys(BASIC, basic), '大双': low, '小单': low,
              '大单': high, '小双': high, '对子': pair, '顺子': straight, '豹子': '99'}
    for n, value in enumerate(('1000', '316', '160', '97', '64.5', '46', '35',
                                '27', '22', '18', '15.6', '14.3', '13.5', '13.2')):
        values[str(n)] = values[str(27-n)] = value
    values.update({f'{ball}{digit}': '9.96' if rule == FULL28 else '9.98'
                   for ball in 'abc' for digit in range(10)})
    values.update({f'三军{digit}': '3.3' for digit in range(10)})
    values.update({f'abc{number:03d}': '928' for number in range(1000)})
    values.update({f'{positions}{number:02d}': '93' for positions in ('ab','ac','bc') for number in range(100)})
    if rule==PAN:
        values.update({'极大':'17.8','极小':'17.8','龙':'2.2','虎':'2.2','合':'9.98','边':'2.269','大边':'4.538','小边':'4.538','中':'1.78'})
        for ball in 'abc':
            values.update({ball+v:'1.99' for v in ('大','小','单','双')})
            values.update({ball+v:'4.98' if v in ('大双','小单') else '3.32' for v in ('大双','小单','小双','大单')})
    return values


def selection_limit(item):
    if re.fullmatch(r'[abc](?:大|小|单|双|大双|小单|小双|大单)',item):return 300000
    if item in ('极大','极小'):return 100000
    if item in ('龙','虎','合','边','大边','小边','中'):return 200000
    if re.fullmatch(r'[abc][0-9]', item): return 200_000
    if re.fullmatch(r'三军[0-9]', item): return 100_000
    if re.fullmatch(r'abc[0-9]{3}', item): return 20_000
    if re.fullmatch(r'(?:ab|ac|bc)[0-9]{2}', item): return 20_000
    return (1_000_000 if item in BASIC else 500_000 if item in COMBINATIONS else
            100_000 if item in ('对子', '顺子') else 10_000)


def validate_legs(legs):
    if not isinstance(legs, (list, tuple)) or not 1 <= len(legs) <= 2:
        raise ValueError('投注明细无效')
    supported = odds_for(PAN)
    for item, stake in legs:
        if item not in supported or type(stake) is not int or stake % 100 or not 100 <= stake <= selection_limit(item):
            raise ValueError('投注金额超出该玩法限额，请查看规则')
    if sum(stake for _, stake in legs) > ISSUE_LIMIT:
        raise ValueError('当期投注合计不能超过20000')


def mode_events(actual, rule):
    match = re.fullmatch(r'\s*([0-9])\s*\+\s*([0-9])\s*\+\s*([0-9])\s*=\s*([0-9]{1,2})\s*',
                         str(actual.get('display', '')) if isinstance(actual, dict) else '')
    if not match:
        raise ValueError('模式结算需要完整的ABC开奖数字')
    a, b, c, total = map(int, match.groups())
    if a+b+c != total or rule not in MODES:
        raise ValueError('开奖数字或赔率模式无效')
    size, parity = ('大' if total >= 14 else '小'), ('单' if total % 2 else '双')
    events = {str(total), size, parity, size+parity}
    digits = {a, b, c}
    if len(digits) == 1:
        events.add('豹子')
    elif len(digits) == 2:
        events.add('对子')
    elif max(digits)-min(digits) == 2 or (rule in (FULL28, FULL32) and digits in ({0, 8, 9}, {0, 1, 9})):
        events.add('顺子')
    return events, digits, total


def settle_mode(legs, actual, rule, *, issue_total=None, cap=True):
    """Settle the frozen mode; threshold uses the whole account's issue stake."""
    validate_legs(legs)
    events, digits, total = mode_events(actual, rule)
    balls=re.findall(r'[0-9]', actual['display'].split('=')[0])
    events.update(f'{ball}{value}' for ball,value in zip('abc',balls,strict=True))
    events.add('abc'+''.join(balls))
    events.update(positions+balls[i]+balls[j] for positions,i,j in (('ab',0,1),('ac',0,2),('bc',1,2)))
    events.update('三军'+value for value in balls)
    if rule==PAN:
        from webapp.catalog1086 import feature_fields
        fields=feature_fields(list(map(int,balls)),total)
        events.update(v for k,v in fields.items() if k[:2] not in ('p0','p1','p2') and v)
        events.update('abc'[int(k[1])]+v for k,v in fields.items() if k[:2] in ('p0','p1','p2'))
    amount = sum(stake for _, stake in legs)
    if issue_total is None:
        issue_total = amount
    if type(issue_total) is not int or issue_total < amount:
        raise ValueError('当期投注合计无效')
    odds = odds_for(rule)
    returned, results = 0, []
    for item, stake in legs:
        standard = item in BASIC or item in COMBINATIONS
        refund = ((rule in (PAN, FULL20) and item in BASIC and total in (0, 27)) or
                  (rule == FULL20 and item in COMBINATIONS and total in (13, 14) and item in events) or
                  # In FULL28, special draws refund only a selected leg that
                  # actually matches the draw. A losing leg remains a loss;
                  # refunding every leg would incorrectly turn mixed bets into
                  # an all-refund result.
                  (rule == FULL28 and standard and item in events and
                   (total in (13, 14) or bool(events & SHAPES))) or
                  (rule == FULL32 and standard and (total in (13, 14) or bool(digits & {0, 9}))))
        if refund:
            returned += stake
            results.append('REFUND')
        elif item in events:
            price = odds[item]
            if item.startswith('三军'):
                count = re.findall(r'[0-9]', actual['display'].split('=')[0]).count(item[-1])
                price = ('3.3', '6.6', '15')[count-1]
            if item in BASIC and total in (13, 14):
                if rule == PAN:
                    price = '1.97'
                elif rule == FULL20 and issue_total > THRESHOLD20:
                    price = '1.98'
            returned += int((Decimal(stake)*Decimal(price)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            results.append('HIT')
        else:
            results.append('MISS')
    outcome = 'HIT' if 'HIT' in results else 'REFUND' if all(value == 'REFUND' for value in results) else 'MISS'
    return outcome, (min(returned, PAYOUT_LIMIT) if cap else returned)-amount


