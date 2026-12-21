"""Membership boundaries and expiry; no real Telegram or payment I/O."""
import asyncio
import pytest
from fastapi.testclient import TestClient

from .test_website import site, login
from .test_accounts import register
from .vip_support import grant_vip


def test_nonvip_and_expired_cannot_bypass_premium_apis_but_can_manage_account(site,monkeypatch):
    from webapp.tests.legacy_task_fixture import CombinationSettings,save_task
    from .test_web_simulation import KEY
    app,admin=site;login(admin)
    with TestClient(app) as member:
        registration=register(member).json();identity=registration['user']['id']
        headers={'x-csrf-token':registration['csrf']}
        private=app.state.account_context(identity)[0]
        body=CombinationSettings(key=KEY,entry='immediate').model_dump();task=save_task(private,body)['id']
        for expires in (0,1):
            grant_vip(app,identity,expires=expires)
            for path in ['/api/trends','/combination/auto-simulation.html','/combination/condition-analysis.html','/combination/batch-forward-status.json']:
                response=member.get(path)
                assert response.status_code==403 and response.headers.get('X-VIP-Required')=='1'
            assert member.post('/api/combination-tasks',json=body,headers=headers).status_code==404
            assert member.patch(f'/api/tasks/{task}',json={'state':'running'},headers=headers).status_code==404
            assert member.patch(f'/api/tasks/{task}',json={'state':'paused'},headers=headers).status_code==404
            for path in ['/api/account','/api/overview','/api/draws','/api/vip/orders/current']:
                assert member.get(path).status_code==200,path
            assert member.get('/api/overview').json()['watches']==[]
        assert member.delete(f'/api/tasks/{task}',headers=headers).status_code==404
        grant_vip(app,identity)
        for path in ['/api/trends','/combination/auto-simulation.html','/combination/condition-analysis.html']:
            assert member.get(path).status_code==200,path
        assert member.get('/combination/batch-simulation.html').status_code==404
        assert member.post('/api/combination-tasks',json=body,headers=headers).status_code==404
        assert app.state.store.tasks()==[]


def test_admin_bypasses_membership_expiry(site):
    app,admin=site;login(admin);grant_vip(app,1,expires=1)
    for path in ['/api/trends','/combination/auto-simulation.html','/combination/condition-analysis.html']:
        assert admin.get(path).status_code==200,path

    assert admin.get('/combination/batch-simulation.html').status_code==404


