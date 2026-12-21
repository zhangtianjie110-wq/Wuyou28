"""Read-only, shared full-history statistics for every reference condition.

One sliding pass counts all routes; append updates only process new draws.
The disposable JSON checkpoint is separate from account and order databases.
"""
import json
import logging
import os
import threading
import time
from bisect import bisect_left
from collections import Counter

from .condition_universe import universe

SUM_SIZE = 28**2
SIZE = SUM_SIZE + 28**3
HISTORY_WINDOWS = (0, 50000, 100000, 200000, 500000, 1000000)


def route_index(config):
    legs = len(config['seq'])
    if legs not in (2, 3) or config['types'] != ['sum'] * legs:
        raise ValueError('Only current two/three-leg sums have catalog statistics')
    code = 0
    for value in config['seq']:
        code = code * 28 + int(value)
    return code + (SUM_SIZE if legs == 3 else 0)


class CatalogHistoryStats:
    def __init__(self, catalog, window=0):
        if window not in HISTORY_WINDOWS:
            raise ValueError('统计期数无效')
        self.catalog = catalog
        self.window = window
        suffix = f'-{window}' if window else ''
        self.path = catalog.store.root / f'condition-history-stats-sum1000-v1{suffix}.json'
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker = None
        self.state = None
        self.snapshot = None
        self.signature = None
        self.source_signature = None
        self.generation = 0
        self._share_snapshot = None
        self._share_cache = {}
        self.routes = [(key, route_index(c)) for key, c in universe.items()]
        self.published = threading.Event()

    def with_multiple(self, snapshot, multiple):
        if multiple == 2.5:
            return snapshot
        with self.lock:
            if snapshot is not self.snapshot:
                return None
            if self._share_snapshot is not snapshot:
                self._share_snapshot = snapshot
                self._share_cache.clear()
            if multiple in self._share_cache:
                return self._share_cache[multiple]
            state = self.state  # Published aggregates are immutable.
        result = {key: dict(snapshot[key], intervalShare=(
            100 * sum(n for gap,n in state['gaps'][slot].items()
                      if int(gap) <= multiple * snapshot[key]['averageOmission']) / (state['counts'][slot]-1)
            if snapshot[key]['averageOmission'] else None)) for key,slot in self.routes}
        with self.lock:
            if snapshot is self.snapshot and self._share_snapshot is snapshot:
                self._share_cache[multiple] = result
                if len(self._share_cache) > 16:
                    self._share_cache.pop(next(iter(self._share_cache)))
        return result

    def request(self):
        runtime = self.catalog.runtime
        blocker=getattr(self.catalog.store,'history_blocker',lambda:None)()
        historical=getattr(runtime,'analysis_status',lambda:{})().get('historicalOnly',False)
        # A matching old head does not prove that live history is complete.
        # Never publish yesterday's validated counters as current during a gap.
        if (blocker or (not historical and (getattr(runtime, 'history_error', None) or
                not getattr(runtime, 'report', {'ready': True}).get('ready')))):
            return None
        index = getattr(runtime, 'occurrence_index', None)
        head = getattr(runtime, 'history_version', None)
        if index is None or head is None:
            return None
        if index.source_signature is None or str(index.source_signature[0]) != str(head):
            index.sync_in_background()
            return None
        # A periodic no-op validation does not invalidate an already validated
        # snapshot. A new issue or changed archive must still wait for its sync.
        if index.archive_stamp() != index.source_signature[1]:
            index.sync_in_background()
            return None
        with self.lock:
            if (self.signature is not None and str(self.signature[1]) == str(head)
                    and self.source_signature == index.source_signature):
                return self.snapshot
            if index.sync_job is not None and not index.sync_job.done():
                return None
            if not self.stop.is_set() and (self.worker is None or not self.worker.is_alive()):
                self.published.clear()
                self.worker = threading.Thread(target=self._build, name='catalog-history-stats', daemon=True)
                self.worker.start()
        # A warm append normally completes within one request; cold scans stay asynchronous.
        if self.published.wait(.05):
            with self.lock:
                if self.source_signature == index.source_signature and str(self.signature[1]) == str(head):
                    return self.snapshot
        return None

    def close(self):
        self.stop.set()
        if self.worker is not None:
            self.worker.join()

    def _build(self):
        try:
            self._scan()
        except Exception:
            logging.getLogger(__name__).exception('Full-history condition statistics failed')

    def _scan(self):
        from .combination_occurrences import raw_bounds
        index = getattr(self.catalog.runtime, 'occurrence_index', None)
        source_signature = index.source_signature if index is not None else None
        with self.catalog.store.connect() as db:
            db.execute('BEGIN')
            first, last, total = raw_bounds(db)
            if first is None or last-first+1 != total:
                return
            if getattr(self.catalog.runtime, 'requires_full_occurrence_history', False) and first != 1:
                return
            if self.window:
                first = max(first, last-self.window+1)
                total = last-first+1
            state = self.state
            in_memory = state is not None
            if state is None:
                try:
                    state = json.loads(self.path.read_bytes())
                except (OSError, ValueError):
                    state = None
            # Raw history is validated by OccurrenceIndex before requests. Also
            # compare checkpoint boundary rows when loading a saved aggregate.
            valid = (isinstance(state, dict) and state.get('version') == (7 if self.window else 6)
                     and isinstance(state.get('first'),int) and state['first'] <= first
                     and (self.window or state['first'] == first) and isinstance(state.get('last'), int)
                     and first + (2 if self.window else 0) <= state['last'] <= last
                     and isinstance(state.get('tail'), list) and len(state['tail']) == 2
                     and all(isinstance(v,int) and v>=0 for v in state['tail'])
                     and state['tail'][0]<28**3 and state['tail'][1]<=3
                     and (in_memory or (all(isinstance(state.get(n), list) and len(state[n]) == SIZE
                             and all(isinstance(v,int) and v>=0 for v in state[n])
                             for n in ('counts', 'first_hits', 'last_hits', 'last_gaps'))
                     and isinstance(state.get('gaps'), list) and len(state['gaps']) == SIZE
                     and all(isinstance(h, dict) and all(k.isdigit() and int(k)>0 and type(v) is int and v>0 for k,v in h.items()) for h in state['gaps']))))
            if valid and state['last'] == last and state.get('source_token') != repr(source_signature):
                valid = False
            if valid and self.window:
                hits = state.get('hits')
                valid = isinstance(hits,dict) and set(hits) == {str(slot) for _,slot in self.routes}
                if valid and state is not self.state:
                    valid = all(isinstance(h,list) and len(h)==state['counts'][int(slot)]
                                and all(type(issue) is int and state['first']+(1 if int(slot)<SUM_SIZE else 2)<=issue<=state['last'] for issue in h)
                                and all(a<b for a,b in zip(h,h[1:])) for slot,h in hits.items())
                    if valid:
                        valid = all(state['first_hits'][int(slot)]==(h[0] if h else 0)
                                    and state['last_hits'][int(slot)]==(h[-1] if h else 0)
                                    and state['last_gaps'][int(slot)]==(h[-1]-h[-2] if len(h)>1 else 0)
                                    and state['gaps'][int(slot)]==dict(Counter(str(b-a) for a,b in zip(h,h[1:])))
                                    for slot,h in hits.items())
            if valid:
                edge = [list(r) for r in db.execute(
                    'SELECT issue,number FROM occurrence_draws WHERE issue=? OR issue=? ORDER BY issue',
                    (state['first'], state['last']))]
                valid = edge == state.get('edges')
            if valid:
                state = dict(state, **{n: state[n].copy() for n in ('counts', 'first_hits', 'last_hits', 'last_gaps')}, gaps=state['gaps'].copy())
                if self.window:
                    state['hits'] = state['hits'].copy()
                after = state['last']
                sums, run = state['tail']
            else:
                state = dict(version=7 if self.window else 6, first=first, counts=[0]*SIZE,
                             first_hits=[0]*SIZE, last_hits=[0]*SIZE, last_gaps=[0]*SIZE, gaps=[{} for _ in range(SIZE)])
                if self.window:
                    state['hits'] = {str(slot): [] for _,slot in self.routes}
                after = first-1
                sums = run = 0
            counts, begins, ends = (state[n] for n in ('counts', 'first_hits', 'last_hits'))
            copied = set()
            copied_gaps = set()
            def writable_gaps(slot):
                if valid and slot not in copied_gaps:
                    state['gaps'][slot] = state['gaps'][slot].copy()
                    copied_gaps.add(slot)
                return state['gaps'][slot]
            if self.window:
                for name,hits in state['hits'].items():
                    slot = int(name)
                    expired = bisect_left(hits, first+(1 if slot<SUM_SIZE else 2))
                    if not expired:
                        continue
                    histogram = writable_gaps(slot)
                    for n in range(min(expired,len(hits)-1)):
                        gap = str(hits[n+1]-hits[n])
                        histogram[gap] -= 1
                        if not histogram[gap]: del histogram[gap]
                    hits = state['hits'][name] = hits[expired:]
                    copied.add(name)
                    counts[slot] = len(hits)
                    begins[slot] = hits[0] if hits else 0
                    ends[slot] = hits[-1] if hits else 0
                    state['last_gaps'][slot] = hits[-1]-hits[-2] if len(hits)>1 else 0
            values = {f'{a}+{b}+{c}': a+b+c
                      for a in range(10) for b in range(10) for c in range(10)}
            cursor = db.execute('SELECT issue,number FROM occurrence_draws WHERE issue>? AND issue<=? ORDER BY issue', (after,last))
            yield_at = time.monotonic() + .05
            while batch := cursor.fetchmany(4096):
                if self.stop.is_set():
                    return
                for issue, number in batch:
                    if issue != after+1:
                        raise ValueError('History gap during condition statistics')
                    value = values[number]
                    sums = (sums % 784)*28+value
                    run += 1
                    slots = []
                    if run >= 2:
                        slots.append(sums % 784)
                    if run >= 3:
                        slots.append(SUM_SIZE + sums)
                    for slot in slots:
                        if self.window:
                            name = str(slot)
                            if name not in state['hits'] or issue < first+(1 if slot<SUM_SIZE else 2):
                                continue
                            if name not in copied:
                                state['hits'][name] = state['hits'][name].copy()
                                copied.add(name)
                            state['hits'][name].append(issue)
                        if counts[slot]:
                            gap = issue - ends[slot]
                            state['last_gaps'][slot] = gap
                            histogram = writable_gaps(slot)
                            histogram[str(gap)] = histogram.get(str(gap), 0) + 1
                        if counts[slot] == 0:
                            begins[slot] = issue
                        counts[slot] += 1
                        ends[slot] = issue
                    after = issue
                # Windows may round a 1ms event wait up to a whole timer tick.
                # Yield by elapsed work, rather than sleeping after every small
                # batch; cancellation is still checked before every batch.
                if time.monotonic() >= yield_at:
                    if self.stop.wait(.001):
                        return
                    yield_at = time.monotonic() + .05
            state.update(first=first, last=last, total=total, tail=[sums,min(run,3)], source_token=repr(source_signature),
                         edges=[list(r) for r in db.execute(
                             'SELECT issue,number FROM occurrence_draws WHERE issue=? OR issue=? ORDER BY issue',
                             (first,last))])
        snapshot = {}
        for key, slot in self.routes:
            average = (ends[slot]-begins[slot])/(counts[slot]-1) if counts[slot]>1 else None
            current = last-ends[slot] if counts[slot] else total
            unchanged = valid and in_memory and not self.window and counts[slot] == self.state['counts'][slot]
            share = (self.snapshot[key]['intervalShare'] if unchanged else
                     100*sum(n for gap,n in state['gaps'][slot].items() if int(gap)<=2.5*average)/(counts[slot]-1) if average else None)
            snapshot[key] = dict(appearanceCount=counts[slot], averageOmission=average, currentOmission=current,
                intervalShare=share,
                previousMultiple=state['last_gaps'][slot]/average if average else None,
                currentMultiple=current/average if average else None)
        if self.stop.is_set():
            return
        # Publish the complete immutable result before persisting its disposable checkpoint.
        with self.lock:
            self.state = state
            self.snapshot = snapshot
            self.signature = (first,last,total)
            self.source_signature = source_signature
            self.generation += 1
            self.published.set()
        temporary = self.path.with_suffix('.tmp')
        try:
            temporary.write_text(json.dumps(state, separators=(',',':')), encoding='utf-8')
            os.replace(temporary,self.path)
        except OSError:
            logging.getLogger(__name__).warning('Could not save disposable condition statistics cache')
