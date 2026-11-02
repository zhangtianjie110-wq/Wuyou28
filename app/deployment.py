"""Runtime preparation and diagnostics for packaged desktop deployments.

This module owns only deployment concerns: creating per-user directories,
configuring file logging, and resolving read-only bundled resources.  It does
not import database, collection, or strategy code.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import tempfile
import traceback
import uuid
from pathlib import Path

from .constants import (
    APP_HOME,
    APP_NAME,
    CONFIG_DIR,
    DATA_DIR,
    LOG_DIR,
    RESOURCES_DIR,
    STRATEGIES_DIR,
    BACKUP_DIR,
)
from .logging_utils import RuntimeContextFormatter

RUNTIME_DIRS = (
    DATA_DIR,
    CONFIG_DIR,
    LOG_DIR,
    BACKUP_DIR,
    STRATEGIES_DIR,
    RESOURCES_DIR,
)


def prepare_runtime() -> dict[str, Path]:
    """Create mutable runtime directories and return their paths.

    The function is intentionally idempotent and never writes to the folder
    containing the executable in frozen mode.
    """
    for path in RUNTIME_DIRS:
        path.mkdir(parents=True, exist_ok=True)
    return {
        "app_home": APP_HOME,
        "data": DATA_DIR,
        "config": CONFIG_DIR,
        "logs": LOG_DIR,
        "backup": BACKUP_DIR,
        "strategies": STRATEGIES_DIR,
        "resources": RESOURCES_DIR,
    }


def configure_logging() -> Path:
    """Configure a rotating application log in the user runtime directory."""
    root = logging.getLogger()
    if not any(getattr(handler, "_wuyou28", False) for handler in root.handlers):
        log_path: Path | None = None
        handler = None
        fallback_root = Path(
            os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
        )
        candidates = (
            LOG_DIR,
            fallback_root / "Wuyou28" / "logs",
            Path(tempfile.gettempdir()) / "Wuyou28" / "logs",
        )
        for directory in candidates:
            try:
                directory.mkdir(parents=True, exist_ok=True)
                candidate = directory / "wuyou28.log"
                handler = logging.handlers.RotatingFileHandler(
                    candidate,
                    maxBytes=2 * 1024 * 1024,
                    backupCount=3,
                    encoding="utf-8",
                )
                log_path = candidate
                break
            except OSError:
                continue
        if handler is None:
            handler = logging.StreamHandler()
            log_path = Path("<stderr>")
        handler._wuyou28 = True  # type: ignore[attr-defined]
        run_id = os.environ.get("WUYOU28_RUN_ID") or uuid.uuid4().hex[:16]
        build_id = os.environ.get("WUYOU28_BUILD_ID")
        if not build_id and getattr(sys, "frozen", False):
            executable_parent = Path(sys.executable).resolve().parent
            if executable_parent.parent.name.lower() == "runtime":
                build_id = executable_parent.name
        handler.setFormatter(
            RuntimeContextFormatter(run_id=run_id, build_id=build_id or "SOURCE")
        )
        root.addHandler(handler)
        root.setLevel(logging.INFO)
    if not getattr(sys, "_wuyou28_excepthook", False):
        previous_hook = sys.excepthook

        def _log_uncaught(exc_type, exc_value, exc_traceback):
            logging.getLogger("wuyou28").error(
                "运行异常",
                exc_info=(exc_type, exc_value, exc_traceback),
            )
            previous_hook(exc_type, exc_value, exc_traceback)

        sys.excepthook = _log_uncaught
        sys._wuyou28_excepthook = True
    return log_path


def resource_path(name: str) -> Path:
    """Resolve a bundled read-only resource for source and frozen runs."""
    if getattr(sys, "frozen", False):
        executable_root = Path(sys.executable).resolve().parent
        # Keep update metadata on the persistent install path.  ``_MEIPASS``
        # may point at a temporary extraction directory that disappears after
        # restart, which would make the updater read a stale version forever.
        for candidate in (
            executable_root / "_internal" / "resources" / name,
            executable_root / "resources" / name,
        ):
            if candidate.is_file():
                return candidate
        base = Path(getattr(sys, "_MEIPASS", executable_root))
        return base / "resources" / name
    return Path(__file__).resolve().parent.parent / "resources" / name


def log_startup_failure(exc: BaseException) -> None:
    """Record a startup failure even when the Qt application cannot start."""
    try:
        configure_logging()
        logging.getLogger(__name__).error(
            "启动失败: %s\n%s",
            exc,
            "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
        )
    except Exception:
        # Last-resort diagnostics must never mask the original startup error.
        pass
