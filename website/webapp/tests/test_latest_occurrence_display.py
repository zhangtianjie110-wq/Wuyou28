"""A completed long wait stays in every family's history after the wait resets."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from webapp.combination_occurrences import OccurrenceIndex
from webapp.combination_runtime import features
from webapp.store import WebStore


MODEL = json.loads((Path(__file__).parents[1]/'combination_model.json').read_text(encoding='utf-8'))
FAMILIES = {tuple(r['config']['types']): r['config'] for r in MODEL['routes']}
NUMBERS = [[0, '', f'{a}+{b}+{c}', a+b+c] for a in range(10) for b in range(10) for c in range(10)]
VALUES = [(row, features(row)) for row in NUMBERS]


@pytest.mark.parametrize('family', FAMILIES)
def test_3474th_completion_is_kept_across_limits_batches_and_restart(tmp_path, monkeypatch, family):
    config = FAMILIES[family]
    legs = [next(row for row, values in VALUES if values[t] == str(v))
            for t, v in zip(config['types'], config['seq'])]
    filler = next(row for row, values in VALUES if values[family[0]] != str(config['seq'][0]))
    origin = datetime(2026, 1, 1)
    def make_row(i, template):
        return [i, (origin+timedelta(minutes=i)).isoformat(' '), *template[2:]]
    raw = [filler]+legs*3473+[filler]*(3596-len(legs))+legs+[filler]*166
    data = [make_row(i, row) for i, row in enumerate(raw, 1)]
    completion = data[-167][0]
    monkeypatch.setenv('WUYOU28_FULL_HISTORY_DB', str(tmp_path/'absent.sqlite3'))
    store = WebStore(tmp_path/'data')
    runtime = SimpleNamespace(store=store, conditions=lambda: {'conditions':[config]},
        _history_seed=lambda: data, history=lambda after=None: dict(previous=data[0],rows=data[1:],last=data[-1][0]))
    index = OccurrenceIndex(runtime)
    try:
        completed_data = data[:]
        data[:] = completed_data[:completion-1]
        index.build(config)
        waiting = index.result(config, 100)
        assert waiting['total'] == 3473 and waiting['current'] == 3595
        assert waiting['hits'][-1]['index'] == 3473
        data.extend(completed_data[completion-1:])
        index.build(config)
        for limit in (100, 200, 500, 1000, 0):
            result = index.result(config, limit)
            assert result['total'] == 3474
            assert result['current'] == 166
            assert result['lastHit'][0] == completion
            assert result['hits'][-1]['gap'] == 3596
            assert result['hits'][-1]['end'][0] == completion
            assert result['hits'][-1]['index'] == 3474
            assert len(result['hits']) == min(limit or 3474, 3474)
    finally:
        index.executor.shutdown(wait=True)
    # A rolling source cache and a process restart must not discard the long
    # completed gap or renumber the historical successes.
    tail = deepcopy(data[-167:])
    runtime._history_seed = lambda: tail
    runtime.history = lambda after=None: dict(previous=tail[0],rows=tail[1:],last=tail[-1][0])
    restarted = OccurrenceIndex(runtime)
    try:
        restarted.build(config)
        result = restarted.result(config, 100)
        assert result['total'] == 3474 and result['current'] == 166
        assert result['hits'][-1]['gap'] == 3596
        assert result['hits'][-1]['end'][0] == completion
    finally:
        restarted.executor.shutdown(wait=True)
