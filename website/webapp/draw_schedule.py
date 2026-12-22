"""Expected Keno pauses, distinct from transport, worker and receipt failures.

PlayNow: 04:00–04:30 PCT. BC now keeps UTC−7 year round, hence
19:00–19:30 Beijing. Ten minutes after opening is a bounded recovery grace,
not a promise about the next draw. See maintenance/canada-maintenance-verified-20261112.
"""
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))


def draw_at(latest):
    try:
        raw = latest.get('time') if isinstance(latest, dict) else latest[1]
        value = datetime.fromisoformat(raw)
        return value.replace(tzinfo=BEIJING) if value.tzinfo is None else value.astimezone(BEIJING)
    except (ValueError, TypeError, KeyError, IndexError):
        return None


def draw_status(latest, *, timestamp=None):
    current = datetime.fromtimestamp(timestamp, BEIJING) if timestamp is not None else datetime.now(BEIJING)
    start = current.replace(hour=19, minute=0, second=0, microsecond=0)
    opens, until = start + timedelta(minutes=30), start + timedelta(minutes=40)
    last = draw_at(latest)
    # Only today's recent pre-maintenance draw qualifies. Missing/old/future
    # data or a new draw after opening must never be hidden by the schedule.
    expected = bool(last and start-timedelta(minutes=10) <= last < start and start <= current < until)
    # The 90s execution signal limit is intentionally stricter than a normal
    # 210s draw cycle. Waiting within that cycle is not a source failure.
    cycle_waiting = bool(last and not expected and 90 < (current-last).total_seconds() <= 270)
    state = ('maintenance' if current < opens else 'resuming') if expected else 'normal'
    return dict(expected=expected, state=state,
                cycleWaiting=cycle_waiting,
                message={'maintenance':'维护中', 'resuming':'等待开奖'}.get(state, '等待开奖' if cycle_waiting else ''),
                startsAt=start.isoformat(), opensAt=opens.isoformat(), until=until.isoformat(),
                lastAt=last.isoformat() if last else None)


def settlement_wait(order, latest, *, timestamp=None):
    """Exempt only an accepted order for the draw spanning this daily pause.

    Receipt acceptance uncertainty is never exempt. After the result arrives,
    allow the usual ten minutes for its settlement receipt, from draw time.
    """
    if order.get('acceptance') != 'ACCEPTED' or order.get('pnl') is not None:
        return False
    status = draw_status(latest, timestamp=timestamp)
    try:
        issue = int(latest['nbr'])
        target = int(order['issue'])
        created = datetime.fromisoformat(order['created_at'])
        created = created.replace(tzinfo=BEIJING) if created.tzinfo is None else created.astimezone(BEIJING)
        start = datetime.fromisoformat(status['startsAt'])
        if not start-timedelta(minutes=10) <= created < start:
            return False
        if status['expected'] and target == issue+1:
            return True
        last = draw_at(latest)
        current = datetime.fromtimestamp(timestamp, BEIJING) if timestamp is not None else datetime.now(BEIJING)
        return bool(last and target == issue and start+timedelta(minutes=30) <= last < start+timedelta(minutes=40)
                    and last <= current < last+timedelta(minutes=10))
    except (TypeError, ValueError, KeyError):
        return False
