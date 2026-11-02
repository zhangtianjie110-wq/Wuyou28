"""Read-only safety guards shared by runtime health and presentation code."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any, Callable, Iterable

DISK_WARNING_BYTES = 5 * 1024**3
DISK_CRITICAL_BYTES = 2 * 1024**3
DISK_WARNING_RATIO = 0.10
DISK_CRITICAL_RATIO = 0.05


class ProductionTestWriteError(RuntimeError):
    pass


class SchemaMismatchError(RuntimeError):
    pass


def _parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(timezone.utc)


def test_mode_active() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) or os.environ.get(
        "WUYOU28_TEST_MODE", ""
    ).strip() == "1"


def isolated_test_database_path(
    path: str | Path,
    *,
    canonical_path: str | Path,
) -> Path:
    """Redirect an implicit formal DB path to a per-test temporary copy."""
    candidate = Path(path)
    if not test_mode_active() or candidate.resolve() != Path(canonical_path).resolve():
        return candidate
    identity = os.environ.get("PYTEST_CURRENT_TEST", "wuyou28-test")
    token = hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()[:16]
    root = Path(tempfile.gettempdir()) / "Wuyou28-tests" / str(os.getpid()) / token
    return root / candidate.name


def ensure_test_database_isolated(
    path: str | Path,
    *,
    canonical_path: str | Path,
    formal_root: str | Path,
) -> None:
    """Refuse test writes to either source-formal or installed user data."""
    if not test_mode_active():
        return
    candidate = Path(path).resolve()
    canonical = Path(canonical_path).resolve()
    root = Path(formal_root).resolve()
    if candidate == canonical or candidate == root or root in candidate.parents:
        raise ProductionTestWriteError(
            f"test database must be isolated from production data: {candidate}"
        )


def ensure_database_creation_path(
    path: str | Path,
    *,
    canonical_path: str | Path,
) -> None:
    """A packaged runtime may create only its configured canonical database.

    This catches deployment/path regressions before SQLite silently creates an
    empty database beside an executable or under a misspelled directory.
    Explicit DEV databases are allowed only below their isolated DEV_HOME and
    only when that root is disjoint from the formal per-user data directory.
    """
    if not getattr(sys, "frozen", False):
        return
    candidate = Path(path).resolve()
    canonical = Path(canonical_path).resolve()
    packaged_self_test = os.environ.get("WUYOU28_PACKAGED_SELF_TEST", "").strip() == "1"
    temporary_root = Path(tempfile.gettempdir()).resolve()
    if packaged_self_test and (candidate == temporary_root or temporary_root in candidate.parents):
        return

    app_mode = os.environ.get("WUYOU28_APP_MODE", "RUNTIME").strip().upper()
    if app_mode == "DEV":
        dev_home = Path(
            os.environ.get(
                "WUYOU28_DEV_HOME",
                Path(tempfile.gettempdir()) / "Wuyou28-DEV",
            )
        ).resolve()
        local_app_data = Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        ).resolve()
        formal_root = (local_app_data / "无忧28").resolve()

        def contains(root: Path, value: Path) -> bool:
            return value == root or root in value.parents

        roots_overlap = contains(formal_root, dev_home) or contains(dev_home, formal_root)
        if (
            not roots_overlap
            and contains(dev_home, candidate)
            and not contains(formal_root, candidate)
        ):
            return
        raise FileNotFoundError(
            f"refusing to create a non-canonical runtime database: {candidate}"
        )

    if candidate == canonical:
        return

    raise FileNotFoundError(
        f"refusing to create a non-canonical runtime database: {candidate}"
    )


def inspect_schema(
    path: str | Path,
    *,
    expected_version: int,
    required_tables: Iterable[str],
) -> dict[str, Any]:
    """Inspect an existing SQLite file without creating or migrating it."""
    import sqlite3

    source = Path(path)
    if not source.is_file() or source.stat().st_size == 0:
        return {"status": "NEW", "version": 0, "tables": ()}
    connection = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    finally:
        connection.close()
    required = set(required_tables)
    if version > int(expected_version):
        raise SchemaMismatchError(
            f"database schema {version} is newer than supported {expected_version}"
        )
    if tables and not required.issubset(tables):
        missing = ",".join(sorted(required - tables))
        raise SchemaMismatchError(f"database is missing required tables: {missing}")
    return {
        "status": "CURRENT" if version == expected_version else "LEGACY",
        "version": version,
        "tables": tuple(sorted(tables)),
    }


@dataclass(frozen=True)
class DiskSpaceGuard:
    warning_bytes: int = DISK_WARNING_BYTES
    critical_bytes: int = DISK_CRITICAL_BYTES
    warning_ratio: float = DISK_WARNING_RATIO
    critical_ratio: float = DISK_CRITICAL_RATIO
    usage: Callable[[str | Path], Any] = shutil.disk_usage

    def check(self, paths: dict[str, str | Path]) -> dict[str, Any]:
        locations: dict[str, dict[str, Any]] = {}
        overall = "HEALTHY"
        for name, raw_path in paths.items():
            path = Path(raw_path)
            probe = path
            while not probe.exists() and probe.parent != probe:
                probe = probe.parent
            try:
                usage = self.usage(probe)
                free = int(usage.free)
                total = max(1, int(usage.total))
                ratio = free / total
                if free <= self.critical_bytes or ratio <= self.critical_ratio:
                    status = "CRITICAL"
                elif free <= self.warning_bytes or ratio <= self.warning_ratio:
                    status = "WARNING"
                else:
                    status = "HEALTHY"
                locations[name] = {
                    "status": status,
                    "path": str(path),
                    "free_bytes": free,
                    "free_ratio": round(ratio, 4),
                }
            except OSError as exc:
                status = "ERROR"
                locations[name] = {
                    "status": status,
                    "path": str(path),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            if status in {"CRITICAL", "ERROR"}:
                overall = "CRITICAL"
            elif status == "WARNING" and overall == "HEALTHY":
                overall = "WARNING"
        return {
            "status": overall,
            "warning_bytes": self.warning_bytes,
            "critical_bytes": self.critical_bytes,
            "warning_ratio": self.warning_ratio,
            "critical_ratio": self.critical_ratio,
            "locations": locations,
        }


def time_sanity(
    draw_time: object = None,
    *,
    now: datetime | None = None,
    expected_utc_offset_hours: int = 8,
) -> dict[str, Any]:
    current = now or datetime.now().astimezone()
    offset = current.utcoffset()
    timezone_ok = offset == timedelta(hours=expected_utc_offset_hours)
    year_ok = 2024 <= current.year <= 2100
    parsed_draw = _parse_timestamp(draw_time)
    future_draw = bool(
        parsed_draw is not None
        and parsed_draw > current.astimezone(timezone.utc) + timedelta(minutes=10)
    )
    status = "HEALTHY"
    if not year_ok or future_draw:
        status = "CRITICAL"
    elif not timezone_ok:
        status = "WARNING"
    return {
        "status": status,
        "timezone_ok": timezone_ok,
        "system_year_ok": year_ok,
        "future_draw_detected": future_draw,
        "utc_offset_hours": None if offset is None else offset.total_seconds() / 3600,
    }


def prediction_display_guard(
    latest_draw_issue: object,
    batches: Iterable[Any],
) -> dict[str, Any]:
    value = str(latest_draw_issue or "").strip()
    if not value.isdigit():
        return {
            "status": "WAITING",
            "expected_issue": None,
            "selected": None,
            "future_rejected": 0,
            "stale_rejected": 0,
        }
    expected = str(int(value) + 1)
    selected = None
    future = stale = 0
    for batch in batches:
        issue = str(getattr(batch, "issue", "") or "")
        if issue == expected and selected is None:
            selected = batch
        elif issue.isdigit() and int(issue) > int(expected):
            future += 1
        elif issue.isdigit() and int(issue) < int(expected):
            stale += 1
    if selected is None:
        status = "WAITING"
    else:
        count = len(tuple(getattr(selected, "predictions", ()) or ()))
        status = "READY" if count == 100 else "WAITING" if count == 0 else "INCOMPLETE"
    return {
        "status": status,
        "expected_issue": expected,
        "selected": selected,
        "future_rejected": future,
        "stale_rejected": stale,
    }


__all__ = [
    "DISK_WARNING_BYTES",
    "DISK_CRITICAL_BYTES",
    "DiskSpaceGuard",
    "ProductionTestWriteError",
    "SchemaMismatchError",
    "ensure_database_creation_path",
    "ensure_test_database_isolated",
    "inspect_schema",
    "isolated_test_database_path",
    "prediction_display_guard",
    "test_mode_active",
    "time_sanity",
]
