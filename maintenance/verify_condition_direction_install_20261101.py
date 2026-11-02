"""Read-only verification of the locally installed synchronization release."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.raw_input_writer import RawInputWriterManager
from app.runtime_manifest import validate_runtime


def main():
    expected = sys.argv[1]
    output = ROOT / "prediction_direction_fix_20261101"
    install = Path("C:/Program Files/无忧28")
    pointer = json.loads((install / "current.json").read_text(encoding="utf-8-sig"))
    valid, build = validate_runtime(install / pointer["runtime_path"])
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    logs = data.parent / "logs"
    lines = (logs / "wuyou28.log").read_text(encoding="utf-8", errors="replace").splitlines()
    matching = [line for line in lines if f"build_id={expected}" in line]
    report = {"checked_at": datetime.now().astimezone().isoformat(), "production_writes": False,
              "installed": pointer, "runtime_manifest_valid": valid, "validated_build": build,
              "runtime_log": (logs / "runtime.log").read_text(encoding="utf-8", errors="replace"),
              "writer_status": RawInputWriterManager().status(),
              "startup_evidence": [line for line in matching if any(marker in line for marker in (
                  "history sync result=", "auto recovery result=", "closed-loop recovery=", "raw input writer start result="))],
              "errors": [line for line in matching if " ERROR " in line]}
    db_report = {}
    for name in ("le28.db", "vip100_history_runtime.sqlite3"):
        path = data / name
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            details = {"quick_check": db.execute("PRAGMA quick_check").fetchone()[0]}
            if name == "le28.db":
                details["latest"] = db.execute("SELECT MAX(CAST(nbr AS INTEGER)) FROM yu28_draws").fetchone()[0]
            else:
                details.update(rows=db.execute("SELECT COUNT(*) FROM vip100_reconstructed_runs").fetchone()[0],
                               predictions=db.execute("SELECT COUNT(*) FROM vip100_reconstructed_predictions").fetchone()[0],
                               latest=db.execute("SELECT MAX(target_issue) FROM vip100_reconstructed_runs").fetchone()[0])
            db_report[name] = details
    report["databases"] = db_report
    (output / "installed_verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    assert valid and build == expected and pointer["current_build_id"] == expected
    assert f"RUNTIME_VERSION_MATCH {expected}" in report["runtime_log"]
    assert not report["errors"]
    assert any("history sync result=" in line for line in report["startup_evidence"]), "startup history sync not observed yet"
    assert all(item["quick_check"] == "ok" for item in db_report.values())


if __name__ == "__main__":
    main()
