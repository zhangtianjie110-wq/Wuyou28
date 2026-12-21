"""Observed draw counts for the personal statistics page."""
from __future__ import annotations

from functools import lru_cache
from itertools import islice, product

REGULAR = (
    ('基本', ('小', '大', '单', '双')),
    ('组合', ('小单', '小双', '大单', '大双')),
    ('极值', ('极小', '极大')),
    ('特殊', ('对子', '顺子', '豹子')),
    ('边类', ('小边', '中', '大边')),
    ('龙虎', ('龙', '虎', '合')),
    ('和值号码', tuple(f'{n:02}' for n in range(28))),
)


def attributes(value, threshold=13):
    size = '小' if value <= threshold else '大'
    parity = '双' if value % 2 == 0 else '单'
    return (size, parity, size + parity)


def _omission_names(value, digits, dimension):
    if dimension == 'number':
        return (str(value),)
    if dimension == 'tail':
        return (f'{value % 10}尾',)
    size, parity, combo = attributes(value)
    names = [size, parity, combo]
    if value <= 5 or value >= 22:
        names.append('极小' if value <= 5 else '极大')
    distinct = sorted(set(digits))
    if len(distinct) == 1:
        names.append('豹子')
    elif len(distinct) == 2:
        names.append('对子')
    elif distinct[2] - distinct[0] == 2:
        names.append('顺子')
    names.append('小边' if value <= 9 else '大边' if value >= 18 else '中')
    names.append('龙' if digits[0] > digits[2] else '虎' if digits[0] < digits[2] else '合')
    return names


@lru_cache(maxsize=3)
def _omission_distribution(dimension):
    if dimension == 'number':
        names = tuple(str(n) for n in range(28))
    elif dimension == 'tail':
        names = tuple(f'{n}尾' for n in range(10))
    elif dimension == 'shape':
        names = tuple(name for _, group in REGULAR[:-1] for name in group)
    else:
        raise ValueError('不支持的遗漏维度')
    counts = dict.fromkeys(names, 0)
    for digits in product(range(10), repeat=3):
        for name in _omission_names(sum(digits), digits, dimension):
            counts[name] += 1
    return counts


def summarize_omission(rows, limit=1000, dimension='number'):
    """Count missed draws, newest first, without bridging missing issues.

    Maximums are observed miss runs within the selected sample. Averages use
    only completed miss runs between two hits in the same contiguous segment.
    Current omission is a lower bound if the latest segment has no known hit.
    """
    distribution = _omission_distribution(dimension)
    segments = [[]]
    previous = None
    missing = 0
    latest = None
    total = 0
    for row in islice(rows, limit):
        issue = int(row['nbr'])
        if previous is not None and previous - issue != 1:
            missing += max(0, previous - issue - 1)
            segments.append([])
        digits = tuple(int(n.strip()) for n in row['number'].split('=')[0].split('+'))
        segments[-1].append(set(_omission_names(row['result'], digits, dimension)))
        if latest is None:
            latest = dict(nbr=row['nbr'], time=row['time'])
        previous = issue
        total += 1

    items = []
    for name, combinations in distribution.items():
        current = None
        lower_bound = False
        maximum = 0
        completed = []
        hits = 0
        for segment_index, segment in enumerate(segments):
            positions = [index for index, names in enumerate(segment) if name in names]
            hits += len(positions)
            if segment_index == 0 and total:
                current = positions[0] if positions else len(segment)
                lower_bound = not positions
            gaps = [right - left - 1 for left, right in zip(positions, positions[1:])]
            completed.extend(gaps)
            observed = ([positions[0], len(segment) - positions[-1] - 1] + gaps
                        if positions else [len(segment)])
            maximum = max(maximum, *observed)
        standard = 1000 / combinations
        items.append(dict(name=name, current=current, current_lower_bound=lower_bound,
                          max_gap=maximum if total else None,
                          average_gap=round(sum(completed) / len(completed), 1) if completed else None,
                          standard_interval=round(standard, 2),
                          interval_multiple=round(current / standard, 2) if current is not None else None,
                          hit_count=hits))
    return dict(total=total, limit=limit, dimension=dimension, latest=latest,
                missing_issues=missing, items=items)


def summarize(rows, limit=None):
    """Rows are newest first; last_time is the latest hit in this sample."""
    def items(keys):
        return {key: dict(name=key, count=0, last_time=None) for key in keys}
    groups = {name: items(keys) for name, keys in REGULAR}
    balls = [{name: items(keys) for name, keys in (
        ('大小单双', ('小', '大', '单', '双')),
        ('组合', ('小单', '小双', '大单', '大双')),
        ('号码', tuple(str(n) for n in range(10))))} for _ in range(3)]
    others = {f'除 {m}': items(tuple(f'{m}N{n}' for n in range(m))) for m in (3, 4, 5)}
    others['尾数'] = items(tuple(f'{n}尾' for n in range(10)))

    def hit(mapping, names, stamp):
        for name in names:
            item = mapping[name]
            item['count'] += 1
            if item['last_time'] is None:
                item['last_time'] = stamp

    total = 0
    latest = None
    for row in rows:
        if limit is not None and total >= limit:
            break
        total += 1
        if latest is None:
            latest = dict(nbr=row['nbr'], time=row['time'])
        value, stamp = row['result'], row['time']
        digits = [int(n.strip()) for n in row['number'].split('=')[0].split('+')]
        size, parity, combo = attributes(value)
        hit(groups['基本'], (size, parity), stamp)
        hit(groups['组合'], (combo,), stamp)
        if value <= 5 or value >= 22:
            hit(groups['极值'], ('极小' if value <= 5 else '极大',), stamp)
        distinct = sorted(set(digits))
        special = ('豹子',) if len(distinct) == 1 else ('对子',) if len(distinct) == 2 else ()
        if len(distinct) == 3 and distinct[2] - distinct[0] == 2:
            special = ('顺子',)
        hit(groups['特殊'], special, stamp)
        hit(groups['边类'], ('小边' if value <= 9 else '大边' if value >= 18 else '中',), stamp)
        hit(groups['龙虎'], ('龙' if digits[0] > digits[2] else '虎' if digits[0] < digits[2] else '合',), stamp)
        hit(groups['和值号码'], (f'{value:02}',), stamp)
        for position, digit in enumerate(digits):
            size, parity, combo = attributes(digit, 4)
            hit(balls[position]['大小单双'], (size, parity), stamp)
            hit(balls[position]['组合'], (combo,), stamp)
            hit(balls[position]['号码'], (str(digit),), stamp)
        for mod in (3, 4, 5):
            hit(others[f'除 {mod}'], (f'{mod}N{value % mod}',), stamp)
        hit(others['尾数'], (f'{value % 10}尾',), stamp)

    def pack(mapping):
        return [dict(title=name, items=list(value.values())) for name, value in mapping.items()]
    return dict(total=total, latest=latest, regular=pack(groups),
                balls=[dict(title=f'{name} 位', groups=pack(group)) for name, group in zip('ABC', balls)],
                other=pack(others))
