"""Account-scoped favorites and complete order totals for the mobile monitor."""
from datetime import datetime, timedelta, timezone
import json

from .condition_universe import universe

FAVORITES = 'combination_favorites:v1'


def favorites(store, *, key=None, saved=None, initial=None):
    allowed = {key: row['number'] for key,row in universe.items()}
    if key is not None and key not in allowed:
        raise ValueError('组合不存在')
    if initial is not None and any(k not in allowed for k in initial):
        raise ValueError('收藏包含无效组合')
    with store.connect() as db:
        if key is not None or initial is not None:
            db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT value FROM config WHERE key=?', (FAVORITES,)).fetchone()
        keys = set(json.loads(row['value'])) if row else set()
        if row is None and initial:
            keys.update(initial)
        if key is not None:
            keys.add(key) if saved else keys.discard(key)
        keys = sorted(keys, key=lambda k: allowed.get(k, k))
        if len(keys) > 2500:
            raise ValueError('收藏数量超过上限')
        changed = key is not None or row is None and bool(initial)
        if changed:
            db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)',
                       (FAVORITES, json.dumps(keys, ensure_ascii=False)))
    # Keep retired saved keys in storage as historical evidence, but never expose
    # them as available favorites or offer a new simulation from them.
    visible=[k for k in keys if k in allowed]
    return dict(keys=visible, names={k: allowed[k] for k in visible}, initialized=row is not None or changed)


def summary(store, *, timestamp=None, virtual_only=False):
    current = datetime.now(timezone(timedelta(hours=8))) if timestamp is None else datetime.fromtimestamp(timestamp, timezone(timedelta(hours=8)))
    start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    # Created timestamps have explicit offsets; SQLite julianday normalizes them.
    with store.connect() as db:
        rows = db.execute('''SELECT task_id,
            sum(CASE WHEN acceptance='ACCEPTED' AND julianday(created_at)>=julianday(?)
                AND julianday(created_at)<julianday(?) THEN amount ELSE 0 END) AS today_amount,
            sum(CASE WHEN acceptance='ACCEPTED' AND settled_at>=? AND settled_at<?
                THEN coalesce(pnl,0) ELSE 0 END) AS today_profit,
            sum(CASE WHEN acceptance='ACCEPTED' AND pnl IS NULL THEN amount ELSE 0 END) AS pending_amount,
            sum(CASE WHEN delivery!='NOT_SENT' AND acceptance NOT IN ('ACCEPTED','REJECTED')
                AND pnl IS NULL THEN amount ELSE 0 END) AS unconfirmed_amount,
            sum(CASE WHEN acceptance='ACCEPTED' AND pnl IS NOT NULL AND settled_at>=? AND settled_at<? THEN 1 ELSE 0 END) AS today_settled_count,
            count(*) AS records
            FROM web_task_orders NOT INDEXED ''' + ("WHERE delivery='LOCAL' AND account_id='website-simulation' AND chat_id='local' " if virtual_only else '') + 'GROUP BY task_id',
            (start.isoformat(), end.isoformat(), start.timestamp(), end.timestamp(), start.timestamp(), end.timestamp())).fetchall()
    fields = ('today_amount', 'today_profit', 'pending_amount', 'unconfirmed_amount', 'today_settled_count')
    items = [dict(row) for row in rows]
    return dict(day=start.date().isoformat(), timezone='Asia/Shanghai', unit='cents',
                totals={k: sum(r[k] for r in items) for k in fields}, items=items)
