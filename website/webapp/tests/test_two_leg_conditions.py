"""New selections, cross-language prices, frozen history and virtual progression."""
import asyncio
import json
from pathlib import Path
import subprocess

import pytest

from webapp.condition_universe import universe, historical_catalog_number, key_for_number
from webapp.tests.legacy_task_fixture import CombinationSettings, markets, registry, save_task, settings_data
from webapp import simulation_pricing, tail_pricing
from webapp.store import WebStore
from webapp.mobile import FAVORITES
from .test_web_simulation import draw
from .test_website import site, login

HIGH = {0, 1, 2, 3, 24, 25, 26, 27}
TAIL_SUMS = {0, 1, 2, 3, 4, 23, 24, 25, 26, 27}


def test_exact_space_both_directions_and_no_identifier_reuse():
    sums = {k: c for k, c in universe.items() if c['family'] == 'sum'}
    tails = {k: c for k, c in universe.items() if c['family'] == 'tail'}
    from itertools import product
    from math import prod
    from webapp.zhima_catalog import conditions, historical_conditions
    expected_sums = {','.join(['sum']*length)+':'+ '|'.join(map(str,seq))
                     for length in (2,3) for seq in product(range(28),repeat=length)
                     if 1000 <= prod(int(simulation_pricing.PRICES[n]) for n in seq) <= 20000}
    assert set(sums) == expected_sums and len(sums) == len(expected_sums)
    assert not tails
    assert sum(len(c['seq'])==2 for c in sums.values())==sum(key.count('sum')==2 for key in expected_sums)
    assert sum(len(c['seq'])==3 for c in sums.values())==sum(key.count('sum')==3 for key in expected_sums)
    assert len(universe) == len({c['number'] for c in universe.values()}) == len(expected_sums)
    assert all(1000 <= c['odds'] <= 20000 for c in universe.values())
    assert all(c['offsets']==list(range(len(c['seq']))) for c in universe.values())
    assert all(key_for_number(c['number']) == key for key, c in universe.items())
    old = dict(historical_conditions(),**conditions())
    for key, c in sums.items():
        assert c['number']==old[key]['number'] if key in old else int(c['number'][1:])>max(int(v['number'][1:]) for v in old.values())
    assert 'sum,sum,sum:9|9|9' in universe
    for key in ('sum,sum:0|0','sum,sum:13|14','sum,sum:0|27','sum,sum:1|2','sum,tail:0|9','tail,sum:0|27','tail,tail:0|9'):
        assert key not in universe
        with pytest.raises(ValueError):CombinationSettings(key=key)


def test_all_quotes_ids_and_integer_rollovers_match_javascript():
    configs = list(universe.values())
    historical = ['sum,sum,sum:9|9|9', 'tail,tail,tail,tail:0|1|8|9', 'sum,sum:0|27', 'sum,sum:1|2']
    script = """
const fs=require('fs');require('./webapp/combination_assets/roll-rules.js');
require('./webapp/combination_assets/combination-ids.js');
require('./webapp/combination_assets/condition-analysis-core.js');
const x=JSON.parse(fs.readFileSync(0,'utf8'));
console.log(JSON.stringify({rows:x.configs.map(c=>({id:CombinationIds.get(c.key),
 quote:RollRules.catalogQuote(c.types,c.seq),
 payouts:[1,1234,20001].map(n=>RollRules.simulationProject(c.types,c.seq,n).at(-1)),
 reference:ConditionAnalysis.referencePayout(c)})),
 old:x.historical.map(k=>[CombinationIds.get(k),RollRules.catalogNumber(k)])}));
"""
    response = subprocess.run(['node', '-e', script], input=json.dumps(dict(configs=configs, historical=historical)),
        cwd=Path(__file__).parents[2], text=True, encoding='utf-8', capture_output=True, check=True)
    result = json.loads(response.stdout)
    for c, js in zip(configs, result['rows'], strict=True):
        assert js['id'] == c['number'] and js['quote']['family'] == c['family']
        assert js['quote']['odds'] == pytest.approx(c['odds'], rel=1e-12)
        for amount, projected in zip((1, 1234, 20001), js['payouts'], strict=True):
            returned = (tail_pricing.project(markets(c['key']), amount) if c['family'] == 'tail'
                        else (simulation_pricing.project(markets(c['key']), amount),) * 2)
            assert returned == (projected['returned'], projected['returnedMax'])
        assert js['reference']['minimum'] == js['payouts'][0]['returned'] / 100
    assert result['old'] == [[historical_catalog_number(k), universe[k]['number'] if k in universe else None] for k in historical]
    from webapp.zhima_catalog import conditions
    assert all(historical_catalog_number(k) == registry()[k] == conditions()[k]['number'] for k in historical[2:])




