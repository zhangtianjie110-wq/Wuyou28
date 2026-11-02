"""Read-only comparison of rule parameters and actual per-issue behavior."""
from collections import defaultdict
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.vip100_history import Vip100HistoryDataSource
from strategy_lab.rules import normalize_condition_type, normalize_prediction, predict_for_row
from app.auto_backtest import convert_prediction

EVIDENCE = ROOT / "condition_behavior_20261031_evidence"


def main():
    EVIDENCE.mkdir(exist_ok=True)
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    workflow = StrategyLabLiveWorkflow(source, storage)
    conditions = workflow.load_generated_conditions(1000000)
    display = storage.condition_display_ids()
    records = list(source.backtest_records())
    evaluator = StrategyEvaluator(shared_history=records)
    converted = convert_prediction(records[-1])
    metrics = workflow.statistics.calculate_many(conditions, records, period="最近100期", persist=False)
    groups = defaultdict(list)
    examples = {}
    selected = {"C2063", "C2177", "C2368", "C2018", "C2043", "C2190", "C2040", "C2310", "C2372", "C1440", "C1540"}
    started = time.perf_counter()
    for condition in conditions:
        item = metrics[condition.condition_id]
        kind = normalize_condition_type(condition.params.get("condition_type"))
        observations = tuple((str(r["issue_no"]), normalize_prediction(kind, r["prediction"])) for r in item["records"])
        prediction = predict_for_row(kind, converted, condition.params) if evaluator.latest_row_triggers(records, condition) else None
        key = (condition.data_source, kind, observations, prediction)
        groups[key].append(display[condition.condition_id])
        if display[condition.condition_id] in selected:
            older = workflow.statistics._from_details(condition, evaluator.backtest(records, condition, period="全部历史")["details"], "全部历史")
            examples[display[condition.condition_id]] = {"id": condition.condition_id, "params": dict(condition.params),
                "recent_records": item["records"], "all_records": older["records"], "next_prediction": prediction}
    repeats = [items for items in groups.values() if len(items) > 1]
    report = {"active": len(conditions), "latest_issue": records[-1]["issue_no"], "history_rows": len(records),
              "behavior_duplicates_100_plus_current": sum(len(items)-1 for items in repeats),
              "distinct_behaviors_100_plus_current": len(groups), "groups": repeats, "examples": examples,
              "seconds": round(time.perf_counter()-started, 3)}
    (EVIDENCE / "audit_before.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("examples", "groups")}, ensure_ascii=True))
    print(json.dumps({"selected_groups": [g for g in repeats if set(g) & selected]}, ensure_ascii=True))


if __name__ == "__main__":
    main()
