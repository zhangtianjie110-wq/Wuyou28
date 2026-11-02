"""Read-only local software audit. Never initialize a production database."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.integration.models import IntegrationPaths
from app.integration.vip100_repository import Vip100Repository
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.condition_retention import BehaviorSnapshot
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    output = ROOT / "software_audit_20261101"
    output.mkdir(exist_ok=True)
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    report = {"checked_at": datetime.now().astimezone().isoformat(), "production_writes": False}
    databases = {}
    for name in ("le28.db", "strategy_lab.db", "vip100_history_runtime.sqlite3"):
        path = data / name
        started = time.perf_counter()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            details = {"size_mb": round(path.stat().st_size / 1024**2, 2),
                       "journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0],
                       "quick_check": [row[0] for row in db.execute("PRAGMA quick_check")],
                       "tables": [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]}
            if name == "le28.db":
                issues = [int(row[0]) for row in db.execute("SELECT nbr FROM yu28_draws ORDER BY length(nbr),nbr")]
                details.update(rows=len(issues), latest_issue=issues[-1],
                               recent_5000_gaps=sum(max(0, b-a-1) for a,b in zip(issues[-5000:],issues[-4999:])))
            if name == "strategy_lab.db":
                details["row_counts"] = {table: db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                    for table in ("condition_input_snapshots", "condition_prediction_evidence", "condition_statistics",
                                  "condition_predictions", "generated_conditions", "retired_generated_conditions")}
                details["snapshot_text_mb"] = round(db.execute(
                    "SELECT COALESCE(SUM(length(input_records)),0) FROM condition_input_snapshots").fetchone()[0]/1024**2,2)
            details["seconds"] = round(time.perf_counter()-started,3)
            databases[name] = details
    report["databases"] = databases
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    workflow = StrategyLabLiveWorkflow(source, storage)
    conditions = workflow.load_generated_conditions(1_000_000)
    records = source.backtest_records()
    metrics = workflow.statistics.calculate_many(conditions, records, period="最近100期", persist=False)
    snapshot = BehaviorSnapshot(records, storage.prediction_validities())
    keys = [snapshot.signature(c, metrics[c.condition_id]) for c in conditions]
    rates = [m["accuracy"] for m in metrics.values() if m["accuracy"] is not None]
    report["conditions"] = {"active": len(conditions), "latest_history": records[-1]["issue_no"],
        "zero_participation_100": sum(m["participation_count"] == 0 for m in metrics.values()),
        "behavior_duplicates": sum(n-1 for key,n in Counter(keys).items() if key is not None),
        "mean_per_condition_accuracy": round(sum(rates)/len(rates),2) if rates else None,
        "warning": "retrospective, selected conditions; not independent forward validation"}
    paths = IntegrationPaths.from_environment()
    repository = Vip100Repository(paths.vip100_production, paths.vip100_hash_status,
                                 paths.strategy_db, draw_db=data / "le28.db")
    issues = repository.list_issues(100)
    started = time.perf_counter()
    single = [repository.get(issue) for issue in issues]
    single_seconds = time.perf_counter()-started
    started = time.perf_counter()
    batch = repository.get_many(issues)
    batch_seconds = time.perf_counter()-started
    report["home_read"] = {"issues": len(issues), "single_query_count": len(issues),
        "batch_query_count": 1, "single_seconds": round(single_seconds,4),
        "batch_seconds": round(batch_seconds,4), "identical_results": tuple(single) == batch,
        "latest_prediction_issue": batch[0].issue if batch else None}
    (output / "readonly_audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__ == "__main__":
    main()
