"""Invoice, chain proof, ownership and atomic activation tests; no live money."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
import io
from types import SimpleNamespace

from PIL import Image
import pytest
from fastapi.testclient import TestClient

from webapp.payments import ADDRESS, USDT, TRANSFER, PaymentService, PaymentUnavailable, TronReader, address_hex
from webapp.store import WebStore
from .test_website import site, login
from .test_accounts import register


class Chain:
    def __init__(self):
        self.rows={'usdt':[],'trx':[]}
        self.proofs={}
        self.failure=False

    def trx_rate(self):
        return Decimal('0.32')

    def transfers(self, method, address, start, end):
        if self.failure:
            raise PaymentUnavailable('offline')
        return deepcopy(self.rows[method])

    def proof(self, txid):
        return deepcopy(self.proofs.get(txid,{}))

    def fund(self, order, *, txid='a'*64, amount=None, timestamp=None):
        amount=round(Decimal(order['amount'])*1_000_000) if amount is None else amount
        timestamp=int((order['created']+2)*1000) if timestamp is None else timestamp
        proof={'id':txid,'blockNumber':12345,'blockTimeStamp':timestamp,'receipt':{}}
        if order['method']=='usdt':
            raw={'transaction_id':txid,'token_info':{'address':USDT,'decimals':6},'type':'Transfer',
                 'to':order['address'],'value':str(amount),'block_timestamp':timestamp}
            proof['receipt']['result']='SUCCESS'
            proof['log']=[{'address':address_hex(USDT)[2:],'topics':[TRANSFER,'0'*64,'0'*24+address_hex(order['address'])[2:]],'data':f'{amount:064x}'}]
        else:
            raw={'txID':txid,'ret':[{'contractRet':'SUCCESS'}],'block_timestamp':timestamp,
                 'raw_data':{'contract':[{'type':'TransferContract','parameter':{'value':{'to_address':address_hex(order['address']),'amount':amount}}}]}}
        self.rows[order['method']].append(raw)
        self.proofs[txid]=proof
        return raw,proof


@pytest.fixture
def payment(tmp_path, monkeypatch):
    store=WebStore(tmp_path/'pay');store.set_password('test-payment-pass')
    chain=Chain();now=[2_000_000_000.0]
    monkeypatch.setattr('webapp.accounts.time',SimpleNamespace(time=lambda:now[0]))
    service=PaymentService(store,reader=chain,clock=lambda:now[0])
    return store,service,chain,now


def test_activation_renewal_restart_and_expiry(payment):
    store,pay,chain,now=payment
    order=pay.create(1,2,'usdt')
    assert Decimal('77.99')<Decimal(order['amount'])<78
    assert pay.create(1,2,'usdt')['id']==order['id']
    assert not store.user(1)['is_vip']
    chain.fund(order)
    now[0]+=5;pay.poll(force=True)
    user=store.user(1);assert user['is_vip']
    expiry=user['vip_expires'];assert expiry==now[0]+30*86400
    assert pay.get(1,order['id'])['status']=='paid'
    pay.poll(force=True);assert store.user(1)['vip_expires']==expiry
    restarted=PaymentService(WebStore(store.root),reader=chain,clock=lambda:now[0])
    restarted.poll(force=True);assert store.user(1)['vip_expires']==expiry
    renewal=restarted.create(1,0,'trx')
    assert abs(Decimal(renewal['amount'])*Decimal('0.32')-4)<Decimal('0.01')
    chain.fund(renewal,txid='b'*64)
    now[0]+=5;restarted.poll(force=True)
    assert store.user(1)['vip_expires']==expiry+86400
    now[0]=expiry+86401;assert not store.user(1)['is_vip']


@pytest.mark.parametrize('change',['wrong_amount','before','late','wrong_to','fake_token','wrong_decimals','unconfirmed','failed','wrong_proof_amount','wrong_proof_to','wrong_proof_token','wrong_time','missing_success'])
def test_usdt_rejects_invalid_transfers(payment,change):
    store,pay,chain,now=payment
    order=pay.create(1,0,'usdt');raw,proof=chain.fund(order)
    if change=='wrong_amount':raw['value']=str(int(raw['value'])+1)
    elif change=='before':raw['block_timestamp']=int((order['created']-1)*1000)
    elif change=='late':raw['block_timestamp']=int((order['expires']+1)*1000)
    elif change=='wrong_to':raw['to']=USDT
    elif change=='fake_token':raw['token_info']['address']=ADDRESS
    elif change=='wrong_decimals':raw['token_info']['decimals']=18
    elif change=='unconfirmed':chain.proofs={}
    elif change=='failed':proof['receipt']['result']='REVERT'
    elif change=='wrong_proof_amount':proof['log'][0]['data']='1'
    elif change=='wrong_proof_to':proof['log'][0]['topics'][2]='0'*64
    elif change=='wrong_proof_token':proof['log'][0]['address']=address_hex(ADDRESS)[2:]
    elif change=='wrong_time':proof['blockTimeStamp']+=1
    elif change=='missing_success':proof['receipt']={}
    now[0]+=5;pay.poll(force=True)
    assert not store.user(1)['is_vip']
    assert pay.get(1,order['id'])['status']=='pending'


@pytest.mark.parametrize('change',['wrong_to','failed','negative','fractional','wrong_type','unconfirmed'])
def test_native_rejects_invalid_transfers(payment,change):
    store,pay,chain,now=payment
    order=pay.create(1,0,'trx');raw,proof=chain.fund(order)
    contract=raw['raw_data']['contract'][0]
    if change=='wrong_to':contract['parameter']['value']['to_address']=address_hex(USDT)
    elif change=='failed':raw['ret'][0]['contractRet']='OUT_OF_ENERGY'
    elif change=='negative':contract['parameter']['value']['amount']=-1
    elif change=='fractional':contract['parameter']['value']['amount']=1.5
    elif change=='wrong_type':contract['type']='TriggerSmartContract'
    elif change=='unconfirmed':chain.proofs={}
    now[0]+=5;pay.poll(force=True)
    assert not store.user(1)['is_vip']


def test_delayed_confirmation_and_outage_recovery(payment):
    store,pay,chain,now=payment
    order=pay.create(1,0,'usdt');chain.fund(order)
    chain.failure=True;now[0]=order['expires']+7200
    pay.poll(force=True)
    assert pay.get(1,order['id'])['status']=='expired'
    with store.connect() as db:assert db.execute('SELECT scan_complete FROM vip_orders').fetchone()[0]==0
    chain.failure=False;pay.poll(force=True)
    assert pay.get(1,order['id'])['status']=='paid'
    assert store.user(1)['is_vip']


def test_amount_never_reused_and_tx_never_replayed(payment):
    store,pay,chain,now=payment
    first=pay.create(1,0,'usdt');pay.cancel(1,first['id'])
    second=pay.create(1,0,'usdt');assert first['amount']!=second['amount']
    pay.cancel(1,second['id']);now[0]+=10
    third=pay.create(1,0,'usdt');chain.fund(third)
    now[0]+=5;pay.poll(force=True);expiry=store.user(1)['vip_expires']
    fourth=pay.create(1,0,'usdt');chain.fund(fourth)  # same hash, different invoice
    now[0]+=5;pay.poll(force=True)
    assert pay.get(1,fourth['id'])['status']=='pending'
    assert store.user(1)['vip_expires']==expiry


def test_concurrent_order_and_settlement_are_idempotent(payment):
    store,pay,chain,now=payment
    with ThreadPoolExecutor(max_workers=4) as pool:
        orders=list(pool.map(lambda _:pay.create(1,0,'usdt'),range(4)))
    assert len({o['id'] for o in orders})==1
    chain.fund(orders[0]);now[0]+=5
    # Independent services model more than one server process.
    services=[PaymentService(store,reader=chain,clock=lambda:now[0]) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda s:s.poll(force=True),services))
    assert store.user(1)['vip_expires']==now[0]+86400
    with store.connect() as db:assert db.execute("SELECT count(*) FROM vip_orders WHERE status='paid'").fetchone()[0]==1


def test_order_api_requires_auth_csrf_ownership_and_server_pricing(site):
    app,admin=site;headers=login(admin)
    chain=Chain();app.state.payments.reader=chain
    guest=TestClient(app)
    assert guest.post('/api/vip/orders',json={'plan':0,'method':'usdt'}).status_code==401
    assert admin.post('/api/vip/orders',json={'plan':0,'method':'usdt'}).status_code==403
    for body in [{'plan':0,'method':'usdt','price':0},{'plan':True,'method':'usdt'},{'plan':5,'method':'usdt'},{'plan':0,'method':'fake'}]:
        assert admin.post('/api/vip/orders',json=body,headers=headers).status_code==422
    result=admin.post('/api/vip/orders',json={'plan':0,'method':'usdt'},headers=headers)
    assert result.status_code==200,result.text
    order=result.json();assert order['price_usdt']==4
    assert admin.post('/api/vip/orders',json={'plan':1,'method':'usdt'},headers=headers).status_code==400
    member=TestClient(app);assert register(member).status_code==200
    member_csrf={'x-csrf-token':member.get('/api/session').json()['csrf']}
    for suffix in ['','/qr']:
        assert member.get('/api/vip/orders/'+order['id']+suffix).status_code==404
    for suffix in ['/cancel','/check']:
        assert member.post('/api/vip/orders/'+order['id']+suffix,json={},headers=member_csrf).status_code==404
    assert member.get(order['checkout_url']).status_code==404
    checkout=admin.get(order['checkout_url'])
    assert checkout.status_code==200 and checkout.headers['cache-control']=='no-cache'
    import re
    import hashlib
    urls=re.findall(r'(?:src|href)="(/static/[^"]+)"',checkout.text)
    assert {'vip-checkout.css','vip-checkout.js','vip-payment-client.js'} <= {url.split('/')[-1].split('?')[0] for url in urls}
    for url in urls:
        assert re.fullmatch(r'/static/[\w.-]+\?v=[a-f0-9]{20}',url),url
        asset=admin.get(url)
        assert asset.status_code==200 and 'immutable' in asset.headers['cache-control']
        assert url.endswith(hashlib.sha256(asset.content).hexdigest()[:20])
    qr=admin.get(order['qr_url']);assert qr.status_code==200
    assert Image.open(io.BytesIO(qr.content)).width>=200
    # A claim alone never grants VIP.
    check=admin.post('/api/vip/orders/'+order['id']+'/check',json={},headers=headers)
    assert check.json()['status']=='pending'
    assert not admin.get('/api/account').json()['user']['is_vip']
    raw,proof=chain.fund(order,timestamp=int((order['created']+.001)*1000))
    app.state.payments.last_poll=-float('inf')
    check=admin.post('/api/vip/orders/'+order['id']+'/check',json={},headers=headers)
    assert check.json()['status']=='paid',check.text
    assert admin.get('/api/account').json()['user']['is_vip']


def test_cancel_and_finalize_unpaid_order(payment):
    store,pay,chain,now=payment
    order=pay.create(1,0,'usdt');now[0]+=10
    cancelled=pay.cancel(1,order['id']);assert cancelled['status']=='cancelled'
    chain.fund(order,timestamp=int((now[0]+1)*1000))
    now[0]+=4000;pay.poll(force=True)
    assert not store.user(1)['is_vip']
    with store.connect() as db:assert db.execute('SELECT scan_complete FROM vip_orders').fetchone()[0]==1


def test_member_payment_credits_owner_not_admin(site):
    app,admin=site;login(admin)
    chain=Chain();app.state.payments.reader=chain
    member=TestClient(app);response=register(member)
    headers={'x-csrf-token':response.json()['csrf']}
    assert member.get('/combination/auto-simulation.html').status_code==403
    order=member.post('/api/vip/orders',json={'plan':0,'method':'usdt'},headers=headers).json()
    chain.fund(order,timestamp=int((order['created']+.001)*1000))
    app.state.payments.poll(force=True)
    assert member.get('/api/account').json()['user']['is_vip']
    assert member.get('/combination/auto-simulation.html').status_code==200
    assert not admin.get('/api/account').json()['user']['is_vip']


def test_provider_pagination_preserves_query_and_does_not_follow_url(monkeypatch):
    reader=TronReader();calls=[]
    def request(path,params):
        calls.append((path,dict(params)))
        if 'fingerprint' not in params:
            return {'success':True,'data':[{'first':1}],'meta':{'fingerprint':'next-page','links':{'next':'https://untrusted.example/steal-key'}}}
        return {'success':True,'data':[{'second':2}],'meta':{}}
    monkeypatch.setattr(reader,'_request',request)
    assert list(reader.transfers('usdt',ADDRESS,1000,2000))==[{'first':1},{'second':2}]
    assert len(calls)==2 and calls[0][0]==calls[1][0]
    assert calls[1][1]['min_timestamp']==1000 and calls[1][1]['max_timestamp']==2000
    assert calls[1][1]['contract_address']==USDT and calls[1][1]['only_confirmed']=='true'
    assert calls[1][1]['fingerprint']=='next-page'


def test_incomplete_provider_scan_keeps_expired_invoice_recoverable(payment):
    store,pay,chain,now=payment
    order=pay.create(1,0,'usdt');now[0]=order['expires']+4000
    def incomplete(*args):
        yield {'unrelated':True}
        raise PaymentUnavailable('pagination failed')
    chain.transfers=incomplete;pay.poll(force=True)
    with store.connect() as db:assert db.execute('SELECT scan_complete FROM vip_orders').fetchone()[0]==0
    assert pay.last_error
