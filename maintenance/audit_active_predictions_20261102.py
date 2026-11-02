"""Read-only, per-condition verification of live predictions and recent replay."""
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.auto_backtest import convert_prediction
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
from strategy_lab.condition_retention import BehaviorSnapshot
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.models import StrategyCondition
from strategy_lab.prediction_integrity import canonical, validity_records
from strategy_lab.rules import predict_for_row
from strategy_lab.services import ConditionIdSource, PredictionService, StatisticsService
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource

GROUPS = ("大单", "大双", "小单", "小双")
PAIRS = {"小单+大双": {"小单", "大双"}, "小双+大单": {"小双", "大单"}}
COVERAGE = {**PAIRS, "大": {"大单", "大双"}, "小": {"小单", "小双"},
            "单": {"大单", "小单"}, "双": {"大双", "小双"}}


def reference(kind, record, params):
    counts = {"大单": int(record["big_single"]), "大双": int(record["big_double"]),
              "小单": int(record["small_single"]), "小双": int(record["small_double"])}
    if params.get("prediction"):
        return params["prediction"]
    if "prediction_rank" in params:
        # Use the documented group order for equal counts, matching converted input.
        from app.constants import COMBINATIONS
        group = sorted(COMBINATIONS, key=lambda value: counts[value])[int(params["prediction_rank"]) - 1]
        if kind == "DUAL_COMBINATION":
            return next(label for label, covered in PAIRS.items() if group in covered)
        return group[0 if params["prediction_axis"] == "size" else 1]
    if kind == "SIZE_PARITY":
        return min(("大", "小", "单", "双"), key=lambda label: sum(counts[g] for g in COVERAGE[label]))
    raise ValueError("Unexpected active rule type")


def main():
    source = Vip100HistoryDataSource()
    revision = source.source_version()
    records = source.backtest_records()
    target = PredictionService.target_issue(records)
    storage = StrategyLabStorage(Path(os.environ["LOCALAPPDATA"]) / "无忧28/data/strategy_lab.db")
    population = storage.generated_population_version()
    active = storage.list_generated_conditions()
    by_input = {str(row["issue_no"]): row for row in records}
    with storage._connect() as c:
        c.execute("BEGIN")
        flags = validity_records(c)
        saved = {}
        for row in c.execute("""SELECT p.*,e.condition_params AS frozen_params,e.snapshot_sha256,e.target_issue
            FROM condition_predictions p LEFT JOIN condition_prediction_evidence e ON e.prediction_id=p.prediction_id
            WHERE p.issue=? ORDER BY p.prediction_id""", (target,)):
            saved[row["condition_id"]] = dict(row)
        snapshots = {}
        for digest in {row["snapshot_sha256"] for row in saved.values() if row["snapshot_sha256"]}:
            snap = c.execute("SELECT * FROM condition_input_snapshots WHERE snapshot_sha256=?", (digest,)).fetchone()
            snapshots[digest] = dict(snap) if snap else None
    errors = []
    snapshot_records = {}
    for digest, snap in snapshots.items():
        if not snap:
            errors.append([digest, "missing_snapshot"])
            continue
        frozen = json.loads(snap["input_records"])
        actual_digest = hashlib.sha256(canonical({"records": frozen, "source_version": snap["source_version"]}).encode()).hexdigest()
        if digest != actual_digest:
            errors.append([digest, "snapshot_hash_mismatch"])
        snapshot_records[digest] = frozen
    evaluator = StrategyEvaluator(shared_history=records)
    rows = []
    signatures = set()
    snapshot = BehaviorSnapshot(records, flags)
    for item in active:
        cid = item["condition_id"]
        params = item["condition_params"]
        kind = params["condition_type"]
        condition = StrategyCondition(cid, item["condition_name"], params)
        excluded = {issue for (key, issue) in flags if key == cid}
        triggered = target not in excluded and evaluator.latest_row_triggers(records, condition, excluded_issues=excluded)
        expected = reference(kind, records[-1], params) if triggered else None
        row = saved.get(cid)
        actual = json.loads(row["prediction"])[0] if row else None
        if (cid, target) in flags:
            actual = None
        if actual != expected:
            errors.append([cid, "current_prediction_mismatch", expected, actual])
        if row and actual:
            frozen = snapshot_records.get(row["snapshot_sha256"])
            if not frozen or row["target_issue"] != target or PredictionService.target_issue(frozen) != target:
                errors.append([cid, "frozen_issue_boundary"])
            else:
                frozen_params = json.loads(row["frozen_params"])
                if frozen_params != params or row["params_signature"] != ConditionIdSource.signature(params):
                    errors.append([cid, "params_mismatch"])
                frozen_condition = StrategyCondition(cid, condition.name, frozen_params)
                if not StrategyEvaluator().latest_row_triggers(frozen, frozen_condition, excluded_issues=excluded):
                    errors.append([cid, "frozen_trigger_mismatch"])
                if reference(kind, frozen[-1], frozen_params) != actual:
                    errors.append([cid, "frozen_prediction_mismatch"])
            displayed = StrategyLabConditionLibraryPage._prediction_from_params(params, item.get("last_prediction"))
            if item.get("last_prediction_issue") != target or displayed != actual:
                errors.append([cid, "page_projection_mismatch"])
        details = evaluator.backtest(records, condition, period="最近100期", excluded_issues=excluded)["details"]
        settled = [d for d in details if d.get("hit") is not None]
        for detail in settled:
            input_row = by_input[str(detail["input_issue"])]
            direction = reference(kind, input_row, params)
            if (detail["prediction"] != direction
                or int(detail["issue_no"]) != int(detail["input_issue"]) + 1
                or bool(detail["hit"]) != (detail["actual_combo"] in COVERAGE[direction])):
                errors.append([cid, "recent_replay_mismatch", detail["issue_no"]])
        metrics = StatisticsService._from_details(condition, details, "最近100期")
        signature = snapshot.signature(condition, metrics)
        if signature in signatures:
            errors.append([cid, "duplicate_behavior"])
        if signature is not None:
            signatures.add(signature)
        if not settled:
            errors.append([cid, "zero_participation"])
        rows.append({"id": cid, "display_id": item.get("display_id"), "type": kind,
                     "triggered": triggered, "prediction": actual, "recent_participation": len(settled)})
    if revision != source.source_version() or population != storage.generated_population_version():
        raise ValueError("Source/population changed during audit; retry")
    report = {"checked_at": datetime.now().astimezone().isoformat(), "production_writes": False,
              "target": target, "active": len(active), "triggered": sum(r["triggered"] for r in rows),
              "not_triggered": sum(not r["triggered"] for r in rows),
              "recent_predictions_checked": sum(r["recent_participation"] for r in rows),
              "distribution": dict(Counter(r["prediction"] for r in rows if r["prediction"])),
              "status": "PASS" if not errors else "FAIL", "errors": errors, "conditions": rows}
    output = ROOT / "dual_pool_rebuild_20261102/each_condition_audit.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "conditions"}, ensure_ascii=False, indent=2))
    assert not errors


if __name__ == "__main__":
    main()
