from __future__ import annotations

import sys

from app.launcher import Launcher


def main() -> int:
    try:
        result = Launcher().run()
        print(f"LAUNCHER_STATUS = {result.get('status', 'UNKNOWN')}", flush=True)
        return 0
    except Exception as exc:
        print(f"LAUNCHER_FAILED = {type(exc).__name__}: {exc}", flush=True)
        return 78


if __name__ == "__main__":
    raise SystemExit(main())
