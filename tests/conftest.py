"""Shared test setup: every test starts with the engine at the current revision (engine/compat.py).

compat.use(R) is module state set by each render (an engine_rev 1 reel leaves it at 1): without this reset a test
of the current drawing rules failed after one that rendered an older reel (order-dependent results)."""
import pytest


@pytest.fixture(autouse=True)
def _engine_rev_current():
    from engine import compat
    compat._CUR[0] = compat.CURRENT
    yield
