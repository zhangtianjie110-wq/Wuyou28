"""Run on the website host as its service account; never put Bot Tokens in argv."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from webapp.miniapp import MiniAppSettings
from webapp.store import default_root
from webapp.vault import TelegramVault


def bot_api(token, method, payload=None):
    body = json.dumps(payload or {}).encode()
    request = Request('https://api.telegram.org/bot' + token + '/' + method,
                      data=body, headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
        if result.get('ok') is not True:
            raise ValueError
        return result['result']
    except Exception:
        # HTTP exceptions contain the URL (and token). Never print or chain them.
        raise RuntimeError('Telegram API 请求失败，请检查 Token、网络及机器人权限') from None


def main():
    parser = argparse.ArgumentParser(description='Configure the existing Telegram bot Mini App menu')
    parser.add_argument('--username', default='Wuyou28Bot')
    parser.add_argument('--origin', default=os.environ.get('WUYOU28_WEB_ORIGIN', 'https://wuyoujnd28.com'))
    parser.add_argument('--set-menu', action='store_true', help='Update the bot default menu button; keep webhook untouched')
    parser.add_argument('--check', action='store_true', help='Read-only check of saved configuration and bot identity')
    args = parser.parse_args()
    if args.check and args.set_menu:
        parser.error('--check is read-only and cannot be combined with --set-menu')
    origin = args.origin.rstrip('/')
    parsed = urlsplit(origin)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.path or parsed.query
            or parsed.fragment or parsed.username or parsed.password):
        parser.error('--origin must be the public HTTPS origin without a path')
    root = default_root()
    if not (root / 'website.sqlite3').is_file():
        parser.error('Website data directory not found; use the website service account and WUYOU28_WEB_HOME')
    if args.check:
        settings = MiniAppSettings.load(root)
        if not settings.token:
            parser.error('Mini App is not configured')
    else:
        if os.environ.get('WUYOU28_MINIAPP_BOT_TOKEN'):
            parser.error('Bot Token is managed by environment; use --check or change it there')
        token = getpass.getpass('Bot Token (hidden): ').strip()
        settings = MiniAppSettings(token, args.username.lstrip('@'))
        if not token:
            parser.error('Bot Token is required')
    identity = bot_api(settings.token, 'getMe')
    if (identity.get('is_bot') is not True or str(identity.get('id')) != settings.bot_id
            or str(identity.get('username', '')).lower() != settings.username.lower()):
        parser.error('Bot Token does not belong to the requested bot; nothing was saved')
    if not args.check:
        TelegramVault(root / 'telegram-miniapp').save({
            'bot_token': settings.token, 'bot_username': identity['username']})
        print('Server-only credentials saved. First-time setup activates on the next Mini App request without a restart.')
        print('If replacing an already active token, schedule a safe website update/restart; do not interrupt tasks.')
    if args.set_menu:
        bot_api(settings.token, 'setChatMenuButton', {'menu_button':{
            'type':'web_app', 'text':'打开无忧28', 'web_app':{'url':origin + '/mini-app/'}}})
        print('Bot menu configured. Existing webhook, commands and messages were not modified.')
    print('Bot: @' + identity['username'])
    print('Mini App URL: ' + origin + '/mini-app/')
    if args.check:
        menu = bot_api(settings.token, 'getChatMenuButton')
        print('Menu matches: ' + str(menu.get('type') == 'web_app' and
              menu.get('web_app', {}).get('url') == origin + '/mini-app/'))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None
