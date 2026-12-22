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
