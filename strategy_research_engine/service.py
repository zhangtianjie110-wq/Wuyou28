from __future__ import annotations

from datetime import datetime, timezone
import json
import msvcrt
import os
from pathlib import Path
import tempfile
import time
import uuid

from .forward import run_forward
from .history import ingest_all
from .research import RESEARCH_ROOT, run_research


RUNTIME = RESEARCH_ROOT / "data" / "runtime"


def read_config() -> dict:
    return json.loads((RESEARCH_ROOT / "config.json").read_text(encoding="utf-8-sig"))


def derived_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def run_once() -> dict:
    from vip100_v2_guard import ensure_v2_hash

    hash_status = ensure_v2_hash("StrategyResearchEngine.service")
    history = ingest_all()
    research = run_research()
    forward = run_forward()
    status = {
        "status": "RUNNING",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "vip100_v2_hash_status": hash_status["status"],
        "historical_samples": history["historical_samples"],
        "strategies_tested": research["strategies_tested"],
        "candidate_strategies": research["candidate_strategies"],
        "forward_strategies": forward["forward_strategies"],
        "reliable_65_status": research["reliable_65_status"],
    }
    derived_json(RUNTIME / "status.json", status)
    return status


def run_loop() -> None:
    config = read_config()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    lock = (RUNTIME / "service.lock").open("a+b")
    if lock.tell() == 0:
        lock.write(b"0")
        lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        lock.close()
        raise RuntimeError("StrategyResearchEngine is already running") from exc
    try:
        while True:
            if (RUNTIME / "STOP").exists():
                return
            try:
                run_once()
            except Exception as exc:
                error = {
                    "recorded_at": datetime.now(timezone.utc).isoformat(),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                derived_json(RUNTIME / "last_error.json", error)
                if "VIP100_V2_HASH_MISMATCH" in str(exc):
                    return
            time.sleep(max(10, int(config.get("poll_seconds", 30))))
    finally:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        lock.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("run-once", "run-loop", "status"))
    args = parser.parse_args()
    if args.command == "run-loop":
        run_loop()
    elif args.command == "status" and (RUNTIME / "status.json").exists():
        print((RUNTIME / "status.json").read_text(encoding="utf-8"))
    else:
        print(json.dumps(run_once(), ensure_ascii=False, indent=2))
