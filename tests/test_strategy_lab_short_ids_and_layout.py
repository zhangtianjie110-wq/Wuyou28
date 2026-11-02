from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTableWidget

from strategy_lab.condition_compare_page import StrategyLabConditionComparePage
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage
from strategy_lab.experiment_history_page import StrategyLabExperimentHistoryPage
from strategy_lab.models import StrategyCondition
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.phase2_page import StrategyLabPhase2Page
from strategy_lab.simulation_page import StrategyLabSimulationPage
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.ui_tokens import CARD_SPACING, PAGE_BOTTOM, PAGE_MARGIN, PAGE_TOP


def _condition(condition_id: str, name: str) -> StrategyCondition:
    return StrategyCondition(
        condition_id,
        name,
        {
            "condition_type": "SIZE_PARITY",
            "rule_version": 2,
            "selected_groups": ["大单"],
        },
    )


def test_condition_display_ids_survive_sort_filter_soft_delete_and_reopen(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    conditions = [
        _condition("LAB-D7FE64DEF071", "旧条件"),
        _condition("LAB-SECOND", "第二条件"),
        _condition("LAB-THIRD", "第三条件"),
    ]
    # This test needs three distinct rules, not renamed duplicates.
    conditions = [StrategyCondition(c.condition_id, c.name, {**c.params, "min_value_min": index})
                  for index, c in enumerate(conditions)]
    storage.save_generated_conditions(conditions, test_period="最近100期", status="PASS")

    original = storage.condition_display_ids()
    assert original == {
        "LAB-D7FE64DEF071": "C001",
        "LAB-SECOND": "C002",
        "LAB-THIRD": "C003",
    }
    storage.soft_delete_condition("LAB-SECOND", True)
    reopened = StrategyLabStorage(storage.path)
    assert reopened.condition_display_ids() == original
    visible_rows = reopened.list_generated_conditions()
    assert {row["display_id"] for row in visible_rows} == {"C001", "C003"}
    assert {
        row["condition_id"] for row in reopened.list_generated_conditions()
    } == {"LAB-D7FE64DEF071", "LAB-THIRD"}


def test_short_id_is_shared_by_home_library_compare_detail_and_simulation(tmp_path):
    app = QApplication.instance() or QApplication([])
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    condition = _condition("LAB-D7FE64DEF071", "一致性条件")
    storage.save_generated_conditions([condition], test_period="最近100期", status="PASS")
    storage.set_favorite(condition.condition_id, True)
    storage.save_prediction(condition.condition_id, "100", ["大"])
    raw_id = condition.condition_id
    short_id = storage.condition_display_ids()[raw_id]
    assert short_id == "C001"
    adapter = SimpleNamespace(
        history_source=object(),
        lab_storage_path=storage.path,
        invalidate_cache=lambda: None,
    )
    home = StrategyLabPhase1Page(
        database=SimpleNamespace(path=tmp_path / "history.db"),
        data_adapter=adapter,
    )
    library = StrategyLabConditionLibraryPage(
        storage=storage, data_adapter=adapter, defer_initial_refresh=True
    )
    compare = StrategyLabConditionComparePage(
        data_adapter=SimpleNamespace(load=lambda **_kwargs: {}),
        defer_initial_load=True,
    )
    detail = StrategyLabPhase2Page(
        condition={
            "id": raw_id,
            "display_id": short_id,
            "name": condition.name,
            "params": condition.params,
            "status": "已完成",
        },
        data_adapter=SimpleNamespace(),
        storage=storage,
        defer_initial_refresh=True,
    )

    class Workflow:
        def __init__(self):
            self.storage = storage

    simulation = StrategyLabSimulationPage(workflow=Workflow())
    try:
        home._condition_rows = [
            {
                "id": raw_id,
                "display_id": short_id,
                "name": condition.name,
                "status": "已完成",
                "prediction": "大单",
            }
        ]
        home._refresh_condition_rows()
        assert home.condition_table.item(0, 1).text() == short_id
        assert home.condition_table.item(0, 1).data(256) == raw_id

        stored = storage.list_generated_conditions()[0]
        row = library._stored_condition_row(stored, {})
        assert row["id"] == raw_id and row["display_id"] == short_id
        library._stored_cache = [stored]
        library._metrics_cache = {raw_id: {}}
        library._current_prediction_issue = "100"
        library._apply_filters()
        assert library.condition_table.item(0, 0).text() == "100"
        assert library.condition_table.item(0, 1).text() == short_id
        assert library.condition_table.toolTip() == ""
        assert library.condition_table.item(0, 1).toolTip() == ""
        assert library.condition_table.columnCount() == 10
        assert library.condition_table.isColumnHidden(2)
        assert library.detail_button.isEnabled()

        compare._apply_refresh_payload(
            {
                "request_id": 1,
                "period": "最近100期",
                "conditions": [
                    {
                        "id": raw_id,
                        "display_id": short_id,
                        "name": condition.name,
                        "status": "已完成",
                        "prediction": "大单",
                    }
                ],
                "selected_ids": [raw_id],
                "metrics": {raw_id: {}},
            }
        )
        compare.resize(1120, 720)
        compare.show()
        app.processEvents()
        assert compare.compare_table.item(0, 0).text() == short_id
        assert compare.compare_table.cellWidget(0, 0) is None
        for column in (7, 8):
            assert compare.compare_table.cellWidget(0, column) is None
            assert compare.compare_table.item(0, column).textAlignment() == int(Qt.AlignCenter)
            assert compare.compare_table.rowHeight(0) == 44
        assert compare.condition_selector.currentText() == short_id
        assert compare.condition_selector.currentData() == raw_id
        assert detail.detail_id.text() == short_id

        simulation.set_conditions([condition], {raw_id: short_id})
        assert simulation.condition_list.item(0).text().startswith(short_id)
        assert simulation.condition_list.item(0).data(256) == raw_id
        assert simulation.condition_selector.itemData(0) == raw_id
        assert simulation._selected_ids == [raw_id]
    finally:
        for page in (home, library, compare, detail, simulation):
            page.close()
            page.deleteLater()
        app.processEvents()


def test_lab_pages_use_shared_outer_geometry_tokens(tmp_path):
    app = QApplication.instance() or QApplication([])
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    adapter = SimpleNamespace(history_source=object(), lab_storage_path=storage.path)
    phase1 = StrategyLabPhase1Page(
        database=SimpleNamespace(path=tmp_path / "history.db"), data_adapter=adapter
    )
    pages = [
        phase1,
        phase1._ensure_backtest_page(),
        phase1._ensure_library_page(),
        StrategyLabPhase2Page(
            condition={"id": "LAB-X", "name": "布局条件"},
            data_adapter=SimpleNamespace(),
            storage=storage,
            defer_initial_refresh=True,
        ),
    ]
    try:
        for page in pages:
            margins = page.layout().contentsMargins()
            assert (margins.left(), margins.top(), margins.right(), margins.bottom()) == (
                PAGE_MARGIN,
                PAGE_TOP,
                PAGE_MARGIN,
                PAGE_BOTTOM,
            ), page.objectName()
            assert page.layout().spacing() == CARD_SPACING, page.objectName()
            title = page.findChild(QLabel, "PageHeaderTitle")
            subtitle = page.findChild(QLabel, "PageHeaderSubtitle")
            assert title is not None and title.text().strip(), page.objectName()
            assert subtitle is not None and subtitle.text().strip(), page.objectName()
            for table in page.findChildren(QTableWidget):
                assert table.columnCount() > 0, page.objectName()
                assert table.focusPolicy() == Qt.NoFocus, table.objectName()
                assert all(
                    table.horizontalHeaderItem(column) is not None
                    and table.horizontalHeaderItem(column).text().strip()
                    for column in range(table.columnCount())
                ), table.objectName()
                assert table.verticalScrollBarPolicy().name == "ScrollBarAsNeeded"
        assert phase1._ensure_library_page().objectName() == "StrategyLabConditionLibraryPage"
    finally:
        for page in pages:
            page.close()
            page.deleteLater()
        app.processEvents()


def test_experiment_history_preserves_single_record_area_and_result_callback(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = StrategyLabExperimentHistoryPage(
        data_adapter=SimpleNamespace(history_source=None),
        storage=StrategyLabStorage(tmp_path / "strategy_lab.db"),
        defer_initial_refresh=True,
    )
    try:
        page._apply_gui_runs(
            [
                {
                    "gui_run_id": "RUN-001",
                    "experiment_type": "真实回测",
                    "status": "COMPLETED",
                    "started_at": "2026-10-22 12:00:00",
                    "result_summary": {"condition_count": 2},
                }
            ]
        )
        requested = []
        page.result_requested.connect(requested.append)
        page._filter_and_render()
        page.resize(1120, 720)
        page.show()
        app.processEvents()

        assert page.findChildren(QTableWidget) == [page.experiment_table]
        assert page.experiment_table.rowCount() == 1
        assert page.experiment_table.item(0, 0).text() == "E001"
        assert page.experiment_table.item(0, 0).data(256) == "RUN-001"
        assert page.experiment_table.item(0, 0).toolTip() == "RUN-001"
        assert page.experiment_table.item(0, 2).text() == "10-22 12:00"
        assert page.experiment_table.item(0, 3).text() == "2"
        assert [
            page.experiment_table.horizontalHeaderItem(index).text()
            for index in range(page.experiment_table.columnCount())
        ] == [
            "实验编号", "实验名称", "创建时间", "条件数量", "测试周期",
            "生成状态", "回测状态",
        ]

        page.search_input.setText("does-not-exist")
        assert page.experiment_table.rowCount() == 0
        page.search_input.setText("RUN-001")
        assert page.experiment_table.rowCount() == 1

        assert page.experiment_table.columnCount() == 7
        used_width = sum(
            page.experiment_table.columnWidth(column)
            for column in range(page.experiment_table.columnCount())
        )
        assert abs(used_width - page.experiment_table.viewport().width()) <= 8
        assert page.experiment_table.font().pixelSize() == 14
        assert page.previous_page_button.text() == "上一页"
        assert page.next_page_button.text() == "下一页"
        assert page.page_label.text() == "第 1 / 1 页 · 共 1 条实验"
        assert not hasattr(page, "page_size_selector")
        assert page.result_button.isEnabled()
        assert not page.rerun_button.isEnabled()
        assert page.more_button.isEnabled()
        page.result_button.click()
        assert requested == ["RUN-001"]
    finally:
        page.close()
        page.deleteLater()
        app.processEvents()


def test_condition_generator_preserves_d4_editable_count_control(tmp_path):
    app = QApplication.instance() or QApplication([])
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    phase1 = StrategyLabPhase1Page(
        database=SimpleNamespace(path=tmp_path / "history.db"),
        data_adapter=SimpleNamespace(
            history_source=object(),
            lab_storage_path=storage.path,
        ),
    )
    generator = phase1._ensure_generator_page()
    try:
        assert generator.generation_count.isEditable()
        assert [
            generator.generation_count.itemText(index)
            for index in range(generator.generation_count.count())
            ] == ["10", "50", "100", "500", "1000", "5000", "10000"]
    finally:
        phase1.close()
        phase1.deleteLater()
        app.processEvents()
