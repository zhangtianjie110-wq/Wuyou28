"""Verify new-condition quotas on a backup of this machine's real history."""
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from strategy_lab.condition_retention import complete_window, semantic_signature
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource

DATA = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
EVIDENCE = ROOT / "condition_population_20261031_evidence"


def evidence_hashes(storage):
    output = {}
    with storage._connect() as db:
        for table in ("condition_predictions", "condition_settlements", "condition_prediction_validity",
                      "prediction_evidence", "condition_prediction_evidence", "condition_input_snapshots"):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                continue
            rows = [tuple(row) for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
            output[table] = {"rows": len(rows), "sha256": hashlib.sha256(
                json.dumps(rows, ensure_ascii=True, default=str).encode()).hexdigest()}
    return output


class SnapshotSource:
    def __init__(self, records, version):
        self.records, self.version, self.calls = records, version, 0

    def backtest_records(self):
        self.calls += 1
        return list(self.records)

    def source_version(self):
        return self.version


def main():
    EVIDENCE.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")
    backup = EVIDENCE / f"strategy_lab_validation_{stamp}.sqlite3"
    with sqlite3.connect(f"file:{(DATA / 'strategy_lab.db').as_posix()}?mode=ro", uri=True) as src:
        with sqlite3.connect(backup) as dst:
            src.backup(dst)
    storage = StrategyLabStorage(backup)
    live = Vip100HistoryDataSource(DATA / "vip100_history_runtime.sqlite3")
    source = SnapshotSource(list(live.backtest_records()), live.source_version())
    assert complete_window(source.records)
    workflow = StrategyLabLiveWorkflow(source, storage)
    before = evidence_hashes(storage)
    display_before = storage.condition_display_ids()
    cleanup = workflow.prune_generated_conditions()
    assert evidence_hashes(storage) == before, "Cleanup altered original prediction/settlement evidence"
    assert storage.condition_display_ids() == display_before
    initial = {semantic_signature(c.params) for c in workflow.load_generated_conditions()}
    batches = []
    seen = set(initial)
    for kind in ("DUAL_COMBINATION", "SIZE_PARITY"):
        for period in ("最近20期", "最近100期"):
            calls = source.calls
            started = time.perf_counter()
            result = workflow.run_generation_batch(limit=100, period=period, condition_type=kind)
            keys = {semantic_signature(c.params) for c in result["conditions"]}
            assert len(keys) == len(result["conditions"]) == 100
            assert not (keys & seen), "Existing rules counted as newly generated"
            assert source.calls - calls == 1, "History reloaded during candidate refill"
            seen.update(keys)
            batches.append({"type": kind, "period": period, "requested": 100,
                            "new_conditions": len(keys), "seconds": round(time.perf_counter()-started, 4),
                            "scan": result["scan_counts"], "history_loads": 1})
    conditions = workflow.load_generated_conditions()
    signatures = Counter(semantic_signature(c.params) for c in conditions)
    metrics = workflow.statistics.calculate_many(conditions, source.records, period="最近100期")
    assert all(item["participation_count"] >= 1 for item in metrics.values())
    assert max(signatures.values()) == 1
    report = {"status": "PASS", "production_writes": False, "validation_db": str(backup),
              "latest_history_issue": source.records[-1]["issue_no"], "cleanup": cleanup,
              "original_evidence_unchanged_by_cleanup": True, "display_ids_preserved": True,
              "before_active": len(initial), "after_active": len(conditions), "batches": batches,
              "zero_participation": 0, "duplicate_rules": 0}
    (EVIDENCE / "generation_verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
