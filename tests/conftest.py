"""Tests need the project root on sys.path to import lib/ and collectors/."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests import snapshot_fixture  # noqa: E402 - needs the path above


def pytest_sessionfinish(session, exitstatus):
    """Drop the temp data dir the snapshot tests assembled for this session."""
    snapshot_fixture.remove_snapshot_data()
