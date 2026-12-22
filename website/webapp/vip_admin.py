"""Administrator-managed VIP membership (R102: replaces the retired USDT checkout)."""
import time

MAX_DAYS = 3650


def expiries(store):
    with store.connect() as db:
        return {row['user_id']: row['expires'] for row in db.execute('SELECT user_id,expires FROM vip_memberships')}


def grant(store, user_id, days, *, now=None):
    """Add `days` to the user's membership (from today if it has lapsed); 0 ends it now."""
    if not isinstance(days, int) or not 0 <= days <= MAX_DAYS:
        raise ValueError('会员天数需要在 0～3650 之间')
    now = time.time() if now is None else now
    with store.connect() as db:
        user = db.execute('SELECT id,role FROM users WHERE id=?', (user_id,)).fetchone()
        if user is None:
            raise ValueError('账号不存在')
        if user['id'] == 1 or user['role'] == 'admin':
            raise ValueError('管理员不需要开通会员')
        if days == 0:
            db.execute('DELETE FROM vip_memberships WHERE user_id=?', (user_id,))
            return 0
        previous = db.execute('SELECT expires FROM vip_memberships WHERE user_id=?', (user_id,)).fetchone()
        expiry = max(now, previous['expires'] if previous else 0) + days * 86400
        db.execute('INSERT INTO vip_memberships(user_id,expires) VALUES(?,?) '
                   'ON CONFLICT(user_id) DO UPDATE SET expires=excluded.expires', (user_id, expiry))
        return expiry
