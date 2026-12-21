"""Sign-in attempt limit per address.

Replaces WebStore.admit_login for every sign-in route. The old check also
refused everyone once 100 attempts had piled up site-wide, so any stranger
could lock the owner out by spraying wrong passwords. Only the address that
keeps failing is held back now. Kept outside store.py so the execution
contract files stay byte-identical.
"""
import time

WINDOW = 900
PER_ADDRESS = 10


def admit_login(store, key):
    with store.connect() as db:
        db.execute('DELETE FROM login_attempts WHERE stamp<?', (time.time()-WINDOW,))
        count = db.execute('SELECT count(*) FROM login_attempts WHERE ip=?', (key,)).fetchone()[0]
        if count >= PER_ADDRESS:
            return False
        db.execute('INSERT INTO login_attempts VALUES(?,?)', (key, time.time()))
    return True
