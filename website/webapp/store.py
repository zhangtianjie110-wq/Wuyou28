from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from app.yu28_store import RainStore
from app.yu28 import parse_latest_response
from .accounts import AccountStore, hashed as password_hash, token_hash as digest
from .history import HistoryStore
from .local_algorithms import LocalAlgorithmStore
from . import limits

DRAW_RETENTION = 50_000

class WebStore(LocalAlgorithmStore, HistoryStore, AccountStore, RainStore):
    def __init__(self, root):
        self._progress_cache = {}
        self._progress_lock = threading.Lock()
        self.root = Path(root)
        # The fast website cache is kept in website.sqlite3.  When a verified
        # full archive is configured, read-only analytics use that archive
        # while homepage/task paths continue using the cache.
        from .full_history_analytics import archive_path
        self.full_history_path = archive_path()
        super().__init__(self.root / 'website.sqlite3')
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS login_attempts (ip TEXT NOT NULL, stamp REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS login_attempts_stamp ON login_attempts(stamp);
                CREATE TABLE IF NOT EXISTS draws (
                    nbr TEXT PRIMARY KEY, time TEXT NOT NULL, number TEXT NOT NULL,
                    combination TEXT NOT NULL, result INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS draw_order ON draws(length(nbr) DESC,nbr DESC);
                CREATE TABLE IF NOT EXISTS web_task_draw_results (
                    order_id INTEGER PRIMARY KEY, outcome TEXT NOT NULL, pnl INTEGER NOT NULL,
                    actual TEXT NOT NULL, draw_time TEXT NOT NULL, recorded_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, algorithm_id INTEGER,
                    name TEXT NOT NULL, min_rate INTEGER NOT NULL, window INTEGER NOT NULL,
                    state TEXT NOT NULL, created REAL NOT NULL, scheme_id INTEGER);
                CREATE TABLE IF NOT EXISTS schemes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                    selection TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS task_records (
                    task_id INTEGER NOT NULL, issue TEXT NOT NULL, prediction TEXT NOT NULL,
                    captured REAL NOT NULL, hit INTEGER, number TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(task_id,issue));
                CREATE TABLE IF NOT EXISTS web_task_runs (
                    task_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, armed INTEGER NOT NULL DEFAULT 0,
                    settings TEXT NOT NULL, account_id TEXT NOT NULL, chat_id TEXT NOT NULL,
                    since_issue TEXT NOT NULL, started REAL NOT NULL, note TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS web_task_checks (
                    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, run_id TEXT NOT NULL,
                    issue TEXT NOT NULL, code TEXT NOT NULL, note TEXT NOT NULL,
                    details TEXT NOT NULL, created REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS web_checks_task ON web_task_checks(task_id,id DESC);
                CREATE INDEX IF NOT EXISTS web_checks_run_issue ON web_task_checks(run_id,issue,id DESC);
                CREATE TABLE IF NOT EXISTS web_task_orders (
                    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, run_id TEXT NOT NULL,
                    issue TEXT NOT NULL, slot INTEGER NOT NULL, account_id TEXT NOT NULL, chat_id TEXT NOT NULL,
                    amount INTEGER NOT NULL, legs TEXT NOT NULL, settlement_rule TEXT NOT NULL,
                    actual_rule TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, send_before TEXT NOT NULL,
                    nonce INTEGER NOT NULL UNIQUE, content TEXT NOT NULL, message_id INTEGER,
                    delivery TEXT NOT NULL DEFAULT 'RESERVED', acceptance TEXT NOT NULL DEFAULT 'AWAITING',
                    bot_receipt_id INTEGER, outcome TEXT, pnl INTEGER, actual TEXT,
                    note TEXT NOT NULL DEFAULT '', UNIQUE(task_id,issue,slot));
                CREATE INDEX IF NOT EXISTS web_orders_task_page ON web_task_orders(task_id,id DESC);
                CREATE INDEX IF NOT EXISTS web_orders_run ON web_task_orders(run_id,id);
                CREATE INDEX IF NOT EXISTS web_orders_run_issue ON web_task_orders(run_id,issue,id);
                CREATE INDEX IF NOT EXISTS web_orders_account_issue ON web_task_orders(account_id,chat_id,issue);
                CREATE INDEX IF NOT EXISTS web_orders_draw_totals ON web_task_orders(issue)
                    WHERE acceptance='ACCEPTED' AND delivery!='NOT_SENT';
                CREATE INDEX IF NOT EXISTS web_orders_pending_window ON web_task_orders(account_id,chat_id,length(issue),issue,id)
                    WHERE delivery NOT IN ('NOT_SENT','RESERVED') AND pnl IS NULL AND acceptance!='REJECTED';
            ''')
            # Scheme tasks have a real scheme link and no algorithm identity.
            db.execute('BEGIN IMMEDIATE')
            order_columns = {row['name'] for row in db.execute('PRAGMA table_info(web_task_orders)')}
            if 'settled_at' not in order_columns:
                db.execute('ALTER TABLE web_task_orders ADD COLUMN settled_at REAL')
                db.execute('UPDATE web_task_orders SET settled_at=? WHERE pnl IS NOT NULL', (time.time(),))
            columns = {row['name']: row for row in db.execute('PRAGMA table_info(tasks)')}
            if columns['algorithm_id']['notnull']:
                db.execute('''CREATE TABLE tasks_migrated (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, algorithm_id INTEGER,
                    name TEXT NOT NULL, min_rate INTEGER NOT NULL, window INTEGER NOT NULL,
                    state TEXT NOT NULL, created REAL NOT NULL, scheme_id INTEGER)''')
                db.execute('''INSERT INTO tasks_migrated(id,algorithm_id,name,min_rate,window,state,created)
                    SELECT id,algorithm_id,name,min_rate,window,state,created FROM tasks''')
                db.execute('DROP TABLE tasks')
                db.execute('ALTER TABLE tasks_migrated RENAME TO tasks')
            elif 'scheme_id' not in columns:
                db.execute('ALTER TABLE tasks ADD COLUMN scheme_id INTEGER')

        from .balance_history import install as install_balance_history
        with self.connect() as db:install_balance_history(db)

        self.migrate_accounts()
        self.init_history()
        self.init_local_algorithms()
        from .execution_audit import install
        with self.connect() as db:install(db)
        from .task_progress import install as install_progress
        with self.connect() as db:install_progress(db)
        self.prune_draws()

    @staticmethod
    def _prune_draws(db):
        # Numeric issue order, not insertion/time order; late history cannot
        # displace newer draws. Runs in the same transaction as each insert.
        db.execute('DELETE FROM draws WHERE nbr IN (SELECT nbr FROM draws '
                   'ORDER BY length(nbr) DESC,nbr DESC LIMIT -1 OFFSET ?)', (DRAW_RETENTION,))

    def prune_draws(self):
        with self.connect() as db:
            self._prune_draws(db)

    def _full_history_ready(self):
        path = self.full_history_path
        if not path or not path.is_file():
            return False
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='draws'").fetchone() is not None
        except (OSError, sqlite3.Error):
            return False

    def _full_history_rows(self, *, start=None, end=None, limit=None):
        clauses, params = [], []
        if start:
            if '-' in str(start):
                clauses.append('substr(draw_time,1,10)>=?')
            else:
                clauses.append('issue>=?')
            params.append(str(start))
        if end:
            if '-' in str(end):
                clauses.append('substr(draw_time,1,10)<=?')
            else:
                clauses.append('issue<=?')
            params.append(str(end))
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        tail = ' LIMIT ?' if limit is not None else ''
        if limit is not None: params.append(int(limit))
        with closing(sqlite3.connect(self.full_history_path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            query = ('SELECT CAST(issue AS TEXT) AS nbr, draw_time AS time, '
                     "number || '=' || CAST(total AS TEXT) AS number, total AS result "
                     'FROM draws' + where + ' ORDER BY issue DESC' + tail)
            return db.execute(query, params).fetchall()

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM config WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self.connect() as db:
            # Compare in the same statement: concurrent writers cannot race a
            # separate read, and unchanged values do not dirty database pages.
            db.execute('INSERT INTO config VALUES(?,?) ON CONFLICT(key) DO UPDATE '
                       'SET value=excluded.value WHERE config.value IS NOT excluded.value',
                       (key, json.dumps(value)))

    def schemes(self):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM schemes ORDER BY updated DESC,id DESC').fetchall()
        return [{**dict(row), 'selection': json.loads(row['selection'])} for row in rows]

    def save_scheme(self, name, selection, identity=None):
        name = limits.scheme_name(name)
        stamp = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if identity is not None:
                if not db.execute('SELECT 1 FROM schemes WHERE id=?', (identity,)).fetchone():
                    return None
                self._require_stopped(db, scheme_id=identity)
            self._unique_scheme_name(db, name, identity)
            if identity is None:
                self._check_scheme_capacity(db)
                identity = db.execute('INSERT INTO schemes(name,selection,created,updated) VALUES(?,?,?,?)',
                    (name, json.dumps(selection), stamp, stamp)).lastrowid
            else:
                if not db.execute('UPDATE schemes SET name=?,selection=?,updated=? WHERE id=?',
                    (name, json.dumps(selection), stamp, identity)).rowcount:
                    return None
            row = db.execute('SELECT * FROM schemes WHERE id=?', (identity,)).fetchone()
        return {**dict(row), 'selection': json.loads(row['selection'])}

    @staticmethod
    def _check_scheme_capacity(db):
        if db.execute('SELECT count(*) FROM schemes').fetchone()[0] >= limits.SAVED_SCHEME_MAX:
            raise ValueError('每个账号最多保存50个方案')

    @staticmethod
    def _check_running_capacity(db, exclude_task_id=0):
        count = db.execute("SELECT count(*) FROM tasks t LEFT JOIN web_task_runs r ON r.task_id=t.id "
                           "WHERE t.id!=? AND t.state!='deleted' "
                           "AND (t.state='running' OR COALESCE(r.armed,0)=1)", (exclude_task_id,)).fetchone()[0]
        if count >= limits.RUNNING_TASK_MAX:
            raise ValueError(f'最多同时运行{limits.RUNNING_TASK_MAX}个任务')

    @staticmethod
    def _unique_scheme_name(db, name, identity=None):
        # Casefold handles non-ASCII names too; normalization matches input rules.
        import unicodedata
        key = unicodedata.normalize('NFC', name).casefold()
        if any(row['id'] != identity and unicodedata.normalize('NFC', row['name'].strip()).casefold() == key
               for row in db.execute('SELECT id,name FROM schemes')):
            raise ValueError('已有同名方案，请更换方案名称')

    @staticmethod
    def _require_stopped(db, *, scheme_id=None, task_id=None):
        clause, value = ('t.scheme_id=?', scheme_id) if scheme_id is not None else ('t.id=?', task_id)
        if db.execute("SELECT 1 FROM tasks t LEFT JOIN web_task_runs r ON r.task_id=t.id WHERE " + clause +
                      " AND t.state!='deleted' AND (t.state='running' OR COALESCE(r.armed,0)=1)", (value,)).fetchone():
            raise ValueError('请先停止此方案，再修改设置')

    def save_scheme_settings(self, identity, settings):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM schemes WHERE id=?', (identity,)).fetchone():
                return None
            self._require_stopped(db, scheme_id=identity)
            db.execute('INSERT OR REPLACE INTO config VALUES(?,?)',
                       ('scheme_settings:'+str(identity), json.dumps(settings)))
        return settings

    def add_scheme_task(self, identity=None, *, name=None, selection=None):
        """Create and attach in one transaction; reuse an already attached scheme."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if identity is None:
                name = limits.scheme_name(name)
                self._unique_scheme_name(db, name)
                self._check_scheme_capacity(db)
                stamp = time.time()
                identity = db.execute('INSERT INTO schemes(name,selection,created,updated) VALUES(?,?,?,?)',
                    (name, json.dumps(selection), stamp, stamp)).lastrowid
            scheme = db.execute('SELECT * FROM schemes WHERE id=?', (identity,)).fetchone()
            if scheme is None:
                return None
            from .markets import require_executable
            require_executable(json.loads(scheme['selection']))
            existing = db.execute("SELECT id FROM tasks WHERE scheme_id=? AND state!='deleted'", (identity,)).fetchone()
            task_id = existing['id'] if existing else db.execute(
                "INSERT INTO tasks(algorithm_id,name,min_rate,window,state,created,scheme_id) VALUES(NULL,?,0,20,'paused',?,?)",
                (scheme['name'], time.time(), identity)).lastrowid
            return dict(id=task_id, scheme_id=identity)

    def admit_login(self, ip):
        # Persist limits across service restarts. Only the address that keeps
        # failing is held back: a site-wide cap would let any stranger lock
        # the owner out by spraying wrong passwords from a few addresses.
        with self.connect() as db:
            db.execute('DELETE FROM login_attempts WHERE stamp<?', (time.time()-900,))
            count = db.execute('SELECT count(*) FROM login_attempts WHERE ip=?', (ip,)).fetchone()[0]
            if count >= 10:
                return False
            db.execute('INSERT INTO login_attempts VALUES(?,?)', (ip, time.time()))
        return True

    def clear_login_attempts(self, ip):
        with self.connect() as db:
            db.execute('DELETE FROM login_attempts WHERE ip=?', (ip,))

    def save_draws(self, rows, *, source='rain:stored'):
        values = []
        for row in rows:
            draw = parse_latest_response({'countdown': '', 'data': [row]})
            values.append((draw.nbr, draw.time, draw.number, draw.combination, int(draw.result)))
        if not values:
            return 0
        # Evidence contains only validated draw fields, never keys, URLs or accounts.
        raw = json.dumps(sorted(set(values)),ensure_ascii=False,separators=(',',':'))
        signature = hashlib.sha256((source+'\n'+raw).encode()).hexdigest()
        now = time.time();conflicts = []
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if len(values)<=500:
                known={r['nbr']:tuple(r) for r in db.execute(
                    'SELECT * FROM draws WHERE nbr IN ('+','.join('?' for _ in values)+')', [r[0] for r in values])}
            else:
                known={r['nbr']:tuple(r) for r in db.execute('SELECT * FROM draws')}
            for row in values:
                old=known.get(row[0])
                if old is not None and old!=row:
                    conflicts.append((row,old))
                else:
                    known[row[0]]=row
            db.execute('INSERT INTO draw_evidence VALUES(?,?,?,?,?,1) ON CONFLICT(signature) '
                       'DO UPDATE SET last_seen=excluded.last_seen,observations=draw_evidence.observations+1',
                       (signature,source,raw,now,now))
            if conflicts:
                for row,old in conflicts:
                    db.execute('INSERT INTO draw_conflicts VALUES(?,?,?,?,?,?,?,1) '
                        'ON CONFLICT(issue,signature) DO UPDATE SET last_seen=excluded.last_seen,'
                        'observations=draw_conflicts.observations+1',
                        (row[0],signature,json.dumps(old),json.dumps(row),source,now,now))
            else:
                before = db.total_changes
                db.executemany('INSERT OR IGNORE INTO draws VALUES(?,?,?,?,?)', values)
                inserted = db.total_changes-before
                if inserted:
                    latest=max(values,key=lambda row:int(row[0]))
                    db.execute('INSERT OR IGNORE INTO web_draw_observations VALUES(?,?,?)',(latest[0],latest[1],now))
                    db.execute('DELETE FROM web_draw_observations WHERE issue IN (SELECT issue FROM web_draw_observations ORDER BY length(issue) DESC,issue DESC LIMIT -1 OFFSET 2000)')
                self.settle_local_forecasts(db, values)
                db.execute('DELETE FROM history_repairs WHERE issue IN (SELECT nbr FROM draws)')
                self._prune_draws(db)
        # Commit evidence before reporting the failure; reject the entire batch,
        # including its new rows, before any forecast/cache writes.
        if conflicts:
            raise ValueError('第 '+conflicts[0][0][0]+' 期开奖记录存在冲突，已保留原记录，请核实雨28数据')
        return inserted

    def draws(self, page=1, page_size=50, issue='', day=''):
        clauses, params = [], []
        if issue:
            clauses.append('nbr=?')
            params.append(issue)
        if day:
            clauses.append('time>=? AND time<?')
            params.extend([day+' 00:00:00', day+' 99:99:99'])
        where = (' WHERE '+' AND '.join(clauses)) if clauses else ''
        with self.connect() as db:
            total = db.execute('SELECT count(*) FROM draws'+where, params).fetchone()[0]
            rows = db.execute('SELECT * FROM draws'+where+' ORDER BY length(nbr) DESC,nbr DESC LIMIT ? OFFSET ?',
                              (*params, page_size, (page-1)*page_size)).fetchall()
        return dict(items=[dict(row) for row in rows], total=total, page=page, pageSize=page_size)

    def streaks(self, records):
        from .streaks import enrich_streaks, pattern_span
        issues = sorted({str(issue) for record in records for issue in pattern_span(record)[0]})
        draws = {}
        with self.connect() as db:
            for offset in range(0, len(issues), 400):
                batch = issues[offset:offset + 400]
                marks = ','.join('?' for _ in batch)
                rows = db.execute(f'SELECT nbr,number,result FROM draws WHERE nbr IN ({marks})', batch)
                draws.update((row['nbr'], dict(row)) for row in rows)
        return enrich_streaks(records, draws)

    def import_history(self, path):
        """Read the existing desktop draw table, never write its database."""
        source = Path(path).resolve()
        count = 0
        with sqlite3.connect(source.as_uri()+'?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            cursor = db.execute('SELECT nbr,draw_time AS time,number,combination FROM yu28_draws')
            while rows := cursor.fetchmany(1000):
                count += self.save_draws([dict(row) for row in rows])
        return count

    def statistics(self, limit=500, start=None, end=None):
        from .full_history_analytics import statistics
        return statistics(self, limit, start, end)

    def omission(self, limit=1000, dimension='number'):
        from .full_history_analytics import omission
        return omission(self, limit, dimension)

    def tasks(self, include_deleted=False):
        with self.connect() as db:
            columns = {row['name'] for row in db.execute('PRAGMA table_info(task_records)')}
            bets = "sum(CASE WHEN typeof(r.amount) IN ('integer','real') AND r.amount>0 THEN 1 ELSE 0 END)" if 'amount' in columns else '0'
            rows = db.execute(f'''SELECT t.*,count(r.issue) AS recorded,{bets} AS bet_count,
                sum(CASE WHEN r.hit=1 THEN 1 ELSE 0 END) AS hits,
                sum(CASE WHEN r.hit=0 THEN 1 ELSE 0 END) AS misses,
                sum(CASE WHEN r.hit IS NULL AND r.issue IS NOT NULL THEN 1 ELSE 0 END) AS pending
                FROM tasks t LEFT JOIN task_records r ON r.task_id=t.id
                WHERE (? OR t.state!='deleted')
                GROUP BY t.id ORDER BY t.id DESC''', (include_deleted,)).fetchall()
        items = [dict(row) for row in rows]
        with self.connect() as db:
            configs = {row['key']: json.loads(row['value']) for row in
                       db.execute("SELECT key,value FROM config WHERE key LIKE 'task_config:%' OR key LIKE 'scheme_settings:%' OR key='scheme_task_settings'")}
            schemes = {row['id']: dict(row) for row in db.execute('SELECT id,name,selection FROM schemes')}
            # This is an account-wide aggregate. Sequential reads avoid a table
            # lookup for every row through the task/id pagination index.
            counts = {row[0]:row[1] for row in db.execute("SELECT task_id,count(DISTINCT issue) FROM web_task_orders NOT INDEXED WHERE acceptance='ACCEPTED' GROUP BY task_id")}
            runs = {row['task_id']:row['note'] for row in db.execute('SELECT task_id,note FROM web_task_runs')}
            gap_notices={row['task_id']:json.loads(row['value']) for row in db.execute(
                "SELECT r.task_id,c.value FROM web_task_runs r JOIN config c ON c.key='web_run_gap_notice:'||r.run_id")}
        for item in items:
            item['bet_count'] += counts.get(item['id'],0)
            item['execution_note'] = runs.get(item['id'],'')
            notice=gap_notices.get(item['id'],'')
            if notice and notice not in item['execution_note']:item['execution_note']+='；'+notice
            if item['scheme_id'] is not None:
                scheme = schemes.get(item['scheme_id'])
                settings = configs.get('scheme_settings:'+str(item['scheme_id']), configs.get('scheme_task_settings', {}))
                if scheme:
                    item.update(name=scheme['name'], selection=json.loads(scheme['selection']))
                item.update(base_amount=settings.get('amount', 10.0), bet_direction=settings.get('direction', 'forward'))
                continue
            item.update(configs.get('task_config:'+str(item['id']), {}))
            if item.get('strategy_name'):
                item['algorithm_name']=item['name']
                item['name']=item['strategy_name']
        return items

    def task_settings(self, identity, settings=None):
        with self.connect() as db:
            # Serialize the existence check with deletion and the configuration write.
            if settings is not None:
                db.execute('BEGIN IMMEDIATE')
            task = db.execute("SELECT * FROM tasks WHERE id=? AND state!='deleted'", (identity,)).fetchone()
            if task is None:
                return None
            key = 'task_config:'+str(identity)
            if settings is not None:
                self._require_stopped(db, task_id=identity)
                db.execute('INSERT OR REPLACE INTO config(key,value) VALUES(?,?)', (key,json.dumps(settings)))
            row = db.execute('SELECT value FROM config WHERE key=?', (key,)).fetchone()
            config = json.loads(row[0]) if row else dict(execution_window=None,base_amount=2.0,
                multiplier_sequence=[1,2,4,8],stop_profit=100.0,stop_loss=100.0)
            config.setdefault('message_format',dict(special_separator='押',special_order='content_first',
                ball_separator='/',ball_order='content_first'))
            config.setdefault('stop_win_streak',0)
            config.setdefault('stop_loss_streak',0)
            config.setdefault('bet_direction','forward')
            config.setdefault('strategy_name','')
            config.setdefault('play_type','single_number')
            config.setdefault('amount_mode','fixed')
            config.setdefault('total_amount',100.0)
            config.setdefault('number_amounts',[])
            return dict(task=dict(task),settings=config,windows=[])

    def create_task(self, watch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check_running_capacity(db)
            if db.execute("SELECT 1 FROM tasks WHERE algorithm_id=? AND state='running'",
                          (watch['algorithm_id'],)).fetchone():
                raise ValueError('这个算法已有运行中的任务')
            return db.execute('INSERT INTO tasks(algorithm_id,name,min_rate,window,state,created) '
                              "VALUES(?,?,?,?,'running',?)", (watch['algorithm_id'],watch['name'],
                              watch['min_rate'],watch['window'],time.time())).lastrowid

    def set_task_state(self, identity, state):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM tasks WHERE id=?', (identity,)).fetchone()
            if row is None or row['state'] == 'deleted':
                raise ValueError('任务不存在')
            if state == 'running' and row['state'] != 'running':
                if row['scheme_id'] is not None:
                    raise ValueError('旧方案任务已停用，请使用网页模拟任务')
                self._check_running_capacity(db, identity)
                if db.execute("SELECT 1 FROM tasks WHERE algorithm_id=? AND state='running' AND id!=?",
                              (row['algorithm_id'], identity)).fetchone():
                    raise ValueError('这个算法已有运行中的任务')
                watch = db.execute('SELECT enabled FROM watches WHERE algorithm_id=?', (row['algorithm_id'],)).fetchone()
                if not watch or not watch['enabled']:
                    raise ValueError('先重新关注这个算法，再继续任务')
            db.execute('UPDATE tasks SET state=? WHERE id=?', (state,identity))

    def unwatch(self, identity):
        super().unwatch(identity)
        with self.connect() as db:
            db.execute("UPDATE tasks SET state='paused' WHERE algorithm_id=? AND state!='deleted'", (identity,))

    def capture_tasks(self, detail, latest_issue):
        """Only observed future predictions enter records; no historical backfill."""
        identity = detail['id']
        stamp = time.time()
        records = {row['nbr']: row for row in detail['records'] if type(row['hit']) is bool}
        with self.connect() as db:
            # Settle already captured records, including paused tasks.
            for issue, row in records.items():
                db.execute('''UPDATE task_records SET hit=?,number=? WHERE issue=? AND prediction=?
                    AND hit IS NULL AND task_id IN (SELECT id FROM tasks WHERE algorithm_id=?)''',
                    (int(row['hit']),row['number'],issue,row['predict'],identity))
            if not latest_issue or detail.get('predictNbr') != str(int(latest_issue)+1) or not detail.get('predict'):
                return
            original = db.execute('SELECT prediction FROM observations WHERE algorithm_id=? AND issue=?',
                                  (identity,detail['predictNbr'])).fetchone()
            if not original or original[0] != detail['predict']:
                return
            for task in db.execute("SELECT * FROM tasks WHERE algorithm_id=? AND state='running'", (identity,)):
                hits, total = map(int,detail['hit'+str(task['window'])].split('/'))
                if not total or hits*100 < task['min_rate']*total:
                    continue
                db.execute('INSERT OR IGNORE INTO task_records(task_id,issue,prediction,captured) VALUES(?,?,?,?)',
                           (task['id'],detail['predictNbr'],detail['predict'],stamp))

    def task_records(self, identity):
        with self.connect() as db:
            if db.execute('SELECT 1 FROM config WHERE key=? AND value=?',
                          ('task_records_hidden:'+str(identity),'true')).fetchone():return []
            rows = db.execute('SELECT * FROM task_records WHERE task_id=? ORDER BY length(issue) DESC,issue DESC LIMIT 200',
                              (identity,)).fetchall()
            bets = db.execute('''SELECT issue, max(created_at) AS created_at,
                sum(amount) AS amount, group_concat(legs,'|') AS selections,
                CASE WHEN count(pnl)=count(*) THEN sum(pnl) END AS pnl,
                CASE WHEN count(outcome)=count(*) THEN max(outcome='HIT') END AS hit,
                max(actual) AS actual FROM web_task_orders WHERE task_id=? AND acceptance='ACCEPTED'
                GROUP BY issue ORDER BY length(issue) DESC,issue DESC LIMIT 200''', (identity,)).fetchall()
        result = {row['issue']:dict(row) for row in rows}
        from datetime import datetime
        for row in bets:
            legs = [leg for text in row['selections'].split('|') for leg in json.loads(text)]
            result[row['issue']] = dict(task_id=identity,issue=row['issue'],prediction=' / '.join(leg[0] for leg in legs),
                captured=datetime.fromisoformat(row['created_at']).timestamp(),amount=row['amount']/100,
                profit=row['pnl']/100 if row['pnl'] is not None else None,hit=row['hit'],number=row['actual'] or '')
        return sorted(result.values(), key=lambda row:(len(row['issue']),row['issue']), reverse=True)[:200]


def default_root():
    return Path(os.environ.get('WUYOU28_WEB_HOME',
                Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'Wuyou28Web'))
