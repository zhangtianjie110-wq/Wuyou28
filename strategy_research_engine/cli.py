from __future__ import annotations

import argparse
import json

from .history import ingest_all
from .forward import run_forward
from .research import run_research


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("ingest", "research", "forward"))
    args = parser.parse_args()
    if args.command == "ingest":
        result = ingest_all()
    elif args.command == "research":
        result = run_research()
    else:
        result = run_forward()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
