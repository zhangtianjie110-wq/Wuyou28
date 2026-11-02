from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QTableWidgetItem

from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.models import StrategyCondition
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.phase2_page import StrategyLabPhase2Page
from strategy_lab.rules import DUAL_COMBINATION, STRATEGY_HIT_RULE_VERSION
from strategy_lab.services import StatisticsService
from strategy_lab.sortable import configure_sortable_table
from strategy_lab.storage import StrategyLabStorage


def _record(issue: int, actual: str = "大单") -> dict:
    return {
        "issue_no": str(issue),
        "source_type": "VIP",
        "big_single": 10,
        "big_double": 20,
        "small_single": 30,
        "small_double": 40,
        "actual_combo": actual,
    }


class _Source:
    def __init__(self, records):
        self.records = list(records)
        self.path = Path("functional-audit.sqlite3")
        self.backtest_calls = 0

    def backtest_records(self):
        self.backtest_calls += 1
        return list(self.records)

    def source_version(self):
        return f"functional-audit-{len(self.records)}"

    def data_status(self):
        return {"data_source": "FUNCTIONAL_AUDIT"}

    def connect(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE vip100_reconstructed_predictions "
            "(algorithm_id TEXT, algorithm_order INTEGER, target_issue TEXT, combination TEXT, hit INTEGER, source_type TEXT)"
        )
        connection.execute(
            "CREATE TABLE vip100_reconstructed_runs (target_issue TEXT, source_type TEXT)"
        )
        return connection


class _DetailAdapter:
    def __init__(self, path: Path):
        self.lab_storage_path = path
        self.limits: list[int] = []

    def condition_metrics(self, _condition_id, _period):
        return {
            "participation_count": 0,
            "hit_count": 0,
            "miss_count": 0,
            "accuracy": None,
            "max_hit_streak": 0,
            "max_miss_streak": 0,
        }

    def condition_records(self, _condition_id, limit):
        self.limits.append(int(limit))
        return [(str(i), "触发", "小单+大双", "大单", "错误") for i in range(int(limit))]

    def load(self, **_kwargs):
        return {"available": True, "latest_issue": "1000"}


def test_generation_payload_keeps_the_real_next_issue(tmp_path, monkeypatch):
    from strategy_lab.conditions import StrategyConditionGenerator
    generate = StrategyConditionGenerator.generate
    def trigger_variants(self, *args, **kwargs):
        # This regression needs one broad and one narrow trigger. The new
        # per-condition directions have their own full-chain coverage.
        kwargs["ranked_predictions"] = False
        return generate(self, *args, **kwargs)
    monkeypatch.setattr(StrategyConditionGenerator, "generate", trigger_variants)
    source = _Source([_record(index) for index in range(1, 41)])
    # The next issue can be untriggered by a rule which participated earlier.
    # Zero-participation rules are no longer accepted as a contrasting seed.
    source.records[-1].update(big_single=5, small_single=35)
    workflow = StrategyLabLiveWorkflow(
        source=source,
        storage=StrategyLabStorage(tmp_path / "strategy_lab.db"),
    )
    payload = workflow.run_generation_batch(
        limit=2, period="最近20期", condition_type=DUAL_COMBINATION
    )
    assert payload["prediction_issue"] == "41"
    assert len(payload["conditions"]) == 2
    assert source.backtest_calls == 1
    assert all(m["participation_count"] > 0 for m in payload["statistics"].values())
    prediction_states = [
        bool(payload["predictions"][item.condition_id])
        for item in payload["conditions"]
    ]
    assert any(prediction_states)
    assert not all(prediction_states)
    projection = StrategyLabReadOnlyAdapter(
        history_source=source,
        lab_storage_path=workflow.storage.path,
    )._lab_condition_summaries()
    assert projection
    assert {
        row["prediction_issue"]
        for row in projection
        if row["prediction_state"] == "TRIGGERED"
    } == {"41"}
    assert {
        row["prediction"] for row in projection
    } <= {"小单+大双", "小双+大单", "待预测"}


