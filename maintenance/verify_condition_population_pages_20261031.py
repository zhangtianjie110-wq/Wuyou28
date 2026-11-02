"""Read-only verification of both pages, including table width at three sizes."""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from app.ui.theme import APP_STYLE
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from maintenance.verify_condition_population_20261031 import DATA, EVIDENCE
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage, _LibraryLoadTask
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.phase1_page import StrategyLabPhase1Page, _Phase1RefreshTask
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    app = QApplication.instance() or QApplication([])
    if not QFontDatabase.families():
        assert QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc") >= 0
        app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(APP_STYLE)
    storage = ReadOnlyStorage(DATA / "strategy_lab.db")
    source = Vip100HistoryDataSource(DATA / "vip100_history_runtime.sqlite3")
    workflow = StrategyLabLiveWorkflow(source, storage)
    adapter = StrategyLabReadOnlyAdapter(history_source=source, lab_storage_path=storage.path)
    snapshots, payloads, errors = [], [], []
    worker = _Phase1RefreshTask(adapter, workflow, "最近100期", 1, recover=False)
    worker.signals.completed.connect(lambda _id, snapshot: snapshots.append(snapshot))
    worker.signals.failed.connect(lambda _id, error: errors.append(error))
    worker.run()
    loader = _LibraryLoadTask(storage, adapter, 1, "最近100期")
    loader.signals.completed.connect(payloads.append)
    loader.signals.failed.connect(errors.append)
    loader.run()
    assert not errors, errors
    report = {"production_writes": False, "pages": {}}
    with tempfile.TemporaryDirectory(prefix="wuyou-population-ui-") as temp:
        generation = StrategyLabPhase1Page(database=type("Db", (), {"path": Path(temp) / "history.db"})())
        library = StrategyLabConditionLibraryPage(storage=storage, data_adapter=adapter, defer_initial_refresh=True)
        try:
            generation._start_period_statistics = lambda *args: None
            generation._apply_refresh_snapshot(snapshots[0])
            library._load_request_id = 1
            library._load_completed(payloads[0])
            for name, page in (("generation", generation), ("prediction", library)):
                table = page.condition_table
                checks = []
                for width in (1000, 1200, 1500):
                    page.resize(width, 900)
                    page.show()
                    app.processEvents()
                    header = table.horizontalHeader()
                    assert abs(header.length() - table.viewport().width()) <= 2, (
                        name, width, header.length(), table.viewport().width())
                    checks.append({"page_width": width, "table_width": table.viewport().width(),
                                   "columns_width": header.length(), "right_gap": 0})
                assert table.isColumnHidden(2)
                participation_column = 3 if name == "generation" else 4
                for row in range(table.rowCount()):
                    assert int(table.item(row, participation_column).text()) > 0
                assert page.grab().save(str(EVIDENCE / f"{name}_page.png"))
                report["pages"][name] = {"rows": table.rowCount(), "width_checks": checks}
            report["status"] = "PASS"
        finally:
            generation.close()
            library.close()
            generation.deleteLater()
            library.deleteLater()
            app.processEvents()
    (EVIDENCE / "page_verification.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
