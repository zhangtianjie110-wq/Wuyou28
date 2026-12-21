"""Local dev server: R99+R100 webapp with the real archive, seeded recent draws,
and a fake upstream that adds one draw every INTERVAL seconds."""
import os, sys, random, threading, time
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.expanduser('~/srv'))
os.environ.setdefault('WUYOU28_HISTORY_FALLBACK', 'off')
import uvicorn
from webapp.server import create_app
from webapp.vault import MemoryVault
from webapp.next_draw_history import history
from webapp.captcha import Captchas
if os.environ.get('FIXED_CAPTCHA'): Captchas._new_code = lambda self: '6 + 2'

ROOT = sys.argv[1] if len(sys.argv) > 1 else '/tmp/wy-site'
INTERVAL = int(os.environ.get('DRAW_INTERVAL', '210'))
KEY = 'yu28_0123456789abcdef'
app = create_app(ROOT, vault=MemoryVault(KEY), background=False, legacy_history=ROOT + '/legacy.db',
                 account_vault_factory=lambda root, identity: MemoryVault())
store = app.state.store
if not store.get('admin'):
    store.set_password('Admin-Local-2026')
BJ = timezone(timedelta(hours=8))
h = history(store)

def row(issue, value, stamp):
    d = [value // 100, value // 10 % 10, value % 10]; s = sum(d)
    return dict(nbr=str(issue), time=stamp, number=f'{d[0]}+{d[1]}+{d[2]}={s}',
                combination=('大' if s >= 14 else '小') + ('双' if s % 2 == 0 else '单'))

last = len(h.values)
if not store.draws(page_size=1)['items']:
    rows = []
    for off in range(max(0, last - 1200), last):
        stamp = datetime.fromtimestamp(h.times[off], BJ).strftime('%Y-%m-%d %H:%M:%S')
        rows.append(row(off + 1, h.values[off], stamp))
    for i in range(0, len(rows), 200):
        store.save_draws(rows[i:i + 200])
print('archive last issue', last, datetime.fromtimestamp(h.times[last - 1], BJ))

def tick():
    nxt = time.time() + 20
    while True:
        left = int(max(0, nxt - time.time()))
        store.save('kj', {'limit': 1}, {'countdown': f'{left // 60:02d}:{left % 60:02d}', 'data': []})
        if left <= 0 and not os.environ.get('NO_DRAW'):
            h2 = history(store); h2.refresh(store)
            issue = len(h2.values) + 1
            # also include anything in the DB beyond the archive
            top = int(store.draws(page_size=1)['items'][0]['nbr'])
            issue = max(issue, top + 1)
            v = random.randrange(1000)
            store.save_draws([row(issue, v, datetime.now(BJ).strftime('%Y-%m-%d %H:%M:%S'))])
            h2._checked = 0; h2.refresh(store)
            print('new draw', issue, v, flush=True)
            nxt = time.time() + INTERVAL
        time.sleep(1)

threading.Thread(target=tick, daemon=True).start()
uvicorn.run(app, host='127.0.0.1', port=int(os.environ.get('PORT', '8787')), log_level='warning')
