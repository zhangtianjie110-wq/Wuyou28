import time


def grant_vip(app, identity, *, expires=None):
    with app.state.store.connect() as db:
        db.execute('INSERT INTO vip_memberships(user_id,expires) VALUES(?,?) '
                   'ON CONFLICT(user_id) DO UPDATE SET expires=excluded.expires',
                   (identity, time.time()+86400 if expires is None else expires))
