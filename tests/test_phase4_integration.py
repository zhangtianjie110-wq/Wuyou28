from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.backup import RestorePreconditionError, restore_block_marker_path
from app.runtime_manager import RuntimeManager
from app.ui.history_page import HistoryPage
from app.ui.main_window import MainWindow


class _RawWriter:
    def trigger_for_draw(self, issue: str) -> dict[str, str]:
        return {"status": "READY", "draw_issue": issue}


class _LockedRecovery:
    def trigger_for_draw(self, issue: str) -> dict[str, str]:
        return {
            "status": "IN_PROGRESS",
            "target_issue": str(int(issue) + 1),
            "producer": "LOCK_OWNER",
        }


def test_locked_producer_status_does_not_start_prediction_download():
    callback_result: list[dict] = []
    callback_finished = threading.Event()
    manager = RuntimeManager(
        SimpleNamespace(),
        vip100_recovery=_LockedRecovery(),
        raw_input_writer=_RawWriter(),
    )

    enqueued = manager.trigger_next_prediction(
        {"nbr": "100"},
        callback=lambda result: (
            callback_result.append(result),
            callback_finished.set(),
        ),
    )

    assert enqueued["status"] == "ENQUEUED"
    assert callback_finished.wait(2)
    assert callback_result[0]["status"] == "IN_PROGRESS"
    assert callback_result[0]["raw_input"]["status"] == "READY"
    assert callback_result[0]["prediction"]["producer"] == "LOCK_OWNER"

    downloads: list[tuple[object, object]] = []
    window = SimpleNamespace(
        _closing=False,
        home_page=SimpleNamespace(
            start_prediction_sync=lambda issue=None, trace=None: downloads.append(
                (issue, trace)
            )
        ),
        _logger=logging.getLogger("phase4-integration"),
    )
    MainWindow._on_prediction_ready(window, callback_result[0])

    assert downloads == []


def test_history_page_direct_reader_honors_recovery_block_marker(
    tmp_path: Path, monkeypatch
):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    history = data_dir / "vip100_history.sqlite3"
    history.write_bytes(b"blocked test database")
    marker = restore_block_marker_path(history)
    marker.write_text(
        json.dumps({"status": "ROLLBACK_FAILED"}), encoding="utf-8"
    )
    monkeypatch.setattr(
        "strategy_lab.vip100_history.resolve_history_database", lambda: history
    )
    page = SimpleNamespace(_issue_key=lambda value: str(value or "").strip())

    with pytest.raises(RestorePreconditionError, match="恢复回滚失败标记"):
        HistoryPage._reconstructed_prediction_records(page, ["100"])
