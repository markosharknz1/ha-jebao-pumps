"""Run the Lovelace card's own discovery tests (card_discovery.test.js).

The card is JavaScript, so its tests are too - this just makes CI and a
local `pytest tests/` run them, instead of them being something to remember
to run by hand. Skips cleanly where node is not installed.
"""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SUITE = Path(__file__).with_suffix("").with_name("card_discovery.test.js")

node = shutil.which("node")
pytestmark = pytest.mark.skipif(node is None, reason="needs node to run the card's tests")


def test_card_discovery_suite():
    result = subprocess.run(
        [node, str(SUITE)], cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    sys.stdout.write(result.stdout)
    sys.stdout.write(result.stderr)
    assert result.returncode == 0, "the card's discovery tests failed - see output above"
