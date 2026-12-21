"""Deterministic continuous-draw reference catalog; no entry or betting rules."""
from decimal import Decimal
from functools import lru_cache
from itertools import product
from math import prod

VERSION = 'two-leg-high-sum-20261204'
LOW, HIGH = Decimal(900), Decimal(15000)
# Website reference prices supplied on 2026-11-30.
from .simulation_pricing import REFERENCE_HALF as HALF_SUM_RATES, PRICES
STANDARD_SUM_RATES = tuple(map(Decimal, HALF_SUM_RATES + HALF_SUM_RATES[::-1]))
HIGH_SUMS = tuple(n for n, price in enumerate(PRICES) if int(price) >= 100)
CATEGORIES = {'sum': dict(name='和值串投')}


@lru_cache(maxsize=1)
def historical_conditions():
    from .condition_universe import probability
    result = {}
    def add(types, seq, standard):
        key = ','.join(types)+':'+ '|'.join(seq)
        source_number = 'Z28-'+str(len(seq))+'-'+'-'.join(seq)
        actual = prod(Decimal(PRICES[int(v)]) for v in seq)
        # Keep published sum identifiers stable after retiring the 33,000 digit routes.
        result[key] = dict(key=key, number=f'S{33000+len(result)+1:05d}', source='zhima', sourceNumber=source_number,
                           types=list(types), seq=list(seq), offsets=list(range(len(seq))),
                           family='sum', category=CATEGORIES['sum']['name'], position=None,
                           label=' → '.join('和'+v for v in seq),
                           standardOdds=float(standard), odds=float(actual), highOdds=float(actual),
                           theory=prod(probability(t,v) for t,v in zip(types,seq,strict=True)),
                           analysisOnly=True)
    for legs in (2,3):
        for numbers in product(range(28),repeat=legs):
            standard = prod(STANDARD_SUM_RATES[n] for n in numbers)
            if LOW <= standard <= HIGH:
                add(('sum',)*legs,tuple(map(str,numbers)),standard)
    if len(result) != 5040:
        raise ValueError('芝麻条件数量校验失败')
    return result


@lru_cache(maxsize=1)
def conditions():
    from .condition_universe import probability
    historical = historical_conditions()
    result = {}
    next_number = 38040
    for a, b in product(range(28), repeat=2):
        if a == b or (a not in HIGH_SUMS and b not in HIGH_SUMS):
            continue
        seq = [str(a), str(b)]
        key = 'sum,sum:' + '|'.join(seq)
        old = historical.get(key)
        if old is None:
            next_number += 1
        price = int(PRICES[a]) * int(PRICES[b])
        result[key] = dict(key=key, number=old['number'] if old else f'S{next_number:05d}',
            source='zhima', sourceNumber='Z28-2-' + '-'.join(seq), types=['sum', 'sum'], seq=seq,
            offsets=[0, 1], family='sum', category='和值串投', position=None,
            label=' → '.join('和' + v for v in seq),
            standardOdds=float(STANDARD_SUM_RATES[a] * STANDARD_SUM_RATES[b]),
            odds=price, highOdds=price,
            theory=probability('sum', seq[0]) * probability('sum', seq[1]), analysisOnly=True)
    assert len(result) == 376
    return result


@lru_cache(maxsize=1)
def sum_conditions():
    """Current ordered two/three-leg sums; published identifiers never move."""
    from .condition_universe import probability
    published = {**historical_conditions(), **conditions()}
    next_number = max(int(row['number'][1:]) for row in published.values())
    result = {}
    for legs in (2, 3):
        for values in product(range(28), repeat=legs):
            odds = prod(int(PRICES[n]) for n in values)
            if not 1000 <= odds <= 20000:
                continue
            seq = list(map(str, values)); types = ['sum'] * legs
            key = ','.join(types) + ':' + '|'.join(seq)
            old = published.get(key)
            if old is None:
                next_number += 1
            result[key] = dict(key=key, number=old['number'] if old else f'S{next_number:05d}',
                source='zhima', sourceNumber=f'Z28-{legs}-' + '-'.join(seq), types=types, seq=seq,
                offsets=list(range(legs)), family='sum', category='和值串投', position=None,
                label=' → '.join('和' + v for v in seq),
                standardOdds=float(prod(STANDARD_SUM_RATES[n] for n in values)), odds=odds, highOdds=odds,
                theory=prod(probability('sum', v) for v in seq), analysisOnly=True)
    assert all(1000 <= c['odds'] <= 20000 for c in result.values())
    assert sum(len(c['seq']) == 2 for c in result.values()) > 268
    return result
