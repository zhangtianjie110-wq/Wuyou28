"""Rehearsal: R101 payload, latest draw 18:58 Beijing, clock pinned to 19:05 Beijing."""
import os, sys, time as _time, types
from datetime import datetime, timedelta, timezone
sys.path.insert(0, '/tmp/r101/payload')
os.environ.setdefault('WUYOU28_HISTORY_FALLBACK', 'off')
import uvicorn
from webapp.server import create_app
from webapp.vault import MemoryVault
from webapp.next_draw_history import history
from webapp import public_history
BJ = timezone(timedelta(hours=8))
ROOT = sys.argv[1]
app = create_app(ROOT, vault=MemoryVault('yu28_0123456789abcdef'), background=False, legacy_history=ROOT + '/legacy.db',
                 account_vault_factory=lambda root, identity: MemoryVault())
store = app.state.store
from webapp.captcha import Captchas
Captchas._new_code = lambda self: '6 + 2'
if not store.get('admin'): store.set_password('Admin-Local-2026')
h = history(store)
# Cut the history at the most recent 18:5x draw before the nightly 19:00 pause.
cut = len(h.values)
while True:
    cut -= 1
    t = datetime.fromtimestamp(h.times[cut], BJ)
    if t.hour == 18 and t.minute >= 50:
        break
cut += 1
del h.values[cut:]; del h.times[cut:]
for family in h.positions.values():
    for i, arr in enumerate(family):
        keep = [x for x in arr if x < cut]; del arr[:]; arr.extend(keep)
h._interval_maxima = None; h._summary = None; h.index = dict(h.index, last=cut)
h._checked = 1e18  # no refresh from the DB beyond the cut
lastdraw = datetime.fromtimestamp(h.times[cut-1], BJ)
pinned = lastdraw.replace(hour=19, minute=5, second=0).timestamp(); offset = pinned - _time.time()
def row(issue, value, stamp):
    d = [value // 100, value // 10 % 10, value % 10]; s = sum(d)
    return dict(nbr=str(issue), time=stamp, number=f'{d[0]}+{d[1]}+{d[2]}={s}',
                combination=('大' if s >= 14 else '小') + ('双' if s % 2 == 0 else '单'))
store.save_draws([row(o + 1, h.values[o], datetime.fromtimestamp(h.times[o], BJ).strftime('%Y-%m-%d %H:%M:%S')) for o in range(cut - 60, cut)])
fake = types.SimpleNamespace(time=lambda: _time.time() + offset)
public_history.time = fake
print('pinned clock', datetime.fromtimestamp(fake.time(), BJ), 'last draw', lastdraw, 'issue', cut, flush=True)
uvicorn.run(app, host='127.0.0.1', port=int(os.environ.get('PORT', '8799')), log_level='warning')
