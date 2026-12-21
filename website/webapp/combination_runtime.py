"""Managed draw history and frozen model decoding. Never simulates or sends bets."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import gzip
import json
import logging
from pathlib import Path
import threading

from .service import age_seconds
from .draw_schedule import draw_status
from .snapshot_reads import SnapshotReads

ZONE = timezone(timedelta(hours=8))
HERE = Path(__file__).parent
log = logging.getLogger(__name__)


class HistoryGap(ValueError):
    """Live data is incomplete; the verified prefix remains useful for analysis."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def draw_time(row):
    value = datetime.fromisoformat(row[1])
    return value.replace(tzinfo=ZONE) if value.tzinfo is None else value


def normalized(row):
    if isinstance(row, dict):
        row = [int(row['nbr']), row['time'], row['number'].split('=')[0], int(row['result'])]
    issue, stamp, number, total = row
    balls = str(number).split('+')
    if (type(issue) is not int or issue < 1 or len(balls) != 3 or
            any(len(v.strip()) != 1 or not v.strip().isascii() or not v.strip().isdigit() for v in balls)
            or sum(map(int, balls)) != total):
        raise ValueError('组合历史开奖格式无效')
    result = [issue, stamp, '+'.join(str(int(v)) for v in balls), int(total)]
    draw_time(result)
    return result


@lru_cache(maxsize=1)
def packaged_model():
    raw = (HERE / 'combination_model.json').read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def features(row):
    balls = list(map(int, row[2].split('+')));distinct = len(set(balls));ordered = sorted(balls)
    from .catalog1086 import feature_fields
    return dict(**feature_fields(balls,row[3]),p0=str(balls[0]),p1=str(balls[1]),p2=str(balls[2]),sum=str(row[3]),tail=str(row[3]%10),
                triple=''.join(map(str, balls)),ab=f'{balls[0]}{balls[1]}',ac=f'{balls[0]}{balls[2]}',bc=f'{balls[1]}{balls[2]}',
                shape=('大' if row[3]>=14 else '小')+('单' if row[3]%2 else '双'),
                pattern='对子' if distinct==2 else '豹子' if distinct==1 else '顺子' if ordered[-1]-ordered[0]==2 else '')


