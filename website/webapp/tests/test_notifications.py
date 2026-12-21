"""Isolated evidence, fake Bot API only. Never creates a wager or sends a live message."""
import io
import json
import sqlite3
from urllib.error import HTTPError, URLError

from fastapi.testclient import TestClient
import pytest

from webapp.notification_delivery import send_notification
from webapp.notifications import NotificationService
from webapp.notifications import classify, CATEGORIES
from webapp.execution_checks import record
from .samples import PASSWORD
from .test_miniapp import TOKEN, launch, mini_site
from .test_website import login, site


@pytest.fixture
def configured(mini_site):
    app, client = mini_site
    headers = login(client)
    assert client.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch()},headers=headers).status_code == 200
    service = app.state.notifications
    sent = []
    service.sender = lambda *args: (sent.append(args) or ('sent',0))
    clock = [2_000_000_000.0]
    service.clock = lambda:clock[0]
    return app,client,headers,service,sent,clock


def task(store, identity=1, run_id='run-one'):
    with store.connect() as db:
        db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(?,? ,0,1,'running',0)",(identity,'测试 <任务>'))
        db.execute("INSERT INTO web_task_runs VALUES(?,?,1,'{}','100','200','99',0,'')",(identity,run_id))


def stop(store, note='已达到累计止盈', identity=1):
    with store.connect() as db:
        db.execute('UPDATE web_task_runs SET armed=0,note=? WHERE task_id=?',(note,identity))


def initialize(service):
    service.sync_recipients()


def ledger(store):
    with store.connect() as db:
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'telegram_notification%'")]
        return {n:[tuple(r) for r in db.execute('SELECT * FROM "'+n+'" ORDER BY 1')] for n in names}


def outbox(service):
    with service.store.connect() as db:
        return [dict(r) for r in db.execute('SELECT * FROM telegram_notification_outbox ORDER BY id')]


def test_disabled_start_is_non_mutating_and_no_website_options(site):
    app,client = site
    login(client)
    before = ledger(app.state.store)
    app.state.notifications.run_once()
    assert ledger(app.state.store) == before
    with app.state.store.connect() as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'telegram_notification%'").fetchall()
    assert not any(getattr(r,'path','').startswith('/api/account/notifications') for r in app.routes)
    assert 'data-notify-save' not in client.get('/static/miniapp.js').text


def test_configured_bot_without_binding_stays_silent(mini_site):
    app,client = mini_site
    sent=[]
    app.state.notifications.sender=lambda *args:(sent.append(args) or ('sent',0))
    before=ledger(app.state.store)
    app.state.notifications.run_once()
    assert not sent and ledger(app.state.store)==before
    with pytest.raises(ValueError):
        app.state.notifications.queue_test(1)


@pytest.mark.parametrize('note,kind',[
    ('已达到累计止盈','profit'),('已达到累计止损','loss'),
    ('当前轮次正在同步，请稍后重试','stopped'),
    ('组合全部关卡已命中，自动暂停','target'),
    ('模拟运行异常，已停止','abnormal_stop'),
    ('VIP 已到期或账号不可用，自动模拟已停止','abnormal_stop'),
])
def test_stop_events_scoped_once_and_read_only(configured,note,kind):
    app,client,headers,service,sent,clock = configured
    task(app.state.store)
    initialize(service)
    stop(app.state.store,note)
    before = ledger(app.state.store)
    service.run_once();service.run_once()
    assert len(sent) == 1
    assert sent[0][1] == '12345678'
    assert '测试 <任务>' in sent[0][2]
    assert ledger(app.state.store) == before
    assert outbox(service)[0]['state'] == 'sent' and outbox(service)[0]['kind'] == kind


def test_automatic_setup_has_no_historic_replay_and_run_can_stop_between_polls(configured):
    app,client,headers,service,sent,clock = configured
    task(app.state.store);stop(app.state.store)
    initialize(service)
    service.run_once()
    assert not sent
    with app.state.store.connect() as db:
        db.execute("UPDATE web_task_runs SET armed=1,run_id='run-two'")
    stop(app.state.store,'已达到累计止损')
    service.run_once()
    assert len(sent) == 1 and '止损停止' in sent[0][2]