def test_condition_projection_preserves_name_and_period_records(tmp_path):
    application = QApplication.instance() or QApplication([])
    adapter = _DetailAdapter(tmp_path / "detail.db")
    page = StrategyLabPhase2Page(
        condition={
            "id": "LAB-ABC",
            "name": "双组合条件 A",
            "params": {"condition_type": DUAL_COMBINATION, "rule_version": STRATEGY_HIT_RULE_VERSION},
            "status": "已完成",
        },
        data_adapter=adapter,
        storage=StrategyLabStorage(tmp_path / "detail.db"),
    )
    try:
        assert page.detail_name.text() == "双组合条件 A"
        assert [page.record_table.horizontalHeaderItem(index).text() for index in range(4)] == [
            "期号", "预测", "实际开奖", "结果"
        ]
        page.period_selector.setCurrentText("最近1000期")
        deadline = time.monotonic() + 3.0
        while (
            page._refresh_task is not None or page._pending_request is not None
        ) and time.monotonic() < deadline:
            application.processEvents()
            time.sleep(0.005)
        application.processEvents()
        assert adapter.limits[-1] == 1000
        assert page.record_table.columnCount() == 4
        assert [page.record_table.item(0, index).text() for index in range(4)] == [
            "0", "小单+大双", "大单", "错误"
        ]
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_list_and_detail_use_identical_recent_100_statistics(tmp_path):
    application = QApplication.instance() or QApplication([])
    source = _Source(
        [_record(index, "大单" if index % 3 else "小双") for index in range(1, 121)]
    )
    isolated_database = type(
        "IsolatedDatabase", (), {"path": tmp_path / "history.db"}
    )()
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    condition = StrategyCondition(
        "LAB-D7FE64DEF071",
        "桌面验收统计一致性条件",
        {
            "condition_type": DUAL_COMBINATION,
            "rule_version": STRATEGY_HIT_RULE_VERSION,
            "selected_groups": ["小单", "大双"],
        },
    )
    storage.save_generated_conditions(
        [condition], test_period="最近100期", status="PASS"
    )
    adapter = StrategyLabReadOnlyAdapter(
        history_source=source, lab_storage_path=storage.path
    )
    page = StrategyLabPhase1Page(
        database=isolated_database, data_adapter=adapter
    )
    try:
        list_metrics = page.live_workflow.statistics_for_conditions(
            [condition], period="最近100期"
        )[condition.condition_id]
        detail_metrics = StatisticsService(adapter).for_condition(
            condition.condition_id, "最近100期"
        )
        fields = (
            "participation_count",
            "hit_count",
            "miss_count",
            "accuracy",
            "max_hit_streak",
            "max_miss_streak",
        )
        assert {key: list_metrics[key] for key in fields} == {
            key: detail_metrics[key] for key in fields
        }

        page._generated_conditions = [condition]
        page._generated_statistics = {condition.condition_id: list_metrics}
        page._generated_period = "最近100期"
        page._condition_rows = [
            {
                "id": condition.condition_id,
                "name": condition.name,
                "params": condition.params,
                "status": "已完成",
                "prediction": "小单+大双",
                "prediction_issue": "121",
            }
        ]
        page._refresh_condition_rows()
        page._show_detail(condition.condition_id)
        detail = page.detail_page
        deadline = time.monotonic() + 5.0
        while (
            detail._refresh_task is not None or detail._pending_request is not None
        ) and time.monotonic() < deadline:
            application.processEvents()
            time.sleep(0.005)
        application.processEvents()

        assert [page.condition_table.item(0, column).text() for column in range(3, 7)] == [
                detail.stat_cards[key].value_label.text()
                for key in ("runs", "hits", "errors", "accuracy")
            ]
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_prediction_cell_omits_issue_and_centers_prediction_label():
    application = QApplication.instance() or QApplication([])
    isolated_root = Path("._strategy_lab_audit_tmp") / "prediction-page"
    isolated_root.mkdir(parents=True, exist_ok=True)
    isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
    page = StrategyLabPhase1Page(database=isolated_database)
    try:
        host = page._prediction_widget(("小单+大双",), "41")
        assert host.findChild(QLabel, "StrategyLabPredictionIssue") is None
        assert [item.text() for item in host.findChildren(QLabel, "StrategyLabPredictionTag")] == ["小单+大双"]
        assert host.layout().alignment() & Qt.AlignCenter
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_home_prediction_requires_the_latest_row_to_trigger(tmp_path):
    source = _Source([_record(index) for index in range(1, 6)])
    workflow = StrategyLabLiveWorkflow(
        source=source,
        storage=StrategyLabStorage(tmp_path / "trigger-gate.db"),
    )
    common = {
        "condition_type": DUAL_COMBINATION,
        "rule_version": STRATEGY_HIT_RULE_VERSION,
    }
    triggered = StrategyCondition(
        "LAB-TRIGGERED",
        "触发",
        {**common, "min_value_min": 0, "min_value_max": 10},
    )
    not_triggered = StrategyCondition(
        "LAB-NOT-TRIGGERED",
        "未触发",
        {**common, "min_value_min": 11, "min_value_max": 20},
    )

    predictions = workflow.predict_many(
        (triggered, not_triggered), records=source.records
    )

    assert predictions[triggered.condition_id]
    assert predictions[not_triggered.condition_id] == ()


