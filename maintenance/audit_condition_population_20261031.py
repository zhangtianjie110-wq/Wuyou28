"""Read-only audit of the current active conditions and retention blockers."""
import json
import os
from pathlib import Path
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.condition_retention import complete_window, zero_participation_ids, semantic_signature
from strategy_lab.prediction_integrity import validity_records
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    workflow = StrategyLabLiveWorkflow(source, storage)
    conditions = workflow.load_generated_conditions()
    records = list(source.backtest_records())
    metrics = workflow.statistics.calculate_many(conditions, records, period="最近100期", persist=False)
    with storage._connect() as db:
        flags = validity_records(db)
        retired = dict(db.execute("SELECT reason, COUNT(*) FROM retired_generated_conditions GROUP BY reason"))
    display = storage.condition_display_ids()
    eligible = set(zero_participation_ids(conditions, metrics, records, flags))
    zeros = [{"id": c.condition_id, "display": display[c.condition_id], "params": dict(c.params),
              "metrics": metrics[c.condition_id], "eligible": c.condition_id in eligible,
              "flags": [issue for cid, issue in flags if cid == c.condition_id]}
             for c in conditions if metrics[c.condition_id]["participation_count"] == 0]
    counts = Counter(semantic_signature(c.params, c.data_source) for c in conditions)
    report = {"active": len(conditions), "latest_issue": records[-1]["issue_no"],
              "complete100": bool(complete_window(records)), "retired": retired,
              "zero_count": len(zeros), "zero_conditions": zeros,
              "duplicate_rules": sum(n - 1 for n in counts.values()),
              "types": dict(Counter(c.params["condition_type"] for c in conditions))}
    evidence = ROOT / "condition_population_20261031_evidence"
    evidence.mkdir(exist_ok=True)
    output_name = sys.argv[1] if len(sys.argv) > 1 else "audit_before.json"
    (evidence / output_name).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "zero_conditions"},
                     ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