def test_execution_connection_checks_stay_local_and_stop_still_notifies(configured):
    app,client,headers,service,sent,clock = configured
    task(app.state.store)
    initialize(service)
    run = {'task_id':1,'run_id':'run-one'}
    for identity,code in enumerate(('execution_retry','execution_recovered','rate_limited','rate_limit_resumed')):
        record(app.state.store,run,str(identity),code,'do not forward private raw errors')
        assert classify('check',{'code':code}) is None
    before=ledger(app.state.store)
    service.run_once();service.run_once();service.run_once();service.run_once()
    assert not sent and not outbox(service)
    assert ledger(app.state.store)==before
    stop(app.state.store)
    service.run_once();service.run_once()
    assert len(sent)==1 and outbox(service)[0]['kind']=='profit'


def test_old_queued_removed_alerts_preserved_silent_and_do_not_block_stops(configured):
    app,client,headers,service,sent,clock=configured
    task(app.state.store);initialize(service)
    with service.store.connect() as db:
        sub=dict(db.execute('SELECT * FROM telegram_notifications WHERE user_id=1').fetchone())
        # Simulate an existing installation, including a large backlog and crashed sends.
        db.executescript('''CREATE TABLE telegram_notification_signals (
            user_id INTEGER NOT NULL,generation TEXT NOT NULL,run_id TEXT NOT NULL,
            channel TEXT NOT NULL,state TEXT NOT NULL,
            PRIMARY KEY(user_id,generation,run_id,channel));''')
        db.execute('INSERT INTO telegram_notification_signals VALUES(?,?,?,?,?)',(1,sub['generation'],'run-one','connection','bad'))
        for i in range(105):
            service.enqueue(db,sub,'check' if i%6<4 else 'event',str(i),('connection_lost','connection_ok','rate_limited','rate_ok','rejected','balance')[i%6],'historical alert')
        db.execute("UPDATE telegram_notification_outbox SET state='sending',updated=? WHERE id=1",(clock[0]-120,))
        db.execute('UPDATE telegram_notification_outbox SET created=? WHERE id=2',(clock[0]-90000,))
        original=[tuple(r) for r in db.execute('SELECT * FROM telegram_notification_outbox ORDER BY id')]
        signals=[tuple(r) for r in db.execute('SELECT * FROM telegram_notification_signals')]
    before=ledger(app.state.store)
    service.run_once();service.run_once()
    assert not sent and ledger(app.state.store)==before
    stop(app.state.store,'已达到累计止损')
    service.run_once();service.run_once()
    assert len(sent)==1 and outbox(service)[-1]['kind']=='loss'
    with service.store.connect() as db:
        assert [tuple(r) for r in db.execute('SELECT * FROM telegram_notification_outbox WHERE id<=105 ORDER BY id')]==original
        assert [tuple(r) for r in db.execute('SELECT * FROM telegram_notification_signals')]==signals


@pytest.mark.parametrize('note',['当前可用余额不足，已停止','余额不足，已停止'])
def test_retired_balance_stop_is_silent_without_abnormal_fallback(configured,note):
    app,client,headers,service,sent,clock=configured
    task(app.state.store);initialize(service)
    assert classify('event',{'event':'TASK_STOPPED','detail':note}) is None
    stop(app.state.store,note)
    before=ledger(app.state.store)
    service.run_once();service.run_once()
    assert not sent and not outbox(service)
    assert ledger(app.state.store)==before


def test_outbox_survives_restart_without_duplicate_and_unknown_not_retried(configured):
    app,client,headers,service,sent,clock = configured
    task(app.state.store);initialize(service);stop(app.state.store)
    service.sender = lambda *_:('uncertain',0)
    service.run_once()
    replacement = NotificationService(app.state.store,app.state.miniapp,sender=lambda *args:sent.append(args),clock=service.clock)
    replacement.run_once()
    assert not sent and outbox(service)[0]['state'] == 'uncertain'


