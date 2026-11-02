from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.runtime_manifest import create_manifest, write_manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    import PyInstaller
    import PySide6
    import shiboken6
    from PySide6.QtCore import qVersion

    payload = create_manifest(
        args.root.resolve(),
        app_version=args.version,
        python_version=platform_version(),
        pyinstaller_version=getattr(PyInstaller, "__version__", ""),
        pyside6_version=getattr(PySide6, "__version__", ""),
        shiboken6_version=getattr(shiboken6, "__version__", ""),
        qt_version=qVersion(),
        build_timestamp=datetime.now(timezone.utc).isoformat(),
    )
    path = write_manifest(args.root.resolve(), payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print(f"RUNTIME_MANIFEST = PASS ({path})")
    return 0


def platform_version() -> str:
    return sys.version.split()[0]


if __name__ == "__main__":
    raise SystemExit(main())
