"""One-launch receipt for a confirmed local-socket handoff (no Qt imports)."""
from __future__ import annotations

import json
import os
from pathlib import Path

RECEIPT_ENV = 'WUYOU28_STARTUP_RECEIPT'
TOKEN_ENV = 'WUYOU28_STARTUP_TOKEN'


def confirm_handoff() -> None:
    path, token = os.environ.get(RECEIPT_ENV), os.environ.get(TOKEN_ENV)
    if not path or not token:
        return
    target = Path(path)
    temporary = target.with_suffix('.tmp')
    try:
        temporary.write_text(json.dumps({'pid': os.getpid(), 'token': token,
                                         'status': 'SINGLE_INSTANCE_HANDOFF'}), encoding='utf-8')
        os.replace(temporary, target)
    except FileNotFoundError:
        # The launcher already observed a live child at its health deadline.
        return


def handoff_confirmed(path: Path, token: str, pid: int) -> bool:
    try:
        receipt = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return receipt == {'pid': pid, 'token': token, 'status': 'SINGLE_INSTANCE_HANDOFF'}
