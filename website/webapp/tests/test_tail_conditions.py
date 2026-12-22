"""Tail catalog, cent allocations, browser parity and actual local progression."""
import asyncio
from fractions import Fraction
import json
from pathlib import Path
import subprocess

import pytest

from webapp import tail_pricing as pricing
from webapp.tests.legacy_task_fixture import CombinationSettings, markets, save_task, settings_data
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
    for c in tails:
        assert sorted(c['types'])==['sum','tail'] and c['offsets']==[0,1]
        assert int(PRICES[int(c['seq'][c['types'].index('sum')])])>=50
