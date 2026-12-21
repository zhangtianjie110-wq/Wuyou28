from itertools import product

import pytest

from webapp.statistics import summarize, summarize_omission


def row(issue, digits, stamp='2026-11-08 10:00:00'):
    return dict(nbr=str(issue), number='+'.join(map(str,digits))+'='+str(sum(digits)), result=sum(digits), time=stamp)


def counts(groups):
    return {g['title']: {item['name']: item['count'] for item in g['items']} for g in groups}


def test_exact_sample_and_last_hit():
    rows=[row(30-i, (i%10,0,0), f'2026-11-08 10:{29-i:02}:00') for i in range(30)]
    result=summarize(rows,20)
    assert result['total']==20
    assert result['latest']['nbr']=='30'
    assert sum(counts(result['regular'])['和值号码'].values())==20
    assert counts(result['regular'])['和值号码']['00']==2
    zero=result['regular'][-1]['items'][0]
    assert zero['last_time']==rows[0]['time']
    assert summarize(rows[:3],20)['total']==3
    assert summarize([])['total']==0


def test_omission_miss_runs_and_sample_boundaries():
    values = [1, 1, 2, 0, 3, 0, 4, 5, 0, 6]
    result = summarize_omission([row(100-i, (value,0,0)) for i,value in enumerate(values)])
    items = {item['name']: item for item in result['items']}
    assert result['total'] == 10 and result['latest']['nbr'] == '100'
    assert items['0']['current'] == 3
    assert items['0']['max_gap'] == 3
    assert items['0']['average_gap'] == 1.5  # 1 and 2 missed draws between hits.
    assert not items['0']['current_lower_bound']
    assert items['1']['current'] == 0
    assert items['1']['average_gap'] == 0  # Consecutive hits have no missed draw.
    assert items['27']['current'] == items['27']['max_gap'] == 10
    assert items['27']['current_lower_bound']
    assert items['27']['average_gap'] is None
    assert items['27']['standard_interval'] == 1000
    assert items['0']['standard_interval'] == 1000


def test_omission_never_bridges_missing_issues():
    rows = [row(20,(1,0,0)), row(19,(0,0,0)), row(15,(0,0,0)), row(14,(2,0,0))]
    result = summarize_omission(rows)
    items = {item['name']: item for item in result['items']}
    assert result['missing_issues'] == 3
    assert items['0']['current'] == 1 and items['0']['average_gap'] is None
    assert items['2']['current'] == 2 and items['2']['current_lower_bound']
    assert items['2']['max_gap'] == 2


def test_omission_empty_and_strict_limit():
    empty = summarize_omission([])
    assert empty['total'] == 0 and empty['latest'] is None
    assert all(item['current'] is None and item['max_gap'] is None
               and item['average_gap'] is None for item in empty['items'])
    rows = [row(20-i,(0,0,0)) for i in range(20)]
    result = summarize_omission(rows, limit=3)
    assert result['total'] == result['items'][0]['hit_count'] == 3
    assert result['items'][1]['current'] == 3


def test_omission_dimensions_and_theoretical_distribution():
    rows = [row(1000-i,digits) for i,digits in enumerate(product(range(10),repeat=3))]
    numbers = summarize_omission(rows)
    assert sum(item['hit_count'] for item in numbers['items']) == 1000
    assert all(abs(item['standard_interval']-1000/item['hit_count']) <= 0.0051
               for item in numbers['items'])
    shapes = {item['name']:item for item in summarize_omission(rows,dimension='shape')['items']}
    assert shapes['小']['hit_count'] == shapes['大']['hit_count'] == 500
    assert shapes['豹子']['hit_count'] == 10
    assert shapes['顺子']['hit_count'] == 48
    tails = summarize_omission(rows,dimension='tail')
    assert len(tails['items']) == 10
    assert all(item['hit_count'] == 100 for item in tails['items'])
    with pytest.raises(ValueError):
        summarize_omission(rows,dimension='unsupported')


def test_all_thousand_combinations_conserve_counts():
    result=summarize(row(1000-i,digits) for i,digits in enumerate(product(range(10),repeat=3)))
    regular=counts(result['regular'])
    assert result['total']==1000
    assert regular['基本']=={'小':500,'大':500,'单':500,'双':500}
    assert regular['极值']=={'极小':56,'极大':56}
    assert regular['特殊']=={'对子':270,'顺子':48,'豹子':10}
    assert regular['边类']=={'小边':220,'中':560,'大边':220}
    assert regular['龙虎']=={'龙':450,'虎':450,'合':100}
    assert regular['和值号码']['00']==regular['和值号码']['27']==1
    for ball in result['balls']:
        groups=counts(ball['groups'])
        assert groups['大小单双']=={'小':500,'大':500,'单':500,'双':500}
        assert all(n==100 for n in groups['号码'].values())
        assert sum(groups['组合'].values())==1000
    assert all(sum(group.values())==1000 for group in counts(result['other']).values())


@pytest.mark.parametrize('digits,expected',[
    ((0,0,5),('小','单','极小','小边','虎','对子')),
    ((0,1,5),('小','双',None,'小边','虎',None)),
    ((4,4,5),('小','单',None,'中','虎','对子')),
    ((5,4,5),('大','双',None,'中','合','对子')),
    ((7,7,7),('大','单',None,'大边','合','豹子')),
    ((9,8,5),('大','双','极大','大边','龙',None)),
    ((3,1,2),('小','双',None,'小边','龙','顺子')),
    ((9,0,1),('小','双',None,'中','龙',None)),
])
def test_category_boundaries_and_order_independent_straights(digits,expected):
    result=counts(summarize([row(1,digits)])['regular'])
    size,parity,extreme,edge,dragon,special=expected
    assert result['基本'][size]==result['基本'][parity]==1
    for name,selected in [('极值',extreme),('边类',edge),('龙虎',dragon),('特殊',special)]:
        assert [k for k,v in result[name].items() if v]==([] if selected is None else [selected])
