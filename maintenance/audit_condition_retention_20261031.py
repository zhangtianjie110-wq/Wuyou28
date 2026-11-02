"""Audit actual local condition rules read-only, optionally back up and clean."""
from __future__ import annotations
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.condition_retention import complete_window, semantic_signature, zero_participation_ids
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.prediction_integrity import validity_records
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    output_dir = ROOT / "condition_retention_20261031_evidence"
    output_dir.mkdir(exist_ok=True)
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    db_path = data / "strategy_lab.db"
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    storage = ReadOnlyStorage(db_path)
    workflow = StrategyLabLiveWorkflow(source, storage)
    conditions = workflow.load_generated_conditions()
    records = list(source.backtest_records())
    started = time.perf_counter()
    metrics = workflow.statistics.calculate_many(conditions, records, period="最近100期", persist=False)
    with storage._connect() as db:
        flags = validity_records(db)
    zero_ids = zero_participation_ids(conditions, metrics, records, flags)
    grouped = {}
    for condition in conditions:
        grouped.setdefault(semantic_signature(condition.params), []).append(condition.condition_id)
    duplicates = [ids for ids in grouped.values() if len(ids) > 1]
    result = {
        "at": datetime.now().astimezone().isoformat(), "applied": args.apply,
        "conditions_before": len(conditions), "history_rows": len(records),
        "latest_issue": records[-1]["issue_no"], "complete_100_window": bool(complete_window(records)),
        "zero_participation_count": len(zero_ids), "zero_ids": zero_ids,
        "duplicate_groups": duplicates, "duplicate_count": sum(len(ids)-1 for ids in duplicates),
        "calculation_seconds": round(time.perf_counter()-started, 3),
    }
    if args.apply:
        backup = output_dir / ("strategy_lab_before_cleanup_" + datetime.now().strftime("%H%M%S") + ".sqlite3")
        with sqlite3.connect(db_path) as src, sqlite3.connect(backup) as target:
            src.backup(target)
        storage = StrategyLabStorage(db_path)
        ids_before = storage.condition_display_ids()
        with storage._connect() as db:
            evidence_before = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                               for name in ("condition_predictions", "condition_settlements", "condition_prediction_evidence", "condition_input_snapshots")}
        result["backup"] = str(backup)
        result["removed"] = StrategyLabLiveWorkflow(source, storage).prune_generated_conditions()
        remaining = storage.list_generated_conditions()
        keys = [semantic_signature(item["condition_params"]) for item in remaining]
        assert len(keys) == len(set(keys))
        assert not (set(zero_ids) & {item["condition_id"] for item in remaining})
        assert storage.condition_display_ids() == ids_before
        with storage._connect() as db:
            evidence_after = {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                              for name in evidence_before}
        assert evidence_before == evidence_after
        result.update(conditions_after=len(remaining), evidence_counts=evidence_after, stable_display_ids=True, status="PASS")
    path = output_dir / ("cleanup.json" if args.apply else "audit.json")
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in {"zero_ids", "duplicate_groups"}}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