def test_api_categories_favorites_and_historical_rows_stay_intact(site):
    app, client = site
    headers = login(client)
    store = app.state.store
    old_keys = ['sum,sum:0|0', 'tail,tail,tail,tail:0|1|8|9', 'sum,sum:0|27', 'sum,sum:1|2']
    store.put(FAVORITES, old_keys)
    with store.connect() as db:
        db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(91,'W00190',0,20,'paused',0)")
        db.execute('''INSERT INTO web_task_orders(task_id,run_id,issue,slot,account_id,chat_id,
            amount,legs,settlement_rule,created_at,send_before,nonce,content,delivery)
            VALUES(91,'historical','101',0,'123','456',100,'[["a0",100]]','CA_PAN_20261106',
            '2026-11-29','2026-11-29',42,'old','UNKNOWN')''')
    store.put('task_config:91', dict(combination=dict(key=old_keys[1], amount=1,
        entry='immediate', _simulation_rule=tail_pricing.RULE)))
    store.put('web_order_recovery:123:456:101', dict(status='CANCEL_UNKNOWN', nonce=42))
    # Warm the normal read schema before comparing all database tables/rows.
    client.get('/api/combination-tasks')
    with store.connect() as db:
        before = list(db.iterdump())
    for family, count in [('sum', len(universe)), ('tail', 0), ('all', len(universe))]:
        result = client.get('/api/auto-simulation/conditions', params=dict(category=family, sort='odds')).json()
        assert result['total'] == count and len(result['items']) == min(25,count)
        assert all(c['odds'] < 20000 for c in result['items'])
        assert all(c['family'] == family for c in result['items']) if family != 'all' else True
    assert client.get('/api/combination-favorites').json()['keys'] == []
    assert client.get('/api/combination-tasks').status_code==404
    assert store.tasks()[0]['id']==91
    with store.connect() as db:
        assert list(db.iterdump()) == before
    for key in old_keys:
        assert client.post('/api/combination-tasks', json=dict(key=key), headers=headers).status_code == 404
    new = 'sum,sum:9|2'
    assert client.patch('/api/combination-favorites', json=dict(key=new, saved=True), headers=headers).status_code == 200
    assert all(k in store.get(FAVORITES) for k in old_keys + [new])
    result = client.post('/api/combination-tasks', json=dict(key=new, amount=1), headers=headers)
    assert result.status_code == 404, result.text
    assert store.tasks()[0]['state']=='paused'




@pytest.mark.parametrize('family', ['sum', 'tail', 'all'])
def test_odds_bands_use_displayed_prices_without_overlapping_boundaries(site, family):
    app, client = site
    login(client)
    candidates={k:c for k,c in universe.items() if family=='all' or c['family']==family}
    covered=set()
    bands=((1300,3000),(3500,6000),(6500,9000),(10000,14000),(15000,18000))
    for low,high in bands:
        expected={k for k,c in candidates.items() if low <= c['odds'] < high}
        actual=set()
        page=1
        while True:
            result=client.get('/api/auto-simulation/conditions', params=dict(
                category=family,odds_band=f'{low}-{high}',sort='odds',page=page)).json()
            assert result['total']==len(expected)
            assert all(low <= c['odds'] < high for c in result['items'])
            actual.update(c['key'] for c in result['items'])
            if page*25>=result['total']:break
            page+=1
        assert actual==expected
        assert not (actual & covered)
        covered.update(actual)
    assert covered=={k for k,c in candidates.items() if any(low <= c['odds'] < high for low,high in bands)}
    # Prices in the gaps remain selectable in the unfiltered catalog.
    result=client.get('/api/auto-simulation/conditions',params=dict(category=family,sort='odds',direction='asc')).json()
    assert result['total']==len(candidates)
    if candidates:assert result['items'][0]['odds']==min(c['odds'] for c in candidates.values())