def test_pending_cancelled_when_unlinked(configured):
    app,client,headers,service,sent,clock = configured
    task(app.state.store);initialize(service);stop(app.state.store)
    with app.state.store.connect() as db:
        sub = dict(db.execute('SELECT * FROM telegram_notifications').fetchone())
    service.scan(sub)
    assert outbox(service)[0]['state'] == 'pending'
    assert client.request('DELETE','/api/account/miniapp',json={'password':PASSWORD},headers=headers).status_code == 200
    service.run_once()
    assert not sent and outbox(service)[0]['state'] == 'cancelled'


@pytest.mark.parametrize('change',['password','disabled','rebind'])
def test_binding_rechecked_before_send(configured,change):
    app,client,headers,service,sent,clock = configured
    task(app.state.store);initialize(service);stop(app.state.store)
    with app.state.store.connect() as db:
        sub = dict(db.execute('SELECT * FROM telegram_notifications').fetchone())
    service.scan(sub)
    if change == 'password':
        app.state.store.set_password('Changed-Pass-2026!')
    elif change == 'disabled':
        with app.state.store.connect() as db:db.execute('UPDATE users SET disabled=1 WHERE id=1')
    else:
        with app.state.store.connect() as db:db.execute('UPDATE telegram_miniapp_links SET linked_at=linked_at+1')
    service.dispatch()
    assert not sent and outbox(service)[0]['state'] == 'cancelled'


def test_other_member_cannot_receive_or_change_notifications(configured):
    app,client,headers,service,sent,clock = configured
    task(app.state.store);initialize(service);stop(app.state.store)
    member = app.state.store.register('notify_user',PASSWORD)
    other = TestClient(app)
    auth = other.post('/api/login',json={'username':member['username'],'password':PASSWORD}).json()
    other_headers = {'x-csrf-token':auth['csrf']}
    assert other.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch(998877)},headers=other_headers).status_code == 200
    initialize(service)
    private = app.state.account_context(member['id'])[0]
    task(private);stop(private,'已达到累计止损')
    service.run_once()
    assert len(sent) == 2 and {x[1] for x in sent} == {'12345678','998877'}
    assert '止盈' in next(x[2] for x in sent if x[1]=='12345678')
    assert '止损' in next(x[2] for x in sent if x[1]=='998877')


def test_rate_limit_persists_and_test_is_throttled(configured):
    app,client,headers,service,sent,clock = configured
    initialize(service)
    assert service.queue_test(1)['queued']
    with pytest.raises(ValueError):service.queue_test(1)
    service.sender = lambda *args:(sent.append(args) or ('rate_limited',120))
    service.run_once();service.run_once()
    assert len(sent) == 1 and outbox(service)[0]['state'] == 'pending'
    clock[0] += 121
    service.sender = lambda *args:(sent.append(args) or ('sent',0))
    service.run_once()
    assert len(sent) == 2 and outbox(service)[0]['state'] == 'sent'


def test_blocked_recipient_backs_off(configured):
    app,client,headers,service,sent,clock = configured
    initialize(service)
    service.queue_test(1)
    service.sender = lambda *_:('blocked',0)
    service.run_once()
    assert outbox(service)[0]['state'] == 'blocked'
    with app.state.store.connect() as db:
        assert db.execute('SELECT retry_until FROM telegram_notifications').fetchone()[0] == clock[0]+3600


