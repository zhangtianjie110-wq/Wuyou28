"""Small, dependency-free helpers for bounded and secret-safe runtime logs."""

from __future__ import annotations

from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
from typing import Final


_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"(?i)(password\s*[:=]\s*)\S+"),
    re.compile(r"(?i)(api[_-]?key\s*[:=]\s*)\S+"),
    re.compile(r"(?i)((?:api|access|refresh|auth)[_-]?token\s*[:=]\s*)\S+"),
    re.compile(r"(?i)((?:client[_-]?)?secret\s*[:=]\s*)\S+"),
    re.compile(r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?\S+"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"-----BEGIN (?:(?:OPENSSH|RSA|EC|DSA) )?PRIVATE KEY-----.*?"
        r"-----END (?:(?:OPENSSH|RSA|EC|DSA) )?PRIVATE KEY-----",
        re.DOTALL,
    ),
)


def redact_secrets(value: object) -> str:
    """Return a printable value with common credential forms removed."""
    text = str(value)
    for pattern in _SECRET_PATTERNS:
        if "PRIVATE KEY" in pattern.pattern:
            text = pattern.sub("[REDACTED PRIVATE KEY]", text)
        else:
            text = pattern.sub(r"\1[REDACTED]", text)
    return text


class RuntimeContextFormatter(logging.Formatter):
    """Add stable operational fields and redact the fully formatted record."""

    def __init__(self, *, run_id: str, build_id: str) -> None:
        super().__init__(
            "%(asctime)s %(levelname)s run_id=%(run_id)s issue=%(issue)s "
            "build_id=%(build_id)s module=%(name)s %(message)s"
        )
        self.run_id = str(run_id or "-")
        self.build_id = str(build_id or "-")

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "run_id"):
            record.run_id = self.run_id
        if not hasattr(record, "issue"):
            record.issue = "-"
        if not hasattr(record, "build_id"):
            record.build_id = self.build_id
        return redact_secrets(super().format(record))


def append_rotating_text_log(
    path: str | Path,
    message: object,
    *,
    level: int = logging.INFO,
    max_bytes: int = 2 * 1024 * 1024,
    backup_count: int = 3,
) -> None:
    """Append one bounded auxiliary log line without configuring root logging."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        destination,
        maxBytes=max(1, int(max_bytes)),
        backupCount=max(1, int(backup_count)),
        encoding="utf-8",
    )
    try:
        record = logging.LogRecord(
            "wuyou28.auxiliary",
            level,
            "",
            0,
            redact_secrets(message),
            (),
            None,
        )
        record.created = datetime.now().timestamp()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        handler.emit(record)
    finally:
        handler.close()


__all__ = [
    "RuntimeContextFormatter",
    "append_rotating_text_log",
    "redact_secrets",
]
