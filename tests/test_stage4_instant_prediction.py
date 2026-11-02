from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import threading
import time

from app.prediction_sync import PredictionSyncService
from app.runtime_manager import RuntimeManager


ALGORITHM_HASH = "ceac161e70735b8319be5f1b5748db520a3c86a86842f54b1550bf82f921b067"


def _prediction(issue: str) -> dict:
    groups = ("大单", "大双", "小单", "小双")
    records = [
        {
            "algorithm_id": f"algorithm-{index:03d}",
            "algorithm_name": str(index),
            "formulaText": f"formula-{index}",
            "local_prediction": index % 28,
            "combination": groups[index % 4],
            "source": "VIP100_LOCAL_V2",
            "algorithm_hash": ALGORITHM_HASH,
        }
        for index in range(100)
    ]
    return {
        "issue": issue,
        "target_issue": issue,
        "source": "VIP100_LOCAL_V2",
        "algorithm_hash": ALGORITHM_HASH,
        "prediction_count": 100,
        "records": records,
    }


class _Controller:
    def start(self):
        return None

    def stop(self):
        return None


class _RawTrigger:
    def __init__(self):
        self.calls: list[str] = []

    def start(self):
        return {"status": "ALREADY_RUNNING"}

    def stop(self):
        return None

    def trigger_for_draw(self, issue):
        self.calls.append(str(issue))
        return {"status": "READY", "target_issue": str(int(issue) + 1)}


class _PredictionTrigger:
    def __init__(self, remote: Path, gate: threading.Event | None = None):
        self.remote = remote
        self.gate = gate
        self.calls: list[str] = []

    def recover(self):
        return {"status": "RUNNING"}

    def stop(self):
        return None

    def trigger_for_draw(self, issue):
        self.calls.append(str(issue))
        if self.gate is not None:
            self.gate.wait(timeout=3)
        target = str(int(issue) + 1)
        t4 = time.perf_counter()
        document = _prediction(target)
        path = self.remote / f"{target}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
        t5 = time.perf_counter()
        return {
            "status": "READY",
            "target_issue": target,
            "prediction_count": 100,
            "algorithm_hash": ALGORITHM_HASH,
            "engine_started_at": t4,
            "engine_completed_at": t5,
            "prediction_committed_at": t5,
            "server_ready_at": t5,
        }


class _IncrementalSync(PredictionSyncService):
    def __init__(self, remote: Path, local: Path):
        paths = type("Paths", (), {"vip100_production": local.parent})()
        super().__init__(paths)
        self.remote = remote
        self.downloaded: list[str] = []

    @property
    def local_predictions_dir(self) -> Path:
        return Path(self.paths.vip100_production) / "predictions"

    def _server_issues(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                (path.stem for path in self.remote.glob("*.json") if path.stem.isdigit()),
                key=int,
                reverse=True,
            )
        )

    def _download(self, issue: str) -> bool:
        source = self.remote / f"{issue}.json"
        target = self.local_predictions_dir / f"{issue}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".syncing")
        shutil.copy2(source, temporary)
        if not self._valid_document(temporary):
            raise ValueError("incomplete remote prediction")
        os.replace(temporary, target)
        self.downloaded.append(issue)
        return True


def _trigger_and_wait(manager: RuntimeManager, issue: int) -> dict:
    completed = threading.Event()
    values = []

    def callback(result):
        values.append(result)
        completed.set()

    started = manager.trigger_next_prediction(
        {
            "nbr": str(issue),
            "_stage4_timing": {
                "t1": time.perf_counter(),
                "t2": time.perf_counter(),
            },
        },
        callback=callback,
    )
    assert started["status"] == "ENQUEUED"
    assert completed.wait(timeout=5)
    assert len(values) == 1
    return values[0]


def test_duplicate_draw_trigger_is_single_flight(tmp_path: Path):
    gate = threading.Event()
    raw = _RawTrigger()
    producer = _PredictionTrigger(tmp_path / "remote", gate)
    manager = RuntimeManager(
        _Controller(), raw_input_writer=raw, vip100_recovery=producer
    )
    completed = threading.Event()
    first = manager.trigger_next_prediction(
        {"nbr": "5000"}, callback=lambda _result: completed.set()
    )
    second = manager.trigger_next_prediction({"nbr": "5000"})
    assert first["status"] == "ENQUEUED"
    assert second["status"] == "DUPLICATE_SUPPRESSED"
    gate.set()
    assert completed.wait(timeout=5)
    assert raw.calls == ["5000"]
    assert producer.calls == ["5000"]


def test_safe_replay_ten_consecutive_draws_incremental_sync_and_display_guard(tmp_path: Path):
    remote = tmp_path / "server" / "predictions"
    local = tmp_path / "client" / "predictions"
    raw = _RawTrigger()
    producer = _PredictionTrigger(remote)
    manager = RuntimeManager(
        _Controller(), raw_input_writer=raw, vip100_recovery=producer
    )
    sync = _IncrementalSync(remote, local)
    displayed: list[str] = []

    for draw_issue in range(6000, 6010):
        result = _trigger_and_wait(manager, draw_issue)
        target = str(draw_issue + 1)
        assert result["status"] == "READY"
        assert result["target_issue"] == target
        assert all(key in result["trace"] for key in ("t1", "t2", "t3", "t4", "t5", "t6", "t7"))

        synced = sync.sync_issue(target)
        assert synced["status"] == "SUCCESS"
        assert synced["synced"] == (target,)
        document = json.loads((local / f"{target}.json").read_text(encoding="utf-8"))
        records = document["records"]
        assert document["issue"] == target
        assert document["prediction_count"] == len(records) == 100
        assert len({row["algorithm_id"] for row in records}) == 100
        assert sum(1 for row in records if row["combination"] in {"大单", "大双", "小单", "小双"}) == 100
        displayed.append(target)

        repeated = sync.sync_issue(target)
        assert repeated["status"] == "SUCCESS"
        assert repeated["synced"] == ()
        assert repeated["skipped"] == (target,)

    assert len(displayed) == len(set(displayed)) == 10
    assert len(sync.downloaded) == 10
    assert raw.calls == [str(issue) for issue in range(6000, 6010)]
    assert producer.calls == [str(issue) for issue in range(6000, 6010)]


def test_partial_prediction_is_never_display_ready(tmp_path: Path):
    path = tmp_path / "predictions" / "7001.json"
    path.parent.mkdir(parents=True)
    partial = _prediction("7001")
    partial["records"] = partial["records"][:99]
    partial["prediction_count"] = 99
    path.write_text(json.dumps(partial, ensure_ascii=False), encoding="utf-8")
    assert PredictionSyncService._valid_document(path) is False