@pytest.mark.parametrize('backoff',[False,True])
def test_one_recipient_backlog_does_not_starve_another(configured,backoff):
    app,client,headers,service,sent,clock=configured
    member=app.state.store.register('notify_queue',PASSWORD)
    other=TestClient(app)
    auth=other.post('/api/login',json={'username':member['username'],'password':PASSWORD}).json()
    assert other.post('/api/account/miniapp',json={'password':PASSWORD,'init_data':launch(998877)},
                      headers={'x-csrf-token':auth['csrf']}).status_code==200
    app.state.account_context(member['id'])
    initialize(service)
    with app.state.store.connect() as db:
        subs={row['user_id']:dict(row) for row in db.execute('SELECT * FROM telegram_notifications')}
        for index in range(105):service.enqueue(db,subs[1],'event',index,'stopped','isolated notice')
        service.enqueue(db,subs[member['id']],'event',1,'stopped','isolated notice')
        if backoff:db.execute('UPDATE telegram_notifications SET retry_until=? WHERE user_id=1',(clock[0]+3600,))
        before=[tuple(row) for row in db.execute('SELECT * FROM telegram_notification_outbox WHERE user_id=1')]
    service.dispatch()
    assert sum(args[1]=='998877' for args in sent)==1
    assert sum(args[1]=='12345678' for args in sent)==(0 if backoff else 1)
    if backoff:
        with app.state.store.connect() as db:
            assert [tuple(row) for row in db.execute('SELECT * FROM telegram_notification_outbox WHERE user_id=1')]==before


def test_crashed_inflight_is_uncertain_without_resend(configured):
    app,client,headers,service,sent,clock = configured
    initialize(service)
    service.queue_test(1)
    with app.state.store.connect() as db:
        db.execute("UPDATE telegram_notification_outbox SET state='sending',updated=updated-61")
    service.run_once()
    assert not sent and outbox(service)[0]['state'] == 'uncertain'


def test_order_pending_review_and_settlement_are_silent(configured):
    app,client,headers,service,sent,clock = configured
    store = app.state.store
    task(store);initialize(service)
    with store.connect() as db:
        db.execute("""INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,amount,legs,
            settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,note)
            VALUES(1,'run-one','100',0,'100','200',100,'[]','pan','0','0',99,'private','UNKNOWN','AWAITING',?)""",(TOKEN,))
    service.run_once()
    assert not sent
    with store.connect() as db:
        db.execute("UPDATE web_task_orders SET delivery='SENT',acceptance='REVIEW'")
    service.run_once()
    assert not sent
    with store.connect() as db:
        db.execute("UPDATE web_task_orders SET acceptance='ACCEPTED'")
    service.run_once()
    assert not sent
    with store.connect() as db:
        db.execute("UPDATE web_task_orders SET pnl=100,outcome='HIT'")
    service.run_once()
    assert not sent
    with store.connect() as db:
        db.execute('UPDATE web_task_orders SET pnl=NULL,outcome=NULL')
    stop(store,'余额检查失败：' + TOKEN)
    before = ledger(store)
    service.run_once()
    assert '暂无已确认数据' in sent[-1][2] and '待核对：1 笔' in sent[-1][2] and TOKEN not in sent[-1][2]
    assert ledger(store) == before


@pytest.mark.parametrize('event',['TASK_STARTED','ORDER_SENT','ORDER_UNKNOWN','ACCEPTANCE_REVIEW','ACCEPTANCE_REJECTED','FINANCIAL_SETTLED','DRAW_VERIFIED'])
def test_routine_and_pending_events_do_not_alert(event):
    selected=classify('event',{'event':event,'detail':''})
    assert not selected or selected[0] not in CATEGORIES


def test_manual_stop_alerts_once(configured):
    app,client,headers,service,sent,clock=configured
    task(app.state.store);initialize(service);stop(app.state.store,'已停止')
    service.run_once();service.run_once()
    assert len(sent)==1 and '任务已停止' in sent[0][2]


@pytest.mark.parametrize('note,kind', [
    ('已达到冻结平均间隔止损期限','loss'),
    ('组合全部关卡已命中，自动暂停','target'),
])
def test_business_stop_policy_to_private_notification_once(configured,note,kind):
    app,client,headers,service,sent,clock=configured
    task(app.state.store);initialize(service)
    stop(app.state.store,note)
    stop(app.state.store,note)
    before=ledger(app.state.store)
    service.run_once();service.run_once()
    assert len(sent)==1 and outbox(service)[0]['kind']==kind
    assert ledger(app.state.store)==before


