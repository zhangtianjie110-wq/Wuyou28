"""Current observation seeds and genuine history, independent of retired P&L reports."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from webapp.combination_occurrences import OccurrenceIndex
from webapp.store import WebStore

ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = ROOT / 'combination_model.json'
MODEL = json.loads(MODEL_PATH.read_text(encoding='utf-8'))




FAMILIES = {tuple(r['config']['types']):r['config'] for r in MODEL['routes']}


@pytest.mark.parametrize('family', FAMILIES)
def test_occurrence_index_matches_independent_genuine_history_replay(tmp_path, monkeypatch, family):
    # Each supported family replays a real contiguous segment independently.
    # Full-prefix validation and full-history seed replay have separate checks.
    source = (ROOT/'combination_assets/history.js').read_text(encoding='utf-8')
    rows = json.loads(source.split(';window.HISTORY=',1)[1].rstrip(';\r\n '))[-10000:]
    config = FAMILIES[family]
    expected = []; leg = 0; start = None; previous = None
    for row in rows[1:]:
        a,b,c = map(int,row[2].split('+')); total = a+b+c
        values = dict(p0=str(a),p1=str(b),p2=str(c),sum=str(total),triple=f'{a}{b}{c}',
                      shape=('大' if total>=14 else '小')+('单' if total%2 else '双'),
                      pattern='豹子' if a==b==c else '对子' if len({a,b,c})==2 else
                              '顺子' if max(a,b,c)-min(a,b,c)==2 else '')
        if values[config['types'][leg]] != str(config['seq'][leg]):
            leg=0;start=None;continue
        if leg==0:start=row[0]
        leg+=1
        if leg==len(config['types']):
            expected.append((start,row[0],row[0]-previous if previous is not None else None))
            previous=row[0];leg=0
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB',str(tmp_path/'absent.sqlite3'))
    store=WebStore(tmp_path/'data')
    runtime=SimpleNamespace(store=store,conditions=lambda:{'conditions':[config]},
        _history_seed=lambda:rows,history=lambda after=None:dict(previous=rows[0],rows=rows[1:],last=rows[-1][0]))
    index=OccurrenceIndex(runtime)
    try:
        index.build(config)
        result=index.result(config,0)
        actual=[(hit['start'][0],hit['end'][0],hit['gap']) for hit in result['hits']]
        assert actual==expected
        assert result['total']==len(expected)
        if expected:assert result['current']==rows[-1][0]-expected[-1][1]
    finally:
        index.executor.shutdown(wait=True)
