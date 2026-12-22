"""Frozen website-only sum prices; no receiver stake or payout caps.

Keep receiver rules in app.simflight.modes unchanged for historical orders.
Amounts use integer cents, prices use integer ten-thousandths. The numeric
range guard protects exact browser/SQLite arithmetic, not a betting limit.
"""
import re
from decimal import Decimal

RULE = 'WEB_SUM_20261130_R44'
REFERENCE_HALF = ('1000.00', '333.333', '166.667', '100.000', '66.6666',
               '47.6190', '35.7142', '27.7777', '22.2222', '18.1818',
               '15.8730', '14.4927', '13.6986', '13.3333')
# The operator explicitly requested truncation for both display and settlement.
HALF_PRICES = tuple(str(int(Decimal(price))) for price in REFERENCE_HALF)
PRICES = HALF_PRICES + HALF_PRICES[::-1]
UNITS = tuple(int(Decimal(value)*10000) for value in PRICES)
MAX_EXACT_CENTS = 2**53-1


def exact(value):
    if type(value) is not int or not 0 <= value <= MAX_EXACT_CENTS:
        raise ValueError('金额超出精确计算范围，请减小起投金额')
    return value


def validate(legs):
    if not isinstance(legs, (list, tuple)) or len(legs) != 1:
        raise ValueError('网页模拟每关仅支持一个和值')
    for item, stake in legs:
        if not isinstance(item, str) or not re.fullmatch(r'(?:[0-9]|1[0-9]|2[0-7])', item):
            raise ValueError('网页模拟仅支持和值0～27')
        exact(stake)
        if stake < 100 or stake % 100:
            raise ValueError('模拟金额须为至少1元的整数')


def payout(stake, item):
    exact(stake)
    return exact((stake * UNITS[int(item)] + 5000)//10000)


def project(items, amount):
    stake = exact(amount*100)
    for i, item in enumerate(items):
        validate([(item, stake)])
        returned = payout(stake, item)
        if i < len(items)-1:
            stake = exact((returned+50)//100*100)
    return returned


def settle(legs, actual):
    validate(legs)
    # Reuse only strict draw validation; no receiver pricing/limit arithmetic.
    from app.simflight.modes import mode_events, PAN
    _, _, total = mode_events(actual, PAN)
    item, stake = legs[0]
    hit = int(item) == total
    return ('HIT', payout(stake, item)-stake) if hit else ('MISS', -stake)
