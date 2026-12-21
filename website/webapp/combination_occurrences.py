"""Historical occurrence index, separate from prospective decisions and wallets.

Build only requested strategies. Stream archive rows in bounded batches; retain
per-strategy checkpoints and insert new successes atomically with each batch.
"""
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import closing, ExitStack
from functools import lru_cache
import hashlib
import json
from math import prod
import re
import sqlite3
import threading
from collections import OrderedDict
from copy import deepcopy

from .combination_runtime import features, normalized
from .snapshot_reads import SnapshotReads


@lru_cache(maxsize=1)
def draw_values():
    """The 1000 possible valid draws, shared by every requested condition."""
    return tuple((f'{a}+{b}+{c}',features([0,'',f'{a}+{b}+{c}',a+b+c]))
                 for a in range(10) for b in range(10) for c in range(10))


@lru_cache(maxsize=128)
def matching_numbers(types,seq):
    return tuple(frozenset(number for number,values in draw_values() if values[kind]==value)
                 for kind,value in zip(types,seq,strict=True))


def raw_bounds(db):
    # Combining min/max/count makes SQLite visit every raw row on each click.
    # Separate extrema use the primary key; count(*) uses SQLite's fast path.
    first=db.execute('SELECT issue FROM occurrence_draws ORDER BY issue LIMIT 1').fetchone()
    last=db.execute('SELECT issue FROM occurrence_draws ORDER BY issue DESC LIMIT 1').fetchone()
    count=db.execute('SELECT count(*) FROM occurrence_draws').fetchone()[0]
    return (first[0] if first else None,last[0] if last else None,count)


def checkpoint_version(config):
    basis='zhima-sliding-v1' if config.get('source')=='zhima' else 'nonoverlap-occurrences-v1'
    return hashlib.sha256(json.dumps([basis, config['types'], config['seq']], ensure_ascii=False).encode()).hexdigest()


def index_key(config):
    # Preserve every original occurrence/checkpoint under its original key.
    return 'zhima-sliding-v1:'+config['key'] if config.get('source')=='zhima' else config['key']


def custom_sum_config(key):
    """Resolve manual analysis without adding entries to the published catalog."""
    parts=key.split(':')
    if len(parts)!=2:return None
    types,seq=parts[0].split(','),parts[1].split('|')
    if (not 1<=len(types)<=3 or len(types)!=len(seq) or any(t!='sum' for t in types)
            or any(not re.fullmatch(r'(?:[0-9]|1[0-9]|2[0-7])',v) for v in seq)):
        return None
    from .condition_universe import probability
    from .zhima_catalog import STANDARD_SUM_RATES, PRICES
    return dict(key=key,types=types,seq=seq,source='zhima',analysisOnly=True,
                odds=prod(int(PRICES[int(v)]) for v in seq),
                standardOdds=float(prod(STANDARD_SUM_RATES[int(v)] for v in seq)),
                theory=prod(probability('sum',v) for v in seq))


