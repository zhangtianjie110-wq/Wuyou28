from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .live_workflow import StrategyLabLiveWorkflow
from .storage import StrategyLabStorage
from .vip100_history import Vip100HistoryDataSource


def _rss_bytes() -> int | None:
    try:
        import psutil
        return int(psutil.Process().memory_info().rss)
    except (ImportError, OSError, AttributeError):
        try:
            import ctypes

            class Counters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong), ("page_fault_count", ctypes.c_ulong),
                    ("peak_ws", ctypes.c_size_t), ("ws", ctypes.c_size_t),
                    ("quota_peak_paged", ctypes.c_size_t), ("quota_paged", ctypes.c_size_t),
                    ("quota_peak_nonpaged", ctypes.c_size_t), ("quota_nonpaged", ctypes.c_size_t),
                    ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
                ]

            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            ok = ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
            )
            return int(counters.ws) if ok else None
        except (AttributeError, OSError, TypeError):
            return None


def backup_strategy_lab_database(storage: StrategyLabStorage, backup_dir: str | Path | None = None, *, version: str = "phase10") -> dict[str, Any]:
    source = Path(storage.path).resolve()
    if not source.is_file():
        raise FileNotFoundError(str(source))
    target_dir = Path(backup_dir or source.parent / "strategy_lab_backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = target_dir / f"strategy_lab_{version}_{stamp}.db"
    source_connection = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    destination = sqlite3.connect(target)
    try:
        source_connection.backup(destination)
        destination.commit()
    finally:
        destination.close()
        source_connection.close()
    metadata = {
        "source": str(source), "backup": str(target),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "size": target.stat().st_size, "version": version,
    }
    target.with_suffix(".json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata


def daily_backup_strategy_lab_database(storage: StrategyLabStorage, backup_dir: str | Path | None = None, *, version: str = "phase10") -> dict[str, Any] | None:
    target_dir = Path(backup_dir or Path(storage.path).resolve().parent / "strategy_lab_backups")
    prefix = f"strategy_lab_{version}_{datetime.now():%Y%m%d}_"
    if any(path.name.startswith(prefix) for path in target_dir.glob("*.db")):
        return None
    return backup_strategy_lab_database(storage, target_dir, version=version)


def database_stability(storage: StrategyLabStorage, source: Vip100HistoryDataSource | None = None) -> dict[str, Any]:
    connection = sqlite3.connect(f"file:{Path(storage.path).resolve()}?mode=ro", uri=True)
    try:
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0]).lower()
        duplicate_conditions = int(connection.execute("SELECT COUNT(*) - COUNT(DISTINCT condition_id) FROM generated_conditions").fetchone()[0])
        duplicate_observations = int(connection.execute("SELECT COUNT(*) - COUNT(DISTINCT condition_id || ':' || issue_no || ':' || outcome) FROM condition_observations").fetchone()[0])
        malformed = int(connection.execute("SELECT COUNT(*) FROM experiment_gui_runs WHERE status = ''").fetchone()[0])
    finally:
        connection.close()
    history = source or Vip100HistoryDataSource()
    history_connection = history.connect()
    try:
        query_only = int(history_connection.execute("PRAGMA query_only").fetchone()[0])
    finally:
        history_connection.close()
    return {"integrity": integrity, "duplicate_conditions": duplicate_conditions, "duplicate_observations": duplicate_observations, "malformed_runs": malformed, "vip100_query_only": query_only == 1}


def recovery_snapshot(storage: StrategyLabStorage) -> dict[str, Any]:
    runs = storage.list_gui_runs(limit=500)
    return {
        "total_runs": len(runs),
        "running_runs": [item.get("gui_run_id") for item in runs if str(item.get("status")) == "运行中"],
        "completed_runs": sum(str(item.get("status")) == "已完成" for item in runs),
        "failed_runs": sum(str(item.get("status")) == "失败" for item in runs),
    }


def run_long_run(workflow: StrategyLabLiveWorkflow, *, cycles: int = 3, condition_limit: int = 10, period: str = "最近20期") -> dict[str, Any]:
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    before = _rss_bytes()
    results, errors = [], []
    for index in range(max(1, int(cycles))):
        try:
            result = workflow.run_full_loop(limit=condition_limit, period=period)
            results.append({"cycle": index + 1, "conditions": len(result["conditions"]), "predictions": len(result["predictions"]), "validated": len(result["validation"]), "status": "完成"})
        except Exception as exc:
            errors.append({"cycle": index + 1, "error": str(exc)})
    after = _rss_bytes()
    return {"started_at": started, "ended_at": datetime.now().astimezone().isoformat(timespec="seconds"), "cycles": len(results) + len(errors), "successes": len(results), "failures": len(errors), "results": results, "errors": errors, "rss_before": before, "rss_after": after, "rss_growth": None if before is None or after is None else after - before, "thread_count": len(threading.enumerate())}


def resource_stability(before_threads: int, before_rss: int | None, after_threads: int | None = None, after_rss: int | None = None) -> dict[str, Any]:
    after_threads = len(threading.enumerate()) if after_threads is None else after_threads
    return {"threads_before": before_threads, "threads_after": after_threads, "thread_leak": max(0, after_threads - before_threads), "rss_growth": None if before_rss is None or after_rss is None else after_rss - before_rss}


__all__ = ["backup_strategy_lab_database", "daily_backup_strategy_lab_database", "database_stability", "recovery_snapshot", "run_long_run", "resource_stability"]
