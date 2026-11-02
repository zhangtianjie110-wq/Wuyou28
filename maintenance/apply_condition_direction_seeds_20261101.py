"""Validate or add the initial dynamic direction conditions without editing history.

Default: isolated validation database. --apply: add to the local user library.
Generation, nonzero retention, exact behavior dedup and prediction evidence use
the application's normal workflow. No existing condition parameters are changed.
"""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from strategy_lab.vip100_history import Vip100HistoryDataSource
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.rules import prediction_options, predict_for_row
from app.auto_backtest import convert_prediction


def main():
    apply = "--apply" in sys.argv
    output = ROOT / "prediction_direction_fix_20261101"
    output.mkdir(exist_ok=True)
    source = Vip100HistoryDataSource()
    records = source.backtest_records()
    revision = source.source_version()
    frozen = SimpleNamespace(backtest_records=lambda: list(records), source_version=lambda: revision,
                             data_status=lambda: {"latest_issue": records[-1]["issue_no"]})
    database = (Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data" / "strategy_lab.db"
                if apply else output / "validation_lab.db")
    storage = StrategyLabStorage(database)
    workflow = StrategyLabLiveWorkflow(source=source if apply else frozen, storage=storage)
    before = storage.list_generated_conditions(limit=10000)
    (output / ("production_before.json" if apply else "validation_before.json")).write_text(
        json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    batches = []
    for kind, count in (("DUAL_COMBINATION", 4), ("SIZE_PARITY", 8)):
        ranked = [r for r in storage.list_generated_conditions(limit=10000)
                  if (r.get("condition_params") or {}).get("condition_type") == kind
                  and "prediction_rank" in (r.get("condition_params") or {})]
        # Re-running this helper never adds a second seed batch for a type.
        if ranked:
            batches.append({"kind": kind, "added": 0, "status": "ALREADY_PRESENT"})
            continue
        payload = workflow.run_generation_batch(limit=count, period="最近100期", condition_type=kind)
        assert len(payload["conditions"]) == count
        outputs = {v[0] for v in payload["predictions"].values() if v}
        assert outputs == set(prediction_options(kind))
        assert all(m["participation_count"] > 0 for m in payload["statistics"].values())
        batches.append({"kind": kind, "added": count, "ids": [c.condition_id for c in payload["conditions"]],
                        "outputs": sorted(outputs), "target": payload["prediction_issue"],
                        "instrumentation": payload["instrumentation"]})
    after = storage.list_generated_conditions(limit=10000)
    old_params = {r["condition_id"]: r["condition_params"] for r in before}
    after_params = {r["condition_id"]: r["condition_params"] for r in after}
    assert all(after_params.get(cid) == params for cid, params in old_params.items())
    ranked = [StrategyCondition(r["condition_id"], r["condition_name"], r["condition_params"])
              for r in after if "prediction_rank" in r["condition_params"]]
    if apply:
        current = source.backtest_records()
        assert source.source_version() == revision, "History changed during seed generation"
        predictions = workflow.predict_many(ranked, records=current)
    else:
        current = records
        predictions = workflow.predict_many(ranked, records=current)
    target = workflow.predictions.target_issue(current)
    evaluator = StrategyEvaluator(shared_history=current)
    metrics = workflow.statistics.calculate_many(ranked, current, period="最近100期", persist=False)
    dynamic_checks = []
    for c in ranked:
        details = evaluator.backtest(current, c, period="最近100期")["details"]
        directions = {r["prediction"] for r in details if r.get("hit") is not None}
        assert len(directions) > 1, "A supposedly dynamic condition never changed on actual recent history"
        dynamic_checks.append({"id": c.condition_id, "params": dict(c.params), "recent_directions": sorted(directions),
                               "current": predictions[c.condition_id],
                               "participation": metrics[c.condition_id]["participation_count"]})
    saved = storage.latest_prediction_records(issue=target)
    distribution = Counter(" / ".join(item["prediction"]) for item in saved.values())
    assert set(distribution) == set(prediction_options("SIZE_PARITY") + prediction_options("DUAL_COMBINATION"))
    report = {"checked_at": datetime.now().astimezone().isoformat(), "production_writes": apply,
              "database": str(database), "batches": batches,
              "before_count": len(before), "after_count": len(after), "old_params_unchanged": True,
              "target": target, "distribution": dict(distribution), "dynamic_checks": dynamic_checks}
    path = output / ("production_applied.json" if apply else "real_history_validation.json")
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not apply:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QFontDatabase, QFont
        from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
        app = QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        app.setFont(QFont("Microsoft YaHei", 9))
        page = StrategyLabConditionLibraryPage(storage=storage,
            data_adapter=SimpleNamespace(history_source=frozen, lab_storage_path=storage.path), defer_initial_refresh=True)
        page._stored_cache = after
        page._metrics_cache = metrics
        page._current_prediction_issue = target
        page._apply_filters()
        page.resize(1360, 850)
        page.show()
        app.processEvents()
        page.grab().save(str(output / "directions.png"))
        page.close()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
