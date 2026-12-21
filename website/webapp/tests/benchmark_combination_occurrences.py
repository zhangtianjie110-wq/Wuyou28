"""Manual synthetic scale check; this never creates real draw history.

Run: python -m webapp.tests.benchmark_combination_occurrences
"""
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

from webapp.combination_occurrences import OccurrenceIndex
from webapp.store import WebStore


def benchmark(count=1_000_000):
    with TemporaryDirectory(prefix='w28-occurrence-scale-') as tmp:
        root = Path(tmp)
        archive = root/'archive.sqlite3'
        base = datetime(2020,1,1)
        def row(i):
            digits = f'{i%1000:03d}'
            return [i,(base+timedelta(seconds=i)).isoformat(' '),
                    '+'.join(digits),sum(map(int,digits))]
        with closing(sqlite3.connect(archive)) as db, db:
            db.execute('CREATE TABLE draws(issue INTEGER PRIMARY KEY,draw_time TEXT,number TEXT,total INTEGER)')
            db.executemany('INSERT INTO draws VALUES(?,?,?,?)',(row(i) for i in range(1,count+1)))
        store = WebStore(root/'data');store.full_history_path = archive
        config = dict(key='triple:999',types=['triple'],seq=['999'],theory=.001)
        data = [row(count-1),row(count)]
        runtime = SimpleNamespace(store=store,conditions=lambda:{'conditions':[config]},
                                  _history_seed=lambda:data,
                                  history=lambda after=None:dict(previous=data[0],rows=data[1:],last=data[-1][0]))
        index = OccurrenceIndex(runtime)
        try:
            start = time.perf_counter();index.build(config)
            initial = time.perf_counter()-start
            result = index.result(config,100)
            assert result['total'] == count//1000 and len(result['hits']) == 100
            assert result['average'] == 1000
            with closing(sqlite3.connect(archive)) as db, db:
                db.execute('INSERT INTO draws VALUES(?,?,?,?)',row(count+1))
            data[:] = [row(count),row(count+1)]
            start = time.perf_counter();index.build(config)
            incremental = time.perf_counter()-start
            result = index.result(config,100)
            assert result['total'] == count//1000 and result['current'] == 2
            return dict(fixture='synthetic benchmark; not actual draw history',draws=count,
                        firstBuildSeconds=round(initial,3),appendOneSeconds=round(incremental,3),
                        occurrences=result['total'],returned=len(result['hits']))
        finally:
            index.executor.shutdown(wait=True)


if __name__ == '__main__':
    output = benchmark()
    target = Path('previews/combination-expansion-4000/occurrence-scale.json')
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(output,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(output))
