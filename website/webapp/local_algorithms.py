"""Transparent, versioned local rules. No downloaded code or formula evaluation.

Inputs are ascending, consecutive draws strictly before the predicted issue.
Changing a rule's semantics requires a new version; archived inputs never change.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
import json

from .backtest import metrics, value


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    dimension: str
    kind: str
    window: int
    formula: str
    version: str = 'v1'


def _rules():
    result = []
    for dimension, label in (('big_small', '大小'), ('odd_even', '单双')):
        for kind, title, window, formula in (
            ('follow', '跟随', 1, '输出上一期的同类结果。'),
            ('reverse', '反向', 1, '输出上一期同类结果的反向。'),
            ('majority', '近5期多数', 5, '输出近5期出现最多的同类结果。'),
            ('minority', '近5期多数反向', 5, '输出近5期多数结果的反向。'),
            ('majority', '近20期多数', 20, '输出近20期多数结果；平票时跟随上一期。'),
            ('minority', '近20期多数反向', 20, '输出近20期多数结果的反向；平票时反向上一期。'),
            ('streak', '三连反向', 3, '近3期同类结果相同则反向，否则跟随上一期。'),
        ):
            result.append(Rule(f'{dimension}-{kind}-{window}', label+' · '+title,
                               dimension, kind, window, formula))
    result.extend([
        Rule('ball-sum-parity', '单双 · 首尾球和', 'odd_even', 'ball_sum', 1,
             '上一期第一球与第三球之和为奇数输出单，否则输出双。'),
        Rule('ball-span-size', '大小 · 球位跨度', 'big_small', 'ball_span', 1,
             '上一期三球最大值减最小值，跨度≥5输出大，否则输出小。'),
    ])
    return tuple(result)


RULES = _rules()
BY_ID = {rule.id: rule for rule in RULES}
MAX_WINDOW = max(rule.window for rule in RULES)


def get_rule(identity):
    try:
        return BY_ID[identity]
    except KeyError:
        raise ValueError('本地算法不存在') from None


def predict(rule, history):
    """Return None for incomplete windows, including any gap in the window."""
    rows = history[-rule.window:]
    if len(rows) != rule.window or any(int(b['nbr']) != int(a['nbr'])+1 for a, b in zip(rows, rows[1:])):
        return None
    choices = ('大', '小') if rule.dimension == 'big_small' else ('单', '双')
    last = value(rows[-1]['result'], rule.dimension)
    opposite = lambda direction: choices[1] if direction == choices[0] else choices[0]
    if rule.kind in ('ball_sum', 'ball_span'):
        balls = [int(n) for n in rows[-1]['number'].split('=')[0].split('+')]
        return ('单' if (balls[0]+balls[2]) % 2 else '双') if rule.kind == 'ball_sum' else (
            '大' if max(balls)-min(balls) >= 5 else '小')
    if rule.kind == 'follow':
        return last
    if rule.kind == 'reverse':
        return opposite(last)
    values = [value(row['result'], rule.dimension) for row in rows]
    if rule.kind == 'streak':
        return opposite(last) if len(set(values)) == 1 else last
    count = values.count(choices[0])
    majority = last if count*2 == len(values) else choices[0] if count*2 > len(values) else choices[1]
    return opposite(majority) if rule.kind == 'minority' else majority


def load_draws(store, limit, end_issue=0):
    with store.connect() as db:
        return [dict(row) for row in reversed(db.execute(
            'SELECT * FROM draws WHERE CAST(nbr AS INTEGER)<=? '
            'ORDER BY length(nbr) DESC,nbr DESC LIMIT ?',
            (end_issue or 10**18, limit+MAX_WINDOW)).fetchall())]


def replay_rows(rule, draws, limit):
    rows = []
    start = max(0, len(draws)-limit)
    for index in range(start, len(draws)):
        draw = draws[index]
        history = draws[max(0, index-rule.window):index]
        if not history or int(history[-1]['nbr'])+1 != int(draw['nbr']):
            continue
        prediction = predict(rule, history)
        if prediction is not None:
            rows.append(dict(nbr=draw['nbr'], time=draw['time'], number=draw['number'],
                             prediction=prediction, hit=prediction == value(draw['result'], rule.dimension)))
    return rows


def replay_summary(rows, available):
    result = metrics(list(reversed(rows)))
    split = int(len(rows)*0.7)
    result.update(skipped=available-len(rows),
                  earlier=metrics(list(reversed(rows[:split]))),
                  later=metrics(list(reversed(rows[split:]))))
    return result


def listing(store, *, limit=500, dimension='', end_issue=0):
    draws = load_draws(store, limit, end_issue)
    anchor = draws[-1]['nbr'] if draws else ''
    available = min(len(draws), limit)
    with store.connect() as db:
        pending = {(row['rule_id'], row['version']): dict(row) for row in db.execute(
            'SELECT rule_id,version,prediction,issue,captured_at FROM local_forecasts '
            'WHERE issue=? AND hit IS NULL AND invalid=0', (str(int(anchor)+1) if anchor else '',))}
        observed = _observed(db, limit)
    items = []
    for rule in RULES:
        if dimension and rule.dimension != dimension:
            continue
        rows = replay_rows(rule, draws, limit)
        items.append(dict(asdict(rule), replay=replay_summary(rows, available),
                          observed=observed.get((rule.id, rule.version), metrics([])),
                          forecast=pending.get((rule.id, rule.version))))
    return dict(items=items, latest=anchor, end_issue=int(anchor) if anchor else 0,
                available=available, limit=limit, baseline=50,
                note='规则固定，不按回测成绩改参。历史前70%与后30%分段展示；后段仍是历史回测，开奖前留档单独统计。')


def _observed(db, limit):
    rows = db.execute('''SELECT rule_id,version,issue AS nbr,hit FROM (
        SELECT *,ROW_NUMBER() OVER(PARTITION BY rule_id,version
            ORDER BY length(issue) DESC,issue DESC) AS position FROM local_forecasts)
        WHERE position<=? AND hit IS NOT NULL AND invalid=0
        ORDER BY length(issue) DESC,issue DESC''', (limit,))
    grouped = {}
    for row in rows:
        grouped.setdefault((row['rule_id'], row['version']), []).append(dict(row))
    return {key: metrics(value) for key, value in grouped.items()}


def detail(store, identity, *, limit=500, page=1, end_issue=0, mode='replay'):
    rule = get_rule(identity)
    if mode == 'observed':
        with store.connect() as db:
            records = [dict(row) for row in db.execute(
                'SELECT issue AS nbr,prediction,captured_at,input_json,hit,number,draw_time AS time,invalid '
                'FROM local_forecasts WHERE rule_id=? AND version=? AND CAST(issue AS INTEGER)<=? '
                'ORDER BY length(issue) DESC,issue DESC LIMIT ?',
                (rule.id, rule.version, end_issue or 10**18, limit))]
        valid = [row for row in records if row['hit'] is not None and not row['invalid']]
        summary = metrics(valid)
        summary.update(pending=sum(row['hit'] is None and not row['invalid'] for row in records),
                       invalid=sum(bool(row['invalid']) for row in records))
        anchor = int(records[0]['nbr']) if records else 0
        for row in records:
            row['inputs'] = json.loads(row.pop('input_json'))
        return dict(rule=asdict(rule), mode=mode, summary=summary, count=len(records),
                    items=records[(page-1)*50:page*50], page=page, end_issue=anchor)
    draws = load_draws(store, limit, end_issue)
    rows = replay_rows(rule, draws, limit)
    return dict(rule=asdict(rule), mode=mode, summary=replay_summary(rows, min(len(draws), limit)),
                count=len(rows), items=list(reversed(rows))[(page-1)*50:page*50], page=page,
                end_issue=int(draws[-1]['nbr']) if draws else 0)


class LocalAlgorithmStore:
    def init_local_algorithms(self):
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS local_forecasts (
                    rule_id TEXT NOT NULL, version TEXT NOT NULL, issue TEXT NOT NULL,
                    prediction TEXT NOT NULL, captured_at TEXT NOT NULL, input_json TEXT NOT NULL,
                    hit INTEGER, number TEXT NOT NULL DEFAULT '', draw_time TEXT NOT NULL DEFAULT '',
                    invalid INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(rule_id,version,issue));
                CREATE INDEX IF NOT EXISTS local_forecasts_issue ON local_forecasts(issue);
            ''')

    def capture_local_forecasts(self, payload, *, now=None):
        """Called only after a live single-draw fetch, never from replay or import.

        Require a plausible fresh draw and >15 seconds remaining. The input and
        future-issue checks share the write transaction with the first insert.
        """
        now = now or datetime.now(timezone.utc)
        parts = payload.get('countdown', '').split(':')
        if len(parts) not in (2, 3) or any(not part.isdigit() for part in parts):
            return 0
        seconds = sum(int(part)*60**index for index, part in enumerate(reversed(parts)))
        if not 15 < seconds <= 240 or len(payload.get('data', [])) != 1:
            return 0
        latest = payload['data'][0]
        try:
            draw_time = datetime.strptime(latest['time'], '%Y-%m-%d %H:%M:%S').replace(
                tzinfo=timezone(timedelta(hours=8)))
            if not 0 <= (now-draw_time).total_seconds() <= 300:
                return 0
            issue = str(int(latest['nbr'])+1)
        except (ValueError, KeyError):
            return 0
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            history = [dict(row) for row in reversed(db.execute(
                'SELECT * FROM draws ORDER BY length(nbr) DESC,nbr DESC LIMIT ?', (MAX_WINDOW,)).fetchall())]
            if not history or history[-1]['nbr'] != latest['nbr'] or history[-1]['number'] != latest['number']:
                return 0
            if db.execute('SELECT 1 FROM draws WHERE nbr=?', (issue,)).fetchone():
                return 0
            inserted = 0
            for rule in RULES:
                prediction = predict(rule, history)
                if prediction is None:
                    continue
                inserted += db.execute('INSERT OR IGNORE INTO local_forecasts '
                    '(rule_id,version,issue,prediction,captured_at,input_json) VALUES(?,?,?,?,?,?)',
                    (rule.id, rule.version, issue, prediction, now.isoformat(),
                     json.dumps(history[-rule.window:], ensure_ascii=False))).rowcount
            return inserted

    @staticmethod
    def settle_local_forecasts(db, values):
        for issue, draw_time, number, _, result in values:
            for row in db.execute('SELECT * FROM local_forecasts WHERE issue=?', (issue,)).fetchall():
                rule = BY_ID.get(row['rule_id'])
                if rule is None or rule.version != row['version']:
                    continue
                try:
                    stamp = datetime.strptime(draw_time, '%Y-%m-%d %H:%M:%S').replace(
                        tzinfo=timezone(timedelta(hours=8)))
                    late = datetime.fromisoformat(row['captured_at']) >= stamp
                except ValueError:
                    late = True
                hit = row['prediction'] == value(result, rule.dimension)
                conflict = row['hit'] is not None and (row['number'] != number or bool(row['hit']) != hit)
                db.execute('UPDATE local_forecasts SET hit=COALESCE(hit,?), '
                    "number=CASE WHEN number='' THEN ? ELSE number END, "
                    "draw_time=CASE WHEN draw_time='' THEN ? ELSE draw_time END, invalid=MAX(invalid,?) "
                    'WHERE rule_id=? AND version=? AND issue=?',
                    (int(hit), number, draw_time, int(late or conflict), rule.id, rule.version, issue))
