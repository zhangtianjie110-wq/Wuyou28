"""Retire active digit capabilities without migrating historical account rows."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from webapp.tests.legacy_task_fixture import CombinationSettings, registry, save_task
from webapp.condition_universe import active_configurations, historical_digit_number, universe
from webapp.mobile import FAVORITES, favorites
from webapp.tests.test_website import site, login

SUM = 'sum,sum:0|27'
ACTIVE = 'sum,sum:9|2'
DIGIT = 'p0,p0,p0:0|0|0'


def test_all_sum_definitions_keep_their_published_identifiers_and_probabilities():
    # Compare against the sealed, distributed source rather than a regenerated
    # expected sequence that could accidentally mirror a renumbering bug.
    root=Path(__file__).absolute().parents[3]
    old=json.loads((root/'maintenance/website-settings-dialog-fit-20261130-r42/delivery/release.json').read_bytes())
    assert 'webapp/zhima_catalog.py' in old['additions']
    import importlib.util
    spec=importlib.util.spec_from_file_location('webapp._previous_zhima',root/'maintenance/website-settings-dialog-fit-20261130-r42/site/webapp/zhima_catalog.py')
    previous=importlib.util.module_from_spec(spec);spec.loader.exec_module(previous)
    sums={k:c for k,c in previous.conditions().items() if c['family']=='sum'}
    from webapp.zhima_catalog import historical_conditions
    history=historical_conditions()
    assert len(sums)==5040 and set(history)==set(sums)
    active={k:c for k,c in active_configurations().items() if c['family']=='sum'}
    assert len(active)==len(universe)
    for key,old in sums.items():
        current=history[key]
        assert {k:v for k,v in current.items() if k not in ('odds','highOdds','standardOdds')}=={k:v for k,v in old.items() if k not in ('odds','highOdds','standardOdds')}
    assert [c['number'] for c in history.values()]==[f'S{n:05d}' for n in range(33001,38041)]
    for key,c in active.items():
        assert c['number']==sums[key]['number'] if key in sums else int(c['number'][1:])>38040
    assert universe.metadata()['categories']==[dict(id='sum',name='和值串投',count=len(universe))]


@pytest.mark.parametrize('key,number',[(DIGIT,'S00001'),('p0,p0,p0,p0:9|9|9|9','S11000'),
    ('p1,p1,p1:1|2|3','S11124'),('p2,p2,p2,p2:9|9|9|9','S33000')])
def test_digit_history_decodes_but_cannot_be_saved_or_analyzed(key,number):
    assert historical_digit_number(key)==registry()[key]==number
    assert key not in universe and universe.get(key) is None
    with pytest.raises(ValidationError,match='条件已移除'):
        CombinationSettings(key=key)


@pytest.mark.parametrize('key',['p0,p1,p0:0|0|0','p3,p3,p3:0|0|0','p0,p0,p0:0|0|00',
    'p0,p0,p0:０|0|0','p0,p0,p0:0|0|0:1','p0,p0,p0:0|0'])
def test_historical_decoder_does_not_register_invalid_routes(key):
    assert historical_digit_number(key) is None


def test_retired_favorite_reads_and_sum_writes_preserve_stored_digit_keys(site):
    app,client=site;headers=login(client);store=app.state.account_context(1)[0]
    store.put(FAVORITES,[DIGIT,SUM,ACTIVE])
    assert client.get('/api/combination-favorites').json()['keys']==[ACTIVE]
    assert store.get(FAVORITES)==[DIGIT,SUM,ACTIVE]
    favorites(store,key='sum,sum:0|11',saved=True)
    assert DIGIT in store.get(FAVORITES)
    assert DIGIT not in favorites(store)['keys']
    assert client.patch('/api/combination-favorites',json=dict(key=DIGIT,saved=True),headers=headers).status_code==400


def test_old_digit_task_and_orders_survive_rejected_start_and_direct_urls(site):
    app,client=site;headers=login(client);store=app.state.account_context(1)[0]
    task=save_task(store,CombinationSettings(key=ACTIVE).model_dump())
    identity=task['id'];saved=store.get('task_config:'+str(identity))
    saved['combination']['key']=DIGIT;store.put('task_config:'+str(identity),saved)
    with store.connect() as db:
        db.execute("UPDATE tasks SET name='S00001' WHERE id=?",(identity,))
        db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
            amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery)
            VALUES(?,'historical','101',0,'123','456',100,'[["a0",100]]','CA_PAN_20261106',
            '2026-11-29','2026-11-29',42,'old','UNKNOWN')''',(identity,))
    store.put('web_order_recovery:123:456:101',dict(status='CANCEL_UNKNOWN',nonce=42))
    def snapshot():
        with store.connect() as db:
            return {table:[tuple(r) for r in db.execute('SELECT * FROM '+table+' ORDER BY 1')]
                    for table in ('tasks','config','web_task_orders','web_task_runs','web_task_draw_results')}
    before=snapshot()
    assert client.post('/api/combination-tasks',json=dict(key=DIGIT),headers=headers).status_code==404
    assert client.patch('/api/tasks/'+str(identity),json=dict(state='running'),headers=headers).status_code==404
    assert client.get('/api/auto-simulation/conditions?category=digit').status_code==422
    assert client.get('/api/auto-simulation/conditions?odds_band=1000').status_code==422
    analysis=client.get('/combination/occurrences.json',params=dict(key=DIGIT,limit=100))
    assert analysis.status_code in (200,409)
    if analysis.status_code==200:
        assert not analysis.json().get('ready') and not analysis.json().get('total',0)
    assert client.get(f'/api/combination-tasks/{identity}/records').status_code==404
    assert client.get('/api/combination-tasks').status_code==404
    assert store.tasks()[0]['id']==identity
    assert snapshot()==before
