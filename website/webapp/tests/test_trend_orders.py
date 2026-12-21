import json
import sqlite3
from types import SimpleNamespace
import pytest

from webapp.trend_orders import totals
from .test_website import site, login


def test_totals_use_accepted_money_and_keep_pending_returns_unknown(tmp_path):
    path=tmp_path/'orders.db'
    def connect():
        db=sqlite3.connect(path);db.row_factory=sqlite3.Row;return db
    with connect() as db:
        db.execute('CREATE TABLE web_task_orders(issue TEXT,amount INTEGER,pnl INTEGER,outcome TEXT,legs TEXT,acceptance TEXT,delivery TEXT)')
        rows=[('101',100,900,'HIT',1,'ACCEPTED','SENT'),('101',200,-200,'MISS',2,'ACCEPTED','SENT'),
              ('101',999,999,'HIT',1,'REJECTED','SENT'),('102',100,None,None,1,'ACCEPTED','SENT'),
              ('103',100,0,'REFUND',1,'ACCEPTED','SENT'),('101',888,888,'HIT',1,'ACCEPTED','NOT_SENT')]
        db.executemany('INSERT INTO web_task_orders VALUES(?,?,?,?,?,?,?)',[(i,a,p,o,json.dumps([['a0',100]]*n),s,d) for i,a,p,o,n,s,d in rows])
    result=totals(SimpleNamespace(connect=connect),['101','102','103','104'])
    assert result['101']==dict(amount=300,returned=1000,count=3,pnl=700)
    assert result['102']==dict(amount=100,returned=None,count=1,pnl=None)
    assert result['103']==dict(amount=100,returned=0,count=1,pnl=0)
    assert result['104']==dict(amount=0,returned=None,count=0,pnl=0)
    with connect() as db:
        db.execute('INSERT INTO web_task_orders VALUES(?,?,?,?,?,?,?)',('101',50,None,None,'[]','ACCEPTED','SENT'))
    assert totals(SimpleNamespace(connect=connect),['101'])['101']['pnl'] is None
    assert totals(SimpleNamespace(connect=connect),[])=={}


def test_endpoint_requires_login_validates_issues_and_scopes_account(site,monkeypatch):
    app,client=site
    assert client.get('/api/trend-orders?issues=101').status_code==401
    login(client)
    seen=[]
    def capture(store,issues):seen.append(store.root);return {i:dict(amount=0,returned=None,count=0,pnl=0) for i in issues}
    monkeypatch.setattr('webapp.trend_orders.totals',capture)
    response=client.get('/api/trend-orders?issues=101,102,101')
    assert response.status_code==200 and len(response.json()['items'])==2
    assert seen==[app.state.account_context(1)[0].root]
    from .test_accounts import register
    user=register(client,'trend_member').json()['user']
    assert client.get('/api/trend-orders?issues=101').status_code==200
    assert seen[-1]==app.state.account_context(user['id'])[0].root
    assert seen[-1]!=seen[0]
    assert client.get('/api/trend-orders?issues=bad').status_code==422
    assert client.get('/api/trend-orders?issues='+','.join(map(str,range(101)))).status_code==422
    # Public draw history never includes private betting totals.
    assert 'betting' not in client.get('/api/public/trends?limit=25').json()


@pytest.mark.parametrize('limit', [20,25,50,100])
def test_combined_read_matches_separate_reads_for_nonpremium_accounts(site,limit):
    from .samples import draw
    from .test_accounts import register
    app,client=site
    app.state.store.save_draws([draw(i) for i in range(1,111)])
    assert client.get(f'/api/trend-orders?limit={limit}').status_code==401
    login(client)
    for identity in (1,register(client,'trend_reader').json()['user']['id']):
        # Use a session for the selected account without changing membership.
        from webapp.server import COOKIE
        token,_=app.state.store.create_session(identity)
        client.cookies.clear()
        client.cookies.set(COOKIE,token)
        private=app.state.account_context(identity)[0]
        with private.connect() as db:
            db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
                amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,pnl,outcome)
                VALUES(999,'fixture','110',0,'fixture','fixture',?,'[]','PAN','','',99,'fixture','SENT','ACCEPTED',NULL,NULL)''',(100*identity,))
            before=list(db.iterdump())
        public=client.get(f'/api/public/trends?limit={limit}').json()
        issues=','.join(row['nbr'] for row in public['items'])
        old=client.get('/api/trend-orders',params={'issues':issues}).json()
        combined=client.get('/api/trend-orders',params={'limit':limit})
        assert combined.status_code==200
        assert combined.headers['cache-control']=='no-store'
        assert combined.json()==dict(draws=public,**old)
        assert combined.json()['items']['110']['amount']==100*identity
        assert 'draws' not in old and 'betting' not in public
        with private.connect() as db:assert list(db.iterdump())==before


def test_combined_read_empty_and_invalid_inputs(site):
    _,client=site;login(client)
    assert client.get('/api/trend-orders?limit=25').json()['items']=={}
    assert client.get('/api/trend-orders?limit=25').json()['draws']['items']==[]
    assert client.get('/api/trend-orders').json()==dict(items={},unit='cents')
    for params in ({'limit':0},{'limit':21},{'limit':101},{'limit':'bad'},{'limit':25,'issues':'101'}):
        assert client.get('/api/trend-orders',params=params).status_code==422


def test_draw_totals_index_preserves_results_and_avoids_order_scan(tmp_path):
    from webapp.store import WebStore
    store=WebStore(tmp_path/'indexed')
    issues=[str(i) for i in range(99980,100001)]
    with store.connect() as db:
        db.executemany('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
            amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,pnl,outcome)
            VALUES(999,'fixture',?,0,'fixture','fixture',100,'[["a0",100]]','PAN','','',?,'fixture',?,?,?,?)''',
            [(str(i),i,'NOT_SENT' if i%7==0 else 'SENT','REJECTED' if i%9==0 else 'ACCEPTED',
              None if i%3==0 else -100,None if i%3==0 else 'MISS') for i in range(1,100001)])
        before=[tuple(r) for r in db.execute('SELECT * FROM web_task_orders')]
        db.execute('DROP INDEX web_orders_draw_totals')
    old=totals(store,issues)
    # Reopening an existing account creates the index without altering rows.
    store=WebStore(store.root)
    assert totals(store,issues)==old
    with store.connect() as db:
        assert [tuple(r) for r in db.execute('SELECT * FROM web_task_orders')]==before
        plan=[r['detail'] for r in db.execute("EXPLAIN QUERY PLAN SELECT issue,amount,pnl,outcome,legs FROM web_task_orders WHERE acceptance='ACCEPTED' AND delivery!='NOT_SENT' AND issue IN (?,?)",issues[:2])]
    assert any('SEARCH' in row and 'web_orders_draw_totals' in row for row in plan),plan
