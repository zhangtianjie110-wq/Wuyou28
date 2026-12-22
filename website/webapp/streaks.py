"""Resolve upstream streak spans against locally saved, actual draw results."""
from .statistics import attributes

MAX_PATTERN_VALUES = 64
CATEGORIES = {'大小', '单双', '组合', '龙虎', '边中'}


def pattern_span(record):
    if record.get('content') not in CATEGORIES:
        return range(0), 0
    try:
        start, end = int(record['start']), int(record['current'])
    except (KeyError, TypeError, ValueError):
        return range(0), 0
    if start < 0 or end < start:
        return range(0), 0
    visible_start = max(start, end - MAX_PATTERN_VALUES + 1)
    return range(visible_start, end + 1), visible_start - start


def draw_value(draw, category):
    if draw is None:
        return None
    value = int(draw['result'])
    size, parity, combo = attributes(value)
    if category in {'大小', '单双', '组合'}:
        return {'大小': size, '单双': parity, '组合': combo}[category]
    if category == '边中':
        return '边' if value <= 9 or value >= 18 else '中'
    digits = tuple(int(n.strip()) for n in draw['number'].split('=')[0].split('+'))
    return '龙' if digits[0] > digits[2] else '虎' if digits[0] < digits[2] else '合'


def enrich_streaks(records, draws):
    output = []
    for record in records:
        span, omitted = pattern_span(record)
        values = [draw_value(draws.get(str(issue)), record['content']) for issue in span]
        output.append(dict(record, values=values, pattern_omitted=omitted,
                           pattern_missing=sum(value is None for value in values)))
    return output
