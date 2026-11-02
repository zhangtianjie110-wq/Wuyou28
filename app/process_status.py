"""Read process liveness without requesting control over service processes."""
from __future__ import annotations

import os
import sys


def _windows_process_running(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    # Services can run under another security token. Querying liveness needs
    # only limited information, whereas os.kill(pid, 0) requests broad access.
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5  # Access denied still identifies an existing process.
    try:
        exit_code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return ctypes.get_last_error() == 5
        return exit_code.value == 259  # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def process_running(pid: object, *, exclude_current: bool = False) -> bool:
    try:
        value = int(pid)
    except (TypeError, ValueError, OverflowError):
        return False
    if value <= 0 or value > 0xFFFFFFFF or (exclude_current and value == os.getpid()):
        return False
    if sys.platform == "win32":
        return _windows_process_running(value)
    try:
        os.kill(value, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True
