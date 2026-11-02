from __future__ import annotations

import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from strategy_lab.condition_retention import complete_window, semantic_signature, zero_participation_ids
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.models import StrategyCondition
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.tests.test_closed_loop_services import MutableHistorySource, _record, _single_condition


def setup_workflow(tmp_path, records=None):
    source = MutableHistorySource(records if records is not None else [_record(i) for i in range(1, 102)])
    return StrategyLabLiveWorkflow(source, StrategyLabStorage(tmp_path / "lab.db"))


def zero_condition():
    return StrategyCondition("zero", "零参与", {**_single_condition().params, "min_value_min": 90})


def test_identity_ignores_labels_period_and_pair_order_but_preserves_actual_rules():
    a = {"condition_type": "双组合", "rule_version": 2, "selected_groups": ["小单", "大双"], "condition_family": "a"}
    b = {**a, "condition_type": "DUAL_COMBINATION", "selected_groups": ["大双", "小单"],
         "condition_family": "b", "test_period": "最近20期", "min_groups": 2, "allow_tie": True}
    assert semantic_signature(a) == semantic_signature(b)
    assert semantic_signature(a) != semantic_signature({**b, "min_value_min": 10})
    assert semantic_signature(a) != semantic_signature({**b, "continuous_min": 1})


def test_storage_rejects_duplicates_even_across_separate_saves(tmp_path):
    w = setup_workflow(tmp_path)
    c = _single_condition()
    duplicate = StrategyCondition("renamed", "另一个名字", {**c.params, "test_period": "最近50期"})
    assert w.storage.save_generated_conditions([c], test_period="最近100期") == 1
    assert w.storage.save_generated_conditions([duplicate], test_period="最近50期") == 0
    assert [r["condition_id"] for r in w.storage.list_generated_conditions()] == [c.condition_id]


@pytest.mark.parametrize("period", ["最近20期", "最近100期", "全部历史"])
def test_zero_generated_candidate_is_never_saved(tmp_path, monkeypatch, period):
    from strategy_lab.conditions import StrategyConditionGenerator
    zero, keep = zero_condition(), _single_condition()
    monkeypatch.setattr(StrategyConditionGenerator, "generate", lambda *a, **k: [zero, keep])
    w = setup_workflow(tmp_path)
    result = w.run_generation_batch(limit=2, period=period, condition_type="SINGLE_COMBINATION")
    assert [c.condition_id for c in result["conditions"]] == [keep.condition_id]
    with w.storage._connect() as db:
        for table in ("generated_conditions", "condition_statistics", "condition_observations", "condition_predictions"):
            assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE condition_id='zero'").fetchone()[0] == 0


def test_existing_zero_deleted_positive_one_kept_and_display_ids_preserved(tmp_path):
    records = [_record(i) for i in range(1, 102)]
    records[-2].update(big_single=11, big_double=19)
    w = setup_workflow(tmp_path, records)
    one = StrategyCondition("one", "恰好一次", {**_single_condition().params, "min_value_min": 11})
    zero = zero_condition()
    w.storage.save_generated_conditions([zero, one], test_period="最近20期")
    ids = w.storage.condition_display_ids()
    w.predict(one)
    original = w.storage.latest_prediction_records([one.condition_id])
    assert w.prune_generated_conditions() == {"duplicates": 0, "zero_participation": 1}
    assert [c.condition_id for c in w.load_generated_conditions()] == ["one"]
    assert w.storage.condition_display_ids() == ids
    assert w.storage.latest_prediction_records([one.condition_id]) == original
    assert w.prune_generated_conditions() == {"duplicates": 0, "zero_participation": 0}
    w.storage.save_statistics_batch([zero], {"zero": {"participation_count": 0}})
    w.storage.save_generated_conditions([zero], test_period="最近100期")
    assert w.storage.save_prediction("zero", "102", ["大单"]) == 0
    assert w.storage.save_predictions([{"condition_id": "zero", "issue": "102", "prediction": ["大单"]}]) == 0
    assert [c.condition_id for c in StrategyLabLiveWorkflow(w.source, StrategyLabStorage(w.storage.path)).load_generated_conditions()] == ["one"]


