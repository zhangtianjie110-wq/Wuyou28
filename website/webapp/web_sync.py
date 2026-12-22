"""R100: small read/write helpers the new website front end needs.

- Draw times for many issues at once (the analysis page lists every
  occurrence with its draw time; the public history only carries the
  latest 100 draws' minutes).
- The condition filter saved on the account, so the website and the app
  open with the same filter.
- Whether public registration is open (closed unless the operator opts in).
"""
import os
import time

FILTER = 'app_condition_filter:v1'
MAX_ISSUES = 500


def parse_issues(raw):
    """'1,2,3' -> [1, 2, 3]; at most MAX_ISSUES distinct positive issues, order kept."""
    if not isinstance(raw, str) or not raw:
        raise ValueError('请提供期号')
    result = []
    seen = set()
    for part in raw.split(','):
        if not part.isascii() or not part.isdecimal() or len(part) > 9:
            raise ValueError('期号无效')
        value = int(part)
        if value < 1:
            raise ValueError('期号无效')
        if value not in seen:
            seen.add(value)
            result.append(value)
    if len(result) > MAX_ISSUES:
        raise ValueError(f'一次最多查询 {MAX_ISSUES} 期')
    return result


def draw_times(source, issues):
    """Issue, time, digits and sum for each requested issue that exists, in request order."""
    items = []
    for issue in issues:
        draw = source.draw(issue - 1)
        if draw is not None:
            items.append(dict(issue=draw['issue'], time=draw['time'], digits=draw['digits'], sum=draw['sum']))
    return dict(items=items, last=len(source.values))


def load_filter(store):
    saved = store.get(FILTER, None)
    if not isinstance(saved, dict):
        return dict(filter=None, sort='desc', updated=None)
    return dict(filter=saved.get('filter'), sort=saved.get('sort', 'desc'), updated=saved.get('updated'))


def save_filter(store, value, sort):
    if value is not None:
        for low, high in (('curLo', 'curHi'), ('lastLo', 'lastHi'), ('oddLo', 'oddHi')):
            if value[high] is not None and value[high] < value[low]:
                raise ValueError('筛选范围的最大值不能小于最小值')
        if 'shareN' not in value:
            value = dict(value, shareN=(load_filter(store)['filter'] or {}).get('shareN'))
    saved = dict(filter=value, sort=sort, updated=int(time.time()))
    store.put(FILTER, saved)
    return saved


def registration_open(store):
    if os.environ.get('WUYOU28_PUBLIC_REGISTRATION') == '1':
        return True
    return store.get('public_registration', False) is True
