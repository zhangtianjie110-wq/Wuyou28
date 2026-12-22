from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
from datetime import date
import hmac
import logging
import os
import re
import secrets
from pathlib import Path
import sqlite3
import threading
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, BeforeValidator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .service import RainService, public_error
from .store import WebStore, default_root
from .vault import KeyVault
from .simulation_remote import load_config as simulation_config
from .access import premium_access, premium_request
from .login_guard import admit_login
from .captcha import Captchas, CaptchaLimit
from .backups import BackupService
from .operations import OperationsMonitor
from .performance import RequestPerformance, PerformanceMiddleware
from . import limits, login_sessions

STATIC = Path(__file__).parent / 'static'
COOKIE = 'wuyou28_session'
SIGNED_OUT = 'wuyou28_signed_out'
CAPTCHA_COOKIE = 'wuyou28_captcha'


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class AppLogin(Input):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=256)
    remember: bool = True


class AppFavoriteChange(Input):
    key: str = Field(min_length=1, max_length=8)
    saved: bool = Field(strict=True)
    start: int | None = Field(default=None, ge=0, le=20_000_000, strict=True)


class AppFavoriteMerge(Input):
    keys: list[Annotated[str, Field(min_length=1, max_length=8)]] = Field(max_length=500)
    starts: dict[Annotated[str, Field(min_length=1, max_length=8)], Annotated[int, Field(ge=0, le=20_000_000, strict=True)]] = Field(default_factory=dict, max_length=500)


# R108: messages kept on the account (see app_messages.py).
MessageId = Annotated[str, Field(min_length=3, max_length=20)]
Issue = Annotated[int, Field(ge=1, le=20_000_000, strict=True)]


class AppMessageChoice(Input):
    ids: Annotated[list[MessageId], Field(max_length=500)] | None = None
    through: Issue | None = None


class AppMessage(Input):
    issue: Issue
    key: str = Field(min_length=1, max_length=8)
    read: bool = Field(default=True, strict=True)


class AppMessageMerge(Input):
    items: list[AppMessage] = Field(max_length=500)


# R100: the condition filter the app and the website share (same fields as the app).
Multiple = Annotated[float, Field(ge=0, le=1000, allow_inf_nan=False)]


class ConditionFilter(Input):
    curLo: Multiple = 0
    curHi: Multiple | None = None
    lastLo: Multiple = 0
    lastHi: Multiple | None = None
    oddLo: Annotated[float, Field(ge=100, le=20000, allow_inf_nan=False)] = 100
    oddHi: Annotated[float, Field(ge=100, le=20000, allow_inf_nan=False)] | None = None
    shareK: Annotated[float, Field(gt=0, le=10, allow_inf_nan=False)] = 2.5
    shareP: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)] | None = None
    # R109: only the last shareN appearances count towards shareP (None: all). The app does not send it.
    shareN: Annotated[int, Field(ge=1, le=10000)] | None = None


class ConditionFilterInput(Input):
    filter: ConditionFilter | None = None
    sort: Literal['desc', 'asc'] = 'desc'


class Login(Input):
    username: str = Field(default='admin', min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=256)
    remember: bool = False
    captcha_id: str = Field(default='', max_length=64)
    captcha_code: str = Field(default='', max_length=16)


class Register(Input):
    username: str = Field(min_length=5,max_length=12)
    password: Annotated[str, BeforeValidator(limits.password)]
    confirm_password: Annotated[str, BeforeValidator(limits.password)]
    invitation: str = Field(default='',max_length=128)
    referrer: str = Field(default='',max_length=32)
    captcha_id: str = Field(default='', max_length=64)
    captcha_code: str = Field(default='', max_length=16)


class UserState(Input):
    disabled: bool


class VipGrant(Input):
    days: int = Field(ge=0, le=3650, strict=True)


class ResetPassword(Input):
    password: Annotated[str, BeforeValidator(limits.password)]


class AccountProfile(Input):
    nickname: Annotated[str, BeforeValidator(limits.nickname)]
    avatar_image: str | None = Field(default=None, max_length=180000)


class Password(Input):
    current_password: str = Field(max_length=256)
    new_password: Annotated[str, BeforeValidator(limits.password)]






def history_path():
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / '无忧28' / 'data' / 'le28.db'


