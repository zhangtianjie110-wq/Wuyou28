from base64 import b64encode
from hashlib import sha256
from datetime import datetime
import threading
import time
import weakref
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


class _SumsCache:
    """Encoded sums for one history object, extended as new draws arrive.

    The history only ever appends (a changed past draw raises instead), so the
    encoded bytes are built once and then grown by the few new issues. Without
    this every anonymous full download re-encoded 3.5 million draws.
    """

    def __init__(self):
        self.sums = bytearray()
        self.full = None  # (last, base64 of every sum)
        self.lock = threading.Lock()

    def through(self, source, last):
        with self.lock:
            known = min(len(self.sums), last)
            if len(self.sums) > last or (known and self.sums[known-1] != _encoded_sums(source.values[known-1:known])[0]):
                # A shorter or rewritten history replaced the cached one: rebuild.
                self.sums, self.full = bytearray(), None
            if len(self.sums) < last:
                self.sums += _encoded_sums(source.values[len(self.sums):last])
            return self.sums

    def encoded(self, source, after, last):
        sums = self.through(source, last)
        if after:
            return b64encode(sums[after:last]).decode('ascii')
        with self.lock:
            if self.full is None or self.full[0] != last:
                self.full = (last, b64encode(sums[:last]).decode('ascii'))
            return self.full[1]


_caches = weakref.WeakKeyDictionary()
_caches_lock = threading.Lock()


def _cache(source):
    with _caches_lock:
        try:
            cache = _caches.get(source)
            if cache is None:
                cache = _caches[source] = _SumsCache()
        except TypeError:  # objects without weak references are not cached
            cache = _SumsCache()
        return cache


def snapshot(source, after, latest, stamp, *, verify_recent=False, audit=None):
    last = min(len(source.values), len(source.times))
    if not last or len(source.values) != len(source.times) or not 0 <= after <= last:
        raise ValueError('history unavailable')
    cache = _cache(source)
    sums = cache.encoded(source, after, last)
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
    result = dict(after=after, last=last, sums=sums,
                  recent=recent, seconds=remaining(latest, stamp))
    if audit is not None and 0 <= audit < after:
        end = min(after, audit + 65536)
        segment = bytes(cache.through(source, last)[audit:end])
        result['audit'] = dict(start=audit, end=end, digest=b64encode(sha256(segment).digest()).decode('ascii'))
    if status['state'] == 'maintenance':
        opens = datetime.fromisoformat(status['opensAt'])
        result.update(maintenanceUntil=opens.strftime('%H:%M'), seconds=max(1, int(opens.timestamp() - now)))
    elif status['state'] == 'resuming':
        result['seconds'] = 0
    return result
