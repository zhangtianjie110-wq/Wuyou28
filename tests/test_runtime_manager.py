from __future__ import annotations

from unittest.mock import Mock

from app.runtime_manager import RuntimeManager


def test_runtime_manager_starts_existing_controller_once():
    controller = Mock()
    manager = RuntimeManager(controller)

    first = manager.start()
    second = manager.start()

    assert first == second
    assert first["RUNTIME_MANAGER_START"] == 1
    assert first["CAPTURE_SERVICE_START"] == 1
    assert first["YU28_REALTIME_START"] == 1
    assert first["DRAW_DATABASE_WRITE_SERVICE"] == 1
    assert first["LE28_COLLECTOR_START"] == 0
    controller.start.assert_called_once_with()

    manager.stop()
    manager.stop()
    controller.stop.assert_called_once_with()