def test_home_uses_single_detail_entry_for_selected_row(tmp_path):
    application = QApplication.instance() or QApplication([])
    isolated_database = type(
        "IsolatedDatabase", (), {"path": tmp_path / "history.db"}
    )()
    page = StrategyLabPhase1Page(database=isolated_database)
    try:
        page._condition_rows = [{
            "id": "LAB-ALIGN",
            "display_id": "条件 1",
            "name": "对齐",
            "params": {},
            "prediction": "",
            "prediction_state": "NOT_TRIGGERED",
            "status": "待验证",
        }]
        page._refresh_condition_rows()
        page.show()
        application.processEvents()
        assert page.condition_table.columnCount() == 8
        assert all(
            page.condition_table.horizontalHeaderItem(column).text() != "查看详情"
            for column in range(page.condition_table.columnCount())
        )
        assert page.condition_table.currentRow() == 0
        assert page.detail_button.isEnabled()
        assert page.condition_table.item(0, 7).text() == "未触发"
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_prediction_content_click_prioritizes_triggered_conditions(tmp_path):
    application = QApplication.instance() or QApplication([])
    isolated_database = type(
        "IsolatedDatabase", (), {"path": tmp_path / "history.db"}
    )()
    page = StrategyLabPhase1Page(database=isolated_database)
    try:
        page._condition_rows = [
            {
                "id": "LAB-NOT-TRIGGERED",
                "name": "未触发",
                "params": {},
                "prediction": "",
                "prediction_state": "NOT_TRIGGERED",
                "status": "已完成",
            },
            {
                "id": "LAB-TRIGGERED-A",
                "name": "已触发 A",
                "params": {},
                "prediction": "小单+大双",
                "prediction_state": "TRIGGERED",
                "status": "已完成",
            },
            {
                "id": "LAB-TRIGGERED-B",
                "name": "已触发 B",
                "params": {},
                "prediction": "小双+大单",
                "prediction_state": "TRIGGERED",
                "status": "已完成",
            },
        ]
        page._refresh_condition_rows()

        page.condition_table.horizontalHeader().sectionClicked.emit(7)

        assert [page.condition_table.item(row, 7).text() for row in range(3)] == [
            "小单+大双",
            "小双+大单",
            "未触发",
        ]
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()


