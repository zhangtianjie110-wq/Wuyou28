"""Frozen sample exclusions affect selection, never saved identifiers or rows."""
import json
import subprocess
from pathlib import Path

import pytest

from webapp.condition_universe import all_configurations, configurations, universe
from webapp.condition_catalog import ConditionCatalog
from webapp.tests.legacy_task_fixture import registry
from .test_website import site, login


def test_js_membership_and_saved_task_decoding_match_every_python_key():
    cases=[dict(key=k,number=registry()[k],active=k in universe) for k,c in all_configurations().items()]
    script="""
const fs=require('fs'),vm=require('vm');const c={window:{},BigInt};vm.createContext(c);
for(const file of ['webapp/combination_assets/roll-rules.js','webapp/combination_assets/combination-ids.js'])vm.runInContext(fs.readFileSync(file,'utf8'),c);
c.window.RollRules=c.RollRules;c.window.CombinationIds=c.CombinationIds;
const cases=JSON.parse(fs.readFileSync(0,'utf8'));
console.log(JSON.stringify(cases.map(row=>{
 const [types,seq]=row.key.split(':').map(part=>part.split(part.includes('|')?'|':','));
 const q=c.RollRules.catalogQuote(types,seq);
 return [c.CombinationIds.get(row.key),c.RollRules.catalogNumber(row.key),q.eligible];
})));
"""
    process=subprocess.run(['node','-e',script],input=json.dumps(cases),text=True,capture_output=True,check=True,cwd=Path(__file__).parents[2])
    for case,(saved,active,eligible) in zip(cases,json.loads(process.stdout),strict=True):
        assert saved==case['number']
        assert active==(case['number'] if case['active'] else None)
        assert eligible==case['active']


def test_retired_ids_cannot_be_selected_searched_or_favorited(site):
    engine=site[0].state.auto_simulation
    removed=[c for k,c in all_configurations().items() if k not in universe]
    assert removed
    for c in removed[:5]:
        assert all(row['key']!=c['key'] for row in engine.conditions(search=c['number'])['items'])
        assert all(row['key']!=c['key'] for row in engine.conditions(search=c['key'])['items'])
        assert engine.conditions(filter='favorites',favorites=[c['key']])['total']==0
        with pytest.raises(ValueError):engine.condition(c['key'])


def test_retired_saved_task_reads_leave_database_unchanged(site):
    app,client=site;login(client)
    store=app.state.store
    # Preserve a route too long for the legacy quote path, including its ID.
    c=all_configurations()['pattern,pattern,pattern,pattern,pattern,pattern,pattern:对子|对子|对子|对子|对子|对子|对子']
    assert c['key'] not in universe
    with store.connect() as db:
        db.execute("INSERT INTO tasks(id,name,min_rate,window,state,created) VALUES(91,?,0,20,'paused',0)",(c['number'],))
    store.put('task_config:91',dict(combination=dict(key=c['key'],amount=1,entry='condition',signal_plan='completed-w100-m2')))
    # Initialize the normal progress schema before comparing the read path.
    client.get('/api/combination-tasks')
    with store.connect() as db:before=list(db.iterdump())
    result=client.get('/api/combination-tasks')
    assert result.status_code==404
    assert client.get('/api/auto-simulation/condition',params=dict(key=c['key'])).status_code==400
    with store.connect() as db:assert list(db.iterdump())==before
