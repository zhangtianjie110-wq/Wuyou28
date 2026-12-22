"""Online assets and an idle-only backend fence; no automatic run resume."""
import asyncio
import hashlib
import json
import time

import pytest
from starlette.testclient import TestClient
from fastapi import FastAPI

from webapp.update_guard import FENCE,updating


def test_expired_deployment_fence_does_not_require_user_to_restart_tasks(tmp_path):
    (tmp_path/FENCE).write_text(json.dumps({'expires_at':time.time()-1}))
    assert not updating(tmp_path)
