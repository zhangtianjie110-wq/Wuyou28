"""R108: a remembered sign-in keeps extending itself while it is being used.

accounts.py issues sessions and may not change (release contract), so this
module only moves their `expires` forward. A remembered sign-in lasts IDLE
after its last use and never longer than LONGEST after the sign-in itself.
Password changes, disabled accounts and signing out delete the session row,
so there is nothing left to extend.
"""
import time

DAY = 86400
IDLE = 30 * DAY
LONGEST = 180 * DAY
ISSUED = 7 * DAY        # what accounts.create_session gives a remembered sign-in


def prepare(store):
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS remembered_sessions ('
                   'token TEXT PRIMARY KEY, created REAL NOT NULL)')


def remember(store, token):
    """Mark a sign-in that was just issued as remembered; returns the cookie age."""
    from .accounts import token_hash
    now = time.time()
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM remembered_sessions WHERE token NOT IN (SELECT token FROM sessions)')
        db.execute('INSERT OR REPLACE INTO remembered_sessions(token,created) VALUES(?,?)', (token_hash(token), now))
        db.execute('UPDATE sessions SET expires=? WHERE token=?', (now + IDLE, token_hash(token)))
    return IDLE


def renew(store, session):
    """New cookie age when the session was extended, else None. At most one write a day."""
    now = time.time()
    left = session['expires'] - now
    if left > IDLE - DAY:
        return None
    with store.connect() as db:
        row = db.execute('SELECT created FROM remembered_sessions WHERE token=?', (session['token'],)).fetchone()
        if row is None and left <= DAY:
            return None         # not remembered: ends a day after the sign-in
        # Sign-ins from before R108 have no row; only a remembered one has more than a day left.
        created = row['created'] if row else session['expires'] - ISSUED
        until = min(now + IDLE, created + LONGEST)
        if until < session['expires'] + 60:
            return None         # reached the longest allowed
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('UPDATE sessions SET expires=? WHERE token=?', (until, session['token'])).rowcount:
            return None         # signed out meanwhile
        if row is None:
            db.execute('INSERT OR IGNORE INTO remembered_sessions(token,created) VALUES(?,?)', (session['token'], created))
    return int(until - now)
