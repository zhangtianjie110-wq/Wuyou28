"""Compare one-draw appends with the sealed R78 implementation on isolated rows."""
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import sqlite3
import statistics
import time
from types import SimpleNamespace

from webapp.catalog_history_stats import CatalogHistoryStats


def test_append_equivalence_and_measurement(tmp_path):
    root=Path(__file__).absolute().parents[3]
    old_path=root/'maintenance/website-page-latency-20261208-r78/delivery/payload/webapp/catalog_history_stats.py'
    spec=importlib.util.spec_from_file_location('webapp._r78_statistics',old_path)
    old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    database=tmp_path/'history.sqlite3'
    @contextmanager
    def connect():
        with sqlite3.connect(database) as db:yield db
    rng=random.Random(6228)
    with connect() as db:
        db.execute('CREATE TABLE occurrence_draws(issue INTEGER PRIMARY KEY,number TEXT)')
        db.executemany('INSERT INTO occurrence_draws VALUES(?,?)',
                       ((i,'+'.join(str(rng.randrange(10)) for _ in range(3))) for i in range(1,500001)))
    def engine(cls,name):
        folder=tmp_path/name;folder.mkdir()
        return cls(SimpleNamespace(store=SimpleNamespace(root=folder,connect=connect),runtime=SimpleNamespace()))
    before,after=engine(old.CatalogHistoryStats,'before'),engine(CatalogHistoryStats,'after')
    for instance in (before,after):instance._scan()
    assert before.snapshot==after.snapshot
    timings={'before':[],'after':[]}
    for issue in range(500001,500006):
        with connect() as db:db.execute('INSERT INTO occurrence_draws VALUES(?,?)',(issue,'1+2+3'))
        for name,instance in (('before',before),('after',after)):
            started=time.perf_counter();instance._scan();timings[name].append((time.perf_counter()-started)*1000)
        assert before.snapshot==after.snapshot and before.state==after.state
    digest=lambda value:hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    # All history rows remain unchanged by either reader.
    with connect() as db:rows=digest(list(db.execute('SELECT * FROM occurrence_draws ORDER BY issue')))
    report=dict(passed=True,synthetic_draws=500005,appends=5,
                before_ms=timings['before'],after_ms=timings['after'],
                median_before_ms=statistics.median(timings['before']),median_after_ms=statistics.median(timings['after']),
                results_sha256=digest(after.snapshot),state_sha256=digest(after.state),rows_sha256=rows,
                limitation='Isolated synthetic data; includes checkpoint writing, excludes production network and source synchronization.')
    if output:=os.environ.get('W28_OPT_EVIDENCE'):
        folder=Path(output);folder.mkdir(parents=True,exist_ok=True)
        (folder/'statistics-performance.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
