"""Automatic bot private-chat alerts; no website controls or business ledger writes."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import sqlite3
import time

from .miniapp import credential_stamp
from .notification_delivery import send_notification
from .notification_image import encode_notice, decode_notice, snapshot_fields
from .condition_reappearance import STOP_REASON

CATEGORIES = frozenset(('profit_loss', 'abnormal', 'stop'))
MESSAGES = {
    'profit': ('止盈停止', '已达到任务设置的止盈条件。'),
    'loss': ('止损停止', '已达到任务设置的止损条件。'),
    'abnormal_stop': ('任务异常停止', '任务已停止，请查看网页中的停止原因与执行记录。'),
    'target': ('信号目标完成', '信号已达到目标，任务已停止。'),
    'stopped': ('任务已停止', '任务已停止，请查看网页中的停止原因与执行记录。'),
    'test': ('通知测试', 'Telegram 通知通道测试，此消息不执行任何任务。'),
}
ERRORS = {
    'sent': '最近一条通知发送成功', 'pending': '等待发送', 'sending': '正在发送',
    'rate_limited': 'Telegram 限流，按要求等待后重试',
    'uncertain': '发送结果待确认，为避免重复未自动重发',
    'blocked': '机器人无法私聊，请打开机器人点击开始或解除屏蔽后再检查通知',
    'invalid_token': '机器人凭据不可用，请联系管理员检查配置',
    'rejected': 'Telegram 拒绝发送，请确认已打开机器人并点击开始',
    'cancelled': '账号绑定已变更，原通知已取消', 'expired': '通知已过期，详情请查看网页记录',
    'retry_exhausted': 'Telegram 持续限流，请稍后检查机器人通知',
}


def classify(source, row):
    if source != 'event' or row['event'] != 'TASK_STOPPED':
        return None
    note = row['detail']
    if note == STOP_REASON:
        return 'abnormal', 'abnormal_stop'
    if '止盈' in note:
        return 'profit_loss', 'profit'
    if '止损' in note:
        return 'profit_loss', 'loss'
    from .execution_policy import stop_kind
    kind=stop_kind(note)
    if kind == 'loss':
        return 'profit_loss', 'loss'
    if kind == 'target':
        return 'stop', 'target'
    if kind == 'balance' or '余额不足' in note:
        return None
    if any(word in note for word in ('异常', '失败', '余额', '不足', '中断', '待核对',
            '过期', '不可用', '到期', '已重启', '未确认', '变化')):
        return 'abnormal', 'abnormal_stop'
    return 'stop', 'stopped'


def link_stamp(row):
    return hashlib.sha256((row['credential_stamp'] + ':' + str(row['linked_at'])).encode()).hexdigest()


class NotificationService:
    def __init__(self, store, miniapp, *, sender=send_notification, clock=time.time):
        self.store, self.miniapp, self.sender, self.clock = store, miniapp, sender, clock
        self.worker = None
        self.pool = None
        self.stopping = False
        self.wake = asyncio.Event()

    @staticmethod
    def exists(db):
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='telegram_notifications' AND type='table'").fetchone())

    def prepare(self):
        # Created by the notification worker only when valid recipients exist.
        with self.store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS telegram_notifications (
                    user_id INTEGER PRIMARY KEY, bot_id TEXT NOT NULL, telegram_id TEXT NOT NULL,
                    link_stamp TEXT NOT NULL, generation TEXT NOT NULL,
                    event_cursor INTEGER NOT NULL, check_cursor INTEGER NOT NULL, since REAL NOT NULL,
                    retry_until REAL NOT NULL DEFAULT 0, last_test REAL NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS telegram_notification_outbox (
                    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, generation TEXT NOT NULL,
                    source TEXT NOT NULL, source_id TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
                    state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
                    due REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(user_id,generation,source,source_id));
                CREATE INDEX IF NOT EXISTS notification_due ON telegram_notification_outbox(state,due,id);
                CREATE INDEX IF NOT EXISTS notification_account ON telegram_notification_outbox(user_id,id);
            ''')

    def binding(self, db, user_id):
        if not self.miniapp.settings.token:
            return None
        row = db.execute('SELECT l.*,u.salt,u.password_hash,u.disabled FROM telegram_miniapp_links l '
                         'JOIN users u ON u.id=l.user_id WHERE l.bot_id=? AND l.user_id=?',
                         (self.miniapp.settings.bot_id, user_id)).fetchone()
        if not row or row['disabled'] or not hmac.compare_digest(row['credential_stamp'], credential_stamp(row)):
            return None
        return row

    def valid(self, sub, binding):
        return bool(binding and sub['bot_id'] == binding['bot_id'] and
                    sub['telegram_id'] == binding['telegram_id'] and sub['link_stamp'] == link_stamp(binding))

    def workspace(self, user_id):
        root = self.store.root if user_id == 1 else self.store.root / 'users' / str(user_id)
        path = root / 'website.sqlite3'
        if not path.resolve().is_relative_to(self.store.root.resolve()) or not path.is_file():
            raise ValueError('通知来源工作区不存在')
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    def sync_recipients(self):
        """One verified website/Telegram binding is one private recipient.

        Baseline new/replaced bindings at current evidence, never replay old
        tasks to a new recipient. No WebStore constructor on private ledgers.
        """
        with self.store.connect() as db:
            users = [r[0] for r in db.execute('SELECT user_id FROM telegram_miniapp_links WHERE bot_id=?',
                                            (self.miniapp.settings.bot_id,))]
        for user_id in users:
            with self.store.connect() as db:
                binding = self.binding(db,user_id)
                sub = db.execute('SELECT * FROM telegram_notifications WHERE user_id=?',(user_id,)).fetchone() if self.exists(db) else None
            if not binding or (sub and self.valid(sub,binding)):
                continue
            try:
                with closing(self.workspace(user_id)) as source:
                    source.execute('BEGIN')
                    event_cursor = source.execute('SELECT coalesce(max(id),0) FROM web_execution_events').fetchone()[0]
            except (sqlite3.Error, ValueError, OSError):
                continue
            self.prepare()
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current = self.binding(db,user_id)
                if not current or link_stamp(current) != link_stamp(binding):
                    continue
                latest = db.execute('SELECT * FROM telegram_notifications WHERE user_id=?',(user_id,)).fetchone()
                if latest and self.valid(latest,current):
                    continue
                db.execute("UPDATE telegram_notification_outbox SET state='cancelled',updated=? WHERE user_id=? AND state='pending'",
                           (self.clock(),user_id))
                db.execute('INSERT OR REPLACE INTO telegram_notifications '
                           '(user_id,bot_id,telegram_id,link_stamp,generation,event_cursor,check_cursor,since) VALUES(?,?,?,?,?,?,?,?)',
                           (user_id,self.miniapp.settings.bot_id,current['telegram_id'],link_stamp(current),
                            secrets.token_hex(12),event_cursor,0,self.clock()))

    def queue_test(self, user_id):
        """Server operator command only. No new website route or UI."""
        self.miniapp.refresh()
        if not self.miniapp.settings.token:
            raise ValueError('机器人尚未配置')
        self.sync_recipients()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            sub = db.execute('SELECT * FROM telegram_notifications WHERE user_id=?',(user_id,)).fetchone() if self.exists(db) else None
            if not sub or not self.valid(sub,self.binding(db,user_id)):
                raise ValueError('该网站账号尚未有效绑定 Telegram 身份')
            if self.clock() - sub['last_test'] < 60:
                raise ValueError('测试通知每分钟最多发送一次')
            self.enqueue(db,sub,'test',secrets.token_hex(12),'test','无忧28 · 通知测试\n' + MESSAGES['test'][1])
            db.execute('UPDATE telegram_notifications SET last_test=?,retry_until=0 WHERE user_id=?', (self.clock(),user_id))
        return {'queued':True}

    def enqueue(self, db, sub, source, source_id, kind, text):
        stamp = self.clock()
        db.execute('INSERT OR IGNORE INTO telegram_notification_outbox '
                   '(user_id,generation,source,source_id,kind,text,state,created,updated,due) '
                   "VALUES(?,?,?,?,?,?,'pending',?,?,?)", (sub['user_id'],sub['generation'],source,str(source_id),kind,text,stamp,stamp,stamp))

    def scan(self, sub):
        with closing(self.workspace(sub['user_id'])) as source:
            source.execute('BEGIN')
            # Keep the legacy check_cursor column and existing signal rows intact.
            # Local execution retries remain in the website log, without bot alerts.
            rows = [dict(r) for r in source.execute('SELECT e.*,t.name AS task_name FROM web_execution_events e '
                'LEFT JOIN tasks t ON t.id=e.task_id WHERE e.id>? ORDER BY e.id LIMIT 100', (sub['event_cursor'],))]
            messages = []
            for row in rows:
                selected = classify('event', row)
                if not selected or selected[0] not in CATEGORIES:
                    continue
                _, kind = selected
                summary = source.execute("SELECT sum(pnl),sum(CASE WHEN pnl IS NULL AND delivery!='NOT_SENT' "
                    "AND acceptance NOT IN ('REJECTED','CANCELLED') THEN 1 ELSE 0 END) FROM web_task_orders WHERE run_id=? AND task_id=?",
                    (row['run_id'],row['task_id'])).fetchone()
                name = re.sub(r'[\r\n\x00-\x1f\x7f]', ' ', row['task_name'] or ('任务 #' + str(row['task_id'])))
                name = re.sub(r'[1-9][0-9]{3,19}:[A-Za-z0-9_-]{30,100}', '[已隐藏]', name)[:60]
                # No raw protocol errors, receipt bodies, settings or credentials.
                text = '无忧28 · ' + MESSAGES[kind][0] + '\n任务：' + name
                if row['issue'] and re.fullmatch(r'[0-9]{1,20}', row['issue']):
                    text += '\n期号：' + row['issue']
                text += '\n' + MESSAGES[kind][1]
                if kind == 'abnormal_stop':
                    error_id = re.search(r'编号 ([0-9a-f]{8})', row['detail'])
                    if error_id:
                        text += '\n异常编号：' + error_id[1]
                if kind in ('profit', 'loss', 'abnormal_stop', 'stopped', 'target'):
                    text += '\n已确认盈亏：' + (f'{summary[0]/100:+.2f} 元' if summary[0] is not None else '暂无已确认数据')
                    text += '\n待核对：' + str(summary[1] or 0) + ' 笔'
                text += '\n事件时间：' + datetime.fromtimestamp(row['observed_at'], timezone(timedelta(hours=8))).strftime('%m-%d %H:%M:%S')
                if row['detail'] == STOP_REASON:
                    text += '\n' + STOP_REASON
                fields = snapshot_fields(source, row, kind)
                messages.append((row['id'],kind,encode_notice(text,fields)))
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT * FROM telegram_notifications WHERE user_id=?', (sub['user_id'],)).fetchone()
            if not current or current['generation'] != sub['generation'] or not self.valid(current,self.binding(db,sub['user_id'])):
                return
            for identity, kind, text in messages:
                self.enqueue(db,sub,'event',identity,kind,text)
            if rows:
                db.execute('UPDATE telegram_notifications SET event_cursor=max(event_cursor,?) WHERE user_id=? AND generation=?',
                           (rows[-1]['id'],sub['user_id'],sub['generation']))

    def dispatch(self):
        now = self.clock()
        # Old pending alerts stay byte-for-byte intact and cannot delay active types.
        kinds=tuple(sorted(MESSAGES))
        allowed='kind IN ('+','.join('?' for _ in kinds)+')'
        with self.store.connect() as db:
            db.execute("UPDATE telegram_notification_outbox SET state='uncertain',updated=? WHERE state='sending' AND updated<? AND "+allowed, (now,now-60,*kinds))
            db.execute("UPDATE telegram_notification_outbox SET state='expired',updated=? WHERE state='pending' AND created<? AND "+allowed, (now,now-86400,*kinds))
            queued = [dict(r) for r in db.execute("SELECT * FROM telegram_notification_outbox WHERE id IN ("
                "SELECT min(o.id) FROM telegram_notification_outbox o LEFT JOIN telegram_notifications s "
                "ON s.user_id=o.user_id AND s.generation=o.generation "
                "WHERE o.state='pending' AND o.due<=? AND (s.retry_until IS NULL OR s.retry_until<=?) AND "+allowed+
                " GROUP BY o.user_id ORDER BY min(o.id) LIMIT 100) ORDER BY id", (now,now,*kinds))]
        for count, item in enumerate(queued, 1):
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                sub = db.execute('SELECT * FROM telegram_notifications WHERE user_id=?', (item['user_id'],)).fetchone()
                binding = self.binding(db,item['user_id'])
                if not sub or sub['generation'] != item['generation'] or not self.valid(sub,binding):
                    db.execute("UPDATE telegram_notification_outbox SET state='cancelled',updated=? WHERE id=? AND state='pending'", (now,item['id']))
                    continue
                if sub['retry_until'] > now:
                    continue
                claimed = db.execute("UPDATE telegram_notification_outbox SET state='sending',attempts=attempts+1,updated=? WHERE id=? AND state='pending'", (now,item['id'])).rowcount
            if not claimed:
                continue
            if self.stopping:
                # No request has begun; safe to return the claim to pending.
                with self.store.connect() as db:
                    db.execute("UPDATE telegram_notification_outbox SET state='pending' WHERE id=? AND state='sending'", (item['id'],))
                return
            try:
                result, delay = self.sender(self.miniapp.settings.token, sub['telegram_id'], decode_notice(item['text']))
            except Exception:
                result, delay = 'uncertain', 0
            if result not in ('sent','rate_limited','blocked','invalid_token','rejected','uncertain'):
                result, delay = 'uncertain', 0
            finished = self.clock()
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                state = 'pending' if result == 'rate_limited' and item['attempts'] < 4 else 'retry_exhausted' if result == 'rate_limited' else result
                db.execute("UPDATE telegram_notification_outbox SET state=?,due=?,updated=? WHERE id=? AND state='sending'",
                           (state,finished+delay,finished,item['id']))
                if result in ('rate_limited','invalid_token'):
                    db.execute('UPDATE telegram_notifications SET retry_until=max(retry_until,?) WHERE bot_id=?',
                               (finished+(delay if result == 'rate_limited' else 600),sub['bot_id']))
                if result == 'blocked':
                    # Respect denial without repeatedly messaging a blocked user.
                    db.execute('UPDATE telegram_notifications SET retry_until=max(retry_until,?) WHERE user_id=? AND generation=?',
                               (finished+3600,item['user_id'],item['generation']))
            if count >= 5:
                break

    def run_once(self):
        self.miniapp.refresh()
        if not self.miniapp.settings.token:
            return
        self.sync_recipients()
        with self.store.connect() as db:
            if not self.exists(db):
                return
            subs = [dict(r) for r in db.execute('SELECT * FROM telegram_notifications')]
        for sub in subs:
            if self.stopping:
                return
            with self.store.connect() as db:
                valid = self.valid(sub,self.binding(db,sub['user_id']))
            if not valid:
                continue
            try:
                self.scan(sub)
            except (sqlite3.Error, ValueError, OSError):
                logging.getLogger(__name__).warning('Notification evidence read failed for user %s', sub['user_id'])
        self.dispatch()

    async def start(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='telegram-notifications')
        self.stopping = False
        self.worker = asyncio.create_task(self.loop(), name='telegram-notifications')

    async def loop(self):
        while not self.stopping:
            self.wake.clear()
            try:
                await asyncio.get_running_loop().run_in_executor(self.pool,self.run_once)
            except Exception:
                logging.getLogger(__name__).warning('Notification worker failed; retrying without changing tasks')
            try:
                await asyncio.wait_for(self.wake.wait(),timeout=3)
            except TimeoutError:
                pass

    async def close(self):
        self.stopping = True
        self.wake.set()
        if self.worker:
            await self.worker
            self.worker = None
        if self.pool:
            self.pool.shutdown(wait=False)
            self.pool = None

