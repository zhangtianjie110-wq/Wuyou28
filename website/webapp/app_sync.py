"""Favorites shared by the iOS app and the website for one account.

The app saves sum sequences of one to three draws, two digits each
("13", "00 13", "01 02 03"), and tail conditions ("尾37").
Two- and three-draw sequences that the website also offers are stored in the
website's own favorites (combination_favorites:v1), so starring on either side
shows up on the other. Everything else, plus the app's display order and the
issue each favorite was starred at, lives in app_favorites:v1.
"""
import json
import re

from .condition_universe import universe
from .mobile import FAVORITES

APP = 'app_favorites:v1'
LIMIT = 2500
_SUM = r'(?:[01][0-9]|2[0-7])'
_KEY = re.compile(_SUM + '(?: ' + _SUM + '){0,2}|尾[0-9]{2}')


def start_issue(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 20_000_000:
        raise ValueError('收藏起始期号不正确')
    return value


def app_key(key):
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError('收藏格式不正确')
    return key


def web_key(key):
    """Website key for an app key, or None when the website does not offer it."""
    if key.startswith('尾'):
        return None
    seq = [str(int(v)) for v in key.split(' ')]
    if len(seq) < 2:
        return None
    value = ','.join(['sum'] * len(seq)) + ':' + '|'.join(seq)
    return value if value in universe else None


def from_web(value):
    kinds, _, values = value.partition(':')
    types, seq = kinds.split(','), values.split('|')
    if not 2 <= len(types) <= 3 or len(seq) != len(types) or any(t != 'sum' for t in types):
        return None
    if not all(v.isascii() and v.isdigit() and len(v) <= 2 for v in seq):
        return None
    key = ' '.join(f'{int(v):02d}' for v in seq)
    return key if _KEY.fullmatch(key) and web_key(key) == value else None


def _load(db):
    row = db.execute('SELECT value FROM config WHERE key=?', (FAVORITES,)).fetchone()
    web = json.loads(row['value']) if row else []
    row = db.execute('SELECT value FROM config WHERE key=?', (APP,)).fetchone()
    saved = json.loads(row['value']) if row else {}
    return web, list(saved.get('keys', [])), dict(saved.get('starts', {}))


def _view(web, keys, starts):
    shared = set(web)
    visible = [k for k in keys if (w := web_key(k)) is None or w in shared]
    present = set(visible)
    for value in web:
        key = from_web(value) if value in universe else None
        if key is not None and key not in present:
            visible.append(key)
            present.add(key)
    return dict(keys=visible, starts={k: v for k, v in starts.items() if k in present})


def _store(db, web, keys, starts):
    allowed = {key: row['number'] for key, row in universe.items()}
    web = sorted(set(web), key=lambda k: allowed.get(k, k))
    # Leave a missing website row missing, so the website can still import a
    # browser's older local favorites the first time it opens.
    if web or db.execute('SELECT 1 FROM config WHERE key=?', (FAVORITES,)).fetchone():
        db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)',
                   (FAVORITES, json.dumps(web, ensure_ascii=False)))
    db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)',
               (APP, json.dumps(dict(keys=keys, starts=starts), ensure_ascii=False)))


def _add(web, keys, starts, key, start):
    if key not in keys:
        keys.append(key)
    if start is not None and key not in starts:
        starts[key] = start
    value = web_key(key)
    if value is not None and value not in web:
        web.append(value)


def state(store):
    with store.connect() as db:
        return _view(*_load(db))


def change(store, key, saved, start=None):
    key, start = app_key(key), start_issue(start)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        web, keys, starts = _load(db)
        # Start from what the other side shows now, so a web-only favorite
        # keeps its place when the app touches the list.
        keys = _view(web, keys, starts)['keys']
        if saved:
            _add(web, keys, starts, key, start)
            if len(keys) > LIMIT:
                raise ValueError('收藏数量超过上限')
        else:
            keys = [k for k in keys if k != key]
            starts.pop(key, None)
            value = web_key(key)
            web = [w for w in web if w != value]
        _store(db, web, keys, starts)
        return _view(web, keys, starts)


def merge(store, items, starts=None):
    """Add favorites saved on a phone before it signed in; never removes any."""
    items = [app_key(k) for k in items]
    starts = {app_key(k): start_issue(v) for k, v in (starts or {}).items()}
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        web, keys, saved = _load(db)
        keys = _view(web, keys, saved)['keys']
        for key in items:
            _add(web, keys, saved, key, starts.get(key))
        if len(keys) > LIMIT:
            raise ValueError('收藏数量超过上限')
        _store(db, web, keys, saved)
        return _view(web, keys, saved)
