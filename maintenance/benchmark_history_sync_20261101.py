"""Benchmark isolated copies of local history; never write production data."""
from contextlib import closing
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.vip100_history_sync import FrozenCanonicalReconstructor, HistorySyncCoordinator


def backup(source, destination):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--real-evaluator", action="store_true")
    parser.add_argument("--gap", type=int, default=1)
    args = parser.parse_args()
    label = args.label
    output = ROOT / "sync_optimization_20261101"
    output.mkdir(exist_ok=True)
    template = output / "template.sqlite3"
    draws = output / "draws.sqlite3"
    if not template.exists():
        data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
        backup(data / "vip100_history_runtime.sqlite3", template)
        backup(data / "le28.db", draws)
        with closing(sqlite3.connect(template)) as db:
            latest = db.execute("SELECT MAX(target_issue) FROM vip100_reconstructed_runs").fetchone()[0]
            db.execute("DELETE FROM vip100_reconstructed_predictions WHERE target_issue=?", (latest,))
            db.execute("DELETE FROM vip100_reconstructed_runs WHERE target_issue=?", (latest,))
            db.commit()
        with closing(sqlite3.connect(draws)) as db:
            db.execute("DELETE FROM yu28_draws WHERE CAST(nbr AS INTEGER)>?", (latest,))
            db.commit()
    history = output / f"{label}.sqlite3"
    shutil.copy2(template, history)
    if args.gap > 1:
        with closing(sqlite3.connect(history)) as db:
            latest = db.execute("SELECT MAX(target_issue) FROM vip100_reconstructed_runs").fetchone()[0] + 1
            db.execute("DELETE FROM vip100_reconstructed_predictions WHERE target_issue>?", (latest - args.gap,))
            db.execute("DELETE FROM vip100_reconstructed_runs WHERE target_issue>?", (latest - args.gap,))
            db.commit()
    # Use the same inexpensive evaluator for both timings to isolate sync I/O
    # and validation costs; production always uses the frozen real evaluator.
    evaluator = None if args.real_evaluator else lambda formula, target, history, *, as_of=None: SimpleNamespace(prediction=6)
    reconstructor = FrozenCanonicalReconstructor(history, evaluator=evaluator)
    coordinator = HistorySyncCoordinator(history, draws, reconstructor=reconstructor)
    started = time.perf_counter()
    result = coordinator.sync()
    elapsed = time.perf_counter() - started
    started = time.perf_counter()
    noop = coordinator.sync()
    noop_elapsed = time.perf_counter() - started
    report = {"production_writes": False, "real_evaluator": args.real_evaluator,
              "history_mb": round(history.stat().st_size / 1024**2, 2),
              "seconds": elapsed, "noop_seconds": noop_elapsed, "result": result.as_dict(),
              "noop_status": noop.status}
    (output / f"{label}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    coordinator.shutdown()
    if result.status != "SUCCESS" or noop.status != "NOOP":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
