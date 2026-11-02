"""Verify cleanup/refill on a consistent backup, or apply cleanup locally."""
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance.verify_condition_population_20261031 import DATA, SnapshotSource, evidence_hashes
from strategy_lab.condition_retention import BehaviorSnapshot, complete_window
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource

EVIDENCE = ROOT / "condition_behavior_20261031_evidence"


def check_population(workflow, records):
    conditions = workflow.load_generated_conditions(1_000_000)
    metrics = workflow.statistics.calculate_many(conditions, records, period="最近100期", persist=False)
    snapshot = BehaviorSnapshot(records)
    keys = [snapshot.signature(c, metrics[c.condition_id]) for c in conditions]
    assert all(keys) and len(keys) == len(set(keys))
    assert all(m["participation_count"] > 0 for m in metrics.values())
    return len(conditions)


def main():
    EVIDENCE.mkdir(exist_ok=True)
    apply = "--apply" in sys.argv
    backup = EVIDENCE / f"strategy_lab_{'before_cleanup' if apply else 'validation'}_{datetime.now():%H%M%S}.sqlite3"
    with sqlite3.connect(f"file:{(DATA / 'strategy_lab.db').as_posix()}?mode=ro", uri=True) as src:
        with sqlite3.connect(backup) as dst:
            src.backup(dst)
    storage = StrategyLabStorage(DATA / "strategy_lab.db" if apply else backup)
    live = Vip100HistoryDataSource(DATA / "vip100_history_runtime.sqlite3")
    source = SnapshotSource(list(live.backtest_records()), live.source_version())
    assert complete_window(source.records)
    workflow = StrategyLabLiveWorkflow(source, storage)
    initial = len(workflow.load_generated_conditions(1_000_000))
    evidence_before = evidence_hashes(storage)
    display_before = storage.condition_display_ids()
    started = time.perf_counter()
    cleanup = workflow.prune_generated_conditions()
    assert evidence_hashes(storage) == evidence_before
    assert storage.condition_display_ids() == display_before
    after_cleanup = check_population(workflow, source.records)
    batches = []
    if not apply:
        for kind in ("DUAL_COMBINATION", "SIZE_PARITY"):
            for period in ("最近20期", "最近100期"):
                before = len(workflow.load_generated_conditions(1_000_000))
                begin = time.perf_counter()
                result = workflow.run_generation_batch(limit=100, period=period, condition_type=kind)
                assert len(result["conditions"]) == 100
                assert check_population(workflow, source.records) == before+100
                batches.append({"type": kind, "period": period, "added": 100,
                    "seconds": round(time.perf_counter()-begin, 3), "scan": result["scan_counts"]})
    final = check_population(workflow, source.records)
    report = {"status": "PASS", "production_writes": apply, "backup": str(backup),
              "latest_issue": source.records[-1]["issue_no"], "before": initial, "cleanup": cleanup,
              "after_cleanup": after_cleanup, "final": final, "zero_participation": 0,
              "behavior_duplicates": 0, "evidence_preserved_by_cleanup": True, "display_ids_preserved": True,
              "batches": batches, "seconds": round(time.perf_counter()-started, 3)}
    (EVIDENCE / ("cleanup_applied.json" if apply else "verification.json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
