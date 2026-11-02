"""Back up and apply the audited zero-participation cleanup locally."""
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance.verify_condition_population_20261031 import DATA, EVIDENCE, evidence_hashes
from strategy_lab.condition_retention import semantic_signature
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    EVIDENCE.mkdir(exist_ok=True)
    path = DATA / "strategy_lab.db"
    backup = EVIDENCE / f"strategy_lab_before_cleanup_{datetime.now():%H%M%S}.sqlite3"
    with sqlite3.connect(path) as src:
        with sqlite3.connect(backup) as dst:
            src.backup(dst)
    storage = StrategyLabStorage(path)
    source = Vip100HistoryDataSource(DATA / "vip100_history_runtime.sqlite3")
    workflow = StrategyLabLiveWorkflow(source, storage)
    before = evidence_hashes(storage)
    ids = storage.condition_display_ids()
    initial_count = len(workflow.load_generated_conditions())
    removed = workflow.prune_generated_conditions()
    assert evidence_hashes(storage) == before
    assert storage.condition_display_ids() == ids
    conditions = workflow.load_generated_conditions()
    records = list(source.backtest_records())
    metrics = workflow.statistics.calculate_many(conditions, records, period="最近100期")
    assert all(item["participation_count"] > 0 for item in metrics.values())
    assert len(conditions) == len({semantic_signature(c.params) for c in conditions})
    report = {"status": "PASS", "backup": str(backup), "before_active": initial_count,
              "removed": removed, "after_active": len(conditions), "zero_participation": 0,
              "duplicate_rules": 0, "original_evidence_unchanged": True,
              "display_ids_preserved": True, "latest_history_issue": records[-1]["issue_no"]}
    (EVIDENCE / "cleanup_applied.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
