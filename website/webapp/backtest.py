"""Replay explicit local rules without lookahead, or summarize archived upstream results."""
from __future__ import annotations


TARGETS = {'big_small': ('大', '小'), 'odd_even': ('单', '双'),
           'combo': ('大单', '大双', '小单', '小双')}


def value(result, dimension):
    size, parity = ('大' if result >= 14 else '小'), ('单' if result % 2 else '双')
    return size if dimension == 'big_small' else parity if dimension == 'odd_even' else size+parity


def metrics(rows):
    wins = sum(row['hit'] for row in rows)
    max_win = max_loss = streak = 0
    previous = previous_hit = None
    for row in reversed(rows):
        continuous = previous is not None and int(row['nbr']) == previous+1
        streak = streak+1 if continuous and previous_hit == row['hit'] else 1
        if row['hit']:
            max_win = max(max_win, streak)
        else:
            max_loss = max(max_loss, streak)
        previous, previous_hit = int(row['nbr']), row['hit']
    missing = sum(max(0, int(a['nbr'])-int(b['nbr'])-1) for a,b in zip(rows, rows[1:]))
    return dict(total=len(rows), wins=wins, losses=len(rows)-wins,
        rate=round(wins/len(rows)*100, 2) if rows else None,
        current_streak=streak if rows and rows[0]['hit'] else -streak,
        max_win=max_win, max_loss=max_loss, missing_issues=missing)


def replay(draw_store, account_store, *, source='local', rule='follow', dimension='big_small',
           target='大', limit=10000, algorithm_id=0, version='', page=1, end_issue=0):
    skipped = conflicts = 0
    if source == 'local':
        if rule == 'fixed' and target not in TARGETS[dimension]:
            raise ValueError('固定预测与所选类型不一致')
        with draw_store.connect() as db:
            draws = [dict(row) for row in db.execute('SELECT * FROM draws WHERE CAST(nbr AS INTEGER)<=? '
                'ORDER BY length(nbr) DESC,nbr DESC LIMIT ?', (end_issue or 10**18, limit+1))]
        rows = []
        for index, row in enumerate(draws[:limit]):
            if rule == 'fixed':
                prediction = target
            else:
                if index+1 >= len(draws) or int(draws[index+1]['nbr'])+1 != int(row['nbr']):
                    skipped += 1
                    continue
                last = draws[index+1]['result']
                prediction = value(27-last if rule == 'reverse' else last, dimension)
            rows.append(dict(nbr=row['nbr'], time=row['time'], number=row['number'],
                prediction=prediction, hit=prediction == value(row['result'], dimension)))
        available = min(len(draws), limit)
        anchor = end_issue or (int(draws[0]['nbr']) if draws else 0)
        note = '固定规则逐期计算；跟随/反向仅使用紧邻上一期，缺少上一期时跳过。'
    else:
        with account_store.connect() as db:
            known = db.execute('SELECT 1 FROM archive_algorithms WHERE algorithm_id=? AND version=?',
                               (algorithm_id, version)).fetchone()
            if not known:
                raise ValueError('请选择当前账户已归档的算法')
            archived = [dict(row) for row in db.execute('SELECT * FROM algorithm_history '
                'WHERE algorithm_id=? AND version=? AND CAST(issue AS INTEGER)<=? AND hit IS NOT NULL '
                'ORDER BY length(issue) DESC,issue DESC LIMIT ?', (algorithm_id,version,end_issue or 10**18,limit))]
        conflicts = sum(row['conflict'] for row in archived)
        rows = [dict(nbr=row['issue'], time=row['time'], number=row['number'],
            prediction=row['prediction'], hit=bool(row['hit'])) for row in archived if not row['conflict']]
        available = len(archived)
        anchor = end_issue or (int(archived[0]['issue']) if archived else 0)
        note = '按雨28已结算记录统计；历史返回与持续归档合并去重，不代表开奖前已采集。接口未提供公式版本。'
    result = metrics(rows)
    result.update(items=rows[(page-1)*50:page*50], page=page, page_size=50,
        limit=limit, available=available, skipped=skipped, conflicts=conflicts,
        source=source, end_issue=anchor, note=note,
        latest=rows[0]['nbr'] if rows else '', earliest=rows[-1]['nbr'] if rows else '')
    return result
