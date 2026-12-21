"""Read-only real draw sources for the isolated local website preview."""
from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time

from webapp.combination_runtime import normalized


def read(path, sql, params=()):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        return db.execute(sql,params).fetchall()


class RealHistorySource:
    def __init__(self, archive, cache=None, limit=100001):
        self.archive = Path(archive).resolve()
        self.cache = Path(cache).resolve() if cache else None
        self.lock = threading.Lock()
        self.checked = 0
        self.first,self.archive_last,self.archive_count = read(
            self.archive,'SELECT min(issue),max(issue),count(*) FROM draws')[0]
        if not self.archive_count or self.archive_last-self.first+1 != self.archive_count:
            raise ValueError('真实历史归档存在缺期，请先补齐')
        self.rows = [normalized(list(r)) for r in reversed(read(self.archive,
            'SELECT issue,draw_time,number,total FROM draws ORDER BY issue DESC LIMIT ?', (limit,)))]
        self.limit = limit
        self.merge(self.recent())

    def recent(self):
        if not self.cache or not self.cache.is_file():
            return []
        values = read(self.cache,'SELECT CAST(nbr AS INTEGER),time,number,result FROM draws '
                      'ORDER BY length(nbr) DESC,nbr DESC LIMIT 50000')
        return [normalized([i,t,n.split('=')[0],v]) for i,t,n,v in reversed(values)]

    def merge(self, recent):
        known = {r[0]:r for r in self.rows}
        for row in recent:
            if row[0] < self.rows[0][0]:
                continue
            existing = known.get(row[0])
            if existing and existing[2:] != row[2:]:
                raise ValueError('真实归档和网站开奖不一致，第 '+str(row[0])+' 期')
            # Preserve original historical timestamps on overlap.
            if existing is None:
                known[row[0]] = row
        merged = sorted(known.values(),key=lambda r:r[0])[-self.limit:]
        if any(b[0] != a[0]+1 for a,b in zip(merged,merged[1:])):
            raise ValueError('真实归档与网站最新开奖之间缺期，无法接入')
        self.rows[:] = merged

    def sync(self, store, runtime, draws):
        with self.lock:
            if time.monotonic()-self.checked < 10:
                return False
            self.merge(self.recent())
            tail = self.rows[-50000:]
            draws[:] = [dict(nbr=str(r[0]),time=r[1],number=r[2]+'='+str(r[3]),
                            combination=('大' if r[3]>=14 else '小')+('单' if r[3]%2 else '双')) for r in tail]
            with runtime.lock:
                store.save_draws(draws)
                payload = dict(countdown='真实历史快照',data=list(reversed(draws[-100:])))
                store.save('kj',{'limit':1},payload)
                store.save('kj',{'limit':100},payload)
                runtime.refresh()
            self.checked = time.monotonic()
            return True

    def label(self):
        return '真实历史 '+str(self.rows[-1][0]-self.first+1)+' 期 · 更新至 '+self.rows[-1][1][:16]
