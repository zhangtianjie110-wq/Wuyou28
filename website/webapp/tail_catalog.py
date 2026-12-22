"""Two consecutive draws: one sum priced at least 50 and one tail, both orders."""
from functools import lru_cache

from .tail_pricing import odds
from .zhima_catalog import HIGH_SUMS, PRICES, STANDARD_SUM_RATES

# Preserve the 160 already published W identifiers, then append newly eligible
# sums. Changing the selection must never renumber saved tasks or orders.
MIXED_SUMS = HIGH_SUMS + tuple(n for n,price in enumerate(PRICES)
                             if int(price) >= 50 and n not in HIGH_SUMS)


@lru_cache(maxsize=1)
def conditions():
    from .condition_universe import probability
    result = {}
    for number in MIXED_SUMS:
        for tail in range(10):
            for types, seq in ((['sum', 'tail'], [str(number), str(tail)]),
                               (['tail', 'sum'], [str(tail), str(number)])):
                key = ','.join(types) + ':' + '|'.join(seq)
                price = float(int(PRICES[number]) * odds(str(tail)))
                result[key] = dict(key=key, number=f'W{10001 + len(result):05d}', source='zhima',
                    sourceNumber='MIX2-' + key, types=types, seq=seq, offsets=[0, 1],
                    family='tail', category='尾数', position=None,
                    label=' → '.join('和' + v if t == 'sum' else v + '尾' for t, v in zip(types, seq)),
                    standardOdds=float(float(STANDARD_SUM_RATES[number]) * float(odds(str(tail)))),
                    odds=price, highOdds=price, theory=probability('sum', str(number)) * .1,
                    analysisOnly=True)
    assert len(result) == 200
    return result