@pytest.mark.parametrize("defect", ["short", "gap", "pending", "partial", "counts", "duplicate"])
def test_incomplete_history_never_deletes(defect, tmp_path):
    records = [_record(i) for i in range(1, 102)]
    if defect == "short": records.pop(0)
    if defect == "gap": records.pop(20)
    if defect == "pending": records[-1]["status"] = "待开奖"
    if defect == "partial": records[-20]["status"] = "不完整"
    if defect == "counts": records[-10].pop("big_single")
    if defect == "duplicate": records.append(dict(records[-1]))
    assert not complete_window(records)
    w = setup_workflow(tmp_path, records)
    w.storage.save_generated_conditions([zero_condition()], test_period="最近100期")
    assert w.prune_generated_conditions()["zero_participation"] == 0
    assert w.load_generated_conditions()


def test_missing_stale_legacy_and_flagged_metrics_never_delete():
    c = zero_condition()
    records = [_record(i) for i in range(1, 102)]
    zero = {"participation_count": 0, "hit_count": 0, "miss_count": 0}
    assert zero_participation_ids([c], {}, records) == []
    for tag in ("stale", "legacy_rule"):
        assert zero_participation_ids([c], {c.condition_id: {**zero, tag: True}}, records) == []
    assert zero_participation_ids([c], {c.condition_id: zero}, records, [(c.condition_id, "50")]) == []


def test_old_flag_outside_retention_window_does_not_preserve_zero_condition():
    c = zero_condition()
    records = [_record(i) for i in range(1000, 1101)]
    zero = {"participation_count": 0, "hit_count": 0, "miss_count": 0}
    assert zero_participation_ids([c], {c.condition_id: zero}, records,
                                  [(c.condition_id, "50"), (c.condition_id, "1000")]) == [c.condition_id]
    assert zero_participation_ids([c], {c.condition_id: zero}, records,
                                  [(c.condition_id, "1001")]) == []


def test_source_changes_during_calculation_do_not_delete(tmp_path, monkeypatch):
    w = setup_workflow(tmp_path)
    zero = zero_condition()
    w.storage.save_generated_conditions([zero], test_period="最近100期")
    original = w.statistics.calculate_many
    def changing(*a, **k):
        result = original(*a, **k)
        w.source.records.append(_record(102))
        return result
    monkeypatch.setattr(w.statistics, "calculate_many", changing)
    assert w.prune_generated_conditions()["zero_participation"] == 0
    assert [c.condition_id for c in w.load_generated_conditions()] == [zero.condition_id]


def test_new_source_snapshot_mismatch_cannot_reject_candidates(tmp_path):
    w = setup_workflow(tmp_path)
    zero = zero_condition()
    records = list(w.source.records)
    revision = w._source_revision()
    w.source.records.append(_record(102))
    kept, _ = w._screen_generated_conditions([zero], records, revision=revision)
    assert kept == [zero]


def test_parameter_variants_with_identical_actions_are_removed(tmp_path):
    w = setup_workflow(tmp_path)
    c = _single_condition()
    different = StrategyCondition("different", "不同范围", {**c.params, "min_value_max": 90})
    w.storage.save_generated_conditions([c, different], test_period="最近100期")
    w.predict(c)
    w.predict(different)
    with w.storage._connect() as db:
        evidence = {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                    for table in ("condition_predictions", "condition_prediction_evidence", "condition_input_snapshots")}
    ids = w.storage.condition_display_ids()
    assert w.prune_generated_conditions() == {"duplicates": 1, "zero_participation": 0}
    assert len(w.load_generated_conditions()) == 1
    assert w.storage.condition_display_ids() == ids
    with w.storage._connect() as db:
        assert evidence == {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                            for table in evidence}


def test_equal_aggregates_with_different_participation_issues_are_retained(tmp_path):
    records = [_record(i) for i in range(1, 102)]
    for i, record in enumerate(records):
        record.update(big_single=10 if i % 2 else 11, big_double=20 if i % 2 else 19)
    w = setup_workflow(tmp_path, records)
    base = _single_condition()
    a = StrategyCondition("odd", "奇数期输入", {**base.params, "min_value_min": 10, "min_value_max": 10})
    b = StrategyCondition("even", "偶数期输入", {**base.params, "min_value_min": 11, "min_value_max": 11})
    w.storage.save_generated_conditions([a, b], test_period="最近100期")
    metrics = w.statistics.calculate_many([a, b], records, period="最近100期")
    assert metrics["odd"]["participation_count"] == metrics["even"]["participation_count"] == 50
    assert metrics["odd"]["hit_count"] == metrics["even"]["hit_count"] == 50
    assert w.prune_generated_conditions() == {"duplicates": 0, "zero_participation": 0}


