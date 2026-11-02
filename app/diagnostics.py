"""Secret-safe, read-only diagnostic bundle export."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
import zipfile

from .backup import database_integrity
from .constants import APP_HOME, APP_VERSION, LOG_DIR
from .logging_utils import redact_secrets
from strategy_lab.rules import STRATEGY_HIT_RULE_VERSION


_SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|secret|private[_-]?key|api[_-]?key|token|authorization|credential)"
)


def _sanitize(value: Any, key: str = "") -> Any:
    if _SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _sanitize(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, str):
        return redact_secrets(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_secrets(value)


def _database_status(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "exists": path.is_file(),
        "integrity": "PASS" if database_integrity(path) else "NOT_AVAILABLE",
    }


def _runtime_status(install_root: Path | None) -> dict[str, Any]:
    runtime_root = Path(sys.executable).resolve().parent
    if install_root is None:
        install_root = (
            runtime_root.parent.parent
            if getattr(sys, "frozen", False)
            and runtime_root.parent.name.lower() == "runtime"
            else runtime_root
        )
    current_path = Path(install_root) / "current.json"
    current: dict[str, Any] = {}
    if current_path.is_file():
        try:
            candidate = json.loads(current_path.read_text(encoding="utf-8-sig"))
            if isinstance(candidate, dict):
                current = candidate
        except (OSError, ValueError):
            current = {"status": "INVALID"}
    build_id = str(
        os.environ.get("WUYOU28_BUILD_ID")
        or current.get("current_build_id")
        or (runtime_root.name if runtime_root.parent.name.lower() == "runtime" else "SOURCE")
    )
    return {
        "build_id": build_id,
        "runtime_path": str(runtime_root),
        "current_json": str(current_path),
        "current_build_id": current.get("current_build_id"),
        "previous_build_id": current.get("previous_build_id"),
        "last_known_good_build_id": current.get("last_known_good_build_id"),
    }


def _recent_errors(log_path: Path, limit: int = 30) -> list[str]:
    if not log_path.is_file():
        return []
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    selected = [
        redact_secrets(line)
        for line in lines
        if any(level in line for level in (" WARNING ", " ERROR ", " CRITICAL "))
    ]
    return selected[-max(1, int(limit)) :]


def export_diagnostics(
    destination_dir: str | Path | None,
    *,
    gateway: Any,
    database_path: str | Path,
    install_root: str | Path | None = None,
    log_path: str | Path | None = None,
) -> Path:
    """Export metadata and status only; raw databases are never included."""
    destination = Path(destination_dir or (APP_HOME / "diagnostics"))
    destination.mkdir(parents=True, exist_ok=True)
    primary = Path(database_path)
    strategy_lab = primary.with_name("strategy_lab.db")
    strategy_research = Path(getattr(gateway.paths, "strategy_db", ""))
    health = dict(gateway.health() or {})
    payload = _sanitize(
        {
            "format": "WUYOU28_DIAGNOSTICS_V1",
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "version": APP_VERSION,
            "runtime": _runtime_status(None if install_root is None else Path(install_root)),
            "databases": {
                "main": _database_status(primary),
                "strategy_lab": _database_status(strategy_lab),
                "strategy_research": _database_status(strategy_research),
            },
            "health": health,
            "rule_version": STRATEGY_HIT_RULE_VERSION,
            "recent_errors": _recent_errors(
                Path(log_path) if log_path is not None else LOG_DIR / "wuyou28.log"
            ),
        }
    )
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    target = destination / f"Wuyou28_Diagnostics_{timestamp}.zip"
    temporary = target.with_suffix(".zip.tmp")
    with zipfile.ZipFile(
        temporary, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        archive.writestr(
            "diagnostics.json",
            json.dumps(payload, ensure_ascii=False, indent=2),
        )
    os.replace(temporary, target)
    return target


__all__ = ["export_diagnostics"]