def create_app(root=None, *, vault=None, client_factory=None, background=True, legacy_history=None, account_vault_factory=None):
    store = WebStore(root or default_root())
    login_sessions.prepare(store)
    vault = vault or KeyVault(store.root)
    options = {'client_factory': client_factory} if client_factory else {}
    service = RainService(store, vault, repair_history=True, legacy_polling=False, **options)
    accounts = {1: (store, service, vault)}
    account_lock = threading.RLock()
    external_simulation = simulation_config(store.root)
    backups = BackupService(store.root, mirror=os.environ.get('WUYOU28_WEB_BACKUP_MIRROR'))
    operations = OperationsMonitor(store.root, service, backups, background=background)
    performance = RequestPerformance(store.root)

    def account_context(identity):
        # Initialization can now run from read workers. Publish each account
        # once, including when its first browser and background scan overlap.
        with account_lock:
            if identity not in accounts:
                private_store = WebStore(store.root / 'users' / str(identity))
                private_vault = account_vault_factory(private_store.root,identity) if account_vault_factory else KeyVault(private_store.root,user_id=identity)
                private_service = RainService(private_store, private_vault, legacy_polling=False, draw_source=service, **options)
                accounts[identity] = (private_store, private_service, private_vault)
            return accounts[identity]

    history = Path(legacy_history) if legacy_history else history_path()

    async def warm_omissions():
        from .next_draw_history import history
        try:
            await asyncio.to_thread(lambda: history(store).summary())
        except Exception:
            logging.getLogger(__name__).exception('Omission history warmup failed; reads will retry')

    @asynccontextmanager
    async def lifespan(app):
        omission_warmup = None
        if background:
            await service.start()
            for user in store.users():
                if user['id']!=1 and not user['disabled']:
                    await account_context(user['id'])[1].start()
            await backups.start()
            await operations.start()
            omission_warmup = asyncio.create_task(warm_omissions(),name='omission-history-warmup')
        try:
            yield
        finally:
            if omission_warmup is not None:
                await omission_warmup
            await operations.close()
            await backups.close()
            for _, worker, _ in list(accounts.values()):
                await worker.close()
            performance.close()

    app = FastAPI(title='无忧28 · 个人网站', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.store, app.state.service, app.state.vault = store, service, vault
    app.state.account_context = account_context
    app.state.external_simulation = external_simulation
    app.state.backups, app.state.operations = backups, operations
    app.state.performance = performance
    public_origin = os.environ.get('WUYOU28_WEB_ORIGIN', '').rstrip('/')
    allowed_hosts = ['127.0.0.1', 'localhost', '[::1]', 'testserver']
    if public_origin:
        parsed = urlsplit(public_origin)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.path or parsed.username:
            raise ValueError('WUYOU28_WEB_ORIGIN 必须是完整的 HTTPS 站点域名，不带路径')
        allowed_hosts.append(parsed.hostname)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.middleware('http')
    async def protection(request, call_next):
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            origin = request.headers.get('origin')
            expected = public_origin or str(request.base_url).rstrip('/')
            if origin and origin != expected:
                return JSONResponse({'detail': '请求来源不匹配'}, status_code=403)
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return JSONResponse({'detail': '不接受跨站请求'}, status_code=403)
            raw = bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > (200000 if request.url.path == '/api/account/profile' else 16384):
                    return JSONResponse({'detail': '请求内容过大'}, status_code=413)
            request._body = bytes(raw)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        # The new front end at '/' builds its pages with inline style attributes.
        web_document = request.url.path in ('/', '/web/')
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        if request.url.path.startswith('/api/') or request.url.path in ('/healthz', '/readyz'):
            response.headers['Cache-Control'] = 'no-store'
        else:
            response.headers.setdefault('Cache-Control', 'no-cache')
        response.headers['Content-Security-Policy'] = ("default-src 'self'; script-src 'self'; "
            + ("style-src 'self' 'unsafe-inline'; " if web_document else "style-src 'self'; ")
            + "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
            + "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if public_origin:
            response.headers['Strict-Transport-Security'] = 'max-age=31536000'
        return response

    app.add_middleware(PerformanceMiddleware, monitor=performance)

    @app.exception_handler(ValueError)
    async def bad_value(_request, exc):
        return JSONResponse({'detail': public_error(exc)}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, _exc):
        # Pydantic's default response includes rejected input, possibly a password/key.
        return JSONResponse({'detail': '请检查填写的字段和数值范围'}, status_code=422)

    from app.yu28 import YU28Error
    @app.exception_handler(YU28Error)
    async def remote_error(_request, exc):
        return JSONResponse({'detail': public_error(exc)}, status_code=502)

    @app.exception_handler(sqlite3.Error)
    async def database_error(_request, _exc):
        return JSONResponse({'detail': '数据暂时不可用，请稍后重试'}, status_code=503)

    async def authorized(request: Request, response: Response):
        session = await asyncio.to_thread(store.session, request.cookies.get(COOKIE, ''))
        if session is None:
            raise HTTPException(401, '请先登录')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and not hmac.compare_digest(
                session['csrf'], request.headers.get('x-csrf-token', '')):
            raise HTTPException(403, '登录校验已失效，请刷新页面')
        request.state.user = await asyncio.to_thread(store.user, session['user_id'])
        if premium_request(request.url.path, request.method):
            require_vip(request.state.user)
        if request.url.path not in ('/api/logout', '/api/settings/password'):
            await asyncio.to_thread(renew_login, session, request, response)
        request.state.account = await asyncio.to_thread(account_context, session['user_id'])
        return session

    def require_vip(user):
        if not premium_access(user):
            raise HTTPException(403, '此功能需要有效的 VIP 会员，请开通或续费', headers={'X-VIP-Required':'1'})

    async def administrator(request: Request, session=Depends(authorized)):
        if request.state.user['role']!='admin':
            raise HTTPException(403,'仅管理员可以执行此操作')
        return session

    def set_auth_cookie(response, request, name, value, *, max_age=None):
        secure = bool(public_origin) or request.url.scheme == 'https'
        response.set_cookie(name, value, max_age=max_age, httponly=True,
                            samesite='strict', secure=secure, path='/')

    def login_response(user,request,response,remember=False):
        old=request.cookies.get(COOKIE)
        if old:store.logout(old)
        token,csrf=store.create_session(user['id'],remember)
        if request.cookies.get(SIGNED_OUT):set_auth_cookie(response,request,SIGNED_OUT,'',max_age=0)
        set_auth_cookie(response,request,COOKIE,token,max_age=login_sessions.remember(store,token) if remember else None)
        return {'csrf':csrf,'user':user}

    def renew_login(session, request, response):
        """R108: a remembered sign-in that is in use moves its expiry forward (same token)."""
        try:
            age = login_sessions.renew(store, session)
        except sqlite3.Error:
            return      # the sign-in is still valid; the next request tries again
        if age:
            set_auth_cookie(response, request, COOKIE, request.cookies[COOKIE], max_age=age)

    # R102: the new front end (webapp/web/) is the main site at '/'; it is
    # mounted by web_client below. The old pages and the Telegram mini-app are retired.

    @app.get('/healthz')
    async def health(request: Request):
        value={'ok': True, 'app': 'wuyou28-web'}
        # Process id, generation and source hash are for the release tooling on
        # the server itself; requests through the public proxy only see ok.
        local = (request.client is not None and request.client.host in ('127.0.0.1', '::1')
                 and not any(name in request.headers for name in (
                     'forwarded', 'x-forwarded-for', 'x-forwarded-host', 'x-forwarded-proto', 'x-real-ip')))
        if external_simulation is not None and local:
            from .independent_control import sha
            manifest=Path(__file__).parent/'source-manifest.json'
            value.update(execution='independent',pid=os.getpid(),
                generation=os.environ.get('WUYOU28_WEB_GENERATION',''),
                source_manifest=sha(manifest.read_bytes()) if manifest.exists() else 'development')
        return value

    @app.get('/readyz')
    async def ready():
        result = operations.public_status()
        return JSONResponse(result, status_code=200 if result['ok'] else 503)

    @app.get('/api/admin/health', dependencies=[Depends(administrator)])
    async def business_health():
        return {**operations.report, **operations.public_status(), 'alerts': list(operations.alerts)}

    @app.get('/api/admin/performance', dependencies=[Depends(administrator)])
    async def performance_report():
        return performance.snapshot()

    captchas = app.state.captchas = Captchas()

    @app.get('/api/auth/captcha')
    async def captcha(request: Request, response: Response, purpose: Literal['login','register']='login'):
        browser = request.cookies.get(CAPTCHA_COOKIE, '')
        if not browser or len(browser)>128:
            browser = secrets.token_urlsafe(32)
        try:
            result = await asyncio.to_thread(captchas.issue, browser,
                request.client.host if request.client else 'unknown', purpose)
        except CaptchaLimit as error:
            raise HTTPException(429, str(error)) from error
        response.set_cookie(CAPTCHA_COOKIE, browser, max_age=86400, httponly=True, samesite='strict',
                            secure=bool(public_origin) or request.url.scheme=='https', path='/')
        return result

    # Only a caller who knows the password learns that the account is disabled.
    def disabled_account(username, password):
        from .accounts import hashed
        with store.connect() as db:
            row = db.execute('SELECT salt,password_hash,disabled FROM users WHERE username=? COLLATE NOCASE',
                             (username.strip(),)).fetchone()
        return bool(row and row['disabled'] and hmac.compare_digest(hashed(password, row['salt']), row['password_hash']))

    @app.post('/api/login')
    async def login(body: Login, request: Request, response: Response):
        ip = request.client.host if request.client else 'unknown'
        if not admit_login(store, ip):
            raise HTTPException(429, '尝试次数过多，请15分钟后重试')
        captchas.verify(request.cookies.get(CAPTCHA_COOKIE,''),body.captcha_id,body.captcha_code,'login')
        user=await service.run_sync(store.authenticate_user, body.username,body.password)
        if not user:
            if await service.run_sync(disabled_account, body.username, body.password):
                raise HTTPException(401, '这个账号已被禁用，请联系管理员')
            raise HTTPException(401, '账号或密码不正确')
        store.clear_login_attempts(ip)
        return login_response(user,request,response,body.remember)

    # iOS app sign-in with a website account. A native app cannot be driven
    # by a cross-site page, so it skips the image challenge; the same per-IP
    # attempt limit as the website login still applies.
    @app.post('/api/app/login')
    async def app_login(body: AppLogin, request: Request, response: Response):
        ip = request.client.host if request.client else 'unknown'
        if request.headers.get('origin') or request.headers.get('sec-fetch-site'):
            raise HTTPException(403, '请使用网页登录')
        if not admit_login(store, 'app:' + ip):
            raise HTTPException(429, '尝试次数过多，请15分钟后重试')
        user = await service.run_sync(store.authenticate_user, body.username, body.password)
        if not user:
            raise HTTPException(401, '账号或密码不正确')
        store.clear_login_attempts('app:' + ip)
        return login_response(user, request, response, body.remember)

    @app.post('/api/register')
    async def register(body: Register,request: Request,response: Response):
        from .web_sync import registration_open
        # R100: public sign-up is closed unless the operator opts in; an
        # administrator's invitation code still lets a new account register.
        if not body.invitation.strip() and not registration_open(store):
            raise HTTPException(403, '暂不开放注册，请向管理员索取邀请码')
        ip=request.client.host if request.client else 'unknown'
        if not admit_login(store, ip):raise HTTPException(429,'尝试次数过多，请15分钟后重试')
        captchas.verify(request.cookies.get(CAPTCHA_COOKIE,''),body.captcha_id,body.captcha_code,'register')
        if body.password!=body.confirm_password:raise ValueError('两次密码不一致')
        user=await service.run_sync(store.register,body.username,body.password,body.invitation,body.referrer)
        store.clear_login_attempts(ip)
        if background:await account_context(user['id'])[1].start()
        return login_response(user,request,response)

    @app.get('/api/admin/invitations',dependencies=[Depends(administrator)])
    def invitations():
        return {'items':store.invitations()}

    @app.post('/api/admin/invitations',dependencies=[Depends(administrator)])
    def create_invitation(request: Request):
        return store.invite(request.state.user['id'])

    @app.delete('/api/admin/invitations/{identity}', dependencies=[Depends(administrator)])
    def revoke_invitation(identity: int):
        store.revoke_invitation(identity)
        return {'ok': True}

    @app.get('/api/session')
    def session(request: Request, response: Response):
        existing = store.session(request.cookies.get(COOKIE, ''))
        if existing is not None:
            renew_login(existing, request, response)
            return {'csrf': existing['csrf'], 'user': store.user(existing['user_id'])}
        # Local direct entry still issues an ordinary session; API permissions and
        # CSRF checks remain in force. Proxied/public requests must sign in.
        loopback = ('127.0.0.1', 'localhost', '::1')
        direct_local = (
            not public_origin
            and store.get('local_auto_login', False) is True
            and request.cookies.get(SIGNED_OUT) != '1'
            and request.client is not None and request.client.host in loopback
            and request.url.hostname in loopback
            and not any(name in request.headers for name in (
                'forwarded', 'x-forwarded-for', 'x-forwarded-host',
                'x-forwarded-proto', 'x-real-ip'))
            and request.headers.get('sec-fetch-site') in (None, 'same-origin', 'none')
            and request.headers.get('origin') in (None, str(request.base_url).rstrip('/'))
        )
        user = store.user(1) if direct_local else None
        if user is None or user['disabled'] or user['role'] != 'admin':
            raise HTTPException(401, '请先登录')
        return {**login_response(user, request, response, remember=True), 'auto_login': True}

    @app.get('/api/account',dependencies=[Depends(authorized)])
    def account(request: Request):
        return {'user':request.state.user, 'profile':store.account_profile(request.state.user['id'])}

    @app.post('/api/account/profile', dependencies=[Depends(authorized)])
    async def save_account_profile(body: AccountProfile, request: Request):
        profile = await service.run_sync(store.save_account_profile, request.state.user['id'],
                                         body.nickname, body.avatar_image)
        return {'profile':profile}

    @app.get('/api/admin/users',dependencies=[Depends(administrator)])
    def users():
        from .vip_admin import expiries
        vip=expiries(store)
        return {'items':[dict(user,vip_expires=vip.get(user['id'],0)) for user in store.users()]}

    # R102: membership is granted by an administrator (the USDT checkout is retired).
    @app.post('/api/admin/users/{identity}/vip',dependencies=[Depends(administrator)])
    async def grant_vip(identity: int,body: VipGrant):
        from .vip_admin import grant
        return {'vip_expires':await service.run_sync(grant,store,identity,body.days)}

    @app.patch('/api/admin/users/{identity}',dependencies=[Depends(administrator)])
    async def user_state(identity: int,body: UserState):
        await asyncio.to_thread(store.disable_user,identity,body.disabled)
        if identity in accounts and body.disabled:
            _,worker,_=accounts.pop(identity)
            await worker.close()
        elif background and not body.disabled:
            await account_context(identity)[1].start()
        return {'ok':True}

    @app.post('/api/admin/users/{identity}/password',dependencies=[Depends(administrator)])
    async def reset_password(identity: int,body: ResetPassword):
        if identity==1:raise ValueError('请在个人中心修改自己的密码')
        await service.run_sync(store.change_user_password,identity,body.password)
        return {'ok':True}

    @app.post('/api/logout', dependencies=[Depends(authorized)])
    def logout(request: Request, response: Response):
        identity = request.state.user['id']
        store.logout(request.cookies.get(COOKIE, ''))
        set_auth_cookie(response,request,COOKIE,'',max_age=0)
        set_auth_cookie(response,request,SIGNED_OUT,'1',max_age=7*86400)
        return {'ok': True}

    @app.get('/api/public/draws')
    def draws(page: int=Query(1,ge=1,le=1000000), page_size: int=Query(50,ge=1,le=100),
                    issue: str=Query('',max_length=20), day: str=Query('',max_length=10)):
        if issue and not issue.isdigit():
            raise ValueError('期号必须是数字')
        if day:
            date.fromisoformat(day)
        return store.draws(page,page_size,issue,day)

    @app.get('/api/public/draw-history')
    def public_draw_history(response: Response, after: int=Query(0, ge=0, le=20_000_000),
                            verify_recent: bool=False, audit: int | None=Query(None, ge=0, le=20_000_000)):
        from .public_history import snapshot
        from .next_draw_history import history
        response.headers['Cache-Control'] = 'public, max-age=2'
        try:
            latest, stamp = store.cached('kj', limit=1)
            return snapshot(history(store), after, latest, stamp, verify_recent=verify_recent, audit=audit)
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            raise HTTPException(503, '完整真实历史暂时无法读取，请稍后重试') from error

    # R100: draw time, digits and sum for up to 500 issues in one request.
    @app.get('/api/public/draw-times')
    def public_draw_times(issues: str=Query(min_length=1, max_length=5000)):
        from .next_draw_history import history
        from .web_sync import draw_times, parse_issues
        try:
            wanted = parse_issues(issues)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        try:
            return draw_times(history(store), wanted)
        except (OSError, ValueError, KeyError, sqlite3.Error) as error:
            raise HTTPException(503, '完整真实历史暂时无法读取，请稍后重试') from error

    # iOS app: the same favorites as the website, plus the app's single sums
    # and the issue each favorite was starred at (see app_sync.py).
    @app.get('/api/app/favorites', dependencies=[Depends(authorized)])
    async def app_favorites(request: Request):
        from .app_sync import state
        return await asyncio.to_thread(state, request.state.account[0])

    # R108: messages count a favorite from the moment it is added, so they are
    # brought up to date before the favorites change.
    def update_messages(account_store):
        from .app_messages import state
        from .next_draw_history import history
        try:
            state(account_store, history(store))
        except (OSError, ValueError, KeyError, sqlite3.Error):
            logging.getLogger(__name__).warning('Messages could not be updated before a favorite change')

    @app.patch('/api/app/favorites', dependencies=[Depends(authorized)])
    async def change_app_favorite(body: AppFavoriteChange, request: Request):
        from .app_sync import change
        await asyncio.to_thread(update_messages, request.state.account[0])
        return await asyncio.to_thread(change, request.state.account[0], body.key, body.saved, body.start)

    @app.post('/api/app/favorites', dependencies=[Depends(authorized)])
    async def merge_app_favorites(body: AppFavoriteMerge, request: Request):
        from .app_sync import merge
        await asyncio.to_thread(update_messages, request.state.account[0])
        return await asyncio.to_thread(merge, request.state.account[0], body.keys, body.starts)

    # R108: "a favorite came up" messages, the same on every phone and on the website.
    async def account_messages(request, action, *arguments, **options):
        from .next_draw_history import history
        def run():
            try:
                source = history(store)
            except (OSError, ValueError, KeyError) as error:
                raise HTTPException(503, '完整真实历史暂时无法读取，请稍后重试') from error
            return action(request.state.account[0], source, *arguments, **options)
        return await asyncio.to_thread(run)

    @app.get('/api/app/messages', dependencies=[Depends(authorized)])
    async def app_messages(request: Request):
        from .app_messages import state
        return await account_messages(request, state)

    @app.post('/api/app/messages/read', dependencies=[Depends(authorized)])
    async def read_app_messages(body: AppMessageChoice, request: Request):
        from .app_messages import read
        return await account_messages(request, read, ids=body.ids, through=body.through)

    @app.post('/api/app/messages/delete', dependencies=[Depends(authorized)])
    async def delete_app_messages(body: AppMessageChoice, request: Request):
        from .app_messages import delete
        return await account_messages(request, delete, ids=body.ids, through=body.through)

    @app.post('/api/app/messages/import', dependencies=[Depends(authorized)])
    async def import_app_messages(body: AppMessageMerge, request: Request):
        from .app_messages import merge
        return await account_messages(request, merge, [item.model_dump() for item in body.items])

    # R100: the condition filter saved on the account (website and app share it).
    @app.get('/api/app/condition-filter', dependencies=[Depends(authorized)])
    async def app_condition_filter(request: Request):
        from .web_sync import load_filter
        return await asyncio.to_thread(load_filter, request.state.account[0])

    @app.put('/api/app/condition-filter', dependencies=[Depends(authorized)])
    async def save_app_condition_filter(body: ConditionFilterInput, request: Request):
        from .web_sync import save_filter
        value = body.filter.model_dump() if body.filter is not None else None
        if value is not None and 'shareN' not in body.filter.model_fields_set:
            del value['shareN']             # sent by the app: save_filter keeps the website's choice
        return await asyncio.to_thread(save_filter, request.state.account[0], value, body.sort)

    @app.post('/api/settings/password', dependencies=[Depends(authorized)])
    async def set_password(body: Password,request: Request):
        user=request.state.user
        if not await service.run_sync(store.authenticate_user,user['username'],body.current_password):
            raise HTTPException(400, '当前密码不正确')
        await service.run_sync(store.change_user_password,user['id'],body.new_password)
        return {'ok': True}


    # R102: of the old site's static files only the icon is still served.
    @app.get('/static/wuyou28-icon.png', include_in_schema=False)
    def site_icon():
        return FileResponse(STATIC / 'wuyou28-icon.png', headers={'Cache-Control': 'public, max-age=604800'})
    from .web_client import mount_web
    mount_web(app)
    return app
