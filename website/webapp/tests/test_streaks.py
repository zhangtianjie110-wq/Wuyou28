from copy import deepcopy

from webapp.store import WebStore
from webapp.streaks import MAX_PATTERN_VALUES
from .test_website import site, login


def record(category='大小', start='100', end='103', **extra):
    return dict(type='跳', content=category, status='已断开', count=4,
                start=start, current=end, **extra)


def draws():
    return [dict(nbr=str(100 + i), time='2026-11-08 10:00:00',
                 number='+'.join(map(str, digits)) + '=' + str(sum(digits)),
                 result=sum(digits), combination=combo)
            for i, (digits, combo) in enumerate([((1, 2, 3), '小双'),
                                                  ((9, 8, 0), '大单'),
                                                  ((4, 4, 4), '小双')])]


def test_actual_patterns_keep_order_and_missing_positions(tmp_path):
    store = WebStore(tmp_path)
    store.save_draws(draws())
    records = [record(category) for category in ['大小', '单双', '组合', '龙虎', '边中']]
    before = deepcopy(records)
    actual = store.streaks(records)
    assert [r['values'] for r in actual] == [
        ['小', '大', '小', None], ['双', '单', '双', None],
        ['小双', '大单', '小双', None], ['虎', '龙', '合', None],
        ['边', '中', '中', None]]
    assert all(r['pattern_missing'] == 1 for r in actual)
    assert records == before


def test_supported_boundaries_and_single_draw(tmp_path):
    store = WebStore(tmp_path)
    rows = []
    for issue, digits in enumerate([(1, 4, 4), (2, 4, 4), (5, 4, 4), (6, 4, 4), (9, 4, 4)], 9):
        rows.append(dict(nbr=str(issue), time='2026-11-08 10:00:00',
                         number='+'.join(map(str, digits))+'='+str(sum(digits)),
                         result=sum(digits), combination=('小' if sum(digits)<=13 else '大') + ('双' if sum(digits)%2==0 else '单')))
    store.save_draws(rows)
    result = store.streaks([record('边中', '9', '13'), record('大小', '11', '12'), record('大小', '9', '9')])
    assert result[0]['values'] == ['边', '中', '中', '中', '中']
    assert result[1]['values'] == ['小', '大']
    assert result[2]['values'] == ['小']


def test_long_patterns_bounded_without_inventing_draws(tmp_path):
    store = WebStore(tmp_path)
    result = store.streaks([record(start='1', end='100000')])[0]
    assert len(result['values']) == MAX_PATTERN_VALUES
    assert result['values'] == [None] * MAX_PATTERN_VALUES
    assert result['pattern_omitted'] == 100000 - MAX_PATTERN_VALUES


def test_unavailable_content_and_invalid_span(tmp_path):
    store = WebStore(tmp_path)
    result = store.streaks([record('赔率'), record('未知'), record(start='103', end='100'), record(start='invalid')])
    assert all(r['values'] == [] and r['pattern_missing'] == 0 for r in result)


