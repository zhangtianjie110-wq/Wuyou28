from __future__ import annotations

import logging
from pathlib import Path
from threading import RLock

from .health import freshness, read_json_object, readonly_sqlite
from .models import DrawRecord


logger = logging.getLogger(__name__)


def _combination(number: str) -> str:
    total = int(str(number).rsplit("=", 1)[1])
    return ("大" if total >= 14 else "小") + ("双" if total % 2 == 0 else "单")


class DrawRepository:
    """Read official YU28 draws without initializing or migrating any database."""

    def __init__(self, database_path: Path, raw_inputs_dir: Path):
        self.database_path = Path(database_path)
        self.raw_inputs_dir = Path(raw_inputs_dir)
        self._cache_lock = RLock()
        self._history_cache_signature: tuple[int, ...] | None = None
        self._history_cache: dict[tuple[int, str | None], tuple[DrawRecord, ...]] = {}
        self._raw_cache_key: tuple[object, ...] | None = None
        self._raw_cache: dict[str, DrawRecord] = {}

    def _database_signature(self) -> tuple[int, ...] | None:
        try:
            stat = self.database_path.stat()
        except OSError:
            return None
        wal_path = Path(str(self.database_path) + "-wal")
        try:
            wal_stat = wal_path.stat()
            wal_signature = (wal_stat.st_mtime_ns, wal_stat.st_size)
        except OSError:
            wal_signature = (0, 0)
        return stat.st_mtime_ns, stat.st_size, *wal_signature

    def _raw_paths(self) -> list[Path]:
        if not self.raw_inputs_dir.is_dir():
            return []
        return sorted(
            (item for item in self.raw_inputs_dir.glob("*.json") if item.stem.isdigit()),
            key=lambda item: int(item.stem),
            reverse=True,
        )

    @staticmethod
    def _record_from_raw(row: dict) -> DrawRecord | None:
        issue = str(row.get("issue", ""))
        number = str(row.get("number", ""))
        draw_time = str(row.get("draw_time", ""))
        if not issue.isdigit() or "=" not in number or not draw_time:
            return None
        return DrawRecord(
            issue=issue,
            draw_time=draw_time,
            number=number,
            combination=_combination(number),
            source="YU28_RAW_SNAPSHOT",
        )

    def _database_draws(self) -> dict[str, DrawRecord]:
        if not self.database_path.is_file():
            logger.warning("draw database missing: path=%s", self.database_path)
            return {}
        try:
            with readonly_sqlite(self.database_path) as connection:
                rows = connection.execute(
                    """SELECT nbr, draw_time, number, combination, countdown
                       FROM yu28_draws ORDER BY length(nbr) DESC, nbr DESC"""
                ).fetchall()
        except Exception:
            logger.exception("draw database read failed: path=%s", self.database_path)
            raise
        logger.info("draw database loaded: path=%s rows=%s", self.database_path, len(rows))
        return {
            str(row["nbr"]): DrawRecord(
                issue=str(row["nbr"]),
                draw_time=str(row["draw_time"]),
                number=str(row["number"]),
                combination=str(row["combination"]),
                countdown=str(row["countdown"] or ""),
                source="YU28_DATABASE",
            )
            for row in rows
        }

    def _database_history(
        self, limit: int, after_issue: str | int | None = None
    ) -> list[DrawRecord]:
        if not self.database_path.is_file():
            logger.warning("draw history database missing: path=%s", self.database_path)
            return []
        signature = self._database_signature()
        cache_key = (int(limit), None if after_issue is None else str(after_issue))
        with self._cache_lock:
            if signature != self._history_cache_signature:
                self._history_cache_signature = signature
                self._history_cache.clear()
            cached = self._history_cache.get(cache_key)
            if cached is not None:
                return list(cached)
        parameters: list[object] = []
        where = ""
        if after_issue is not None:
            where = "WHERE CAST(nbr AS INTEGER) > ?"
            parameters.append(int(after_issue))
        parameters.append(limit)
        try:
            with readonly_sqlite(self.database_path) as connection:
                rows = connection.execute(
                    f"""SELECT nbr, draw_time, number, combination, countdown
                        FROM yu28_draws {where}
                        ORDER BY length(nbr) DESC, nbr DESC LIMIT ?""",
                    tuple(parameters),
                ).fetchall()
        except Exception:
            logger.exception(
                "draw history read failed: path=%s limit=%s after_issue=%s",
                self.database_path,
                limit,
                after_issue,
            )
            raise
        records = [
            DrawRecord(
                issue=str(row["nbr"]),
                draw_time=str(row["draw_time"]),
                number=str(row["number"]),
                combination=str(row["combination"]),
                countdown=str(row["countdown"] or ""),
                source="YU28_DATABASE",
            )
            for row in reversed(rows)
        ]
        with self._cache_lock:
            if signature == self._history_cache_signature:
                if len(self._history_cache) >= 6:
                    self._history_cache.pop(next(iter(self._history_cache)))
                self._history_cache[cache_key] = tuple(records)
        return records

    def _database_draw(self, issue: str | int) -> DrawRecord | None:
        if not self.database_path.is_file():
            return None
        with readonly_sqlite(self.database_path) as connection:
            row = connection.execute(
                """SELECT nbr, draw_time, number, combination, countdown
                   FROM yu28_draws WHERE nbr = ? LIMIT 1""",
                (str(issue),),
            ).fetchone()
        if row is None:
            return None
        return DrawRecord(
            issue=str(row["nbr"]),
            draw_time=str(row["draw_time"]),
            number=str(row["number"]),
            combination=str(row["combination"]),
            countdown=str(row["countdown"] or ""),
            source="YU28_DATABASE",
        )

    def _latest_database_draw(self) -> DrawRecord | None:
        rows = self._database_history(1)
        return rows[-1] if rows else None

    def _latest_raw_draw(self) -> DrawRecord | None:
        if not self.raw_inputs_dir.is_dir():
            return None
        for path in self._raw_paths():
            try:
                document = read_json_object(path)
            except (OSError, ValueError):
                continue
            candidates = [
                record
                for row in document.get("history", [])
                if (record := self._record_from_raw(row)) is not None
            ]
            if candidates:
                return max(candidates, key=lambda row: int(row.issue))
        return None

    def _raw_draws(
        self,
        limit: int | None = None,
        after_issue: str | int | None = None,
    ) -> dict[str, DrawRecord]:
        values: dict[str, DrawRecord] = {}
        paths = self._raw_paths()
        if not paths:
            return values
        full_read = limit is None and after_issue is None
        if full_read:
            latest = paths[0]
            latest_stat = latest.stat()
            cache_key = (
                len(paths),
                latest.name,
                latest_stat.st_mtime_ns,
                latest_stat.st_size,
            )
            with self._cache_lock:
                if cache_key == self._raw_cache_key:
                    return dict(self._raw_cache)
        cutoff = int(after_issue) if after_issue is not None else None
        safe_limit = max(1, int(limit)) if limit is not None else None
        for path_index, path in enumerate(paths):
            if cutoff is not None and int(path.stem) <= cutoff:
                break
            try:
                document = read_json_object(path)
            except (OSError, ValueError):
                continue
            for row in document.get("history", []):
                record = self._record_from_raw(row)
                if record is None or record.issue in values:
                    continue
                if cutoff is not None and int(record.issue) <= cutoff:
                    continue
                values[record.issue] = record
            if safe_limit is not None and path_index + 1 >= safe_limit:
                break
        if full_read:
            with self._cache_lock:
                self._raw_cache_key = cache_key
                self._raw_cache = dict(values)
        return values

    def _raw_draw(self, issue: str | int) -> DrawRecord | None:
        issue_text = str(issue)
        if not issue_text.isdigit() or not self.raw_inputs_dir.is_dir():
            return None
        issue_value = int(issue_text)
        # A snapshot named N contains the completed history immediately before N.
        # The writer currently keeps seven rows; probing a bounded range avoids a
        # full raw archive scan for a single issue.
        for snapshot_issue in range(issue_value + 16, issue_value, -1):
            path = self.raw_inputs_dir / f"{snapshot_issue}.json"
            if not path.is_file():
                continue
            try:
                document = read_json_object(path)
            except (OSError, ValueError):
                continue
            for row in document.get("history", []):
                record = self._record_from_raw(row)
                if record is not None and record.issue == issue_text:
                    return record
        return None

    def _all(self) -> dict[str, DrawRecord]:
        try:
            values = self._database_draws()
        except Exception:
            logger.exception("draw database source unavailable: path=%s", self.database_path)
            values = {}
        try:
            values.update(self._raw_draws())
        except Exception:
            logger.exception("draw raw snapshot source unavailable: path=%s", self.raw_inputs_dir)
            pass
        return values

    def latest(self) -> DrawRecord | None:
        database = self._latest_database_draw()
        raw = self._latest_raw_draw()
        values = [row for row in (database, raw) if row is not None]
        return (
            max(
                values,
                key=lambda row: (
                    int(row.issue),
                    row.source == "YU28_RAW_SNAPSHOT",
                ),
            )
            if values
            else None
        )

    def recent(self, limit: int = 20) -> list[DrawRecord]:
        safe_limit = max(1, min(int(limit), 500000))
        values = {row.issue: row for row in self._database_history(safe_limit)}
        try:
            raw_values = (
                self._raw_draws()
                if safe_limit >= 1000
                else self._raw_draws(limit=safe_limit)
            )
            values.update(raw_values)
        except Exception:
            logger.exception("draw raw snapshot source unavailable: path=%s", self.raw_inputs_dir)
        issues = sorted(values, key=int, reverse=True)[:safe_limit]
        return [values[issue] for issue in issues]

    def database_recent(self, limit: int = 20) -> list[DrawRecord]:
        """Return only official rows persisted in ``yu28_draws``.

        Some views must report the exact database row count.  They should not
        include a raw snapshot that has arrived before the database writer
        commits the corresponding draw.
        """
        safe_limit = max(1, min(int(limit), 500000))
        return list(reversed(self._database_history(safe_limit)))

    def history(self, limit: int = 500000) -> list[DrawRecord]:
        """Return oldest-to-newest official draws using the indexed issue key."""
        safe_limit = max(1, min(int(limit), 500000))
        values = {row.issue: row for row in self._database_history(safe_limit)}
        try:
            values.update(self._raw_draws())
        except Exception:
            pass
        issues = sorted(values, key=int)[-safe_limit:]
        return [values[issue] for issue in issues]

    def since(self, issue: str | int, limit: int = 500000) -> list[DrawRecord]:
        """Return new draws after an issue without rescanning the full database."""
        safe_limit = max(1, min(int(limit), 500000))
        marker = str(issue)
        values = {
            row.issue: row
            for row in self._database_history(safe_limit, after_issue=marker)
        }
        try:
            values.update(
                {
                    key: row
                    for key, row in self._raw_draws(after_issue=marker).items()
                }
            )
        except Exception:
            pass
        issues = sorted(values, key=int)[:safe_limit]
        return [values[value] for value in issues]

    def get(self, issue: str | int) -> DrawRecord | None:
        try:
            raw = self._raw_draw(issue)
        except Exception:
            raw = None
        if raw is not None:
            return raw
        try:
            return self._database_draw(issue)
        except Exception:
            logger.exception("draw database lookup failed: path=%s issue=%s", self.database_path, issue)
            return None

    def status(self) -> dict:
        try:
            source_errors = []
            try:
                database_latest = self._latest_database_draw()
                database_status = "ONLINE" if database_latest else "OFFLINE"
            except Exception as exc:
                database_latest = None
                database_status = "ERROR"
                source_errors.append(f"database: {type(exc).__name__}: {exc}")
            try:
                raw_latest = self._latest_raw_draw()
                raw_status = "ONLINE" if raw_latest else "OFFLINE"
            except Exception as exc:
                raw_latest = None
                raw_status = "ERROR"
                source_errors.append(f"raw snapshots: {type(exc).__name__}: {exc}")
            candidates = [row for row in (database_latest, raw_latest) if row is not None]
            latest = (
                max(
                    candidates,
                    key=lambda row: (
                        int(row.issue),
                        row.source == "YU28_RAW_SNAPSHOT",
                    ),
                )
                if candidates
                else None
            )
            if latest is None:
                status = "ERROR" if source_errors else "OFFLINE"
                return {
                    "status": status,
                    "latest_issue": None,
                    "database_status": database_status,
                    "raw_snapshots_status": raw_status,
                    "errors": source_errors,
                    "freshness": {"status": status},
                }
            current = freshness(latest.draw_time, 600)
            return {
                "status": "ONLINE" if current["status"] == "FRESH" else "STALE",
                "latest_issue": latest.issue,
                "source": latest.source,
                "freshness": current,
                "database_status": database_status,
                "raw_snapshots_status": raw_status,
                "errors": source_errors,
            }
        except Exception as exc:
            return {
                "status": "ERROR",
                "latest_issue": None,
                "error": f"{type(exc).__name__}: {exc}",
                "freshness": {"status": "ERROR"},
            }
