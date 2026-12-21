"""Real local settlement and photo encoding, with a fake Bot API only."""
import asyncio
from email.parser import BytesParser
from email.policy import default
import io
import json
from urllib.error import HTTPError, URLError

from PIL import Image
import pytest

from webapp.tests.legacy_task_fixture import CombinationSettings, save_task
from webapp.condition_reappearance import STOP_REASON
from webapp.notification_delivery import send_notification
from webapp.notification_image import EVENTS, ImageNotice, decode_notice, render_notice, condition_content
from webapp.notifications import classify
from webapp.store import WebStore
from .test_notifications import configured, initialize, ledger, outbox, task, stop
from .test_web_simulation import draw
from .test_miniapp import TOKEN, mini_site
from .test_website import site










def test_photo_snapshot_is_task_local_lifetime_periods_and_frozen_in_outbox(configured):
    app,client,headers,service,sent,clock=configured
    task(app.state.store)
    app.state.store.put('task_config:1',{'combination':{'key':'sum,sum:3|18'}})
    with app.state.store.connect() as db:
        for i in range(100):
            db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
                amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,pnl)
                VALUES(1,?,?,0,'website-simulation','local',100,'[]','PAN','','',?,'fixture','LOCAL','ACCEPTED',100)''',
                ('old' if i<99 else 'run-one',str(i+1),i+1))
        # Historical real orders never enter image P&L or period counts.
        db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
                amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery,acceptance,pnl)
                VALUES(1,'old','999',0,'legacy','old',100,'[]','PAN','','',999,'fixture','SENT','ACCEPTED',9000000)''')
    initialize(service)
    stop(app.state.store,STOP_REASON)
    before=ledger(app.state.store)
    with service.store.connect() as db:sub=dict(db.execute('SELECT * FROM telegram_notifications').fetchone())
    service.scan(sub)
    queued=decode_notice(outbox(service)[0]['text'])
    assert isinstance(queued,ImageNotice)
    assert queued.image_fields==dict(kind='abnormal_stop',number='S33058',content='和03 和18',odds='1800',
        periods='100期',pnl='+100.00 元',time=queued.image_fields['time'],reason=STOP_REASON)
    assert ledger(app.state.store)==before
    app.state.store.put('task_config:1',{'combination':{'key':'sum,sum:9|2'}})
    service.dispatch();service.run_once()
    assert len(sent)==1 and sent[0][2].image_fields==queued.image_fields


@pytest.mark.parametrize('kind',list(EVENTS))
def test_five_types_render_png_and_use_one_photo_request_without_caption(kind,monkeypatch):
    fields=dict(kind=kind,number='S33058',content='和03 和18',odds='1800',periods='100期',
        pnl='+1,280.00 元',time='12-05 15:26:44',reason=STOP_REASON if kind=='abnormal_stop' else '')
    photo=render_notice(fields)
    assert Image.open(io.BytesIO(photo)).size==(1440,1280)
    requests=[]
    class Opener:
        def open(self,request,timeout):
            requests.append(request)
            return io.BytesIO(b'{"ok":true,"result":{"message_id":123}}')
    monkeypatch.setattr('webapp.notification_delivery.build_opener',lambda *_:Opener())
    assert send_notification(TOKEN,'123',ImageNotice('private legacy caption',fields))==('sent',0)
    assert len(requests)==1 and requests[0].full_url.endswith('/sendPhoto')
    mime=BytesParser(policy=default).parsebytes(('Content-Type: '+requests[0].get_header('Content-type')+'\r\n\r\n').encode()+requests[0].data)
    parts={p.get_param('name',header='content-disposition'):p.get_payload(decode=True) for p in mime.iter_parts()}
    assert set(parts)=={'chat_id','photo'} and parts['chat_id']==b'123'
    assert parts['photo']==photo and b'private legacy caption' not in requests[0].data


@pytest.mark.parametrize('status,expected',[(429,('rate_limited',17)),(403,('blocked',0)),(401,('invalid_token',0)),(400,('rejected',0)),(500,('uncertain',0))])
def test_photo_failures_reuse_delivery_backoff_and_ambiguity_rules(status,expected,monkeypatch):
    monkeypatch.setattr('webapp.notification_image.render_notice',lambda _:b'fake-photo')
    class Opener:
        def open(self,request,timeout):raise HTTPError(request.full_url,status,TOKEN,{},io.BytesIO(b'{"parameters":{"retry_after":17}}'))
    monkeypatch.setattr('webapp.notification_delivery.build_opener',lambda *_:Opener())
    assert send_notification(TOKEN,'123',ImageNotice('example',{'kind':'stopped'}))==expected


def test_plain_pending_and_test_notices_remain_text():
    assert decode_notice('old queued plain text')=='old queued plain text'


@pytest.mark.parametrize('key,expected',[
    ('sum,sum:3|18','和03 和18'),('sum,tail:27|8','和27 尾08'),
    ('tail,sum:9|0','尾09 和00'),('sum,tail:0|0','和00 尾00'),
])
def test_notification_content_has_market_prefix_and_two_digits(key,expected):
    assert condition_content(key)==expected
