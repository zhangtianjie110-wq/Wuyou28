from types import SimpleNamespace
from unittest.mock import Mock

from app.ui.main_window import MainWindow


def test_history_waits_for_official_draw_catchup():
    window = SimpleNamespace(yu28_controller=SimpleNamespace(busy=True), _history_sync=Mock())
    MainWindow._schedule_history_sync(window)
    window._history_sync.assert_not_called()


def test_noop_draw_poll_releases_pending_history_catchup():
    window = SimpleNamespace(_closing=False, _schedule_history_sync=Mock())
    MainWindow._on_yu28_synced(window, {"inserted": 0, "updated": 0})
    window._schedule_history_sync.assert_called_once()
    window._schedule_history_sync.reset_mock()
    MainWindow._on_yu28_synced(window, {"inserted": 0, "updated": 0})
    window._schedule_history_sync.assert_not_called()
    MainWindow._on_yu28_synced(window, {"inserted": 64, "updated": 0})
    window._schedule_history_sync.assert_not_called()


def test_progress_is_visible_and_close_ignores_late_callbacks():
    status_bar, label, detail = Mock(), Mock(), Mock()
    window = SimpleNamespace(_closing=False, statusBar=lambda: status_bar,
                             runtime_status_cards={"draw": (label, detail)})
    MainWindow._on_yu28_status(window, "YU28 自动补数 64/2100 期", "working")
    status_bar.showMessage.assert_called_once_with("YU28 自动补数 64/2100 期", 0)
    label.setText.assert_called_once_with("● 补数中")
    window._closing = True
    MainWindow._on_yu28_status(window, "late", "error")
    assert status_bar.showMessage.call_count == 1
