"""Qt-independent Rain cache and watch storage, shared by desktop and web."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from .yu28_openapi import algorithm_id


def cache_key(endpoint, params):
    return endpoint + ':' + json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


class RainStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS responses (
                    key TEXT PRIMARY KEY, payload TEXT NOT NULL, captured_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS watches (
                    algorithm_id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                    category TEXT NOT NULL, min_rate INTEGER NOT NULL DEFAULT 0,
                    window INTEGER NOT NULL DEFAULT 20, enabled INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS observations (
                    algorithm_id INTEGER NOT NULL, issue TEXT NOT NULL, prediction TEXT NOT NULL,
                    captured_at TEXT NOT NULL, PRIMARY KEY(algorithm_id,issue));
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, endpoint, params, payload):
        stamp = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO responses VALUES(?,?,?)',
                       (cache_key(endpoint, params), json.dumps(payload, ensure_ascii=False), stamp))
            # Observations are captured before the draw; settled history is never
            # retrospectively promoted into a prospective prediction.
            if endpoint == 'sf' and payload.get('predictNbr') and payload.get('predict'):
                db.execute('INSERT OR IGNORE INTO observations VALUES(?,?,?,?)',
                           (payload['id'], payload['predictNbr'], payload['predict'], stamp))
            # Bound parameterized browse caches; watches and observations remain.
            db.execute('DELETE FROM responses WHERE key NOT IN '
                       '(SELECT key FROM responses ORDER BY captured_at DESC LIMIT 256)')
        return stamp

    def cached(self, endpoint, **params):
        with self.connect() as db:
            row = db.execute('SELECT * FROM responses WHERE key=?', (cache_key(endpoint, params),)).fetchone()
        return (json.loads(row['payload']), row['captured_at']) if row else (None, '')

    def watch(self, detail, *, min_rate=0, window=20):
        identity = algorithm_id(detail['id'])
        if type(min_rate) is not int or not 0 <= min_rate <= 100 or window not in (20, 100):
            raise ValueError('命中率须为0～100，统计窗口须为20或100')
        with self.connect() as db:
            if db.execute('SELECT count(*) FROM watches WHERE enabled=1').fetchone()[0] >= 32 and not db.execute(
                    'SELECT 1 FROM watches WHERE algorithm_id=? AND enabled=1', (identity,)).fetchone():
                raise ValueError('最多关注32个算法')
            db.execute('INSERT OR REPLACE INTO watches VALUES(?,?,?,?,?,1)',
                       (identity, detail['name'], detail['category'], min_rate, window))

    def watches(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT * FROM watches ORDER BY algorithm_id')]

    def unwatch(self, identity):
        with self.connect() as db:
            db.execute('UPDATE watches SET enabled=0 WHERE algorithm_id=?', (algorithm_id(identity),))

    def observation(self, identity, issue):
        with self.connect() as db:
            row = db.execute('SELECT * FROM observations WHERE algorithm_id=? AND issue=?',
                             (algorithm_id(identity), str(issue))).fetchone()
        return dict(row) if row else None


def poll_delay(countdown, zero_reads=0):
    try:
        parts = list(map(int, countdown.split(':')))
        if len(parts) not in (2, 3) or any(x < 0 for x in parts) or parts[-1] > 59:
            return 15
        seconds = sum(x * 60**i for i, x in enumerate(reversed(parts)))
    except (ValueError, AttributeError):
        return 15
    if seconds == 0:
        return 15 if zero_reads >= 20 else 1
    return min(20, max(1, seconds-10)) if seconds > 15 else 1

