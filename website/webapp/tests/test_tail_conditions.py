"""Tail catalog, cent allocations, browser parity and actual local progression."""
import asyncio
from fractions import Fraction
import json
from pathlib import Path
import subprocess

import pytest

from webapp import tail_pricing as pricing
from webapp.tests.legacy_task_fixture import CombinationSettings, markets, save_task, settings_data
from webapp.combination_occurrences import matching_numbers
from webapp.condition_universe import universe, key_for_number, historical_catalog_number
from webapp.simulation_pricing import PRICES
from webapp.tests.test_web_simulation import draw
from webapp.store import WebStore
from webapp.tests.test_website import site, login

KEY='tail,sum:0|27'






def test_complete_ordered_space_stable_numbers_and_real_hit_sets():
    from webapp.tail_catalog import conditions
    tails=list(conditions().values())
    assert not any(c['family']=='tail' for c in universe.values())
    assert len(tails)==200 and len({c['key'] for c in tails})==200
    assert {c['number'] for c in tails}=={f'W{n:05d}' for n in range(10001,10201)}
    assert key_for_number('W00001') is None
    assert historical_catalog_number('tail,tail,tail,tail:0|0|0|0')=='W00001'
    assert key_for_number('W10000') is None
    assert historical_catalog_number('tail,tail,tail,tail:9|9|9|9')=='W10000'
    assert all(0<c['odds']<20000 for c in tails)
    for value in map(str,range(10)):
        hits=matching_numbers(('tail',),(value,))[0]
        assert len(hits)==100
        assert all(sum(map(int,n.split('+')))%10==int(value) for n in hits)
    for c in tails:
        assert sorted(c['types'])==['sum','tail'] and c['offsets']==[0,1]
        assert int(PRICES[int(c['seq'][c['types'].index('sum')])])>=50


def test_allocation_settlement_and_javascript_use_identical_integer_cents():
    amounts=(100,200,1000,123400,2000100,10**10)
    fixtures=[dict(value=str(v),stake=s) for v in range(10) for s in amounts]
    from webapp.tail_catalog import conditions
    configs=list(conditions().values())
    script="""require('./webapp/combination_assets/roll-rules.js');
let input='';process.stdin.on('data',s=>input+=s);process.stdin.on('end',()=>{const x=JSON.parse(input);
console.log(JSON.stringify({alloc:x.fixtures.map(x=>RollRules.tailAllocate(x.value,x.stake)),
quotes:x.configs.map(c=>({number:RollRules.historicalCatalogNumber(c.key),odds:RollRules.simulationProject(c.types,c.seq,1).at(-1).returned/100})),
project:x.samples.map(c=>RollRules.simulationProject(c.types,c.seq,1).at(-1))}));});"""
    samples=configs[::19]+[configs[-1]]
    result=json.loads(subprocess.run(['node','-e',script],cwd=Path(__file__).absolute().parents[2],
        input=json.dumps(dict(fixtures=fixtures,configs=configs,samples=samples)),
        text=True,encoding='utf-8',capture_output=True,check=True).stdout)
    for fixture,js in zip(fixtures,result['alloc'],strict=True):
        value,stake=fixture.values();legs=pricing.allocate(value,stake)
        assert [list(v) for v in legs]==js
        assert sum(s for _,s in legs)==stake and all(s>0 for _,s in legs)
        for number,part in legs:
            quota=stake*pricing.weights(value)[pricing.selections(value).index(number)]
            assert abs(part-quota)<1
            n=int(number);a=min(n,9);b=min(n-a,9);c=n-a-b
            assert pricing.settle(legs,{'display':f'{a}+{b}+{c}={n}'})==('HIT',part*int(PRICES[n])-stake)
        miss=(int(value)+1)%10
        assert pricing.settle(legs,{'display':f'0+0+{miss}={miss}'})==('MISS',-stake)
    for c,js in zip(configs,result['quotes'],strict=True):
        assert js['number']==c['number'] and js['odds']==pricing.project(markets(c['key']),1)[0]/100
    for c,js in zip(samples,result['project'],strict=True):
        assert pricing.project(markets(c['key']),1)==(js['returned'],js['returnedMax'])






def test_tail_filter_favorites_settings_and_invalid_routes(site):
    app,client=site;headers=login(client)
    page=client.get('/api/auto-simulation/conditions',params=dict(category='tail',sort='odds')).json()
    assert page['total']==0 and page['items']==[]
    assert client.patch('/api/combination-favorites',json=dict(key=KEY,saved=True),headers=headers).status_code==400
    assert client.post('/api/combination-tasks',json=dict(key=KEY),headers=headers).status_code==404
    assert client.get('/api/auto-simulation/conditions?category=all&filter=favorites').json()['total']==0
    with pytest.raises(ValueError):settings_data(dict(key=KEY))
    for key in ('tail:0','tail,tail:0|1','tail,tail,tail:0|1|2','tail,tail,tail,tail:0|1|2|10','tail,sum,tail,tail:0|1|2|3'):
        with pytest.raises(ValueError):CombinationSettings(key=key)
    for legs in ([('0',100)],[('0',1),('10',64),('20',34)],[('0',0),('10',64),('20',36)]):
        with pytest.raises(ValueError):pricing.validate(legs)