class OccurrenceIndex:
    def __init__(self, runtime):
        self.runtime = runtime
        self.store = runtime.store
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='occurrences')
        self.lock = threading.Lock()
        self.jobs = {}
        self.progress = {}
        self.sync_job = None
        self.source_signature = None
        self.configs = None
        self.reads = SnapshotReads(self.store)
        # Fixed stripes deduplicate cold summaries without an unbounded lock map.
        self.summary_locks = tuple(threading.Lock() for _ in range(32))
        self.number_index_ready = False
        self.compact_cache = OrderedDict()
        self.compact_snapshot = None
        self.compact_cache_lock = threading.Lock()
        with self.store.connect() as db:
            db.executescript("""CREATE TABLE IF NOT EXISTS occurrence_draws(
                issue INTEGER PRIMARY KEY,time TEXT,number TEXT,total INTEGER);
                CREATE TABLE IF NOT EXISTS occurrence_checkpoints(
                key TEXT PRIMARY KEY,version TEXT NOT NULL,state TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS occurrence_hits(
                key TEXT NOT NULL,issue INTEGER NOT NULL,start TEXT NOT NULL,
                end TEXT NOT NULL,gap INTEGER,ordinal INTEGER NOT NULL,
                PRIMARY KEY(key,issue));
                CREATE INDEX IF NOT EXISTS occurrence_read_projection
                ON occurrence_hits(key,issue,ordinal,gap);""")

    def _raw_bounds(self, db, *, fresh=False):
        owned=not db.in_transaction
        # An existing caller snapshot may predate the observer's cached count.
        # Only our own new transaction or an explicitly fresh BEGIN can reuse.
        if not owned and not fresh:return raw_bounds(db)
        if owned:db.execute('BEGIN')
        try:return self._bounds_in_snapshot(db)
        finally:
            if owned:db.rollback()

    def _bounds_in_snapshot(self, db):
        token=self.reads.pin(db)
        return self.reads.read(token,'bounds',lambda:raw_bounds(db))

    def close(self):
        self.executor.shutdown(wait=True,cancel_futures=True)
        with ExitStack() as stack:
            for lock in self.summary_locks:stack.enter_context(lock)
            self.reads.close()
            with self.compact_cache_lock:self.compact_cache.clear()

    def sync_in_background(self):
        """Keep genuine raw history beyond the website's rolling cache window.

        Use the same serial executor as builds; never block the live ledger loop
        on a large historical import. Strategy replay remains lazy.
        """
        with self.lock:
            if self.sync_job is None or self.sync_job.done():
                if self.sync_job is not None:
                    self.sync_job.exception()  # Observed again by a requested build.
                self.sync_job = self.executor.submit(self.sync_source)

    def archive_stamp(self):
        """Identity of the archive whose rows a source sync must validate."""
        archive = self.store.full_history_path if self.store._full_history_ready() else None
        return (str(archive), archive.stat().st_mtime_ns, archive.stat().st_size) if archive else None

    def request(self, key, limit, *, window=None, page=1, compact=False):
        result=self._request(key,limit,window=window,page=page,compact=compact)
        blocker=getattr(self.store,'history_blocker',lambda:None)()
        if blocker:raise ValueError(blocker)
        status=getattr(self.runtime,'analysis_status',lambda:{})()
        if status.get('historicalOnly') and result.get('ready') and result['last'][0]!=status['historyThrough']:
            raise ValueError('历史统计截止期正在同步，请稍后重试')
        return dict(result,**status)

    def _request(self, key, limit, *, window=None, page=1, compact=False):
        if self.configs is None:
            if getattr(self.runtime,'history_only',False) and getattr(self.runtime,'seed',None) is None:
                from .condition_universe import universe
                self.configs=universe
            else:self.configs={c['key']:c for c in self.runtime.conditions()['conditions']}
        config = self.configs.get(key) or custom_sum_config(key)
        if config is None:
            raise ValueError('所选策略已不在当前组合池中')
        if any(t not in features((0,'','0+0+0',0)) for t in config['types']):
            raise ValueError('此策略尚不支持历史出现索引')
        with self.lock:
            completed=self.jobs.get(key)
            if completed is not None and completed.done():self.jobs.pop(key,None)
            else:completed=None
        if completed is not None:completed.result()
        cached=self.current_result(config,limit,window=window,page=page,compact=compact)
        if cached is not None:
            return cached
        with self.lock:
            future = self.jobs.get(key)
            if future is None:
                future = self.executor.submit(self.build, config)
                self.jobs[key] = future
        # A warm incremental build usually finishes inside this bounded wait,
        # avoiding an extra browser round trip without blocking long replays.
        if not wait((future,),timeout=.05).done:
            progress = self.progress.get(key, dict(processed=0,total=0,percent=0))
            return dict(ready=False, state='building', progress=progress,
                        message='正在建立历史出现记录，完成后自动显示')
        with self.lock:
            if self.jobs.get(key) is future:self.jobs.pop(key, None)
        future.result()
        return self.compact_result(config,window,page) if compact else self.result(config, limit, window=window)

    def current_result(self, config, limit, *, window=None, page=1, compact=False):
        """A validated current checkpoint need not queue behind another replay.

        Startup still validates the full archive first. A new source head,
        archive revision, missing raw draw or stale checkpoint cannot use this
        path. Historical ordinals and the normal result integrity checks stay
        identical to the full replay path.
        """
        if self.source_signature is None:return None
        data=self._analysis_history(self.source_signature[0])
        if data.get('error'):return None
        stamp=self.archive_stamp()
        if (data['last'],stamp)!=self.source_signature:return None
        with self.store.connect() as db:
            db.execute('BEGIN')
            first,last,count=self._raw_bounds(db,fresh=True)
            saved=db.execute('SELECT version,state FROM occurrence_checkpoints WHERE key=?',(index_key(config),)).fetchone()
            if not saved or saved['version']!=checkpoint_version(config):return None
            state=json.loads(saved['state'])
            if state['last'][0]!=data['last']:return None
            if first is None or last-first+1!=count:
                raise ValueError('出现记录历史缺期，等待补齐')
            if getattr(self.runtime,'requires_full_occurrence_history',False) and first!=1:
                raise ValueError('全量历史尚未接齐：出现记录必须从第 1 期连续读取，不能用最近缓存计算累计出现次数')
            if state['reference']!=first or last!=state['last'][0]:return None
        return self.compact_result(config,window,page) if compact else self.result(config,limit,window=window)

    def compact_result(self,config,window,page,page_size=20,chart_size=600):
        with self.summary_locks[hash(index_key(config))%len(self.summary_locks)]:
            return self._compact_result(config,window,page,page_size,chart_size)

    def _compact_result(self,config,window,page,page_size,chart_size):
        """Return exact full-range metrics with only one detail page and sampled chart rows."""
        if window not in (0,50,100,200,500,1000,2000) or not isinstance(page,int) or not 1<=page<=1_000_000:
            raise ValueError('分析范围或记录页码无效')
        key=index_key(config)
        with self.store.connect() as db:
            db.execute('BEGIN')
            token=self.reads.pin(db)
            saved=db.execute('SELECT state FROM occurrence_checkpoints WHERE key=?',(key,)).fetchone()
            if not saved:raise ValueError('出现记录尚未就绪')
            state=json.loads(saved['state'])
            from .history_integrity import index_faults
            checkpoint=json.dumps(state,sort_keys=True,separators=(',',':'))
            faults=self.reads.read(token,('integrity',key,checkpoint),lambda:tuple(index_faults(db,key,state)))
            if faults:raise ValueError('出现索引与历史记录不一致，请核对后重建，未显示不完整图表')
            # Chart and statistics belong to the window/checkpoint, not a page.
            # Keep one summary while each caller owns its response and detail rows.
            cache_key=(token,key,window,page_size,chart_size,checkpoint)
            with self.compact_cache_lock:
                # Old snapshots have no future cache consumers. Do not retain
                # a chart per unrelated account commit, or let a late old read
                # replace the currently published generation.
                if token is not None and (self.compact_snapshot is None or token>self.compact_snapshot):
                    self.compact_snapshot=token;self.compact_cache.clear()
                cached=self.compact_cache.get(cache_key) if token is not None else None
                if cached is not None:
                    self.compact_cache.move_to_end(cache_key)
            if config.get('research1086'):
                where='key=?';args=[key]
            else:
                where='key=? AND gap IS NOT NULL';args=[key]
            if cached is not None:
                return self._compact_page(db,cached[0],where,args,page,contiguous=cached[1])
            # Unique ordinals alone do not prove ordering (two can be swapped
            # by an external repair). Verify the integer projection in index
            # order before using ordinals as row positions or page anchors.
            def selected_summary():return tuple(db.execute(
                'SELECT count(*),max(ordinal),min(ordinal-rn),max(ordinal-rn),avg(gap),max(gap),sum(gap),min(issue),max(issue) FROM '
                '(SELECT ordinal,gap,issue,row_number() OVER (ORDER BY issue) AS rn FROM occurrence_hits WHERE '+where+')',args).fetchone())
            total,hi,delta_lo,delta_hi,full_average,full_maximum,full_sum,first_issue,last_issue=self.reads.read(
                token,('selected',key,checkpoint,bool(config.get('research1086'))),selected_summary)
            contiguous=bool(total and delta_lo==delta_hi)
            count=min(window,total) if window else total
            if not window:
                if config.get('research1086'):
                    samples=total;intervals=max(0,total-1)
                    interval_sum=last_issue-first_issue if total else None
                else:
                    current=db.execute('SELECT gap FROM occurrence_hits WHERE key=? AND issue=?',(key,state['last'][0])).fetchone()
                    completed=bool(current is not None and current[0] is not None)
                    samples=total-int(completed);intervals=samples
                    interval_sum=full_sum-(current[0] if completed else 0) if samples else None
            elif config.get('research1086'):
                sample_sql='SELECT count(*) AS n,min(issue) AS first,max(issue) AS last FROM (SELECT issue FROM occurrence_hits WHERE '+where+' ORDER BY issue DESC'+(' LIMIT ?' if window else '')+')'
                sample_args=args+([window] if window else [])
                sample=db.execute(sample_sql,sample_args).fetchone()
                samples=sample['n'];intervals=max(0,samples-1)
                interval_sum=(sample['last']-sample['first']) if samples and (not window or samples==window) else None
            else:
                completed=db.execute('SELECT 1 FROM occurrence_hits WHERE key=? AND issue=?',(key,state['last'][0])).fetchone() is not None
                prior_where=where+(' AND issue<>?' if completed else '')
                prior_args=args+([state['last'][0]] if completed else [])
                prior_sql='SELECT count(*) AS n,coalesce(sum(gap),0) AS total FROM (SELECT gap FROM occurrence_hits WHERE '+prior_where+' ORDER BY issue DESC'+(' LIMIT ?' if window else '')+')'
                prior=db.execute(prior_sql,prior_args+([window] if window else [])).fetchone()
                samples=prior['n'];intervals=samples
                interval_sum=prior['total'] if samples and (not window or samples==window) else None
            pages=max(1,(count+page_size-1)//page_size)
            stride=max(1,(count+chart_size-3)//(chart_size-2))
            chart_sql=('WITH recent AS (SELECT ordinal,start,end,gap,issue FROM occurrence_hits WHERE '+where+
                       ' ORDER BY issue DESC'+(' LIMIT ?' if window else '')+'), ranked AS '
                       '(SELECT *,row_number() OVER (ORDER BY issue) AS rn,count(*) OVER() AS n FROM recent) '
                       'SELECT ordinal,start,end,gap,issue FROM ranked WHERE rn=1 OR rn=n OR rn%?=0 ORDER BY issue')
            chart_args=args+([window] if window else [])+[stride]
            if contiguous:
                # Validated consecutive ordinals already encode row_number.
                # Bound the recent range by issue using the existing primary key.
                lower=hi-count+1
                edge=first_issue if count==total else db.execute('SELECT issue FROM occurrence_hits WHERE '+where+
                    ' ORDER BY issue DESC LIMIT 1 OFFSET ?',args+[count-1]).fetchone()[0]
                # Select sample keys from the integer-only covering index, then
                # fetch JSON for those rows instead of visiting every payload.
                chart_sql=('SELECT ordinal,start,end,gap,issue FROM occurrence_hits WHERE key=? AND issue IN '
                    '(SELECT issue FROM occurrence_hits WHERE '+where+
                    ' AND issue>=? AND (ordinal=? OR ordinal=? OR (ordinal-?+1)%?=0)) ORDER BY issue')
                chart_args=[key]+args+[edge,lower,hi,lower,stride]
            chart=[dict(index=r['ordinal'],start=json.loads(r['start']),end=json.loads(r['end']),gap=r['gap'])
                   for r in db.execute(chart_sql,chart_args)][:chart_size]
            if config.get('research1086') and chart:chart[0]['gap']=None
            if window:
                aggregate_sql='SELECT avg(gap),max(gap) FROM (SELECT gap FROM occurrence_hits WHERE '+where+' ORDER BY issue DESC LIMIT ?)'
                average,maximum=db.execute(aggregate_sql,args+[window]).fetchone()
            else:average,maximum=full_average,full_maximum
            available=state['last'][0]-state['reference']+int(config.get('source')=='zhima')
            result=dict(ready=True,chartHits=chart,average=average,historicalAverage=full_average,historicalMaximum=full_maximum,
                        multiplier=1/config['theory'],lastHit=state['previous'],last=state['last'],
                        current=state['last'][0]-(state['previous'][0] if state['previous'] else state['reference']),
                        lowerBound=not bool(state['previous']),total=state['hits'],recordCount=count,
                        requested=0 if window==0 else window,available=available,
                        first=state['reference']+int(config.get('source')!='zhima'),limited=False,
                        source='历史出现索引',key=config['key'],pages=pages,pageSize=page_size,
                        observation=dict(window=window,samples=samples,intervals=intervals,sum=interval_sum,maximum=maximum))
            with self.compact_cache_lock:
                if token is not None and token==self.compact_snapshot:
                    self.compact_cache[cache_key]=(result,contiguous)
                    self.compact_cache.move_to_end(cache_key)
                while len(self.compact_cache)>128:self.compact_cache.popitem(last=False)
            return self._compact_page(db,result,where,args,page,contiguous=contiguous)

    @staticmethod
    def _compact_page(db,summary,where,args,page,*,contiguous=False):
        page=min(page,summary['pages']);offset=(page-1)*summary['pageSize']
        # recordCount already applies the observation window. Bound the last
        # page directly; no inner window CTE is needed.
        size=min(summary['pageSize'],max(0,summary['recordCount']-offset))
        if contiguous and summary['chartHits']:
            desired=summary['chartHits'][-1]['index']-offset
            anchor=min((r for r in summary['chartHits'] if r['index']>=desired),key=lambda r:r['index'])
            where+=' AND issue<=?';args=args+[anchor['end'][0]]
            offset=anchor['index']-desired
        detail=[dict(index=r['ordinal'],start=json.loads(r['start']),end=json.loads(r['end']),gap=r['gap'])
                for r in db.execute('SELECT ordinal,start,end,gap FROM occurrence_hits WHERE '+where+
                                    ' ORDER BY issue DESC LIMIT ? OFFSET ?',args+[size,offset])]
        return dict(deepcopy(summary),hits=detail,page=page)

    def _analysis_history(self, after=None):
        return getattr(self.runtime,'history_for_analysis',self.runtime.history)(after)

    def sync_source(self):
        # Runtime history validates live overlaps and continuity before ingestion.
        data = self._analysis_history(self.source_signature[0] if self.source_signature else None)
        if data.get('error'):
            raise ValueError(data['error'])
        stamp = self.archive_stamp()
        archive = self.store.full_history_path if stamp is not None else None
        signature = (data['last'], stamp)
        if signature == self.source_signature:
            return
        def ingest(rows):
            if not rows:
                return
            with self.store.connect() as db:
                known = {r['issue']:(r['time'],r['number'],r['total']) for r in db.execute(
                    'SELECT * FROM occurrence_draws WHERE issue BETWEEN ? AND ?', (int(rows[0][0]),int(rows[-1][0])))}
                additions=[]
                for raw in rows:
                    issue=int(raw[0])
                    # Identical persisted rows were already normalized. Startup
                    # still compares the entire archive, without parsing times
                    # and issuing ignored inserts for millions of known draws.
                    if known.get(issue)==tuple(raw[1:]):continue
                    row=normalized([issue,raw[1],raw[2],raw[3]])
                    if issue in known and known[issue] != tuple(row[1:]):
                        raise ValueError('历史开奖已修订，请核对第 '+str(row[0])+' 期，暂停出现索引')
                    if issue not in known:additions.append(row)
                db.executemany('INSERT OR IGNORE INTO occurrence_draws VALUES(?,?,?,?)', additions)
        if archive and (self.source_signature is None or self.source_signature[1] != stamp):
            # Full validation on process startup. During ordinary append-only
            # archive updates, read new/backfilled data and a recent overlap.
            with self.store.connect() as db:
                first,last,_ = self._raw_bounds(db)
            with closing(sqlite3.connect(archive.as_uri()+'?mode=ro', uri=True)) as source:
                if first is not None:
                    # Compare unchanged persisted rows inside SQLite. Both
                    # archives remain read-only here; changed/new rows still
                    # pass through the normal validation and writer below.
                    source.execute('ATTACH DATABASE ? AS occurrence_cache',
                                   (self.store.path.resolve().as_uri()+'?mode=ro',))
                ranges=[('issue<=?', [str(data['last'])])]
                if self.source_signature is not None and first is not None:
                    # Two primary-key ranges avoid scanning the entire archive
                    # merely to validate a recent overlap after one new draw.
                    ranges=[('issue<? AND issue<=?',[str(first),str(data['last'])]),
                            ('issue>=? AND issue<=?',[str(max(first,last-5000)),str(data['last'])])]
                for where,args in ranges:
                    if first is None:
                        sql='SELECT issue,draw_time,number,total FROM draws WHERE '+where+' ORDER BY issue'
                    else:
                        sql=('SELECT s.issue,s.draw_time,s.number,s.total FROM draws s '
                             'LEFT JOIN occurrence_cache.occurrence_draws k ON k.issue=s.issue WHERE '+
                             where.replace('issue','s.issue')+
                             ' AND (k.issue IS NULL OR s.draw_time IS NOT k.time OR s.number IS NOT k.number '
                             'OR s.total IS NOT k.total OR typeof(s.total)!=typeof(k.total)) ORDER BY s.issue')
                    cursor = source.execute(sql, args)
                    while batch := cursor.fetchmany(5000):
                        ingest(batch)
        # The seed contains a genuine predecessor; use it only as the reference
        # row, never count a success at the unknown left boundary.
        if self.source_signature is None:
            seed = self.runtime._history_seed()
            for offset in range(0, len(seed), 5000):
                ingest(seed[offset:offset+5000])
        ingest([data['previous']]+data['rows'])
        with self.store.connect() as db:
            first,last,count = self._raw_bounds(db)
        if first is None or last-first+1 != count:
            raise ValueError('历史开奖不连续，请补齐缺期后再建立出现记录')
        if getattr(self.runtime, 'requires_full_occurrence_history', False) and first != 1:
            raise ValueError('全量历史尚未接齐：出现记录必须从第 1 期连续读取，不能用最近缓存计算累计出现次数')
        if not self.number_index_ready:
            with self.store.connect() as db:
                db.execute('CREATE INDEX IF NOT EXISTS occurrence_draw_number ON occurrence_draws(number,issue)')
            self.number_index_ready=True
        self.source_signature = signature

    def replay_batches(self, after, right, candidates, sparse, *, follow=0, batch_size=5000):
        """One bounded-memory cursor; avoid sorting the same matches per batch."""
        with self.store.connect() as source:
            if follow:
                # Only a matching first leg can start a sequence. Read its
                # following legs by primary key instead of scanning every draw
                # matching any later, often very broad, leg (e.g. dragon).
                values=sorted(candidates)
                columns=['s.issue','s.number']+[f'n{i}.number' for i in range(1,follow+1)]
                joins=''.join(f' LEFT JOIN occurrence_draws n{i} ON n{i}.issue=s.issue+{i}'
                              for i in range(1,follow+1))
                cursor=source.execute('SELECT '+','.join(columns)+' FROM occurrence_draws s'+joins+
                    ' WHERE s.number IN ('+','.join('?' for _ in values)+
                    ') AND s.issue>? AND s.issue<=? ORDER BY s.issue',
                    [*values,after-follow,right])
                batch=[]
                for row in cursor:
                    for offset,number in enumerate(tuple(row)[1:]):
                        issue=row[0]+offset
                        if issue>right:break
                        if issue<=after:continue
                        batch.append((issue,number));after=issue
                        if len(batch)>=batch_size:
                            yield batch;batch=[]
                if batch:yield batch
            elif sparse:
                values=sorted(candidates)
                cursor=source.execute('SELECT issue,number FROM occurrence_draws WHERE number IN ('+
                    ','.join('?' for _ in values)+') AND issue>? AND issue<=? ORDER BY issue',
                    [*values,after,right])
            else:
                cursor=source.execute('SELECT issue,number FROM occurrence_draws WHERE issue>? AND issue<=? ORDER BY issue',
                                      (after,right))
            if not follow:
                while batch:=cursor.fetchmany(batch_size):
                    after=batch[-1][0]
                    yield batch
            # A filtered replay must still advance through the actual raw head.
            if sparse and after<right:
                yield [source.execute('SELECT issue,number FROM occurrence_draws WHERE issue=?',(right,)).fetchone()]

    def apply_batch(self, db, config, matches, sparse, state, rows):
        """Replay compact covering-index rows; load metadata only for results."""
        leg=state['leg'];last=state['last'][0];hits=state['hits']
        start=state['start'][0] if state['start'] else None
        previous=state['previous'][0] if state['previous'] else None
        completed=[]
        for issue,number in rows:
            if sparse and issue>last+1:leg=0
            elif issue!=last+1:raise ValueError('出现记录历史缺期，等待补齐')
            if leg==0:start=issue
            hit=number in matches[leg]
            if hit and leg==len(matches)-1:
                hits+=1
                completed.append((start,issue,issue-previous if previous is not None else None,hits))
                previous=issue;leg=0
            elif hit:leg+=1
            else:leg=0
            last=issue
        records={row[0]:row for row in (state['start'],state['previous'],state['last']) if row}
        needed={last,start,previous}
        needed.update(issue for begin,end,_,_ in completed for issue in (begin,end))
        needed=sorted(needed-records.keys()-{None})
        for offset in range(0,len(needed),900):
            values=needed[offset:offset+900]
            records.update((row[0],list(row)) for row in db.execute(
                'SELECT * FROM occurrence_draws WHERE issue IN ('+','.join('?' for _ in values)+')',values))
        db.executemany('INSERT INTO occurrence_hits VALUES(?,?,?,?,?,?)',
            ((config['key'],end,json.dumps(records[begin]),json.dumps(records[end]),gap,ordinal)
             for begin,end,gap,ordinal in completed))
        state.update(leg=leg,hits=hits,last=records[last],start=records.get(start),previous=records.get(previous))

    def build(self, config):
        self.sync_source()
        if config.get('source')=='zhima':return self.build_sliding(config)
        key = config['key']
        matches=matching_numbers(tuple(config['types']),tuple(map(str,config['seq'])))
        candidates=frozenset().union(*matches)
        sparse=len(candidates)<=500
        follow=len(matches)-1 if 1<len(matches)<=3 and len(matches[0])<=100 else 0
        if follow:
            candidates=matches[0];sparse=True
        version = checkpoint_version(config)
        with self.store.connect() as db:
            left,right,count=self._raw_bounds(db)
            if left is None or right-left+1!=count:
                raise ValueError('出现记录历史缺期，等待补齐')
            first = list(db.execute('SELECT * FROM occurrence_draws ORDER BY issue LIMIT 1').fetchone())
            saved = db.execute('SELECT version,state FROM occurrence_checkpoints WHERE key=?', (key,)).fetchone()
            if saved and saved['version'] == version:
                state = json.loads(saved['state'])
                # Older archive changes the alignment; rebuild historical index only.
                if state['reference'] != first[0]:
                    saved = None
            else:
                saved = None
            if not saved:
                db.execute('DELETE FROM occurrence_hits WHERE key=?', (key,))
                state = dict(reference=first[0], last=first, leg=0, start=None, previous=None, hits=0)
                db.execute('INSERT OR REPLACE INTO occurrence_checkpoints VALUES(?,?,?)', (key,version,json.dumps(state)))
        total = right-state['reference']
        # A very rare first leg already has a cheap covering-index replay.
        # Candidate proofs help broad first legs or a rarer later leg.
        if config.get('research1086') and len(matches) in (2,3) and len(matches[0])>10:
            from .occurrence_candidates import verified_candidates
            with self.store.connect() as db:
                # One serial index worker owns this short-lived read cache.
                # The budget is connection-local and released when it closes.
                db.execute('PRAGMA cache_size=-131072')
                db.execute('BEGIN')
                verified=verified_candidates(db,matches,state,right)
            if verified is not None:
                completions,(leg,start)=verified
                self.apply_verified(config,state,completions,leg,start,right)
                self.progress.pop(key,None)
                return state
        with closing(self.replay_batches(state['last'][0],right,candidates,sparse,follow=follow,
                                        batch_size=25000 if config.get('research1086') else 5000)) as batches:
            for rows in batches:
                with self.store.connect() as db:
                    self.apply_batch(db,config,matches,sparse,state,rows)
                    db.execute('INSERT OR REPLACE INTO occurrence_checkpoints VALUES(?,?,?)', (key,version,json.dumps(state)))
                processed = state['last'][0]-state['reference']
                self.progress[key] = dict(processed=processed,total=total,
                                          percent=min(99,int(processed*100/total)) if total else 0)
        self.progress.pop(key, None)
        return state

    def build_sliding(self,config):
        """Count every contiguous window, including overlapping completions."""
        key=index_key(config);version=checkpoint_version(config)
        matches=matching_numbers(tuple(config['types']),tuple(config['seq']))
        length=len(matches)
        with self.store.connect() as db:
            left,right,count=self._raw_bounds(db)
            if left is None or right-left+1!=count:
                raise ValueError('出现记录历史缺期，等待补齐')
            if getattr(self.runtime,'requires_full_occurrence_history',False) and left!=1:
                raise ValueError('全量历史尚未接齐：必须从第1期连续读取')
            saved=db.execute('SELECT version,state FROM occurrence_checkpoints WHERE key=?',(key,)).fetchone()
            state=json.loads(saved['state']) if saved else None
            if saved and (saved['version']!=version or state['reference']!=left):
                raise ValueError('芝麻出现索引版本或历史起点变化，原记录已保留待核对')
            first=list(db.execute('SELECT * FROM occurrence_draws WHERE issue=?',(left,)).fetchone())
            head=list(db.execute('SELECT * FROM occurrence_draws WHERE issue=?',(right,)).fetchone())
        if state and state['last'][0]>right:raise ValueError('出现索引等待历史补齐')
        if state and state['last'][0]==right:return state
        after=state['last'][0] if state else left+length-2
        if state is None:state=dict(reference=left,last=first,leg=0,start=None,previous=None,hits=0)
        tail='s' if length==1 else f'n{length-1}'
        joins=''.join(f' JOIN occurrence_draws n{i} ON n{i}.issue=s.issue+{i}' for i in range(1,length))
        predicates=[];params=[]
        for i,values in enumerate(matches):
            alias='s' if i==0 else f'n{i}';values=sorted(values)
            predicates.append(alias+'.number IN ('+','.join('?' for _ in values)+')');params.extend(values)
        # Each joined tail is exactly s.issue+length-1. Bound the driving
        # primary key directly so incremental replay never scans old starts.
        sql=f'SELECT s.issue,s.time,s.number,s.total,{tail}.issue,{tail}.time,{tail}.number,{tail}.total FROM occurrence_draws s'+joins+' WHERE '+' AND '.join(predicates)+' AND s.issue>? AND s.issue<=? ORDER BY s.issue'
        with self.store.connect() as source:
            cursor=source.execute(sql,[*params,after-length+1,right-length+1])
            while rows:=cursor.fetchmany(5000):
                records=[]
                for row in rows:
                    begin,end=list(row[:4]),list(row[4:]);prior=state['previous']
                    state['hits']+=1
                    records.append((key,end[0],json.dumps(begin),json.dumps(end),end[0]-prior[0] if prior else None,state['hits']))
                    state.update(previous=end,last=end)
                with self.store.connect() as db:
                    db.executemany('INSERT INTO occurrence_hits VALUES(?,?,?,?,?,?)',records)
                    db.execute('INSERT OR REPLACE INTO occurrence_checkpoints VALUES(?,?,?)',(key,version,json.dumps(state)))
                self.progress[config['key']]=dict(processed=state['last'][0]-left,total=count,percent=min(99,int((state['last'][0]-left)*100/count)))
        state['last']=head
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO occurrence_checkpoints VALUES(?,?,?)',(key,version,json.dumps(state)))
        self.progress.pop(config['key'],None)
        return state

    def apply_verified(self, config, state, completions, leg, start, right):
        """Persist proven matches using the unchanged checkpoint/record format."""
        length=len(config['types']);previous=state['previous'][0] if state['previous'] else None
        records={row[0]:row for row in (state['start'],state['previous'],state['last']) if row}
        needed={right,start}
        needed.update(issue for end in completions for issue in (end-length+1,end))
        needed=sorted(needed-records.keys()-{None})
        with self.store.connect() as db:
            for offset in range(0,len(needed),900):
                issues=needed[offset:offset+900]
                records.update((r[0],list(r)) for r in db.execute(
                    'SELECT * FROM occurrence_draws WHERE issue IN ('+','.join('?' for _ in issues)+')',issues))
            if any(issue not in records for issue in needed):
                raise ValueError('出现记录历史缺期，等待补齐')
            inserts=[]
            for ordinal,end in enumerate(completions,state['hits']+1):
                inserts.append((config['key'],end,json.dumps(records[end-length+1]),json.dumps(records[end]),
                                end-previous if previous is not None else None,ordinal))
                previous=end
            db.executemany('INSERT INTO occurrence_hits VALUES(?,?,?,?,?,?)',inserts)
            state.update(leg=leg,hits=state['hits']+len(completions),last=records[right],
                         start=records.get(start),previous=records.get(previous))
            db.execute('INSERT OR REPLACE INTO occurrence_checkpoints VALUES(?,?,?)',
                       (config['key'],checkpoint_version(config),json.dumps(state)))

    def detail(self, key, issue):
        """Read only the bounded, genuine draw sequence of a stored completion."""
        if getattr(self.runtime,'history_only',False) and getattr(self.runtime,'seed',None) is None:
            from .condition_universe import universe
            config=universe.get(key)
        else:config = next((c for c in self.runtime.conditions()['conditions'] if c['key'] == key), None)
        config=config or custom_sum_config(key)
        if config is None:
            raise ValueError('所选策略已不在当前组合池中')
        with self.store.connect() as db:
            db.execute('BEGIN')
            hit = db.execute('SELECT * FROM occurrence_hits WHERE key=? AND issue=?', (index_key(config), issue)).fetchone()
            if hit is None:
                raise ValueError('出现记录已更新，请刷新后重试')
            start, end = json.loads(hit['start']), json.loads(hit['end'])
            length=end[0]-start[0]+1
            if length!=len(config['types']) or not config['types']:
                raise ValueError('出现记录范围异常，未显示不完整明细')
            draws = [list(r) for r in db.execute(
                'SELECT * FROM occurrence_draws WHERE issue BETWEEN ? AND ? ORDER BY issue', (start[0], end[0]))]
            if len(draws)!=length or draws[0] != start or draws[-1] != end:
                raise ValueError('开奖明细缺失或已修订，请核对历史数据')
            matches = matching_numbers(tuple(config['types']), tuple(map(str, config['seq'])))
            if any(row[2] not in expected for row,expected in zip(draws,matches,strict=True)):
                raise ValueError('开奖明细与出现记录不一致')
        return dict(index=hit['ordinal'], key=key, issue=issue, draws=draws)

    def result(self, config, limit, *, window=None):
        if window is not None and window not in (0, 50, 100, 200, 500, 1000, 2000):
            raise ValueError('完整间隔样本无效')
        with self.store.connect() as db:
            db.execute('BEGIN')
            state = json.loads(db.execute('SELECT state FROM occurrence_checkpoints WHERE key=?', (index_key(config),)).fetchone()[0])
            from .history_integrity import index_faults
            if index_faults(db,index_key(config),state):
                raise ValueError('出现索引与历史记录不一致，请核对后重建，未显示不完整图表')
            historical_average,historical_maximum=db.execute('SELECT avg(gap),max(gap) FROM occurrence_hits WHERE key=?',
                                                             (index_key(config),)).fetchone()
            sql = 'SELECT * FROM occurrence_hits WHERE key=? ORDER BY issue DESC'
            args = [index_key(config)]
            if window is not None and window > 0:
                # One extra interval supplies the prior mean when a combination
                # completed at the head. Its own interval must not enter that mean.
                sql += ' LIMIT ?'
                args.append(window+1)
            elif window is None and limit:
                sql += ' LIMIT ?'
                args.append(limit)
            hits = [dict(index=r['ordinal'],start=json.loads(r['start']),end=json.loads(r['end']),gap=r['gap']) for r in db.execute(sql,args)]
        hits.reverse()
        observation = None
        if window is not None:
            completed = bool(hits and hits[-1]['end'][0] == state['last'][0])
            prior = hits[:-1] if completed else hits
            if config.get('research1086'):
                recent=hits[-window:];samples=len(recent)
                observation=dict(window=window,samples=samples,intervals=max(0,samples-1),unit='appearances',
                                 sum=recent[-1]['end'][0]-recent[0]['end'][0] if samples and (not window or samples==window) else None)
            else:
                prior_gaps = [r['gap'] for r in prior if r['gap'] is not None]
                if window:prior_gaps=prior_gaps[-window:]
                samples = len(prior_gaps)
                observation = dict(window=window,samples=samples,intervals=samples,
                                   sum=sum(prior_gaps) if samples and (not window or samples==window) else None)
            # The chart and record list contain the latest complete intervals;
            # the additional prior interval is used only for the trigger mean.
            hits = (hits[-window:] if window else hits) if config.get('research1086') else [r for r in hits if r['gap'] is not None]
            if window and not config.get('research1086'):hits=hits[-window:]
            if config.get('research1086') and hits:
                # The gap preceding the first displayed appearance lies
                # outside this selected range and must not enter its chart.
                hits[0]=dict(hits[0],gap=None)
        gaps = [r['gap'] for r in hits if r['gap'] is not None]
        available = state['last'][0]-state['reference']+int(config.get('source')=='zhima')
        result = dict(ready=True, hits=hits, average=sum(gaps)/len(gaps) if gaps else None,
                    historicalAverage=historical_average,historicalMaximum=historical_maximum,
                    multiplier=1/config['theory'], lastHit=state['previous'], last=state['last'],
                    current=state['last'][0]-(state['previous'][0] if state['previous'] else state['reference']),
                    lowerBound=not bool(state['previous']), total=state['hits'], requested=limit,
                    available=available, first=state['reference']+int(config.get('source')!='zhima'), limited=bool(limit and len(hits)<limit),
                    source='历史出现索引', key=config['key'])
        if observation is not None:
            result['observation'] = observation
        return result