def test_equal_past_actions_but_different_pending_action_are_retained(tmp_path):
    records = [_record(i) for i in range(1, 102)]
    records[-1].update(big_single=11, big_double=19)
    w = setup_workflow(tmp_path, records)
    base = _single_condition()
    other = StrategyCondition("narrow", "当前不触发", {**base.params, "min_value_max": 10})
    w.storage.save_generated_conditions([base, other], test_period="最近100期")
    assert w.prune_generated_conditions() == {"duplicates": 0, "zero_participation": 0}


def test_equal_participation_with_different_predictions_are_retained(tmp_path):
    w = setup_workflow(tmp_path)
    base = _single_condition()
    other = StrategyCondition("other", "不同预测", {**base.params, "prediction": "小单"})
    w.storage.save_generated_conditions([base, other], test_period="最近100期")
    assert w.prune_generated_conditions() == {"duplicates": 0, "zero_participation": 0}


def test_unverified_recent_behavior_is_not_used_to_delete_a_condition(tmp_path):
    w = setup_workflow(tmp_path)
    base = _single_condition()
    other = StrategyCondition("different", "范围不同", {**base.params, "min_value_max": 90})
    w.storage.save_generated_conditions([base, other], test_period="最近100期")
    w.predict(other)
    with w.storage._connect() as db:
        pid = db.execute("SELECT prediction_id FROM condition_predictions WHERE condition_id=?", (other.condition_id,)).fetchone()[0]
        db.execute("INSERT INTO condition_prediction_validity VALUES (?,?,?,?,?,?,?)",
                   (pid, "UNVERIFIED", "测试待核验", None, "{}", "test", "2026-10-31T00:00:00Z"))
    assert w.prune_generated_conditions() == {"duplicates": 0, "zero_participation": 0}


def test_repeated_candidate_and_period_changes_cannot_count_as_new(tmp_path, monkeypatch):
    from strategy_lab.conditions import StrategyConditionGenerator
    c = _single_condition()
    monkeypatch.setattr(StrategyConditionGenerator, "generate", lambda *a, **k: [c])
    w = setup_workflow(tmp_path)
    first = w.generate_conditions(1, "最近20期")
    second = w.generate_conditions(1, "最近100期")
    assert len(first) == len(w.load_generated_conditions()) == 1
    assert second == []


@pytest.mark.parametrize("kind", ["DUAL_COMBINATION", "SIZE_PARITY"])
def test_generation_fills_each_new_quota_after_skipping_existing_retired_and_zero(tmp_path, kind):
    import random
    rng = random.Random(793)
    records = [_record(i) for i in range(1, 102)]
    for record in records:
        cuts = sorted(rng.sample(range(1, 100), 3))
        counts = [cuts[0], cuts[1]-cuts[0], cuts[2]-cuts[1], 100-cuts[2]]
        record.update(zip(("big_single", "big_double", "small_single", "small_double"), counts))
    w = setup_workflow(tmp_path, records)
    batches = [w.run_generation_batch(limit=100, period=period, condition_type=kind)
               for period in ("最近20期", "最近100期")]
    first, second = batches
    assert all(len(batch["conditions"]) == batch["requested_count"] == 100 for batch in batches)
    assert all(batch["shortfall_count"] == 0 for batch in batches)
    assert not ({c.condition_id for c in first["conditions"]}
                & {c.condition_id for c in second["conditions"]})
    saved = w.load_generated_conditions()
    assert len(saved) == len({semantic_signature(c.params) for c in saved}) == 200
    metrics = w.statistics.calculate_many(saved, w.source.records, period="最近100期")
    from strategy_lab.condition_retention import BehaviorSnapshot
    snapshot = BehaviorSnapshot(w.source.records)
    assert len({snapshot.signature(c, metrics[c.condition_id]) for c in saved}) == 200
    assert all(item["participation_count"] >= 1 for item in metrics.values())
    retired = first["conditions"][0]
    w.storage.retire_generated_conditions([retired], reason="ZERO_PARTICIPATION_100")
    third = w.run_generation_batch(limit=10, period="最近100期", condition_type=kind)
    assert len(third["conditions"]) == 10
    assert retired.condition_id not in {c.condition_id for c in third["conditions"]}
    assert third["scan_counts"]["duplicates"] > 0