def test_accuracy_sort_toggles_descending_then_ascending_with_null_last():
    application = QApplication.instance() or QApplication([])
    table = QTableWidget(3, 2)
    table.setHorizontalHeaderLabels(("条件", "准确率"))
    controller = configure_sortable_table(table, (1,), identity_column=0)
    for row, value in enumerate(("—", "80.0%", "20.0%")):
        table.setItem(row, 0, QTableWidgetItem(f"C-{row}"))
        table.setItem(row, 1, QTableWidgetItem(value))
    controller.begin_refresh()
    controller.complete_refresh()
    table.horizontalHeader().sectionClicked.emit(1)
    assert [table.item(row, 1).text() for row in range(3)] == ["80.0%", "20.0%", "—"]
    table.horizontalHeader().sectionClicked.emit(1)
    assert [table.item(row, 1).text() for row in range(3)] == ["20.0%", "80.0%", "—"]
    table.deleteLater()
    application.processEvents()


def test_required_periods_and_library_detail_name_are_consistent(tmp_path):
    application = QApplication.instance() or QApplication([])
    isolated = StrategyLabStorage(tmp_path / "library.db")
    condition = StrategyCondition(
        "LAB-NAME",
        "真实双组合条件",
        {
            "condition_type": DUAL_COMBINATION,
            "rule_version": STRATEGY_HIT_RULE_VERSION,
            "selected_groups": ["小单", "大双"],
        },
    )
    isolated.save_generated_conditions([condition], test_period="最近100期", status="PASS")
    isolated.set_favorite(condition.condition_id, True)
    isolated.save_prediction(condition.condition_id, "100", ["小单+大双"])
    from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage

    library = StrategyLabConditionLibraryPage(storage=isolated, defer_initial_refresh=False)
    detail = None
    try:
        # The library now reads SQLite on a worker thread; wait for its queued
        # completion signal before asserting the rendered table contents.
        deadline = time.monotonic() + 5.0
        while library._load_task is not None and time.monotonic() < deadline:
            application.processEvents()
            time.sleep(0.01)
        application.processEvents()
        library._stored_cache = [
            {
                **isolated.list_generated_conditions()[0],
                "last_prediction_issue": library._current_prediction_issue,
                "last_prediction": '["小单+大双"]',
            }
        ]
        library._apply_filters()
        assert library._load_task is None, library.table_notice.text()
        assert library.condition_table.rowCount() == 1, library.table_notice.text()
        assert library.condition_table.columnCount() == 10
        headers = [
            library.condition_table.horizontalHeaderItem(index).text()
            for index in range(library.condition_table.columnCount())
        ]
        assert "条件名称" not in headers
        assert "创建时间" not in headers
        assert "保存时间" not in headers
        assert "当前状态" not in headers
        assert "操作" not in headers
        assert headers[0] == "预测期号"
        assert headers[1] == "条件编号"
        assert headers[2] == "状态"
        assert headers[7] == "当前连中"
        assert headers[8] == "当前连错"
        assert headers[9] == "预测内容"
        assert library.detail_button.text() == "查看详情"
        assert not hasattr(library, "cancel_favorite_button")
        row = library._stored_condition_row(isolated.list_generated_conditions()[0])
        stale_row = library._stored_condition_row(
            {
                **isolated.list_generated_conditions()[0],
                "last_prediction": '["小单+大双"]',
                "last_prediction_issue": "100",
            },
            current_prediction_issue="101",
        )
        assert stale_row["prediction"] == "未触发"
        detail = StrategyLabPhase2Page(
            condition={**row, "params": condition.params},
            storage=isolated,
            data_adapter=_DetailAdapter(tmp_path / "library.db"),
        )
        assert detail.detail_name.text() == "真实双组合条件"
        assert headers[9] == "预测内容"
    finally:
        library.close()
        if detail is not None:
            detail.close()
        application.processEvents()


