import random
from types import SimpleNamespace

import pytest

from app.auto_backtest import convert_prediction
from strategy_lab.condition_retention import BehaviorSnapshot, semantic_signature
from strategy_lab.conditions import StrategyConditionGenerator
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.rules import predict_for_row, prediction_options
from strategy_lab.services import ConditionIdSource
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.tests.test_closed_loop_services import MutableHistorySource, _record


def records():
    rng = random.Random(771)
    rows = []
    for issue in range(1, 132):
        cuts = sorted(rng.sample(range(1, 100), 3))
        values = [cuts[0], cuts[1] - cuts[0], cuts[2] - cuts[1], 100 - cuts[2]]
        rows.append({**_record(issue, ("大单", "小单", "大双", "小双")[issue % 4]),
                     **dict(zip(("big_single", "big_double", "small_single", "small_double"), values))})
    return rows


@pytest.mark.parametrize("kind", ["SIZE_PARITY", "DUAL_COMBINATION"])
def test_same_issue_contains_all_directions_and_every_condition_changes_with_inputs(kind):
    conditions = StrategyConditionGenerator().generate(8 if kind == "SIZE_PARITY" else 4,
                                                      condition_type=kind, ranked_predictions=True)
    assert all("prediction" not in c.params and "selected_groups" not in c.params for c in conditions)
    fields = ("big_single", "big_double", "small_single", "small_double")
    seen = {c.condition_id: set() for c in conditions}
    values = [10, 20, 30, 40]
    for offset in range(4):
        row = convert_prediction({**_record(offset + 1), **dict(zip(fields, values[offset:] + values[:offset]))})
        predictions = {c.condition_id: predict_for_row(kind, row, c.params) for c in conditions}
        assert set(predictions.values()) == set(prediction_options(kind))
        for cid, value in predictions.items():
            seen[cid].add(value)
    assert all(len(values) > 1 for values in seen.values())
    # Changing the completed outcome while preserving the input counts must
    # never affect its next-issue prediction.
    other = dict(row, actual_combo="小双")
    assert [predict_for_row(kind, row, c.params) for c in conditions] == [
        predict_for_row(kind, other, c.params) for c in conditions]


def test_invalid_rank_or_axis_never_falls_back_to_one_global_direction():
    row = convert_prediction(_record(1))
    for rank in (None, 0, 5, -1, True, 1.5, "bad"):
        assert predict_for_row("SIZE_PARITY", row, {"prediction_rank": rank, "prediction_axis": "size"}) is None
    assert predict_for_row("SIZE_PARITY", row, {"prediction_rank": 1, "prediction_axis": "bad"}) is None
    assert predict_for_row("DUAL_COMBINATION", dict(row, ascending_rank=()), {"prediction_rank": 1}) is None
    # Explicit historical rules and the original default stay compatible.
    assert predict_for_row("SIZE_PARITY", row) == "大"
    assert predict_for_row("SIZE_PARITY", row, {"prediction": "双", "prediction_rank": 1}) == "双"
    a = {"condition_type": "DUAL_COMBINATION", "prediction_rank": "1"}
    assert semantic_signature(a) == semantic_signature({**a, "prediction_rank": 1, "prediction_axis": "size"})
    assert semantic_signature(a) != semantic_signature({**a, "prediction_rank": 2})


@pytest.mark.parametrize("kind", ["SIZE_PARITY", "DUAL_COMBINATION"])
def test_generation_live_storage_details_and_next_issue_replay_agree(tmp_path, kind):
    source = MutableHistorySource(records())
    storage = StrategyLabStorage(tmp_path / "lab.db")
    workflow = StrategyLabLiveWorkflow(source, storage)
    first = workflow.run_generation_batch(limit=100, period="最近100期", condition_type=kind)
    assert len(first["conditions"]) == 100
    assert all(c.params.get("prediction_rank") in (1, 2, 3, 4) for c in first["conditions"])
    assert set(v[0] for v in first["predictions"].values() if v) == set(prediction_options(kind))
    assert all(m["participation_count"] > 0 for m in first["statistics"].values())
    snapshot = BehaviorSnapshot(source.records)
    keys = [snapshot.signature(c, first["statistics"][c.condition_id]) for c in first["conditions"]]
    assert len(set(keys)) == 100
    pending = {r["condition_id"]: r for r in storage.list_pending_predictions()}
    before = storage.latest_prediction_records([c.condition_id for c in first["conditions"]])
    future = source.records + [_record(132, "小双")]
    evaluator = StrategyEvaluator(shared_history=future)
    for c in first["conditions"]:
        prediction = first["predictions"][c.condition_id]
        if not prediction:
            continue
        assert pending[c.condition_id]["frozen_params"] == c.params
        assert pending[c.condition_id]["frozen_records"] == source.records
        detail = next(r for r in evaluator.backtest(future, c, period="最近100期")["details"]
                      if r["issue_no"] == "132")
        assert detail["prediction"] == prediction[0]
    second = workflow.run_generation_batch(limit=100, period="最近20期", condition_type=kind)
    assert len(second["conditions"]) == 100
    assert not ({c.condition_id for c in first["conditions"]} & {c.condition_id for c in second["conditions"]})
    assert storage.latest_prediction_records(list(before)) == before


def test_library_distribution_counts_real_predictions_without_changing_rows(tmp_path):
    from PySide6.QtWidgets import QApplication
    from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
    app = QApplication.instance() or QApplication([])
    source = MutableHistorySource(records())
    storage = StrategyLabStorage(tmp_path / "ui.db")
    workflow = StrategyLabLiveWorkflow(source, storage)
    for kind in ("SIZE_PARITY", "DUAL_COMBINATION"):
        workflow.run_generation_batch(limit=10, period="最近100期", condition_type=kind)
    page = StrategyLabConditionLibraryPage(storage=storage,
        data_adapter=SimpleNamespace(history_source=source, lab_storage_path=storage.path), defer_initial_refresh=True)
    try:
        page._stored_cache = storage.list_generated_conditions()
        page._metrics_cache = {}
        page._current_prediction_issue = "132"
        page._apply_filters()
        outputs = {row["prediction"] for row in page._visible_rows}
        assert outputs == set(prediction_options("SIZE_PARITY") + prediction_options("DUAL_COMBINATION"))
        assert all(label in page.prediction_summary.text() for label in outputs)
        assert page.condition_table.columnCount() == 10
    finally:
        page.close()
        app.processEvents()
