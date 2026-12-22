"""Recognize a restarted condition in settled local draws, without changing wagers."""
import re

STOP_REASON = '条件重新出现并完整开出，模拟已自动停止'


def advance(config, order, leg, prefixes):
    """Only a first-leg repeat during a continuation starts this observer.

    Prefixes are reconstructed from the current run's ledger on every read;
    no restart state, historical order mutation or separate settlement exists.
    Every leg must have an actual, consecutive, settled simulation draw.
    """
    if order.get('delivery') != 'LOCAL' or order.get('pnl') is None:
        return (), False
    actual = re.fullmatch(r'([0-9])\+([0-9])\+([0-9])=([0-9]{1,2})', ''.join((order.get('actual') or '').split()))
    if not actual or sum(map(int, actual.groups()[:3])) != int(actual[4]):
        return (), False
    types, values = config['key'].split(':')
    types, values = types.split(','), values.split('|')
    # These are the two active local market families. Legacy real wagers and
    # historical retired strategies do not acquire a new interpretation.
    if len(types) < 2 or any(kind not in ('sum', 'tail') for kind in types):
        return (), False
    total = int(actual[4]); issue = int(order['issue'])
    matches = lambda index: str(total if types[index] == 'sum' else total % 10) == values[index]
    following = []
    for index, previous in prefixes:
        if issue == previous + 1 and matches(index):
            if index + 1 == len(types):
                return (), True
            following.append((index + 1, issue))
    if (leg > 0 or prefixes) and matches(0):
        following.append((1, issue))
    return tuple(following), False
