from __future__ import annotations

import logging
from pathlib import Path

from app.logging_utils import (
    RuntimeContextFormatter,
    append_rotating_text_log,
    redact_secrets,
)


def test_runtime_formatter_adds_context_and_redacts_credentials() -> None:
    formatter = RuntimeContextFormatter(run_id="run-1", build_id="build-1")
    record = logging.LogRecord(
        "app.sync", logging.INFO, "", 0, "api_key=plain-secret", (), None
    )

    rendered = formatter.format(record)

    assert "run_id=run-1" in rendered
    assert "issue=-" in rendered
    assert "build_id=build-1" in rendered
    assert "module=app.sync" in rendered
    assert "plain-secret" not in rendered
    assert "api_key=[REDACTED]" in rendered


def test_auxiliary_log_rotates_and_redacts(tmp_path: Path) -> None:
    path = tmp_path / "bounded.log"
    for index in range(12):
        append_rotating_text_log(
            path,
            f"row={index} bearer top-secret-token-value",
            max_bytes=120,
            backup_count=2,
        )

    files = sorted(tmp_path.glob("bounded.log*"))
    content = "\n".join(item.read_text(encoding="utf-8") for item in files)
    assert 1 <= len(files) <= 3
    assert "top-secret-token-value" not in content
    assert "bearer [REDACTED]" in content


def test_private_key_is_not_preserved() -> None:
    value = "-----BEGIN OPENSSH PRIVATE KEY-----\nsecret\n-----END OPENSSH PRIVATE KEY-----"
    assert redact_secrets(value) == "[REDACTED PRIVATE KEY]"
