"""Render both condition pages using read-only live data and isolated widgets."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from app.ui.theme import APP_STYLE
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage, _LibraryLoadTask
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.services import StatisticsService
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    app = QApplication.instance() or QApplication([])
    for font in ("msyh.ttc","msyhbd.ttc","segoeui.ttf"):
        QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{font}")
    app.setFont(QFont("Microsoft YaHei UI",9))
    app.setStyleSheet(APP_STYLE)
    output = ROOT / "software_audit_20261101"
    output.mkdir(exist_ok=True)
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    workflow = StrategyLabLiveWorkflow(source,storage)
    adapter = StrategyLabReadOnlyAdapter(history_source=source,lab_storage_path=storage.path)
    conditions = workflow.load_generated_conditions(100000)
    records = source.backtest_records()
    metrics = workflow.statistics.calculate_many(conditions,records,period="最近100期",persist=False)
    snapshot = adapter.load(force=True)
    target = workflow.predictions.target_issue(records)
    snapshot.update(generated_conditions=conditions,generated_statistics=metrics,
                    statistics_period="最近100期",statistics_current=True,saved_conditions_snapshot=True)
    for row in snapshot.get("conditions") or ():
        row["prediction_issue"] = target
    report = {"production_writes":False,"pages":{},"detail_checks":[]}
    # Skip the loader's write-side maintenance for this read-only audit.
    storage.deduplicate_generated_conditions = lambda: []
    payloads, errors = [], []
    loader = _LibraryLoadTask(storage, adapter, 1, "最近100期")
    loader.signals.completed.connect(payloads.append)
    loader.signals.failed.connect(errors.append)
    started = time.perf_counter()
    loader.run()
    assert not errors, errors
    projection = payloads[0]
    assert not projection["metrics_warning"], projection["metrics_warning"]
    for condition_id, values in projection["metrics"].items():
        assert (values["current_hit_streak"], values["current_miss_streak"]) == (
            metrics[condition_id]["current_hit_streak"], metrics[condition_id]["current_miss_streak"])
    report["prediction_loader"] = {"seconds": round(time.perf_counter()-started,4),
                                   "rows":len(projection["stored"]),"canonical_streaks":True}
    selected = {}
    for condition in conditions:
        selected.setdefault(condition.params["condition_type"],condition)
    for kind,condition in selected.items():
        windows = ("最近20期","最近50期","最近100期","最近1000期","全部历史")
        detail = adapter.condition_detail_snapshot(condition.condition_id,windows)
        for window in windows:
            rows = detail["records"][window]
            stats = StatisticsService._normalize_metrics(condition.condition_id,window,detail["statistics"][window])
            assert len(rows) == stats["participation_count"]
            assert sum(row[4]=="命中" for row in rows) == stats["hit_count"]
            assert sum(row[4]=="错误" for row in rows) == stats["miss_count"]
            report["detail_checks"].append({"kind":kind,"window":window,"records":len(rows)})
    with tempfile.TemporaryDirectory(prefix="wuyou-audit-ui-") as temporary:
        generation = StrategyLabPhase1Page(database=type("Db",(),{"path":Path(temporary)/"history.db"})())
        library = StrategyLabConditionLibraryPage(storage=storage,data_adapter=adapter,defer_initial_refresh=True)
        try:
            generation._start_period_statistics = lambda *args: None
            generation._apply_refresh_snapshot(snapshot)
            library._stored_cache = projection["stored"]
            library._metrics_cache = projection["metrics"]
            library._current_prediction_issue = projection["current_prediction_issue"]
            library._apply_filters()
            for name,page in (("generation",generation),("prediction",library)):
                checks=[]
                for width in (1000,1200,1500):
                    page.resize(width,900)
                    page.show()
                    app.processEvents()
                    table=page.condition_table
                    gap=abs(table.horizontalHeader().length()-table.viewport().width())
                    assert gap <= 2,(name,width,gap)
                    assert table.isColumnHidden(2)
                    checks.append({"width":width,"table_width":table.viewport().width(),"right_gap":gap})
                assert page.grab().save(str(output/f"{name}.png"))
                report["pages"][name]={"rows":page.condition_table.rowCount(),"layout":checks}
        finally:
            for page in (generation,library):
                page.close()
                page.deleteLater()
            app.processEvents()
    report["status"]="PASS"
    (output/"ui_audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=="__main__":
    main()
