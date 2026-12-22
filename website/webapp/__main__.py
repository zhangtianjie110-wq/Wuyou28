from __future__ import annotations
import argparse
import getpass
import os
from pathlib import Path
import secrets

from .store import WebStore, default_root


def main():
    parser = argparse.ArgumentParser(description='无忧28个人网站')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8787)
    parser.add_argument('--control-root', type=Path)
    parser.add_argument('--generation')
    parser.add_argument('--init-admin', action='store_true', help='首次生成随机登录密码')
    parser.add_argument('--ensure-admin', action='store_true', help='仅在首次安装时创建登录')
    parser.add_argument('--reset-password', action='store_true', help='在服务器控制台重设密码')
    parser.add_argument('--import-history', type=Path)
    args = parser.parse_args()
    root = default_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != 'nt':
        root.chmod(0o700)
    store = WebStore(root)
    if args.ensure_admin and store.get('admin'):
        print('Website login already initialized.')
        return
    if args.init_admin or args.ensure_admin:
        if store.get('admin'):
            parser.error('管理员已创建；需要改密码请使用 --reset-password')
        password = secrets.token_urlsafe(15)
        store.set_password(password)
        path = root / 'web-access.txt'
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(f'无忧28个人网站\n本机地址：http://127.0.0.1:{args.port}\n登录账号：admin\n登录密码：{password}\n'
                         '首次登录后可在设置中修改密码。此文件仅供本人查看，修改密码后可删除。\n')
        if os.name == 'nt':
            import subprocess
            sid = subprocess.check_output(['whoami','/user','/fo','csv','/nh'], text=True).strip().split(',')[-1].strip('"')
            subprocess.run(['icacls',str(root),'/inheritance:r','/grant:r',f'*{sid}:(OI)(CI)F','*S-1-5-18:(OI)(CI)F'],
                           check=True, capture_output=True)
        print('登录信息已保存到：'+str(path))
        return
    if args.reset_password:
        password = getpass.getpass('输入新密码（10～64个字符）：')
        if password != getpass.getpass('再次输入：'):
            parser.error('两次密码不一致')
        store.set_password(password)
        print('密码已更新，所有旧登录已退出。')
        return
    if args.import_history:
        print('新增历史开奖：'+str(store.import_history(args.import_history)))
        store.put('history_imported', True)
        return
    if not store.get('admin'):
        parser.error('首次使用先运行 python -m webapp --init-admin')
    if args.host not in ('127.0.0.1','localhost','::1'):
        parser.error('请保持后台仅监听本机，通过部署目录中的 HTTPS 反向代理对外提供服务')
    lockfile = open(root / 'server.lock', 'a+b')
    lockfile.seek(0)
    lockfile.write(b'0')
    lockfile.flush()
    lockfile.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lockfile.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lockfile.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        parser.error('这个数据目录已有网站后台运行，请使用已有服务')
    import uvicorn
    from .server import create_app
    from .runtime_logs import log_config
    try:
        config=uvicorn.Config(create_app(root), host=args.host, port=args.port, access_log=False,
                    log_config=log_config(root), timeout_graceful_shutdown=30,
                    proxy_headers=True, forwarded_allow_ips='127.0.0.1,::1', server_header=False)
        server=uvicorn.Server(config)
        if args.control_root:
            import asyncio
            from .independent_control import website_pointer, contained
            if not args.generation:parser.error('Missing website generation')
            current=website_pointer(args.control_root)
            if current['generation']!=args.generation or contained(args.control_root,current['source'])!=Path(__file__).resolve().parents[1]:
                return
            async def controlled():
                async def watch():
                    while True:
                        await asyncio.sleep(.25)
                        try:
                            from .update_guard import updating
                            changed=(website_pointer(args.control_root)['generation']!=args.generation or
                                ((args.control_root/'independent/shutdown.json').exists() and updating(root)))
                        except (OSError,ValueError,KeyError):continue
                        if changed:
                            server.should_exit=True
                            return
                watcher=asyncio.create_task(watch())
                try:await server.serve()
                finally:
                    watcher.cancel()
                    await asyncio.gather(watcher,return_exceptions=True)
            asyncio.run(controlled())
        else:
            server.run()
    finally:
        lockfile.close()


if __name__ == '__main__':
    main()
