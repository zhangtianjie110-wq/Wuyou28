from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

from app.integration.draw_repository import DrawRepository


def _create_database(path: Path, issues: tuple[int, ...]) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """CREATE TABLE yu28_draws(
                nbr TEXT PRIMARY KEY,
                draw_time TEXT NOT NULL,
                number TEXT NOT NULL,
                combination TEXT NOT NULL,
                countdown TEXT NOT NULL DEFAULT ''
            )"""
        )
        for issue in issues:
            connection.execute(
                "INSERT INTO yu28_draws VALUES(?,?,?,?,?)",
                (str(issue), "2026-10-02 10:00:00", "1+2+3=6", "小双", ""),
            )
        connection.commit()
    finally:
        connection.close()


def _write_snapshot(directory: Path, target_issue: int, history: tuple[int, ...]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "history": [
            {
                "issue": str(issue),
                "draw_time": "2026-10-02 10:00:00",
                "number": "2+3+4=9",
            }
            for issue in history
        ]
    }
    (directory / f"{target_issue}.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


def test_status_reads_only_latest_records(tmp_path: Path) -> None:
    database = tmp_path / "draws.db"
    raw = tmp_path / "raw"
    _create_database(database, (99, 100, 101))
    _write_snapshot(raw, 103, (102, 101, 100))
    repository = DrawRepository(database, raw)

    with (
        patch.object(repository, "_database_draws", side_effect=AssertionError("full database scan")),
        patch.object(repository, "_raw_draws", side_effect=AssertionError("full raw scan")),
    ):
        status = repository.status()

    assert status["latest_issue"] == "102"
    assert status["source"] == "YU28_RAW_SNAPSHOT"
    assert status["database_status"] == "ONLINE"
    assert status["raw_snapshots_status"] == "ONLINE"


def test_recent_uses_numeric_order_and_raw_precedence(tmp_path: Path) -> None:
    database = tmp_path / "draws.db"
    raw = tmp_path / "raw"
    _create_database(database, (98, 99, 100, 101, 102))
    _write_snapshot(raw, 104, (103, 102, 101))
    repository = DrawRepository(database, raw)

    rows = repository.recent(3)

    assert [row.issue for row in rows] == ["103", "102", "101"]
    assert rows[0].source == "YU28_RAW_SNAPSHOT"
    assert rows[1].source == "YU28_RAW_SNAPSHOT"


def test_database_history_cache_invalidates_on_wal_change(tmp_path: Path) -> None:
    database = tmp_path / "draws.db"
    raw = tmp_path / "raw"
    _create_database(database, (100, 101))
    repository = DrawRepository(database, raw)
    assert [row.issue for row in repository.recent(2)] == ["101", "100"]

    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(
            "INSERT INTO yu28_draws VALUES(?,?,?,?,?)",
            ("102", "2026-10-02 10:05:00", "1+2+3=6", "小双", ""),
        )
        connection.commit()
        assert [row.issue for row in repository.recent(2)] == ["102", "101"]
    finally:
        connection.close()


def test_full_raw_cache_invalidates_when_new_snapshot_arrives(tmp_path: Path) -> None:
    database = tmp_path / "draws.db"
    raw = tmp_path / "raw"
    _create_database(database, (100,))
    _write_snapshot(raw, 102, (101, 100))
    repository = DrawRepository(database, raw)
    assert repository.history(10)[-1].issue == "101"

    _write_snapshot(raw, 103, (102, 101))

    assert repository.history(10)[-1].issue == "102"
