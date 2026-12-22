"""Read-only draw-history summaries for the sealed archive."""
from array import array
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from itertools import islice
from operator import sub
import json
from pathlib import Path
import threading
import sqlite3
import time
from contextlib import closing
from copy import copy
import sys

from .draw_archive import archive

ARTIFACTS = Path(__file__).with_name('simulation-history-v1')
_lock = threading.Lock()
_store_histories = {}


class NextDrawHistory:
    def __init__(self, source):
        self.index = json.loads((source / 'index.json').read_bytes())
        if self.index['first'] != 1:
            raise ValueError('下一期历史归档起点无效')
        self.values = archive(source / 'triples.bin', self.index['historyHash'], self.index['last'])
        clock_index = json.loads((source / 'times-index.json').read_bytes())
        raw_times = (source / 'times.bin').read_bytes()
        if (clock_index['historyHash'] != self.index['historyHash'] or
                clock_index['first'] != 1 or clock_index['last'] != self.index['last'] or
                len(raw_times) != len(self.values) * 4 or sha256(raw_times).hexdigest() != clock_index['sha256']):
            raise ValueError('下一期历史时间校验失败')
        self.times = array('I')
        self.times.frombytes(raw_times)
        if sys.byteorder != 'little':
            self.times.byteswap()
        self.positions = {family: [array('I') for _ in range(size)]
                          for family, size in (('sum', 28), ('tail', 10))}
        self._interval_maxima = None
        totals = [n // 100 + n // 10 % 10 + n % 10 for n in range(1000)]
        for offset, value in enumerate(self.values):
            total = totals[value]
            self.positions['sum'][total].append(offset)
            self.positions['tail'][total % 10].append(offset)

    def refresh(self, store):
        """Append validated genuine draws, leaving both input databases unchanged."""
        if time.monotonic()-getattr(self, '_checked', 0)<10:
            return
        last=len(self.values)
        rows={}
        source=store.full_history_path
        if source and source.is_file():
            with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                rows.update((r[0],r) for r in db.execute(
                    'SELECT issue,draw_time,number,total FROM draws WHERE issue>=? ORDER BY issue',(last,)))
        with closing(sqlite3.connect(store.path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            for issue,stamp,number,total in db.execute(
                    'SELECT CAST(nbr AS INTEGER),time,number,result FROM draws WHERE CAST(nbr AS INTEGER)>=? ORDER BY CAST(nbr AS INTEGER)',(last,)):
                row=(issue,stamp,number.split('=')[0].replace(' ',''),total)
                if issue in rows and rows[issue][2:]!=row[2:]:
                    raise ValueError('真实归档与网站开奖不一致')
                rows[issue]=row
        additions=[]
        from .combination_runtime import normalized
        for issue,row in sorted(rows.items()):
            normalized_row=normalized(list(row))
            digits=list(map(int,normalized_row[2].split('+')))
            value=digits[0]*100+digits[1]*10+digits[2]
            if issue<=last:
                if self.values[issue-1]!=value:
                    raise ValueError('真实开奖与下一期归档不一致')
                continue
            if issue!=last+len(additions)+1:
                raise ValueError('下一期真实历史存在缺期')
            stamp=int(datetime.fromisoformat(normalized_row[1]).replace(tzinfo=timezone(timedelta(hours=8))).timestamp())
            additions.append((value,stamp,sum(digits)))
        for value,stamp,total in additions:
            offset=len(self.values)
            self.values.append(value)
            self.times.append(stamp)
            for family,number in (('sum',total),('tail',total%10)):
                positions=self.positions[family][number]
                if self._interval_maxima is not None and positions:
                    previous=self._interval_maxima[family][number]
                    self._interval_maxima[family][number]=max(previous or 0,offset-positions[-1])
                positions.append(offset)
        self.index=dict(self.index,last=len(self.values))
        self._checked=time.monotonic()
        if additions:self._summary=None

    def summary(self):
        if getattr(self,'_summary',None) is not None:return self._summary
        if self._interval_maxima is None:
            self._interval_maxima={family:[max(map(sub,islice(p,1,None),p),default=None)
                                           for p in groups] for family,groups in self.positions.items()}
        dimensions={}
        for family,groups in self.positions.items():
            dimensions[family]=[]
            for number,positions in enumerate(groups):
                count=len(positions)
                dimensions[family].append(dict(number=number,count=count,
                    current=len(self.values)-positions[-1]-1 if count else len(self.values),
                    averageInterval=round((positions[-1]-positions[0])/(count-1),2) if count>1 else None,
                    maxInterval=self._interval_maxima[family][number]))
        self._summary=dict(first=1,last=len(self.values),total=len(self.values),
            latest=self.draw(len(self.values)-1),source='完整真实历史及网站开奖',dimensions=dimensions)
        return self._summary

    def draw(self, offset):
        if offset >= len(self.values):
            return None
        value = self.values[offset]
        digits = [value // 100, value // 10 % 10, value % 10]
        total = sum(digits)
        stamp = datetime.fromtimestamp(self.times[offset], timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
        return dict(issue=offset + 1, time=stamp, digits=digits, sum=total, tail=total % 10)

@lru_cache(maxsize=1)
def _load():
    return NextDrawHistory(ARTIFACTS)


def history(store=None):
    # functools' cache alone can build the full index twice on concurrent misses.
    with _lock:
        if store is None:return _load()
        key=str(store.path.resolve())
        if key not in _store_histories:
            if len(_store_histories)>=4:_store_histories.pop(next(iter(_store_histories)))
            base=_load()
            # Prime archive-wide maxima once; each account copy then only scans
            # its own appended draws instead of replaying the shared archive.
            base.summary()
            value=copy(base)
            value.values=array('H',base.values)
            value.times=array('I',base.times)
            value.positions={family:[array('I',p) for p in groups] for family,groups in base.positions.items()}
            value._interval_maxima=({family:list(maxima) for family,maxima in base._interval_maxima.items()}
                                    if base._interval_maxima is not None else None)
            value._summary=None
            _store_histories[key]=value
        result=_store_histories[key]
        result.refresh(store)
        return result
