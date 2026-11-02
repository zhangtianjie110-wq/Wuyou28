from __future__ import annotations

import os
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

from app.process_status import process_running
from app.raw_input_writer import RawInputWriterManager
from app.vip100_auto_recovery import Vip100AutoRecovery
from app.integration.data_center_repository import DataCenterRepository


def test_liveness_queries_leave_live_process_running_and_detect_exit():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        for check in (process_running, RawInputWriterManager._pid_running,
                      Vip100AutoRecovery._pid_running, DataCenterRepository._pid_running):
            assert check(child.pid)
            assert child.poll() is None
    finally:
        child.terminate()
        child.wait(timeout=5)
    assert not process_running(child.pid)


@pytest.mark.parametrize("pid", [None, "invalid", -1, 0, float("inf"), 2**40])
def test_invalid_process_ids_are_not_alive(pid):
    assert not process_running(pid)


def test_current_process_exclusion_is_explicit():
    assert process_running(os.getpid())
    assert not process_running(os.getpid(), exclude_current=True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process query API")
def test_windows_probe_uses_limited_rights_and_closes_handle():
    kernel = MagicMock()
    kernel.OpenProcess.return_value = 123

    def read_exit_code(handle, pointer):
        pointer._obj.value = 259
        return True

    kernel.GetExitCodeProcess.side_effect = read_exit_code
    with patch("ctypes.WinDLL", return_value=kernel):
        assert process_running(42)
    kernel.OpenProcess.assert_called_once_with(0x1000, False, 42)
    kernel.CloseHandle.assert_called_once_with(123)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process query API")
@pytest.mark.parametrize("error,expected", [(5, True), (87, False)])
def test_windows_access_denied_does_not_report_live_service_offline(error, expected):
    kernel = MagicMock()
    kernel.OpenProcess.return_value = None
    with patch("ctypes.WinDLL", return_value=kernel), patch("ctypes.get_last_error", return_value=error):
        assert process_running(42) is expected
    kernel.CloseHandle.assert_not_called()