def test_server_check_is_read_only_and_test_never_starts_tasks(configured,monkeypatch,capsys):
    from webapp.deploy import check_notifications as cli
    app,client,headers,service,sent,clock=configured
    task(app.state.store);initialize(service)
    monkeypatch.setattr(cli,'default_root',lambda:app.state.store.root)
    monkeypatch.setattr(cli.MiniAppSettings,'load',lambda root:app.state.miniapp.settings)
    monkeypatch.setattr(cli,'NotificationService',lambda *args:service)
    monkeypatch.setattr('sys.argv',['check_notifications'])
    before=ledger(app.state.store)
    with app.state.store.connect() as db:dump_before=list(db.iterdump())
    cli.main()
    with app.state.store.connect() as db:assert list(db.iterdump())==dump_before
    assert 'Verified private recipient: linked' in capsys.readouterr().out
    monkeypatch.setattr('sys.argv',['check_notifications','--test'])
    cli.main()
    assert len(sent)==1 and '通知测试' in sent[0][2]
    assert ledger(app.state.store)==before


def test_evidence_pagination_does_not_skip_later_stop(configured):
    app,client,headers,service,sent,clock = configured
    task(app.state.store);initialize(service)
    with app.state.store.connect() as db:
        db.executemany("INSERT INTO web_execution_events(task_id,run_id,event,observed_at) VALUES(1,'run-one','DRAW_VERIFIED',?)",[(clock[0],)]*105)
    stop(app.state.store)
    service.run_once()
    assert not sent
    service.run_once();service.run_once()
    assert len(sent) == 1


def test_scan_commits_messages_and_cursor_together(configured,monkeypatch):
    app,client,headers,service,sent,clock=configured
    for identity in (1,2):task(app.state.store,identity,'run-'+str(identity))
    initialize(service)
    with app.state.store.connect() as db:
        sub=dict(db.execute('SELECT * FROM telegram_notifications').fetchone())
    for identity in (1,2):stop(app.state.store,identity=identity)
    with app.state.store.connect() as db:
        last=db.execute("INSERT INTO web_execution_events(task_id,run_id,event,observed_at) VALUES(1,'run-1','DRAW_VERIFIED',?)",(clock[0],)).lastrowid
    before=ledger(app.state.store);enqueue=service.enqueue;calls=[]
    def fail_second(*args):
        enqueue(*args);calls.append(1)
        if len(calls)==2:raise sqlite3.OperationalError('isolated queue failure')
    with monkeypatch.context() as patch:
        patch.setattr(service,'enqueue',fail_second)
        with pytest.raises(sqlite3.OperationalError):service.scan(sub)
    assert outbox(service)==[] and not sent and ledger(app.state.store)==before
    with app.state.store.connect() as db:
        assert db.execute('SELECT event_cursor FROM telegram_notifications').fetchone()[0]==sub['event_cursor']
    service.scan(sub);service.scan(sub)
    assert len(outbox(service))==2 and all(row['source']=='event' for row in outbox(service))
    assert not sent and ledger(app.state.store)==before
    with app.state.store.connect() as db:
        assert db.execute('SELECT event_cursor FROM telegram_notifications').fetchone()[0]==last
        assert db.execute('SELECT check_cursor FROM telegram_notifications').fetchone()[0]==sub['check_cursor']


def test_transport_sanitizes_errors_and_never_changes_other_bot_endpoints(monkeypatch):
    requests = []
    class Opener:
        def open(self,request,timeout):
            requests.append(request)
            raise HTTPError(request.full_url,429,TOKEN,{},io.BytesIO(b'{"parameters":{"retry_after":17}}'))
    monkeypatch.setattr('webapp.notification_delivery.build_opener',lambda *_:Opener())
    assert send_notification(TOKEN,'123','test') == ('rate_limited',17)
    assert requests[0].full_url.endswith('/sendMessage')
    data = json.loads(requests[0].data)
    assert data['chat_id'] == '123' and 'parse_mode' not in data
    assert 'reply_markup' not in data
    class Broken:
        def open(self,*args,**kwargs):raise URLError(TOKEN)
    monkeypatch.setattr('webapp.notification_delivery.build_opener',lambda *_:Broken())
    assert send_notification(TOKEN,'123','test') == ('uncertain',0)
