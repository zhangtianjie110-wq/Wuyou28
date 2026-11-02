"""Apply existing desktop preferences without relocating user databases."""
from pathlib import Path
import logging
import subprocess
import sys


def set_windows_autostart(enabled: bool, *, executable=None, registry=None) -> None:
    """Manage only this application's current-user Windows Run value."""
    if registry is None:
        import winreg as registry
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    value_name = "Wuyou28"
    if enabled:
        current = Path(executable or sys.executable).resolve()
        launcher = (current.parent.parent.parent / "Wuyou28Launcher.exe"
                    if current.parent.parent.name.lower() == "runtime" else current)
        if not launcher.is_file():
            raise FileNotFoundError(f"开机自启启动器不存在：{launcher}")
        command = subprocess.list2cmdline([str(launcher)])
        with registry.CreateKeyEx(registry.HKEY_CURRENT_USER, key_path, 0, registry.KEY_SET_VALUE) as key:
            registry.SetValueEx(key, value_name, 0, registry.REG_SZ, command)
    else:
        try:
            with registry.OpenKey(registry.HKEY_CURRENT_USER, key_path, 0, registry.KEY_SET_VALUE) as key:
                try:
                    registry.DeleteValue(key, value_name)
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            pass


def apply_log_level(database) -> None:
    value = str(database.get_setting("log_level", "INFO")).upper()
    level = {"INFO": logging.INFO, "DEBUG": logging.DEBUG, "WARNING": logging.WARNING}.get(value, logging.INFO)
    logging.getLogger().setLevel(level)
