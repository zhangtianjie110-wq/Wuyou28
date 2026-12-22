"""R108: "a favorite came up" messages kept on the account, shared by the app and the website.

Messages are worked out from the account's favorites and the draw history when
someone reads them, so nothing runs in the background. `last` is the newest
issue already checked; a deleted message is behind it and never comes back.
Keys are the app's favorite keys ("13", "03 15", "尾37"), see app_sync.py.
Everything lives in one config row of the account's own database.
"""
import json

from . import app_sync

MESSAGES = 'app_messages:v1'
LIMIT = 500             # newest messages kept
FIRST = 480             # draws looked back the first time, as the website did before
LONGEST_GAP = 200_000   # draws checked at once after a long absence (over a year)


def message_id(issue, key):
    return f'{issue}:{key}'


def _sums(source, first, last):
    """{issue: sum} for the issues first..last that exist."""
    values = source.values
    return {issue: sum(divmod(values[issue - 1] // 10, 10)) + values[issue - 1] % 10
            for issue in range(max(1, first), min(last, len(values)) + 1)}


def _endings(sums, issue):
    """Every favorite key that this draw completes."""
    now = sums[issue]
    result = [f'{now:02d}']
    if issue - 1 in sums:
        result.append(f'{sums[issue - 1]:02d} {now:02d}')
        result.append(f'尾{sums[issue - 1] % 10}{now % 10}')
        if issue - 2 in sums:
            result.append(f'{sums[issue - 2]:02d} {sums[issue - 1]:02d} {now:02d}')
    return result


def _load(db):
    row = db.execute('SELECT value FROM config WHERE key=?', (MESSAGES,)).fetchone()
    return json.loads(row['value']) if row else None


def _refresh(db, source):
    """Saved state brought up to the newest draw, and whether it changed."""
    state, latest = _load(db), len(source.values)
    first = state is None
    if first:
        state = dict(last=max(0, latest - FIRST), cut=0, gone=[], items=[])
    elif state['last'] >= latest:
        return state, False
    saved = app_sync._view(*app_sync._load(db))
    favorites, starts = set(saved['keys']), saved['starts']
    begin = max(state['last'], latest - LONGEST_GAP)
    found = []
    if favorites:
        sums = _sums(source, begin - 1, latest)
        for issue in range(begin + 1, latest + 1):
            for key in _endings(sums, issue):
                # Without a start the favorite counts from now on, not for older draws.
                if key in favorites and issue > starts.get(key, latest if first else 0):
                    found.append([issue, key, first])
    state['items'] = (found[::-1] + state['items'])[:LIMIT]
    state['last'] = latest
    return state, True


def _save(db, state):
    db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)',
               (MESSAGES, json.dumps(state, ensure_ascii=False)))


def _view(state, source):
    items = [dict(id=message_id(issue, key), issue=issue, key=key, read=read, time=source.draw(issue - 1)['time'])
             for issue, key, read in state['items'] if issue <= len(source.values)]
    return dict(items=items, unread=sum(not item['read'] for item in items), last=state['last'])


def _change(store, source, edit=None):
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        state, changed = _refresh(db, source)
        if edit is not None:
            before = json.dumps(state)
            edit(state)
            changed = changed or json.dumps(state) != before
        if changed:
            _save(db, state)
    return _view(state, source)


def state(store, source):
    with store.connect() as db:
        saved = _load(db)
    if saved is not None and saved['last'] >= len(source.values):
        return _view(saved, source)     # the usual case: nothing to write
    return _change(store, source)


def _chosen(ids, through):
    if (ids is None) == (through is None):
        raise ValueError('请选择消息')
    wanted = set(ids or ())
    return lambda item: item[0] <= through if through is not None else message_id(item[0], item[1]) in wanted


def read(store, source, ids=None, through=None):
    chosen = _chosen(ids, through)

    def edit(state):
        for item in state['items']:
            if chosen(item):
                item[2] = True
    return _change(store, source, edit)


def delete(store, source, ids=None, through=None):
    chosen = _chosen(ids, through)

    def edit(state):
        removed = [item for item in state['items'] if chosen(item)]
        state['items'] = [item for item in state['items'] if not chosen(item)]
        if through is not None:
            state['cut'] = max(state['cut'], min(through, state['last']))
        # Remembered so that another phone's old messages do not bring them back.
        state['gone'] = ([message_id(i, k) for i, k, _ in removed if i > state['cut']] + state['gone'])[:LIMIT]
    return _change(store, source, edit)


def merge(store, source, items):
    """Add the messages a phone kept before they were on the account."""
    wanted = [(item['issue'], app_sync.app_key(item['key']), item['read']) for item in items]

    def edit(state):
        have = {message_id(i, k): [i, k, r] for i, k, r in state['items']}
        gone = set(state['gone'])
        for issue, key, seen in wanted:
            name = message_id(issue, key)
            if name in have or name in gone or not state['cut'] < issue <= state['last']:
                continue
            sums = _sums(source, issue - 2, issue)
            if issue in sums and key in _endings(sums, issue):
                have[name] = [issue, key, seen]
        state['items'] = sorted(have.values(), key=lambda item: -item[0])[:LIMIT]
    return _change(store, source, edit)
