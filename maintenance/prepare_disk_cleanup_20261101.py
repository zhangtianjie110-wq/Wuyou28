"""Prepare an explicit cleanup inventory; this script does not delete files."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "disk_cleanup_20261101"
OUT.mkdir(exist_ok=True)
evidence_dirs = (
    "acceptance_closure_20261023", "incremental_closure_20261023", "audit_readonly_20261023",
    "condition_population_20261031_evidence", "condition_behavior_20261031_evidence",
    "condition_retention_20261031_evidence", "condition_refresh_perf_20261031_evidence",
    "sync_optimization_20261101",
)
files = []
for name in evidence_dirs:
    base = ROOT / name
    for parent, dirs, names in os.walk(base, followlinks=False):
        safe_dirs = []
        for directory in dirs:
            try:
                if not os.lstat(Path(parent) / directory).st_file_attributes & 0x400:
                    safe_dirs.append(directory)
            except OSError:
                pass
        dirs[:] = safe_dirs
        for filename in names:
            path = Path(parent) / filename
            try:
                stat = path.lstat()
            except OSError:
                continue
            if stat.st_file_attributes & 0x400:
                continue
            # Preserve reports, source, small fixtures and the production DB.
            if path.suffix.lower() in {".sqlite3", ".db"} and stat.st_size >= 100 * 1024**2:
                files.append({"path": str(path.resolve()), "bytes": stat.st_size,
                              "reason": "historical isolated validation/backup database"})
install = Path("C:/Program Files/无忧28")
protected = set()
for name in ("current.json", "current.json.bak"):
    path = install / name
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8-sig"))
        (OUT / name).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        for key in ("current_build_id", "previous_build_id", "last_known_good_build_id"):
            if state.get(key):
                protected.add(state[key])
runtime_dirs = []
for path in (install / "runtime").iterdir():
    if (path.name in protected or not path.is_dir()
            or not re.fullmatch(r"[0-9A-F]{24}(?:\.installing)?", path.name)
            or path.lstat().st_file_attributes & 0x400):
        continue
    size = sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())
    runtime_dirs.append({"path": str(path.resolve()), "bytes": size, "reason": "obsolete installed runtime"})
usage = shutil.disk_usage("C:/")
manifest = {"created_at": datetime.now().astimezone().isoformat(), "workspace": str(ROOT),
            "free_before": usage.free, "protected_builds": sorted(protected),
            "files": files, "runtime_dirs": runtime_dirs,
            "estimated_bytes": sum(item["bytes"] for item in files + runtime_dirs)}
(OUT / "plan.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"files": len(files), "runtime_dirs": len(runtime_dirs),
                  "estimated_GiB": round(manifest["estimated_bytes"]/1024**3, 2),
                  "protected_builds": sorted(protected)}, ensure_ascii=True))
