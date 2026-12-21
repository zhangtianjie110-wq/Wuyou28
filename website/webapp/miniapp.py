"""Telegram Mini App identity. Independent of Telethon accounts and betting."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
from urllib.parse import parse_qsl

from fastapi import HTTPException
from .accounts import hashed, token_hash
from .vault import TelegramVault

MAX_AGE = 300


@dataclass(frozen=True)
class MiniAppSettings:
    token: str = field(default='', repr=False)
    username: str = 'Wuyou28Bot'

    def __post_init__(self):
        if self.token and not re.fullmatch(r'[1-9][0-9]{3,19}:[A-Za-z0-9_-]{30,100}', self.token):
            raise ValueError('Telegram 小程序 Bot Token 格式不正确')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{4,31}', self.username):
            raise ValueError('Telegram 机器人用户名格式不正确')

    @property
    def bot_id(self):
        return self.token.split(':', 1)[0]

    @classmethod
    def load(cls, root):
        token = os.environ.get('WUYOU28_MINIAPP_BOT_TOKEN', '').strip()
        saved = {} if token else TelegramVault(root / 'telegram-miniapp').load()
        return cls(token or saved.get('bot_token', ''),
                   os.environ.get('WUYOU28_MINIAPP_BOT_USERNAME', '').strip().lstrip('@')
                   or saved.get('bot_username', 'Wuyou28Bot'))


def validate_init_data(raw, token, *, now=None):
    """HMAC the original decoded fields, never initDataUnsafe or a browser user ID."""
    try:
        if not isinstance(raw, str) or not 1 <= len(raw) <= 8192 or not token:
            raise ValueError
        fields = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                           encoding='utf-8', errors='strict', max_num_fields=32)
        values = dict(fields)
        if len(values) != len(fields) or any(not key or '\n' in key or '\r' in key for key in values):
            raise ValueError
        received = values.pop('hash')
        if not re.fullmatch(r'[a-fA-F0-9]{64}', received):
            raise ValueError
        check = '\n'.join(f'{key}={value}' for key, value in sorted(values.items()))
        secret = hmac.digest(b'WebAppData', token.encode(), 'sha256')
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received.lower()):
            raise ValueError
        stamp = values['auth_date']
        if not re.fullmatch(r'[0-9]{1,12}', stamp):
            raise ValueError
        now = time.time() if now is None else now
        if not -30 <= now - int(stamp) <= MAX_AGE:
            raise ValueError
        user = json.loads(values['user'])
        identity = user.get('id')
        if type(identity) is not int or not 0 < identity < 2**52 or user.get('is_bot') is True:
            raise ValueError
        return str(identity), expected, int(stamp) + MAX_AGE
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
        raise HTTPException(401, 'Telegram 身份校验失败或已过期，请关闭小程序后重新打开') from None


def credential_stamp(row):
    return hashlib.sha256((row['salt'] + ':' + row['password_hash']).encode()).hexdigest()


class MiniAppIdentity:
    def __init__(self, store, settings, settings_loader=None):
        self.store, self.settings = store, settings
        self.settings_loader = settings_loader
        self.config_lock = threading.Lock()
        # Disabled by default; existing installations acquire no new tables until configured.
        if settings.token:
            self._prepare_schema()

    def _prepare_schema(self):
        with self.store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS telegram_miniapp_links (
                    bot_id TEXT NOT NULL, telegram_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    credential_stamp TEXT NOT NULL, linked_at REAL NOT NULL,
                    PRIMARY KEY(bot_id,telegram_id), UNIQUE(bot_id,user_id));
                CREATE TABLE IF NOT EXISTS telegram_miniapp_launches (
                    hash TEXT PRIMARY KEY, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS telegram_miniapp_sessions (
                    token TEXT PRIMARY KEY, bot_id TEXT NOT NULL, user_id INTEGER NOT NULL);
            ''')

    def refresh(self):
        # First-time operator configuration can activate the entry without
        # restarting a service that may currently have executing tasks.
        if not self.settings.token and self.settings_loader:
            with self.config_lock:
                if not self.settings.token:
                    settings = self.settings_loader()
                    if settings.token:
                        self._prepare_schema()
                        self.settings = settings

    def require_enabled(self):
        self.refresh()
        if not self.settings.token:
            raise HTTPException(503, 'Telegram 小程序尚未配置，请先使用网站账号登录')

    def status(self, user_id):
        self.refresh()
        result = {'enabled': bool(self.settings.token), 'bot_username': self.settings.username,
                  'linked': False, 'requires_rebind': False}
        if not self.settings.token:
            return result
        with self.store.connect() as db:
            row = db.execute('SELECT l.*,u.salt,u.password_hash FROM telegram_miniapp_links l '
                             'JOIN users u ON u.id=l.user_id WHERE l.bot_id=? AND l.user_id=?',
                             (self.settings.bot_id, user_id)).fetchone()
        if row:
            result.update(linked=True, telegram_id=row['telegram_id'],
                          requires_rebind=not hmac.compare_digest(row['credential_stamp'], credential_stamp(row)))
        return result

    def _password(self, db, user_id, password):
        row = db.execute('SELECT * FROM users WHERE id=? AND disabled=0', (user_id,)).fetchone()
        if not row or not hmac.compare_digest(hashed(password, row['salt']), row['password_hash']):
            raise HTTPException(400, '当前网站密码不正确')
        return row

    def bind(self, user_id, password, raw):
        self.require_enabled()
        try:
            telegram_id, launch, expires = validate_init_data(raw, self.settings.token)
        except HTTPException as error:
            # The website session is still valid; only this Telegram launch expired.
            raise HTTPException(400, error.detail) from None
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            user = self._password(db, user_id, password)
            other = db.execute('SELECT user_id,telegram_id FROM telegram_miniapp_links '
                               'WHERE bot_id=? AND (telegram_id=? OR user_id=?)',
                               (self.settings.bot_id, telegram_id, user_id)).fetchall()
            if any(row['user_id'] != user_id or row['telegram_id'] != telegram_id for row in other):
                raise HTTPException(409, '此 Telegram 或网站账号已绑定，请先在原账号解除绑定')
            db.execute('INSERT INTO telegram_miniapp_links VALUES(?,?,?,?,?) '
                       'ON CONFLICT(bot_id,telegram_id) DO UPDATE SET credential_stamp=excluded.credential_stamp',
                       (self.settings.bot_id, telegram_id, user_id, credential_stamp(user), time.time()))
            db.execute('INSERT OR IGNORE INTO telegram_miniapp_launches VALUES(?,?)', (launch, expires))
        return self.status(user_id)

    def unbind(self, user_id, password):
        self.require_enabled()
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._password(db, user_id, password)
            db.execute('DELETE FROM sessions WHERE token IN (SELECT token FROM telegram_miniapp_sessions '
                       'WHERE bot_id=? AND user_id=?)', (self.settings.bot_id, user_id))
            db.execute('DELETE FROM telegram_miniapp_sessions WHERE bot_id=? AND user_id=?',
                       (self.settings.bot_id, user_id))
            db.execute('DELETE FROM telegram_miniapp_links WHERE bot_id=? AND user_id=?',
                       (self.settings.bot_id, user_id))
        return {'ok': True}

    def authenticate(self, raw, current=None):
        self.require_enabled()
        telegram_id, launch, expires = validate_init_data(raw, self.settings.token)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT l.*,u.salt,u.password_hash,u.disabled FROM telegram_miniapp_links l '
                             'JOIN users u ON u.id=l.user_id WHERE l.bot_id=? AND l.telegram_id=?',
                             (self.settings.bot_id, telegram_id)).fetchone()
            if not row:
                raise HTTPException(404, '请先登录网站账号，在个人中心绑定 Telegram 小程序')
            if row['disabled'] or not hmac.compare_digest(row['credential_stamp'], credential_stamp(row)):
                raise HTTPException(401, '账号不可用或密码已修改，请重新登录网站并绑定')
            if current and current['user_id'] == row['user_id']:
                return self.store.user(row['user_id']), current
            db.execute('DELETE FROM telegram_miniapp_launches WHERE expires<?', (time.time(),))
            try:
                db.execute('INSERT INTO telegram_miniapp_launches VALUES(?,?)', (launch, expires))
            except sqlite3.IntegrityError:
                raise HTTPException(409, '本次 Telegram 登录已使用，请关闭小程序后重新打开') from None
        return self.store.user(row['user_id']), None

    def record_session(self, token, user_id):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT l.credential_stamp,u.salt,u.password_hash,u.disabled '
                             'FROM telegram_miniapp_links l JOIN users u ON u.id=l.user_id '
                             'WHERE l.bot_id=? AND l.user_id=?', (self.settings.bot_id,user_id)).fetchone()
            valid = row and not row['disabled'] and hmac.compare_digest(row['credential_stamp'],credential_stamp(row))
            if not valid:
                db.execute('DELETE FROM sessions WHERE token=?',(token_hash(token),))
            else:
                db.execute('DELETE FROM telegram_miniapp_sessions WHERE token NOT IN (SELECT token FROM sessions)')
                db.execute('INSERT INTO telegram_miniapp_sessions VALUES(?,?,?)',
                           (token_hash(token), self.settings.bot_id, user_id))
        if not valid:
            raise HTTPException(401, '账号绑定或密码已变更，请重新登录')
