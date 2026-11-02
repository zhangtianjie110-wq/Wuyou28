"""Replace the local legacy dual pool; default mode only prepares isolated data."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from strategy_lab.condition_retention import BehaviorSnapshot, complete_window, semantic_signature
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource
from strategy_lab.prediction_integrity import statistics_source_version, validity_records
from strategy_lab.rules import DUAL_COMBINATION

OUTPUT = ROOT / "dual_pool_rebuild_20261102"
REASON = "REPLACED_BY_DYNAMIC_DUAL_20261102"


def legacy(params):
    return params.get("condition_type") == DUAL_COMBINATION and "prediction_rank" not in params


def model(item):
    return StrategyCondition(item["condition_id"], item["condition_name"], item["condition_params"])


def history_digest(connection, ids):
    """Hash original forecasts/settlements/evidence without reading large snapshots."""
    placeholders = ",".join("?" for _ in ids)
    output = {}
    for table in ("condition_predictions", "condition_settlements", "condition_observations", "condition_statistics"):
        rows = [tuple(row) for row in connection.execute(
            f"SELECT * FROM {table} WHERE condition_id IN ({placeholders}) ORDER BY rowid", ids)]
        output[table] = {"rows": len(rows), "sha256": hashlib.sha256(
            json.dumps(rows, ensure_ascii=True).encode()).hexdigest()}
    rows = [tuple(row) for row in connection.execute(f"""SELECT e.* FROM condition_prediction_evidence e
        JOIN condition_predictions p ON p.prediction_id=e.prediction_id
        WHERE p.condition_id IN ({placeholders}) ORDER BY e.prediction_id""", ids)]
    output["condition_prediction_evidence"] = {"rows": len(rows), "sha256": hashlib.sha256(
        json.dumps(rows, ensure_ascii=True).encode()).hexdigest()}
    return output


def replace_population(storage, old, new, *, population_version, validity_version):
    """Atomically archive definitions and install new IDs; never rewrite history."""
    if not old or len(old) != len(new):
        raise ValueError("Replacement must preserve the legacy condition count")
    if not all(legacy(c.params) for c in old):
        raise ValueError("Only legacy dual conditions may be replaced")
    if not all(c.params.get("condition_type") == DUAL_COMBINATION
               and c.params.get("prediction_rank") in (1, 2, 3, 4)
               and not any(key in c.params for key in ("prediction", "selected_groups", "specified_groups", "specified_pair"))
               for c in new):
        raise ValueError("Replacement conditions must use dynamic ranks")
    if len({c.condition_id for c in new}) != len(new):
        raise ValueError("Duplicate replacement IDs")
    old_ids = [c.condition_id for c in old]
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    with storage._connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if population_version != storage._population_version(connection):
            raise ValueError("Condition population changed; prepare again")
        if validity_version != statistics_source_version(connection, ""):
            raise ValueError("Prediction validity changed; prepare again")
        before = history_digest(connection, old_ids)
        for condition in old:
            row = connection.execute("SELECT condition_params FROM generated_conditions WHERE condition_id=?",
                                     (condition.condition_id,)).fetchone()
            if not row or json.loads(row[0]) != dict(condition.params):
                raise ValueError("Legacy parameters changed")
        seen = {semantic_signature(json.loads(row[1])) for row in connection.execute("""SELECT g.condition_id,g.condition_params
            FROM generated_conditions g LEFT JOIN condition_state s ON s.condition_id=g.condition_id
            WHERE COALESCE(s.deleted,0)=0""") if row[0] not in old_ids}
        for condition in new:
            signature = semantic_signature(condition.params)
            if signature in seen:
                raise ValueError("Duplicate replacement rule")
            if connection.execute("SELECT 1 FROM generated_conditions WHERE condition_id=?", (condition.condition_id,)).fetchone():
                raise ValueError("Replacement ID already exists")
            if connection.execute("SELECT 1 FROM retired_generated_conditions WHERE condition_id=?", (condition.condition_id,)).fetchone():
                raise ValueError("Replacement ID was retired")
            seen.add(signature)
            connection.execute("INSERT INTO generated_conditions VALUES (?,?,?,?,?,?,?)",
                (condition.condition_id, condition.name, storage._json(dict(condition.params)), "最近100期", "RUNNING", now, now))
            storage._upsert_state_connection(connection, condition.condition_id,
                params_signature=storage.params_signature(dict(condition.params)), rule_version=2)
        for condition in old:
            first_seen = connection.execute("SELECT created_at FROM generated_conditions WHERE condition_id=?",
                                            (condition.condition_id,)).fetchone()[0]
            connection.execute("INSERT INTO retired_generated_conditions VALUES (?,?,?,?)",
                               (condition.condition_id, first_seen, REASON, now))
            storage._upsert_state_connection(connection, condition.condition_id, deleted=1, active=0, favorite=0)
        after = history_digest(connection, old_ids)
        if before != after:
            raise ValueError("Original historical records changed")
    return before


def main():
    OUTPUT.mkdir(exist_ok=True)
    applying = "--apply" in sys.argv
    database = Path(os.environ["LOCALAPPDATA"]) / "无忧28/data/strategy_lab.db"
    storage = StrategyLabStorage(database)
    source = Vip100HistoryDataSource()
    records = source.backtest_records()
    revision = source.source_version()
    if not complete_window(records):
        raise ValueError("100 consecutive complete periods required")
    active = storage.list_generated_conditions(10000)
    old = [model(item) for item in active if legacy(item["condition_params"])]
    if not old:
        print("ALREADY_MIGRATED: no active legacy dual conditions")
        return
    frozen = SimpleNamespace(backtest_records=lambda: list(records), source_version=lambda: revision)
    if not applying:
        stage_path = OUTPUT / f"stage_{datetime.now().strftime('%H%M%S')}.db"
        stage = StrategyLabStorage(stage_path)
        stage.save_generated_conditions([model(item) for item in active], test_period="最近100期")
        with storage._connect() as src, stage._connect() as dst:
            dst.executemany("INSERT OR IGNORE INTO retired_generated_conditions VALUES (?,?,?,?)",
                            [tuple(row) for row in src.execute("SELECT * FROM retired_generated_conditions")])
        workflow = StrategyLabLiveWorkflow(frozen, stage)
        payload = workflow.run_generation_batch(limit=len(old), period="最近100期", condition_type=DUAL_COMBINATION)
        new = payload["conditions"]
        if len(new) != len(old):
            raise ValueError("Could not fill the replacement quota")
        plan = {"population_version": storage.generated_population_version(), "source_version": revision,
                "old_ids": [c.condition_id for c in old],
                "conditions": [{"condition_id": c.condition_id, "condition_name": c.name, "condition_params": dict(c.params)} for c in new],
                "stage_database": str(stage_path), "scan": payload["scan_counts"]}
        (OUTPUT / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        plan = json.loads((OUTPUT / "plan.json").read_text(encoding="utf-8"))
        new = [model(item) for item in plan["conditions"]]
        if set(plan["old_ids"]) != {c.condition_id for c in old}:
            raise ValueError("Legacy population changed")
    workflow = StrategyLabLiveWorkflow(frozen, storage)
    retained = [model(item) for item in active if not legacy(item["condition_params"])]
    with storage._connect() as connection:
        flags = validity_records(connection)
        validity_version = statistics_source_version(connection, "")
    metrics = workflow.statistics.calculate_many(new + retained, records, period="最近100期", persist=False)
    snapshot = BehaviorSnapshot(records, flags)
    seen = {snapshot.signature(c, metrics[c.condition_id]) for c in retained}
    dynamic_checks = []
    for c in new:
        item = metrics[c.condition_id]
        key = snapshot.signature(c, item)
        if key is None or key in seen or item["participation_count"] < 1:
            raise ValueError("Replacement has zero participation or duplicates retained behavior")
        seen.add(key)
        directions = sorted({row["prediction"] for row in item["records"]})
        dynamic_checks.append({"id": c.condition_id, "rank": c.params["prediction_rank"],
                               "participation": item["participation_count"], "directions": directions})
    if any(len(item["directions"]) != 2 for item in dynamic_checks):
        raise ValueError("Replacement condition did not vary across actual recent history")
    report = {"mode": "APPLY" if applying else "PREPARE", "replaced": len(old), "new": len(new),
              "active_before": len(active), "active_after": len(retained) + len(new),
              "rank_counts": dict(Counter(c.params["prediction_rank"] for c in new)), "checks": dynamic_checks}
    if applying:
        if source.source_version() != revision:
            raise ValueError("Source changed during validation; retry")
        with storage._connect() as connection:
            before = {"conditions": active, "states": [dict(row) for row in connection.execute("SELECT * FROM condition_state")]}
        (OUTPUT / "population_before.json").write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
        report["preserved_history"] = replace_population(storage, old, new,
            population_version=plan["population_version"], validity_version=validity_version)
        current = source.backtest_records()
        current_workflow = StrategyLabLiveWorkflow(source, storage)
        # Capture new forecasts through the normal evidence service; do not copy staged forecasts.
        current_workflow.predict_many(new + retained, records=current)
        current_workflow.statistics_for_conditions(new, period="最近100期", records=current, persist_records=True)
        target = current_workflow.predictions.target_issue(current)
        active_after = storage.list_generated_conditions(10000)
        assert len(active_after) == len(active) and not any(legacy(r["condition_params"]) for r in active_after)
        active_ids = {r["condition_id"] for r in active_after}
        saved = storage.latest_prediction_records(issue=target)
        report["target"] = target
        report["dual_prediction_distribution"] = dict(Counter(" / ".join(row["prediction"]) for cid,row in saved.items()
            if cid in active_ids and next(r for r in active_after if r["condition_id"] == cid)["condition_params"].get("condition_type") == DUAL_COMBINATION))
        with storage._connect() as connection:
            assert history_digest(connection, [c.condition_id for c in old]) == report["preserved_history"]
        report["history_preserved"] = True
        report["other_condition_params_preserved"] = all(
            next(r for r in active_after if r["condition_id"] == c.condition_id)["condition_params"] == dict(c.params) for c in retained)
    report["status"] = "PASS"
    (OUTPUT / ("applied.json" if applying else "prepared.json")).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k != "checks"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