@pytest.mark.parametrize("kind", ["DUAL_COMBINATION", "SIZE_PARITY"])
def test_constant_history_reports_shortfall_instead_of_parameter_only_duplicates(tmp_path, kind):
    from strategy_lab.condition_retention import BehaviorSnapshot
    w = setup_workflow(tmp_path)
    first = w.run_generation_batch(limit=100, period="最近100期", condition_type=kind)
    assert 0 < len(first["conditions"]) < 100
    assert first["shortfall_count"] == 100 - len(first["conditions"])
    snapshot = BehaviorSnapshot(w.source.records)
    keys = [snapshot.signature(c, first["statistics"][c.condition_id]) for c in first["conditions"]]
    assert len(keys) == len(set(keys))
    second = w.run_generation_batch(limit=100, period="最近20期", condition_type=kind)
    assert not second["conditions"]
    assert second["shortfall_count"] == 100


def test_storage_rejects_concurrent_population_change_before_any_insert(tmp_path):
    w = setup_workflow(tmp_path)
    version = w.storage.generated_population_version()
    base = _single_condition()
    other = StrategyCondition("other", "不同预测", {**base.params, "prediction": "小单"})
    w.storage.save_generated_conditions([base], test_period="最近100期")
    with pytest.raises(ValueError, match="条件库已被其他任务更新"):
        w.storage.save_generated_conditions([other], test_period="最近100期", population_version=version)
    assert [c.condition_id for c in w.load_generated_conditions()] == [base.condition_id]


def test_generation_without_completed_outcomes_never_saves_candidates(tmp_path, monkeypatch):
    from strategy_lab.conditions import StrategyConditionGenerator
    monkeypatch.setattr(StrategyConditionGenerator, "generate", lambda *a, **k: [_single_condition()])
    w = setup_workflow(tmp_path, [_record(1)])
    result = w.run_generation_batch(limit=10, period="最近100期", condition_type="SINGLE_COMBINATION")
    assert result["conditions"] == []
    assert result["shortfall_count"] == 10
    assert not w.load_generated_conditions()


def test_generation_does_not_save_when_history_changes_during_scan(tmp_path, monkeypatch):
    from strategy_lab.conditions import StrategyConditionGenerator
    w = setup_workflow(tmp_path)
    def generate(*args, **kwargs):
        c = _single_condition()
        assert kwargs["accept_candidate"](c)
        w.source.records.append(_record(102))
        return [c]
    monkeypatch.setattr(StrategyConditionGenerator, "generate", generate)
    with pytest.raises(ValueError, match="历史数据正在更新"):
        w.generate_conditions(1)
    assert not w.load_generated_conditions()


def test_legacy_duplicates_removed_with_stable_ids_and_original_evidence(tmp_path):
    w = setup_workflow(tmp_path)
    c = _single_condition()
    w.storage.save_generated_conditions([c], test_period="最近100期")
    w.predict(c)
    with w.storage._connect() as db:
        db.execute("INSERT INTO generated_conditions SELECT 'legacy-copy', '改名', condition_params, test_period, status, created_at, updated_at FROM generated_conditions WHERE condition_id=?", (c.condition_id,))
    ids = w.storage.condition_display_ids()
    original = w.storage.latest_prediction_records([c.condition_id])
    assert len(w.storage.deduplicate_generated_conditions()) == 1
    assert w.storage.condition_display_ids() == ids
    assert w.storage.latest_prediction_records([c.condition_id]) == original
    signatures = [semantic_signature(item["condition_params"]) for item in w.storage.list_generated_conditions()]
    assert len(signatures) == len(set(signatures)) == 1


def test_status_columns_hidden_on_both_pages(tmp_path):
    from PySide6.QtWidgets import QApplication
    from strategy_lab.phase1_page import StrategyLabPhase1Page
    from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
    from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
    app = QApplication.instance() or QApplication([])
    w = setup_workflow(tmp_path)
    database = type("Db", (), {"path": tmp_path / "history.db"})()
    phase1 = StrategyLabPhase1Page(database=database)
    library = StrategyLabConditionLibraryPage(storage=w.storage,
        data_adapter=StrategyLabReadOnlyAdapter(history_source=w.source, lab_storage_path=w.storage.path), defer_initial_refresh=True)
    try:
        assert phase1.condition_table.isColumnHidden(2)
        assert library.condition_table.isColumnHidden(2)
        assert "推荐" not in library.result_hint.text()
    finally:
        phase1.close()
        library.close()
        phase1.deleteLater()
        library.deleteLater()
        app.processEvents()
