"""Screenshot prices, uncapped local execution, and frozen historical rules."""
import asyncio
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import subprocess

import pytest

from app.simflight.modes import PAN, odds_for
from webapp import simulation_pricing as pricing
from webapp.tests.legacy_task_fixture import CombinationSettings, markets, save_task
from webapp.condition_universe import active_configurations
from webapp.tests.test_web_simulation import draw


EXPECTED = ('1000.00','333.333','166.667','100.000','66.6666','47.6190','35.7142',
            '27.7777','22.2222','18.1818','15.8730','14.4927','13.6986','13.3333')


def test_screenshot_prices_and_cent_rounding_match_browser_for_all_sums():
    root=Path(__file__).absolute().parents[2]
    script="""require('./webapp/combination_assets/roll-rules.js');
const R=RollRules;console.log(JSON.stringify(Array.from({length:28},(_,n)=>{
const p=R.simulationSpec('sum',String(n));return {units:p.rates[0],
returns:[100,123400,2000100,10000000000].map(s=>R.simulationPay(s,p.rates[0]))};})));"""
    browser=json.loads(subprocess.run(['node','-e',script],cwd=root,text=True,capture_output=True,check=True).stdout)
    for n,reference in enumerate(EXPECTED+EXPECTED[::-1]):
        price=str(int(Decimal(reference)))
        assert Decimal(pricing.PRICES[n])==Decimal(price)
        assert browser[n]['units']==int(Decimal(price)*10000)
        for i,stake in enumerate((100,123400,2000100,10000000000)):
            expected=int((Decimal(stake)*Decimal(price)).quantize(Decimal(1),rounding=ROUND_HALF_UP))
            assert pricing.payout(stake,str(n))==browser[n]['returns'][i]==expected
    assert odds_for(PAN)['1']=='316' and odds_for(PAN)['9']=='18'


def test_all_current_sum_quotes_and_returns_match_browser():
    root=Path(__file__).absolute().parents[2]
    script="""require('./webapp/combination_assets/roll-rules.js');
require('./webapp/combination_assets/condition-analysis-core.js');
let input='';process.stdin.on('data',s=>input+=s);process.stdin.on('end',()=>console.log(JSON.stringify(
JSON.parse(input).map(c=>({number:RollRules.catalogNumber(c.key),quote:RollRules.catalogQuote(c.types,c.seq).odds,
payout:ConditionAnalysis.referencePayout(c).minimum})))));"""
    configs=[c for c in active_configurations().values() if c['family']=='sum']
    result=json.loads(subprocess.run(['node','-e',script],cwd=root,input=json.dumps(configs),text=True,capture_output=True,check=True).stdout)
    assert len(result)==len(configs)
    for c,actual in zip(configs,result,strict=True):
        assert actual['number']==c['number']
        assert actual['quote']==pytest.approx(c['odds'],rel=1e-12)
        assert actual['payout']==pricing.project(markets(c['key']),1)/100






def test_invalid_values_and_unsafe_arithmetic_are_rejected():
    for item,stake in (('28',100),('01',100),('a1',100),('1',150),('1',0),('1',float('inf'))):
        with pytest.raises(ValueError):pricing.validate([(item,stake)])
    with pytest.raises(ValueError,match='精确计算'):
        CombinationSettings(key='sum,sum:0|11',amount=10**16)
