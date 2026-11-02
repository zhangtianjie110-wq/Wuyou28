from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime_payload_files import (  # noqa: E402
    collect_payload_files,
    manifest_entries,
    sha256_file,
    verify_payload_tree,
    verify_payload_zip,
    write_payload_zip,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--zip", dest="zip_path", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()

    files = collect_payload_files(args.root)
    expected = manifest_entries(files)
    write_payload_zip(args.zip_path, files)
    tree_errors = verify_payload_tree(args.root, expected)
    zip_errors = verify_payload_zip(args.zip_path, expected)
    if tree_errors or zip_errors:
        raise SystemExit(
            f"runtime payload verification failed: tree={tree_errors}, zip={zip_errors}"
        )
    payload = {
        "schema": 1,
        "app_version": args.version,
        "build_id": args.build_id,
        "zip_sha256": sha256_file(args.zip_path),
        "zip_size": args.zip_path.stat().st_size,
        "file_count": len(expected),
        "files": expected,
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"RUNTIME_PAYLOAD_MANIFEST = {args.output}")
    print(f"RUNTIME_PAYLOAD_FILES = {len(expected)}")
    print(f"RUNTIME_PAYLOAD_ZIP_SHA256 = {payload['zip_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
