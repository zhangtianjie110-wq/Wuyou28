"""Back up and repair official draw gaps using the desktop's startup path."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import time

from app.database import Database
from app.secure_store import load_yu28_api_key
from app.yu28 import YU28Client
from app.yu28_controller import _yu28_writer_lock, sync_latest_draws


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    database = Database(args.database)
    started = time.perf_counter()
    before = database.yu28_issue_numbers()
    backup = args.output / "draws_before.sqlite3"
    if backup.exists():
        raise RuntimeError("refusing to overwrite prior backup")
    with sqlite3.connect(args.database) as source, sqlite3.connect(backup) as target:
        source.backup(target)

    def progress(value):
        print(json.dumps(value | {"elapsed_seconds": round(time.perf_counter() - started, 2)}), flush=True)

    with _yu28_writer_lock(args.database):
        result = sync_latest_draws(database, YU28Client(load_yu28_api_key()), progress=progress)
    after = database.yu28_issue_numbers()
    gaps = sum(right - left - 1 for left, right in zip(after, after[1:]))
    report = result | {
        "before_count": len(before), "before_latest": max(before) if before else None,
        "after_count": len(after), "after_latest": max(after) if after else None,
        "remaining_internal_gaps": gaps, "backup": str(backup),
        "duration_seconds": round(time.perf_counter() - started, 2),
    }
    (args.output / "draw_catchup_result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report), flush=True)
    if gaps:
        raise RuntimeError("draw gaps remain")


if __name__ == "__main__":
    main()
