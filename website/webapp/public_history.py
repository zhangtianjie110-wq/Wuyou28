from base64 import b64encode
from hashlib import sha256
from datetime import datetime
import time
from .draw_schedule import BEIJING, draw_status


TOTALS = bytes(value // 100 + value // 10 % 10 + value % 10 for value in range(1000))


def remaining(latest, stamp):
    try:
        minutes, seconds = map(int, latest['countdown'].split(':'))
        captured = datetime.fromisoformat(stamp)
        age = time.time() - captured.timestamp()
        if not captured.tzinfo or not (0 <= seconds < 60 and 0 <= minutes <= 60 and age >= -2):
            return 0
        return max(0, int(minutes * 60 + seconds - max(0, age)))
    except (KeyError, TypeError, ValueError, AttributeError):
        return 0


def _encoded_sums(values):
    totals = bytearray()
    for value in values:
        if not isinstance(value, int) or not 0 <= value < len(TOTALS):
            raise ValueError('invalid draw in history')
        totals.append(TOTALS[value])
    return totals


def snapshot(source, after, latest, stamp, *, verify_recent=False, audit=None):
    last = min(len(source.values), len(source.times))
    if not last or len(source.values) != len(source.times) or not 0 <= after <= last:
        raise ValueError('history unavailable')
    delta = _encoded_sums(source.values[after:last])
    recent = []
    if after != last or verify_recent:
        for offset in range(last - 1, max(-1, last - 101), -1):
            value = source.values[offset]
            if not isinstance(value, int) or not 0 <= value < len(TOTALS):
                raise ValueError('invalid recent draw')
            recent.append(dict(issue=offset + 1, minutes=(source.times[offset] // 60 + 480) % 1440,
                               digits=[value // 100, value // 10 % 10, value % 10]))
    now = time.time()
    status = draw_status({'time': datetime.fromtimestamp(source.times[last-1], BEIJING).isoformat()}, timestamp=now)
    result = dict(after=after, last=last, sums=b64encode(delta).decode('ascii'),
                  recent=recent, seconds=remaining(latest, stamp))
    if audit is not None and 0 <= audit < after:
        end = min(after, audit + 65536)
        segment = _encoded_sums(source.values[audit:end])
        result['audit'] = dict(start=audit, end=end, digest=b64encode(sha256(segment).digest()).decode('ascii'))
    if status['state'] == 'maintenance':
        opens = datetime.fromisoformat(status['opensAt'])
        result.update(maintenanceUntil=opens.strftime('%H:%M'), seconds=max(1, int(opens.timestamp() - now)))
    elif status['state'] == 'resuming':
        result['seconds'] = 0
    return result
