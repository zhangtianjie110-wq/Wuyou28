"""照 App 的 Swift 源码（HistoryIndex.swift / Model.swift / Conditions.swift）用 Python 独立再写一遍，和 core.js 的结果逐项对比。"""
import json, base64, math
from array import array
h = json.load(open('/tmp/hist.json'))
sums = base64.b64decode(h['sums'])
js = json.load(open('/tmp/js_out.json'))
n = len(sums); assert n == js['n'], (n, js['n'])

ways = [sum(1 for a in range(10) for b in range(10) if 0 <= s - a - b < 10) for s in range(28)]
def odds_tenths(nums):
    top = 10
    for _ in nums: top *= 1000
    d = 1
    for x in nums: d *= ways[x]
    return top // d
def swift_round(x): return math.floor(x + 0.5)   # 正数时和 Swift .rounded() 一样

NB = 28 + 784 + 21952
first = [0]*NB; last = [0]*NB; count = [0]*NB; maximum = [0]*NB; intervals = [None]*NB
tails = [[0, 0, 0] for _ in range(100)]
def rec(b, issue):
    if count[b] == 0: first[b] = issue
    else:
        iv = issue - last[b]; maximum[b] = max(maximum[b], iv)
        if intervals[b] is None: intervals[b] = array('I')
        intervals[b].append(iv)
    last[b] = issue; count[b] += 1
prev = None; pprev = None
for i, v in enumerate(sums):
    issue = i + 1
    rec(v, issue)
    if prev is not None:
        t = prev % 10 * 10 + v % 10
        if tails[t][2] == 0: tails[t][0] = issue
        tails[t][1] = issue; tails[t][2] += 1
        pair = prev * 28 + v
        rec(28 + pair, issue)
        if issue >= 3: rec(812 + pprev * 784 + pair, issue)
    pprev, prev = prev, v
def b_of(nums): return [0, 0, 28, 812][len(nums)] + sum(x * 28 ** (len(nums) - 1 - i) for i, x in enumerate(nums))
def mean(b): return (last[b] - first[b]) / (count[b] - 1) if count[b] > 1 else 0.0
bad = 0
for key, (cur, avg, mn, m, lastm, odds) in js['conds'].items():
    nums = [int(x) for x in key.split('-')]; b = b_of(nums)
    mean_ = mean(b)
    exp = [n - last[b], max(1, swift_round(mean_)), mean_, n - last[b], odds_tenths(nums) / 10]
    prevgap = intervals[b][-1] if intervals[b] else 0
    m_exp = (n - last[b]) / mean_ if mean_ > 0 else 0
    if cur != exp[0] or avg != exp[1] or abs(mn - mean_) > 1e-9 or abs(m - m_exp) > 1e-9 or odds != exp[4] or (lastm is not None and abs(lastm - prevgap / mean_) > 1e-9):
        bad += 1
print('conditions checked', len(js['conds']), 'mismatches', bad)
# 尾数
bad = 0
for t, (cur, avg, m) in enumerate(js['tails']):
    f, l, c = tails[t]; mean_ = (l - f) / (c - 1) if c > 1 else 0
    if cur != n - l or avg != max(1, swift_round(mean_)) or abs(m - (n - l) / 100) > 1e-12: bad += 1
print('tails mismatches', bad)
# 首页遗漏（Home.swift：current ÷ oddsValue）
bad = sum(1 for s, (cur, p) in enumerate(js['misses']) if cur != n - last[s] or p != swift_round(cur / (odds_tenths([s]) / 10) * 100))
print('misses mismatches', bad)
# 出现占比 + 筛选（Conditions.swift：passes）
catalog = [k for k in js['conds'] if k.count('-') >= 1]
def share(b, k):
    if count[b] <= 1: return 0.0
    lim = k * mean(b)
    return 100 * sum(1 for iv in intervals[b] if iv <= lim) / (count[b] - 1)
for k, name in ((2.5, 'share25'), (1.3, 'share13')):
    for p, got in js[name].items():
        exp = sum(1 for key in catalog if share(b_of([int(x) for x in key.split('-')]), k) >= float(p))
        print(f'share k={k} p>={p}: js={got} swift={exp}', 'OK' if got == exp else 'MISMATCH')
def passes(key, f):
    nums = [int(x) for x in key.split('-')]; b = b_of(nums); mn = mean(b)
    mult = (n - last[b]) / mn if mn > 0 else 0
    def inr(v, lo, hi, base): return (lo == base and hi is None) or (v >= lo and v <= (hi if hi is not None else math.inf))
    if not inr(mult, f['curLo'], f['curHi'], 0): return False
    if f['lastLo'] != 0 or f['lastHi'] is not None:
        lg = intervals[b][-1] if intervals[b] else 0
        if mn == 0 or not inr(lg / mn, f['lastLo'], f['lastHi'], 0): return False
    if f['oddLo'] != 100 or f['oddHi'] is not None:
        if not inr(odds_tenths(nums) / 10, f['oddLo'], f['oddHi'], 100): return False
    if f['shareP'] is not None and share(b, f['shareK']) < f['shareP']: return False
    return True
f = dict(curLo=1.5, curHi=3, lastLo=0.5, lastHi=None, oddLo=1000, oddHi=5000, shareK=2.5, shareP=60)
exp = [k for k in catalog if passes(k, f)]
print('combined filter: js', len(js['filters']['a']), 'swift', len(exp), 'OK' if sorted(exp) == sorted(js['filters']['a']) else 'MISMATCH')
# 分析页（Model.occurrences：百分比 = 间隔 ÷ 赔率）
def occ(nums=None, tail=None):
    if tail is not None:
        a, bb = divmod(tail, 10)
        hits = [i + 1 for i in range(1, n) if sums[i - 1] % 10 == a and sums[i] % 10 == bb]; odds = 100
    else:
        w = len(nums); hits = [i + 1 for i in range(w - 1, n) if list(sums[i - w + 1:i + 1]) == nums]; odds = odds_tenths(nums) / 10
    gaps = [hits[i] - hits[i - 1] for i in range(1, len(hits))]
    cur = n - (hits[-1] if hits else 0)
    mn = (hits[-1] - hits[0]) / (len(hits) - 1) if len(hits) > 1 else 0
    lst = [[s, hits[s - 1], gaps[s - 2], swift_round(gaps[s - 2] / odds * 100), sums[hits[s - 1]] if hits[s - 1] < n else None] for s in range(2, len(hits) + 1)]
    lst.append([None, n, cur, swift_round(cur / odds * 100), None])
    return [len(hits), max(gaps) if gaps else 0, max(1, swift_round(mn)), cur, lst[-30:]]
for key, got in js['ana'].items():
    exp = occ(tail=int(key[1:])) if key[0] == 't' else occ([int(x) for x in key.split('-')])
    print('analysis', key, 'OK' if exp == got else ('MISMATCH', exp[:4], got[:4]))
for key, got in js['odds'].items():
    print('odds', key, got, odds_tenths([int(x) for x in key.split('-')]) / 10)
