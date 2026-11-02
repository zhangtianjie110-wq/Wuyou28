"""Build and verify a controlled Wuyou28 candidate runtime bundle.

This tool only packages an already audited staging directory.  It never reads
or copies production data and refuses unsafe ZIP paths or unexpected files.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import shutil
import tempfile
from pathlib import Path, PurePosixPath
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_payload_files import (  # noqa: E402
    collect_payload_files,
    copy_payload_tree,
    manifest_entries,
    verify_payload_tree,
    verify_payload_zip,
    write_payload_zip,
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def safe_rel(value: str) -> str:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"unsafe bundle path: {value!r}")
    if "\\" in value or ":" in value:
        raise ValueError(f"unsafe bundle path: {value!r}")
    return path.as_posix()


def forbidden_delivery_path(value: str) -> bool:
    """Identify mutable/sensitive runtime artifacts, without name substrings."""

    path = PurePosixPath(safe_rel(value))
    lowered = tuple(part.lower() for part in path.parts)
    basename = lowered[-1]
    if basename in {"state.json", "service.lock", "secure_store.py"}:
        return True
    if basename.endswith((".db", ".db-wal", ".db-shm", ".log", ".bak", ".tmp")):
        return True
    forbidden_directories = {
        "predictions", "prediction_receipts", "receipts", "bundles", "outcomes",
        "diagnostics", "logs", "backup", "backups", "cache", "__pycache__",
    }
    if any(part in forbidden_directories for part in lowered[:-1]):
        return True
    return "credential" in basename or "secret" in basename


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def expected_files(root: Path) -> list[dict]:
    files = manifest_entries(collect_payload_files(root))
    for item in files:
        item["relative_path"] = safe_rel(str(item["relative_path"]))
    return files


def verify_bundle_tree(root: Path, expected: list[dict]) -> list[str]:
    return verify_payload_tree(root, expected)


def zip_tree(source: Path, destination: Path) -> None:
    write_payload_zip(destination, collect_payload_files(source))


def verify_zip(path: Path, expected: list[dict]) -> list[str]:
    return verify_payload_zip(path, expected)


def negative_checks(source: Path, expected: list[dict]) -> dict[str, bool]:
    results: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="wuyou28-candidate-negative-") as temp:
        clean = Path(temp) / "clean"
        copy_payload_tree(source, clean)

        base = Path(temp) / "base"
        shutil.copytree(clean, base)
        target = next(base.rglob("*.py"))
        target.write_bytes(target.read_bytes() + b"\n# isolated tamper\n")
        results["hash_mismatch_rejected"] = bool(verify_bundle_tree(base, expected))

        missing = Path(temp) / "missing"
        shutil.copytree(clean, missing)
        next(missing.rglob("*.py")).unlink()
        results["missing_file_rejected"] = bool(verify_bundle_tree(missing, expected))

        extra = Path(temp) / "extra"
        shutil.copytree(clean, extra)
        (extra / "not_in_allowlist.txt").write_text("isolated", encoding="utf-8")
        results["allowlist_extra_rejected"] = bool(verify_bundle_tree(extra, expected))

    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--output-zip", type=Path, required=True)
    parser.add_argument("--output-manifest", type=Path, required=True)
    parser.add_argument("--output-report", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    args = parser.parse_args()

    staging = args.staging.resolve()
    expected = expected_files(staging)
    if not expected:
        raise SystemExit("staging directory is empty")
    forbidden = [item["relative_path"] for item in expected if forbidden_delivery_path(item["relative_path"])]
    if forbidden:
        raise SystemExit(f"forbidden runtime artifacts in staging: {forbidden}")
    args.output_zip.parent.mkdir(parents=True, exist_ok=True)
    zip_tree(staging, args.output_zip)
    zip_errors = verify_zip(args.output_zip, expected)
    tree_errors = verify_bundle_tree(staging, expected)
    negatives = negative_checks(staging, expected)
    build_timestamp = datetime.now(timezone.utc).isoformat()
    manifest_payload = {
        "schema": 1,
        "build_id": args.build_id,
        "build_timestamp": build_timestamp,
        "file_count": len(expected),
        "zip_sha256": sha256(args.output_zip),
        "zip_size": args.output_zip.stat().st_size,
        "files": expected,
    }
    args.output_manifest.write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report = {
        "schema": 1,
        "build_id": args.build_id,
        "build_timestamp": build_timestamp,
        "staging_root": str(staging),
        "bundle_zip": str(args.output_zip.resolve()),
        "file_count": len(expected),
        "zip_size": args.output_zip.stat().st_size,
        "zip_sha256": manifest_payload["zip_sha256"],
        "manifest_sha256": sha256(args.output_manifest),
        "tree_errors": tree_errors,
        "zip_errors": zip_errors,
        "negative_checks": negatives,
        "secure_store_present": False,
        "production_data_copied": False,
        "forbidden_patterns_found": forbidden,
        "status": "PASS" if not tree_errors and not zip_errors and all(negatives.values()) else "FAIL",
    }
    args.output_report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
