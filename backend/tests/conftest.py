import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="micropilot-test-")
os.environ.setdefault("MICROPILOT_PACE", "0")
os.environ.setdefault("MICROPILOT_SIM_SPEED", "0")
os.environ.setdefault("MICROPILOT_BLOCK_WAIT", "0")
os.environ["MICROPILOT_RUNS_DIR"] = str(Path(_tmp) / "runs")
os.environ["MICROPILOT_APPROVAL_TIMEOUT"] = "30"
os.environ.pop("OPENROUTER_API_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asyncio  # noqa: E402

import pytest  # noqa: E402

from app.platform import Platform  # noqa: E402
from app.schemas import ExecutionMode  # noqa: E402


@pytest.fixture
def plat():
    return Platform(db_path=":memory:", mode=ExecutionMode.SUPERVISED)


@pytest.fixture
def manual_plat():
    return Platform(db_path=":memory:", mode=ExecutionMode.MANUAL)


async def wait_status(p, statuses, timeout=5.0):
    t = 0.0
    while p.status.value not in statuses and t < timeout:
        await asyncio.sleep(0.02)
        t += 0.02
    return p.status.value
