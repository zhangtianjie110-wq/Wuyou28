"""All current private routes must reject unauthenticated or CSRF-less calls."""
from fastapi.routing import APIRoute

from webapp.server import COOKIE
from .test_website import site


def private_routes(app):
    for route in app.routes:
        if not isinstance(route,APIRoute):continue
        private=any(getattr(dependency.call,'__name__','') in ('authorized','administrator','workspace')
                    for dependency in route.dependant.dependencies)
        public=(route.path in ('/','/selected/','/client','/client/{legacy_path:path}',
                '/healthz','/readyz','/api/auth/captcha','/api/login','/api/app/login','/api/register','/api/session',
                '/mini-app/','/api/miniapp/config','/api/miniapp/auth',
                # R100: the new front end's static pages (all data still comes from the APIs above).
                '/web','/web/','/web/{name}',
                # R102: the new front end is the main site; only the old icon remains.
                '/static/wuyou28-icon.png')
                or route.path.startswith('/api/public/'))
        assert private or public,('Route requires explicit access classification',route.path)
        if private:
            path=route.path_format.format(**{name:'1' for name in route.param_convertors})
            for method in route.methods-{'HEAD','OPTIONS'}:yield method,path


def protected_rows(store):
    with store.connect() as db:
        return {name:[tuple(row) for row in db.execute('SELECT * FROM '+name+' ORDER BY 1')]
                for name in ('users','tasks','web_task_runs','web_task_orders','vip_memberships')}


def test_every_private_route_rejects_anonymous_identity_spoofing(site):
    app,client=site;before=protected_rows(app.state.store);checked=[]
    for method,path in private_routes(app):
        response=client.request(method,path,headers={'X-User-ID':'1','X-Role':'admin'},params={'user_id':1},
                                json={} if method not in ('GET','HEAD') else None)
        assert response.status_code==401,(method,path,response.status_code,response.text)
        checked.append((method,path))
    assert len(checked)>=39
    assert protected_rows(app.state.store)==before


def test_every_private_mutation_requires_csrf_even_with_admin_session(site):
    app,client=site
    token,_=app.state.store.create_session(1)
    client.cookies.set(COOKIE,token)
    before=protected_rows(app.state.store);checked=[]
    for method,path in private_routes(app):
        if method in ('GET','HEAD'):continue
        response=client.request(method,path,json={})
        assert response.status_code==403,(method,path,response.status_code,response.text)
        checked.append((method,path))
    assert len(checked)>=15
    assert protected_rows(app.state.store)==before


def test_anonymous_static_paths_cannot_expose_source_or_database(site):
    _,client=site
    for path in ('/static/../server.py','/static/%2e%2e/server.py','/static/%2e%2e%2fserver.py',
                 '/static/website.sqlite3','/static/telegram-credentials.dpapi','/combination/../server.py',
                 '/combination/%2e%2e%2fserver.py'):
        response=client.get(path)
        assert response.status_code in (401,404),path
