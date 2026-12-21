"""Export genuine draw times after checking every row against the sealed triples.

Run from website: python -m webapp.tests.build_next_draw_times --database ../data/yu28_history_full.sqlite3
Both input sources are read-only; this only creates timestamp artifacts.
"""
from array import array
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from webapp.draw_archive import archive
from webapp.history_fallback import PublicHistoryClient


def build(database, target):
    index = json.loads((target / 'index.json').read_bytes())
    values = archive(target / 'triples.bin', index['historyHash'], index['last'])
    recovery, recovery_hash = PublicHistoryClient().snapshot()
    zone = timezone(timedelta(hours=8))
    times = array('I')

    def append(issue, stamp, number, total):
        assert issue == len(times) + 1, f'Missing issue {len(times) + 1}'
        digits = [int(n) for n in number.split('+')]
        assert len(digits) == 3 and all(0 <= n <= 9 for n in digits)
        assert digits[0] * 100 + digits[1] * 10 + digits[2] == values[issue - 1], f'Number mismatch {issue}'
        assert sum(digits) == total, f'Sum mismatch {issue}'
        value = datetime.fromisoformat(stamp).replace(tzinfo=zone)
        assert value.strftime('%Y-%m-%d %H:%M:%S') == stamp
        epoch = int(value.timestamp())
        # Preserve recorded clock corrections instead of inventing timestamps
        # from issue spacing. Successors are defined by issue, not clock order.
        times.append(epoch)

    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for row in db.execute('SELECT issue,draw_time,number,total FROM draws WHERE issue<=? ORDER BY issue', (index['last'],)):
            append(*row)
    database_last = len(times)
    for issue in range(database_last + 1, index['last'] + 1):
        row = recovery[str(issue)]
        append(issue, row['time'], row['number'].split('=')[0], sum(map(int, row['number'].split('=')[0].split('+'))))
    assert len(times) == len(values)
    if sys.byteorder != 'little':
        times.byteswap()
    raw = times.tobytes()
    metadata = dict(first=1, last=index['last'], total=len(values), historyHash=index['historyHash'],
                    sha256=sha256(raw).hexdigest(), timezone='Asia/Shanghai',
                    source='original draw_time plus verified public history snapshot',
                    databaseLast=database_last, recoverySha256=recovery_hash)
    (target / 'times.bin').write_bytes(raw)
    (target / 'times-index.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(metadata, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True, type=Path)
    args = parser.parse_args()
    build(args.database, Path(__file__).resolve().parents[1] / 'simulation-history-v1')
