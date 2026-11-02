"""Minimal frozen-package startup check without importing the Qt UI."""
from __future__ import annotations

import tempfile
from pathlib import Path
import os
import hashlib
import json

from .database import Database
from .runtime_manifest import validate_runtime
from .vip100_history_sync import (
    PROTECTED_ALGORITHM_HASH,
    _load_evaluator,
    _verified_canonical_layout,
    resolve_canonical_engine_root,
)


def _report(message: str) -> None:
    """Keep the self-test result independent of GUI process stdout handles."""
    try:
        print(message, flush=True)
    except OSError:
        # A frozen GUI executable may inherit an invalid/closed stdout handle
        # when launched from Explorer or a shell.  Logging remains available;
        # this must not turn a successful runtime check into a false failure.
        pass


def _write_runtime_failure(stage: str, exc: BaseException) -> None:
    try:
        log_path = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "无忧28" / "logs" / "runtime.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(f"SELF_TEST_{stage}_FAIL {type(exc).__name__}: {exc}\n")
    except OSError:
        pass


def run() -> int:
    if getattr(__import__("sys"), "frozen", False):
        valid, detail = validate_runtime()
        if not valid:
            _report(f"RUNTIME_VERSION_MISMATCH = FAIL: {detail}")
            return 78
        _report(f"RUNTIME_VERSION_MATCH = PASS ({detail})")
    try:
        canonical_root = resolve_canonical_engine_root()
        if canonical_root is None:
            raise RuntimeError("verified packaged canonical root is unavailable")
        layout = _verified_canonical_layout(canonical_root)
        if layout is None:
            raise RuntimeError("packaged canonical layout is not hash-bound")
        catalog_path, evaluator_path = layout
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        catalog_hash = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
        if catalog_hash != PROTECTED_ALGORITHM_HASH:
            raise RuntimeError("packaged canonical hash mismatch")
        if not isinstance(catalog, list) or len(catalog) != 100:
            raise RuntimeError("packaged canonical algorithm count mismatch")
        if not callable(_load_evaluator(canonical_root)):
            raise RuntimeError("packaged canonical evaluator import failed")
        _report(f"PACKAGED_CANONICAL_HASH = PASS ({catalog_hash})")
        _report("PACKAGED_CANONICAL_ALGORITHM_COUNT = 100")
        _report(f"PACKAGED_CANONICAL_EVALUATOR = PASS ({evaluator_path})")
    except Exception as exc:
        _write_runtime_failure("CANONICAL", exc)
        _report(f"PACKAGED_CANONICAL = FAIL: {type(exc).__name__}: {exc}")
        return 78
    try:
        # Set this before importing Qt so the platform plugin is selected in
        # headless installer/self-test contexts as well as interactive runs.
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QObject
        _report("QTCORE_IMPORT = PASS")
        from PySide6.QtGui import QGuiApplication
        _report("QTGUI_IMPORT = PASS")
        from PySide6.QtWidgets import QApplication
        _report("QTWIDGETS_IMPORT = PASS")
        application = QApplication.instance() or QApplication([])
        platform_name = str(application.platformName())
        if not platform_name:
            raise RuntimeError("Qt platform plugin did not initialize")
        _report(f"QT_PLATFORM_PLUGIN = PASS ({platform_name})")
        if QApplication.instance() is application:
            application.quit()
    except Exception as exc:
        _write_runtime_failure("QT", exc)
        _report(f"QTCORE_IMPORT = FAIL: {type(exc).__name__}: {exc}")
        return 78
    path = Path(tempfile.gettempdir()) / "wuyou28_packaged_self_test.db"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()
    try:
        os.environ["WUYOU28_PACKAGED_SELF_TEST"] = "1"
        database = Database(path)
        record_id = database.add_prediction(
            {
                "issue_no": "3485504",
                "source_type": "VIP",
                "plan_count": 100,
                "big_single": 25,
                "big_double": 25,
                "small_single": 25,
                "small_double": 25,
            }
        )
        database.save_yu28_draw(
            {
                "nbr": "3485503",
                "time": "2026-09-29 00:00:00",
                "number": "8+2+5=15",
                "combination": "大单",
                "countdown": "",
            }
        )
        if database.get_prediction(record_id) is None:
            raise RuntimeError("核心数据库自检未能读取预测记录")
        if database.find_yu28_draw("3485503") is None:
            raise RuntimeError("核心数据库自检未能读取 YU28 开奖记录")
        return 0
    finally:
        os.environ.pop("WUYOU28_PACKAGED_SELF_TEST", None)
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(path) + suffix)
            if candidate.exists():
                candidate.unlink()
