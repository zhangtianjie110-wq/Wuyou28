"""Compatibility entry point for rebuilding the approved Wuyou28 icon."""
from __future__ import annotations

from build_icon_resources import build


def main() -> None:
    build(None)


if __name__ == "__main__":
    main()
