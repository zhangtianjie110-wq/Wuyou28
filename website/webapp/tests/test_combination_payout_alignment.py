"""Backtest reference returns must match the execution receiver's frozen PAN rules."""
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import subprocess

from app.simflight.modes import PAN, odds_for, validate_legs, PAYOUT_LIMIT
from webapp.tests.legacy_task_fixture import markets


def test_every_backtest_quote_matches_receiver_paths():
    root=Path(__file__).resolve().parents[2]
    configs=[r['config'] for r in json.loads((root/'webapp/combination_model.json').read_text(encoding='utf-8'))['routes']]
    script="""require('./webapp/combination_assets/roll-rules.js');
require('./webapp/combination_assets/condition-analysis-core.js');
let text='';process.stdin.on('data',s=>text+=s);process.stdin.on('end',()=>{
console.log(JSON.stringify(JSON.parse(text).map(c=>ConditionAnalysis.referencePayout(c))));});"""
    actual=json.loads(subprocess.run(['node','-e',script],cwd=root,input=json.dumps(configs),
                                    text=True,capture_output=True,check=True).stdout)
    prices=odds_for(PAN)
    for config,quote in zip(configs,actual,strict=True):
        from webapp.condition_universe import active_configurations
        from webapp.simulation_pricing import project
        if config["key"] in active_configurations():
            amount=project(markets(config["key"]),1)/100
            assert quote==dict(minimum=amount,maximum=amount)
            continue
        stakes={100};returns=set()
        for item in markets(config['key']):
            returns=set()
            for stake in stakes:
                validate_legs([(item,stake)])
                rates=('3.3','6.6','15') if item.startswith('三军') else ('1.97','1.99') if item in ('大','小','单','双') else (prices[item],)
                for rate in rates:
                    amount=int((Decimal(stake)*Decimal(rate)).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
                    assert amount<=PAYOUT_LIMIT
                    returns.add(amount)
            stakes={(amount+50)//100*100 for amount in returns}
        assert quote==dict(minimum=min(returns)/100,maximum=max(returns)/100),config['key']
