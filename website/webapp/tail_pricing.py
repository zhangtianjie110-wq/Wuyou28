"""Frozen local tail pricing: inverse integer sum odds, exact cent allocation."""
from fractions import Fraction
from functools import lru_cache
import re

from .simulation_pricing import PRICES, exact, payout

RULE = 'WEB_TAIL_20261130_R45'
MIXED_RULE = 'WEB_SUM_TAIL_20261204'


def selections(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]', value):
        raise ValueError('尾数须为0～9')
    return tuple(str(n) for n in range(int(value), 28, 10))


@lru_cache(maxsize=10)
def weights(value):
    inverse = tuple(Fraction(1, int(PRICES[int(n)])) for n in selections(value))
    total = sum(inverse)
    return tuple(w / total for w in inverse)


def odds(value):
    return 1 / sum(Fraction(1, int(PRICES[int(n)])) for n in selections(value))


def allocate(value, stake):
    exact(stake)
    if stake < 100 or stake % 100:
        raise ValueError('模拟金额须为至少1元的整数')
    quotas = [stake * w for w in weights(value)]
    amounts = [q.numerator // q.denominator for q in quotas]
    remaining = stake - sum(amounts)
    # Stable ties favor the lower sum. Every cent belongs to exactly one sum.
    ranked = sorted(range(len(quotas)), key=lambda i: (-(quotas[i]-amounts[i]), i))
    for i in ranked[:remaining]:
        amounts[i] += 1
    if not all(amounts):
        raise ValueError('模拟金额不足以分配所有和值')
    return list(zip(selections(value), amounts, strict=True))


def validate(legs):
    if not isinstance(legs, (list, tuple)) or len(legs) not in (2, 3):
        raise ValueError('尾数模拟须包含同一尾数的全部和值')
    try:
        value = str(int(legs[0][0]) % 10)
        total = sum(exact(stake) for _, stake in legs)
        if [list(v) for v in legs] != [list(v) for v in allocate(value, total)]:
            raise ValueError('尾数金额分配与冻结规则不一致')
    except (TypeError, IndexError):
        raise ValueError('尾数模拟记录格式无效') from None


def expand(item, stake):
    if not isinstance(item, str) or not re.fullmatch(r'tail[0-9]', item):
        raise ValueError('尾数玩法无效')
    return allocate(item[-1], stake)


def project(items, amount):
    stakes = {exact(amount * 100)}
    for i, item in enumerate(items):
        returns = {payout(part, number) for stake in stakes for number, part in expand_mixed(item, stake)}
        if i < len(items)-1:
            stakes = {exact((r+50)//100*100) for r in returns}
    return min(returns), max(returns)


def expand_mixed(item, stake):
    if isinstance(item, str) and item.startswith('tail'):
        return expand(item, stake)
    from .simulation_pricing import validate as validate_sum
    legs = [(item, stake)]
    validate_sum(legs)
    return legs


def settle(legs, actual):
    validate(legs)
    from app.simflight.modes import mode_events, PAN
    _, _, total = mode_events(actual, PAN)
    amount = sum(stake for _, stake in legs)
    for number, stake in legs:
        if int(number) == total:
            return 'HIT', payout(stake, number) - amount
    return 'MISS', -amount
