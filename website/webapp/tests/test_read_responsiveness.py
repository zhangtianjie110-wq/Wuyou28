"""Slow synchronous account reads must leave unrelated HTTP requests responsive."""
import asyncio
import threading
import time

import httpx
import pytest

from webapp import server
from webapp.server import COOKIE
from .test_website import site,PASSWORD


@pytest.mark.parametrize('method,path,target,name',[
    ('GET','/api/admin/users','store','users'),
    ('GET','/api/admin/invitations','store','invitations'),
    ('GET','/api/account/miniapp','miniapp','status'),
    ('POST','/api/admin/invitations','store','invite'),
    ('DELETE','/api/admin/invitations/{invitation}','store','revoke_invitation'),
    ('PATCH','/api/admin/users/{user}','store','disable_user'),
    ('POST','/api/logout','store','logout'),
])
def test_slow_account_operations_leave_health_responsive(site,monkeypatch,method,path,target,name):
    app,_=site
    token,csrf=app.state.store.create_session(1)
    body=None
    if '{invitation}' in path:
        path=path.format(invitation=app.state.store.invite(1)['id'])
    if '{user}' in path:
        invite=app.state.store.invite(1)
        user=app.state.store.register('testreader',PASSWORD,invite['code'])
        path=path.format(user=user['id']);body={'disabled':True}
    owner={'store':app.state.store,'miniapp':app.state.miniapp,'server':server}[target]
    original=getattr(owner,name)
    entered,release=threading.Event(),threading.Event()
    def slow(*args,**kwargs):
        entered.set()
        assert release.wait(3),'slow read blocked the HTTP event loop'
        return original(*args,**kwargs)
    monkeypatch.setattr(owner,name,slow)
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver',
                                    cookies={COOKIE:token},headers={'X-CSRF-Token':csrf}) as client:
            pending=asyncio.create_task(client.request(method,path,json=body))
            try:
                assert await asyncio.to_thread(entered.wait,2)
                start=time.monotonic()
                response=await client.get('/healthz')
                assert response.status_code==200 and time.monotonic()-start<.5
                assert not pending.done()
            finally:
                release.set()
                result=await pending
            assert result.status_code==200,result.text
    asyncio.run(scenario())
