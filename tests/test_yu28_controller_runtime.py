from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from app.database import Database
from app.yu28 import YU28Draw
from app.yu28_controller import YU28Controller, sync_latest_draws


class _Client:
    def __init__(self, latest: int):
        self.latest = latest
        self.calls: list[int] = []

    def fetch_latest(self) -> YU28Draw:
        return self._draw(self.latest)

    def fetch_draw_by_issue(self, issue: str | int) -> YU28Draw:
        value = int(issue)
        self.calls.append(value)
        return self._draw(value)

    @staticmethod
    def _draw(issue: int) -> YU28Draw:
        return YU28Draw(
            nbr=str(issue),
            time="2026-10-01 00:00:00",
            number="1+2+3=6",
            combination="小双",
            countdown="",
        )


def test_sync_latest_draws_fills_only_real_gap(tmp_path: Path):
    database = Database(tmp_path / "draws.db")
    database.save_yu28_draw(
        {
            "nbr": "100",
            "time": "2026-10-01 00:00:00",
            "number": "1+2+3=6",
            "combination": "小双",
            "countdown": "",
        }
    )
    client = _Client(102)

    result = sync_latest_draws(database, client)

    assert result["inserted"] == 2
    assert client.calls == [101]
    assert database.latest_yu28_draw()["nbr"] == "102"


def test_sync_latest_draws_repairs_internal_gap_from_official_source(tmp_path: Path):
    database = Database(tmp_path / "draws.db")
    for issue in (100, 102):
        database.save_yu28_draw(_Client._draw(issue).payload())
    client = _Client(103)

    result = sync_latest_draws(database, client)

    assert result["inserted"] == 2
    assert client.calls == [101]
    assert [row["nbr"] for row in database.list_yu28_draws()] == [
        "100", "101", "102", "103",
    ]


def test_controller_emits_refresh_when_existing_draw_settles_prediction(tmp_path: Path):
    QCoreApplication.instance() or QCoreApplication([])
    controller = YU28Controller(Database(tmp_path / "draws.db"))
    received = []
    controller.new_draw.connect(received.append)

    controller._done(
        {
            "draw": {"nbr": "103", "number": "1+2+3=6"},
            "inserted": 0,
            "updated": 1,
        }
    )

    assert received == [
        {
            "nbr": "103",
            "number": "1+2+3=6",
            "updated_predictions": 1,
            "_stage4_timing": {},
        }
    ]
