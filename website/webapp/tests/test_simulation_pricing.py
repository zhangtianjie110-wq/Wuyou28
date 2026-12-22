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


def test_screenshot_prices_and_cent_rounding_for_all_sums():
    for n,reference in enumerate(EXPECTED+EXPECTED[::-1]):
        price=str(int(Decimal(reference)))
        assert Decimal(pricing.PRICES[n])==Decimal(price)
        for stake in (100,123400,2000100,10000000000):
            expected=int((Decimal(stake)*Decimal(price)).quantize(Decimal(1),rounding=ROUND_HALF_UP))
            assert pricing.payout(stake,str(n))==expected
    assert odds_for(PAN)['1']=='316' and odds_for(PAN)['9']=='18'


def test_invalid_values_and_unsafe_arithmetic_are_rejected():
    for item,stake in (('28',100),('01',100),('a1',100),('1',150),('1',0),('1',float('inf'))):
        with pytest.raises(ValueError):pricing.validate([(item,stake)])
    with pytest.raises(ValueError,match='精确计算'):
        CombinationSettings(key='sum,sum:0|11',amount=10**16)