def test_phase1_exposes_all_required_statistical_periods():
    application = QApplication.instance() or QApplication([])
    isolated_root = Path("._strategy_lab_audit_tmp") / "period-page"
    isolated_root.mkdir(parents=True, exist_ok=True)
    isolated_database = type("IsolatedDatabase", (), {"path": isolated_root / "history.db"})()
    page = StrategyLabPhase1Page(database=isolated_database)
    try:
        assert [page.period_selector.itemText(index) for index in range(page.period_selector.count())] == [
            "最近20期", "最近50期", "最近100期", "最近1000期", "全部历史"
        ]
    finally:
        page.close()
        page.deleteLater()
        application.processEvents()

def test_saved_condition_projection_never_runs_a_full_backtest_per_condition(tmp_path):
    source = _Source([_record(index) for index in range(1, 41)])
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    storage.save_generated_conditions(
        [
            StrategyCondition(
                "LAB-FAST",
                "快速投影测试条件",
                {
                    "condition_type": DUAL_COMBINATION,
                    "rule_version": STRATEGY_HIT_RULE_VERSION,
                    "selected_groups": ["小单", "大双"],
                },
            )
        ],
        test_period="最近20期",
        status="PASS",
    )
    adapter = StrategyLabReadOnlyAdapter(
        history_source=source,
        lab_storage_path=storage.path,
    )

    rows = adapter._lab_condition_summaries(source_version=source.source_version())

    assert len(rows) == 1
    assert rows[0]["id"] == "LAB-FAST"
    assert source.backtest_calls == 0


def test_history_remains_available_when_no_strategy_conditions_exist(tmp_path):
    source = _Source([_record(index) for index in range(1, 41)])
    storage = StrategyLabStorage(tmp_path / "empty-lab.db")
    adapter = StrategyLabReadOnlyAdapter(
        history_source=source,
        lab_storage_path=storage.path,
    )

    snapshot = adapter.load(force=True)

    assert snapshot["available"] is True
    assert snapshot["period_count"] == 40
    assert snapshot["algorithm_count"] == 0
    # The source is read once for the snapshot, not once for every condition.
    assert source.backtest_calls == 1


def test_batch_condition_metrics_reads_history_once_for_all_conditions_and_periods(tmp_path):
    source = _Source([_record(index) for index in range(1, 101)])
    storage = StrategyLabStorage(tmp_path / "batch-lab.db")
    conditions = [
        StrategyCondition(
            f"LAB-BATCH-{index}",
            f"批量条件 {index}",
            {
                "condition_type": DUAL_COMBINATION,
                "rule_version": STRATEGY_HIT_RULE_VERSION,
                "selected_groups": ["小单", "大双"],
            },
        )
        for index in range(2)
    ]
    storage.save_generated_conditions(conditions, test_period="最近100期", status="PASS")
    adapter = StrategyLabReadOnlyAdapter(
        history_source=source,
        lab_storage_path=storage.path,
    )

    result = adapter.condition_metrics_many(
        [condition.condition_id for condition in conditions],
        (20, 100),
    )

    assert source.backtest_calls == 1
    assert set(result) == {condition.condition_id for condition in conditions}
    assert all(set(values) == {20, 100} for values in result.values())


def test_snapshot_does_not_materialize_unused_algorithm_prediction_rows(tmp_path):
    source = _Source([_record(index) for index in range(1, 41)])
    source.connect = lambda: (_ for _ in ()).throw(
        AssertionError("unused algorithm detail query should not run")
    )
    adapter = StrategyLabReadOnlyAdapter(
        history_source=source,
        lab_storage_path=tmp_path / "empty-lab.db",
    )

    snapshot = adapter.load(force=True)

    assert snapshot["available"] is True
    assert snapshot["algorithm_records"] == {}


def test_display_status_accepts_persisted_chinese_labels():
    from strategy_lab.lifecycle import display_status

    assert display_status("已完成") == "已完成"
    assert display_status("运行中") == "运行中"
    assert display_status("待验证") == "待验证"
    assert display_status("已冻结") == "已冻结"
    assert display_status("失败") == "失败"
