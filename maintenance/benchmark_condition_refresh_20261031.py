"""Read live history; benchmark only a SQLite backup and disposable stores."""
from pathlib import Path
import json
import os
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.services import StatisticsService, PredictionService
from tests.test_condition_refresh_performance import FullHistoryEvaluator

output = ROOT / 'condition_refresh_perf_20261031_evidence'
output.mkdir(exist_ok=True)
live = Path(os.environ['LOCALAPPDATA']) / '无忧28' / 'data'
clone = output / 'lab_snapshot.db'
with sqlite3.connect((live / 'strategy_lab.db').as_uri() + '?mode=ro', uri=True) as src:
    with sqlite3.connect(clone) as dst:
        src.backup(dst)
source = Vip100HistoryDataSource(live / 'vip100_history_runtime.sqlite3')
storage = StrategyLabStorage(clone)
workflow = StrategyLabLiveWorkflow(source, storage)
conditions = workflow.load_generated_conditions()
records = list(source.backtest_records())
report = {'conditions': len(conditions), 'history_rows': len(records),
          'latest_issue': records[-1]['issue_no'], 'timings': {}}
def timed(label, callback):
    start = time.perf_counter()
    value = callback()
    report['timings'][label] = round(time.perf_counter() - start, 4)
    print(label, report['timings'][label], flush=True)
    return value
print('dataset', report['conditions'], report['history_rows'], flush=True)
with storage._connect() as connection:
    from strategy_lab.prediction_integrity import validity_records
    flagged = validity_records(connection)
reference = FullHistoryEvaluator()
def baseline():
    result = {}
    for condition in conditions:
        excluded = {issue for cid, issue in flagged if cid == condition.condition_id}
        raw = reference.backtest(records, condition, period=100, excluded_issues=excluded)
        result[condition.condition_id] = StatisticsService._from_details(condition, raw['details'], 100)
    return result
before = timed('full_history_statistics', baseline)
after = timed('batched_statistics', lambda: workflow.statistics.calculate_many(conditions, records, period=100))
assert before == after, 'canonical statistics changed'
report['statistics_identical'] = True
timed('cached_display_snapshot', lambda: workflow.cached_statistics_for_conditions(conditions, period=100))
timed('recovery_on_snapshot', workflow.recover_closed_loop)
timed('repeated_recovery', workflow.recover_closed_loop)

# Recreate identical current prediction work in two disposable stores.
for mode in ('individual', 'batch'):
    path = output / (mode + '_predictions.db')
    if path.exists():
        raise RuntimeError('benchmark destination already exists: ' + str(path))
    target_storage = StrategyLabStorage(path)
    target_storage.save_generated_conditions(conditions, test_period=100)
    predictor = PredictionService(target_storage, source)
    if mode == 'individual':
        def run():
            return {c.condition_id: predictor.predict(c, records=records) for c in conditions}
    else:
        def run():
            return predictor.predict_many(conditions, records=records)
    result = timed(mode + '_predictions', run)
    if mode == 'individual':
        old_predictions = result
    else:
        assert old_predictions == result, 'current predictions changed'
report['predictions_identical'] = True
(output / 'benchmark.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
print(json.dumps(report, ensure_ascii=True), flush=True)
