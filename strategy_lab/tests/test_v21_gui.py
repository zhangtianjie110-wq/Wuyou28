import os
import sqlite3

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from strategy_lab.page import StrategyExperimentPage
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.tests.test_page import _Database


class _HistorySource:
    def backtest_records(self):
        return []


def test_v21_mode_and_fixed_validation_are_visible(tmp_path):
    app = QApplication.instance() or QApplication([])
    page = StrategyExperimentPage(
        _Database(),
        storage=StrategyLabStorage(tmp_path / "strategy_lab.db"),
        history_source=_HistorySource(),
    )
    assert page.experiment_mode.currentData() == "v21"
    assert [page.experiment_mode.itemText(i) for i in range(3)] == [
        "基础回测 v1", "可复现实验 v2", "稳健型实验 v2.1"
    ]
    assert page.page_header.subtitle_label.text() == "自动化测试策略，快速筛选优质策略"
    assert page.results.columnCount() == 7
    assert [page.results.horizontalHeaderItem(i).text() for i in range(7)] == [
        "策略名称", "触发次数", "训练命中率", "验证命中率", "最近表现", "状态", "详情"
    ]
    assert [page.data_range.itemText(i) for i in range(page.data_range.count())] == [
        "全部", "最近500", "最近1000", "最近5000"
    ]
    assert page.result_tabs.tabBar().isHidden()
    assert "70%" in page.validation_plan.text()
    assert "20%" in page.validation_plan.text()
    assert "10%" in page.validation_plan.text()
    assert page.v21_button.text() == "开始实验"
    assert page.experiment_detail_button.text() == "实验详情"
    assert page.csv_export_button.text() == "导出 CSV"
    assert page.xlsx_export_button.text() == "导出 Excel"
    assert page.compare_experiments_button.text() == "对比实验"
    assert page.result_tabs.tabText(7) == "稳定性 v2.1"
    assert page.experiment_history.count() == 0
    assert page.reproduce_button.isEnabled() is False
    page.close()
    app.processEvents()


def test_gui_run_table_is_initialized(tmp_path):
    storage = StrategyLabStorage(tmp_path / "strategy_lab.db")
    storage.save_gui_run({
        "gui_run_id": "GUI-TEST",
        "started_at": "2026-09-29T00:00:00+08:00",
        "experiment_type": "v2.1",
        "parameters": {"validation": {"train_ratio": 0.7}},
        "snapshot_id": "SNAP-TEST",
        "status": "PASS",
    })
    with sqlite3.connect(tmp_path / "strategy_lab.db") as connection:
        row = connection.execute(
            "SELECT experiment_type, snapshot_id, status FROM experiment_gui_runs WHERE gui_run_id = 'GUI-TEST'"
        ).fetchone()
    assert row == ("v2.1", "SNAP-TEST", "PASS")
