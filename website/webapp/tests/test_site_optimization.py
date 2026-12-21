"""Ranges keep their preceding draw; bundles retain cache and update semantics."""
import gzip
import hashlib
import json
import re
from types import SimpleNamespace

import pytest
from fastapi import FastAPI,HTTPException
from starlette.testclient import TestClient

from .test_combination_runtime import runtime


def test_every_history_range_is_exact_suffix_with_reference_and_delta(runtime):
    runner,store,_,_=runtime
    runner.refresh()
    rows=[[i,'2026-11-12 00:00:00','1+2+3',6] for i in range(1,100002)]
    with store.connect() as db:
        db.execute('DELETE FROM combination_history')
        db.executemany('INSERT INTO combination_history VALUES(?,?,?,?)',rows)
    for count in (5000,10000,20000,50000,100000):
        result=runner.history(count=count)
        assert result['rows']==rows[-count:]
        assert result['previous']==rows[-count-1]
        assert result['first']==rows[-count][0] and result['available']==100000
        delta=runner.history(after=100000,count=count)
        assert delta['delta'] and delta['previous']==rows[-2] and delta['rows']==rows[-1:]
        assert runner.history(after=100001,count=count)['rows']==[]
        fallback=runner.history(after=1,count=count)
        if count<100000:
            assert not fallback['delta'] and fallback['rows']==rows[-count:]
    with pytest.raises(ValueError):runner.history(count=4999)
