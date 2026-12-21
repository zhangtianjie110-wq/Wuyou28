"""Server-only check/test of private bot alerts; never instantiate business workers."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from webapp.miniapp import MiniAppSettings
from webapp.notifications import NotificationService, ERRORS
from webapp.store import default_root


class NotificationStore:
    def __init__(self, root):
        self.root = Path(root)

    @contextmanager
    def connect(self):
        db = sqlite3.connect((self.root/'website.sqlite3').resolve().as_uri()+'?mode=rw', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()


def main():
    parser = argparse.ArgumentParser(description='Check automatic robot private-chat alerts; optional explicit test message')
    parser.add_argument('--username', default='admin', help='Website account, not Telegram username')
    parser.add_argument('--test', action='store_true', help='Send one test notification to this account existing verified binding')
    args = parser.parse_args()
    store = NotificationStore(default_root())
    if not (store.root/'website.sqlite3').is_file():
        parser.error('Website data directory not found; use the website service account and WUYOU28_WEB_HOME')
    settings = MiniAppSettings.load(store.root)
    if not settings.token:
        raise ValueError('机器人尚未配置，请先完成已有机器人 Token 配置')
    identity = SimpleNamespace(settings=settings,refresh=lambda:None)
    service = NotificationService(store,identity)
    with store.connect() as db:
        user = db.execute('SELECT id,username FROM users WHERE username=? COLLATE NOCASE',(args.username,)).fetchone()
        if not user:
            raise ValueError('网站账号不存在')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='telegram_miniapp_links'").fetchone():
            raise ValueError('尚无 Telegram 账号绑定，请先在原小程序验证网站账号绑定')
        binding = service.binding(db,user['id'])
        if not binding:
            raise ValueError('此网站账号未有效绑定 Telegram，请在原小程序验证账号绑定')
    print('Bot: @'+settings.username)
    print('Website account: '+user['username'])
    print('Verified private recipient: linked')
    if args.test:
        service.queue_test(user['id'])
        service.dispatch()
    with store.connect() as db:
        last = db.execute('SELECT state FROM telegram_notification_outbox WHERE user_id=? ORDER BY id DESC LIMIT 1',
                          (user['id'],)).fetchone() if service.exists(db) else None
    print('Last delivery: '+ (last['state'] if last else 'none'))
    if last:
        print(ERRORS.get(last['state'],'请检查服务器通知记录'))
    elif not args.test:
        print('更新启动后自动接收新提醒；不补推历史事件。')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, sqlite3.Error):
        # No raw exceptions: connection/vault errors must not expose credentials.
        raise SystemExit('通知检查未完成：请确认服务账号、数据路径、机器人配置及当前账号绑定。') from None