class CombinationRuntime:
    @property
    def requires_full_occurrence_history(self):
        # Production ordinals are counted from the genuine archive origin.
        # Explicit synthetic/isolated seeds may use a different reference.
        return self.seed is None

    def __init__(self, store, *, seed=None, history_seed=None, clock=None, history_only=True):
        if not history_only:raise ValueError("旧模拟引擎已移除")
        self.history_only=True
        self.store=store;self.seed=seed;self.history_seed=history_seed
        self.clock=clock or (lambda:datetime.now(ZONE));self.worker=None
        self.lock=threading.RLock();self.schema=False;self.history_version=None;self.last_source=None
        self.report={'ready':False,'state':'starting','error':'组合数据正在准备'}

        self.history_checked=None;self.history_error='组合历史正在准备'
        self.history_gap=None
        self.managed=True
        self.catalog_payload=None;self.catalog_lock=threading.Lock()
        self.history_reads=SnapshotReads(store)
        self.wake=asyncio.Event()

    def _schema(self):
        if self.schema:return
        with self.store.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS combination_history(
                issue INTEGER PRIMARY KEY,time TEXT NOT NULL,number TEXT NOT NULL,total INTEGER NOT NULL);''')
        self.schema=True

    def _history_seed(self):
        if self.history_seed is not None:return self.history_seed
        raw=(HERE/'combination_assets'/'history.js').read_text(encoding='utf-8')
        before,rows=raw.split(';window.HISTORY=',1)
        return [json.loads(before.split('=',1)[1])]+json.loads(rows.rstrip(';\r\n '))

    def _sync_history(self):
        blocker=self.store.history_blocker()
        if blocker:raise ValueError(blocker)
        latest=self.store.draws(page_size=1)['items']
        if not latest:raise ValueError('等待正式开奖数据同步')
        latest=normalized(latest[0])
        if self.last_source==latest:return latest
        with self.store.connect() as db:
            last=db.execute('SELECT max(issue) FROM combination_history').fetchone()[0]
        if last is None:
            rows=[normalized(r) for r in self._history_seed()]
            if latest[0]<rows[0][0]:raise ValueError('正式开奖源早于组合历史起点')
            if any(b[0]!=a[0]+1 for a,b in zip(rows,rows[1:])):raise ValueError('初始组合历史缺期')
            with self.store.connect() as db:
                db.executemany('INSERT OR IGNORE INTO combination_history VALUES(?,?,?,?)',rows)
            last=rows[-1][0]
        source=self.store.draws(page_size=50000)['items']
        source=[normalized(r) for r in reversed(source)]
        if source[0][0]>last+1 and self.store._full_history_ready():
            archive=self.store._full_history_rows(start=last+1,end=source[0][0]-1)
            source=[normalized(dict(r)) for r in reversed(archive)]+source
        gap=None
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            # Compare overlaps, so a changed source cannot silently rewrite a fitted model.
            known={r['issue']:(r['time'],r['number'],r['total']) for r in db.execute(
                'SELECT issue,time,number,total FROM combination_history WHERE issue>=?',(source[0][0],))}
            for row in source:
                if row[0] in known and known[row[0]]!=tuple(row[1:]):raise ValueError('组合历史出现开奖修订，请核对第 '+str(row[0])+' 期')
            # Validate every overlap before committing any new prefix. A gap
            # may permit historical browsing; a revision never does.
            for row in source:
                if row[0]>last:
                    if row[0]!=last+1:
                        first, end = last+1, row[0]-1
                        gap=dict(first=first,last=end,through=last)
                        break
                    db.execute('INSERT INTO combination_history VALUES(?,?,?,?)',row);last=row[0]
            if gap is None and last!=latest[0]:raise ValueError('正式开奖源暂时落后于组合历史')
            # Keep every post-archive draw for current occurrence readers.
            boundary=json.loads((HERE/'simulation-history-v1'/'index.json').read_bytes())['last']
            cutoff=min(last-100000,boundary+1)
            db.execute('DELETE FROM combination_history WHERE issue<?',(cutoff,))
        if gap is not None:
            message=f"开奖历史缺少第 {gap['first']}—{gap['last']} 期（{gap['last']-gap['first']+1}期），正在自动重试补齐；最新统计暂停"
            self.history_version=str(last)
            self.history_gap=dict(gap,error=message)
            self.history_error=message
            self.history_checked=self.clock().isoformat()
            self.report={**self.report,'ready':False,'state':'history-gap','error':message}
            raise HistoryGap(message)
        self.history_gap=None
        self.last_source=latest;self.history_version=str(last)
        return latest

    def analysis_status(self):
        gap=self.history_gap
        historical=bool(gap and self.history_error==gap['error'])
        warning=(f"当前显示截至第 {gap['through']} 期的完整历史；缺失第 {gap['first']}—{gap['last']} 期，最新统计等待雨28补齐"
                 if historical else None)
        return dict(historicalOnly=historical,historyThrough=gap['through'] if historical else int(self.history_version) if self.history_version else None,
                    historyWarning=warning,liveReady=bool(self.report.get('ready')) and not self.history_error)

    def history_for_analysis(self, after=None):
        """Explicit read-only view. Live callers still receive the gap error."""
        data=self.history(after)
        state=self.analysis_status()
        if (state['historicalOnly'] and data.get('error')==self.history_gap['error']
                and data['last']==state['historyThrough']):
            data=dict(data,error=None)
        return dict(data,**state)

    def history(self, after=None, count=None):
        if count is not None and count not in (5000,10000,20000,50000,100000):
            raise ValueError('历史范围无效')
        if not self.schema or self.history_version is None:
            self.refresh()
        if self.history_version is None:raise ValueError(self.report.get('error') or '组合历史尚未就绪')
        checked,error=self.history_checked,self.store.history_blocker() or self.history_error
        # WAL readers can use the committed draw history while paper accounts
        # are recovering. One SQLite read transaction keeps bounds and rows on
        # the same snapshot even when a new draw commits between SELECTs.
        with self.store.connect() as db:
            db.execute('BEGIN')
            token=self.history_reads.pin(db)
            def bounds_read():
                first=db.execute('SELECT issue FROM combination_history ORDER BY issue LIMIT 1').fetchone()
                last=db.execute('SELECT issue FROM combination_history ORDER BY issue DESC LIMIT 1').fetchone()
                count=db.execute('SELECT count(*) FROM combination_history').fetchone()[0]
                return (first[0] if first else None,last[0] if last else None,count)
            bounds=self.history_reads.read(token,'bounds',bounds_read)
            if bounds[0] is None:raise ValueError('组合历史尚未就绪')
            if bounds[1]-bounds[0]+1!=bounds[2]:raise ValueError('组合历史缺期，请等待补齐')
            start=max(bounds[0],bounds[1]-count) if count is not None else bounds[0]
            delta=after is not None and start<=after<=bounds[1]
            rows=[list(row) for row in db.execute('SELECT * FROM combination_history WHERE issue>? ORDER BY issue',
                                                 (after if delta else start,))]
            previous=list(db.execute('SELECT * FROM combination_history WHERE issue=?',(after if delta else start,)).fetchone())
        waiting=draw_status(previous if not rows else rows[-1], timestamp=self.clock().timestamp())
        _,stamp=self.store.cached('kj',limit=1)
        if waiting['expected'] and age_seconds(stamp)>30:
            error=error or '正式开奖缓存已过期，等待同步'
        return dict(ready=True,version=str(bounds[1]),delta=delta,previous=previous,rows=rows,
                    first=start+1,last=bounds[1],available=bounds[2]-1,source='正式开奖库',
                    checkedAt=checked,error=error,
                    sourceAgeSeconds=(self.clock()-draw_time(previous if not rows else rows[-1])).total_seconds(),
                    drawStatus=waiting)

    def _model(self):
        if self.seed is not None:return self.seed,hashlib.sha256(encode(self.seed).encode()).hexdigest()
        return packaged_model()

    def conditions(self):
        """Read-only public condition fields; never publish fitted state or wallets."""
        if self.seed is None:
            from .condition_universe import universe
            return dict(universe.metadata(),conditions=universe.page())
        model, version = self._model()
        fields = ('key', 'label', 'types', 'seq', 'theory', 'odds')
        return dict(version=version, conditions=[
            {field: deepcopy(route['config'][field]) for field in fields}
            for route in model['routes']])

    def conditions_payload(self):
        """Immutable public catalog, encoded once per model version."""
        with self.catalog_lock:
            _,version=self._model()
            if self.seed is None:
                from .condition_universe import SIGNATURE
                version=SIGNATURE
            if self.catalog_payload is None or self.catalog_payload[0]!=version:
                raw=encode(self.conditions()).encode('utf-8')
                self.catalog_payload=(version,raw,gzip.compress(raw,compresslevel=6,mtime=0))
            return self.catalog_payload[1:]

    def refresh(self):
        with self.lock:
            try:
                self._schema()
                try:
                    latest=self._sync_history();timestamp=self.clock()
                    self.history_checked=timestamp.isoformat();self.history_error=None
                except Exception as error:
                    self.history_error=(str(error) if isinstance(error,ValueError) else
                                        '组合历史未能同步，以下为最后保存的数据')
                    raise
                self.report=dict(ready=True,state='history-only',error=None,
                                 checkedAt=timestamp.isoformat(),last=latest,nextIssue=latest[0]+1)
            except Exception as error:
                message=str(error) if isinstance(error,ValueError) else '组合后台更新失败，请检查服务日志'
                self.report={**self.report,'ready':False,'state':'degraded','error':message,'checkedAt':self.clock().isoformat()}
                if not isinstance(error,ValueError):log.exception('Combination runtime refresh failed')
            return self.report

    async def start(self):
        from .combination_occurrences import OccurrenceIndex
        if not hasattr(self, 'occurrence_index'):
            self.occurrence_index = OccurrenceIndex(self)
        self.worker=asyncio.create_task(self._loop(),name='combination-runtime')

    async def _loop(self):
        while True:
            self.wake.clear()
            await asyncio.to_thread(self.refresh)
            self.occurrence_index.sync_in_background()
            try:
                await asyncio.wait_for(self.wake.wait(),timeout=10)
            except asyncio.TimeoutError:
                pass

    async def close(self):
        if self.worker:
            self.worker.cancel();await asyncio.gather(self.worker,return_exceptions=True)
            # Cancelling to_thread does not stop its SQLite write; drain it before shutdown.
            await asyncio.to_thread(self._drain)

        if hasattr(self, 'occurrence_index'):
            await asyncio.to_thread(self.occurrence_index.close)
        self.history_reads.close()

    def _drain(self):
        with self.lock:pass
