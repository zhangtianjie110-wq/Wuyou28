"""Check the page against live databases without changing production data."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Lock
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.phase1_page import StrategyLabPhase1Page, _Phase1RefreshTask
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.vip100_history import Vip100HistoryDataSource


class ReadOnlyStorage(StrategyLabStorage):
    def __init__(self, path):
        self.path = Path(path)
        self._connection_count = 0
        self._connection_count_lock = Lock()

    @contextmanager
    def _connect(self):
        with self._connection_count_lock:
            self._connection_count += 1
        connection = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()


def main():
    app = QApplication.instance() or QApplication([])
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    adapter = StrategyLabReadOnlyAdapter(history_source=source, lab_storage_path=storage.path)
    workflow = StrategyLabLiveWorkflow(source, storage)
    result = {"verified_at": datetime.now().astimezone().isoformat(), "production_writes": False}
    snapshots, failures = [], []
    worker = _Phase1RefreshTask(adapter, workflow, "最近100期", 1, recover=False)
    worker.signals.completed.connect(lambda _request_id, snapshot: snapshots.append(snapshot))
    worker.signals.failed.connect(lambda _request_id, message: failures.append(message))
    started = time.perf_counter()
    worker.run()
    result["read_snapshot_seconds"] = round(time.perf_counter() - started, 4)
    assert not failures, failures
    assert len(snapshots) == 1
    snapshot = snapshots[0]
    conditions = snapshot["generated_conditions"]
    metrics = snapshot["generated_statistics"]
    target = str(int(snapshot["latest_issue"]) + 1)
    assert len(conditions) == 1300
    assert len(metrics) == len(conditions), (len(metrics), len(conditions))
    assert all(str(row["prediction_issue"]) == target for row in snapshot["conditions"])
    assert all(m["participation_count"] == m["hit_count"] + m["miss_count"] for m in metrics.values())
    result.update(history_rows=snapshot["period_count"], latest_history_issue=snapshot["latest_issue"],
                  prediction_target=target, conditions=len(conditions), cached_metrics=len(metrics),
                  stale_metrics=sum(bool(m.get("stale")) for m in metrics.values()))
    with tempfile.TemporaryDirectory(prefix="wuyou-condition-page-") as temp:
        isolated_database = type("IsolatedDatabase", (), {"path": Path(temp) / "history.db"})()
        page = StrategyLabPhase1Page(database=isolated_database)
        try:
            requested = []
            page._start_period_statistics = lambda *args: requested.append(args)
            page._apply_refresh_snapshot(snapshot)
            assert page.condition_table.rowCount() == len(conditions)
            first_rows = []
            for row in range(page.condition_table.rowCount()):
                assert page.condition_table.item(row, 0).text() == target
                values = [page.condition_table.item(row, col).text() for col in (3, 4, 5)]
                assert all(v not in ("", "—") for v in values), (row, values)
                assert int(values[0]) == int(values[1]) + int(values[2])
                if row < 3:
                    first_rows.append([page.condition_table.item(row, col).text() for col in range(7)])
            result.update(rendered_rows=page.condition_table.rowCount(),
                          refresh_scheduled=bool(requested), period_hint=page.period_hint.text(),
                          first_rows=first_rows, status="PASS")
        finally:
            page.close()
            page.deleteLater()
            app.processEvents()
    output = ROOT / "condition_refresh_perf_20261031_evidence" / "live_data_page_check.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
