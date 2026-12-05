"""Shared pytest fixtures and sample payloads for the bpstat test-suite.

The fixtures here return copies of representative BPstat API payloads so that
individual tests can mutate them freely without leaking state into one another.
"""

from __future__ import annotations

import copy
import logging
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
import wrapkit.http

from bpstat.__main__ import _CLI_HANDLER_FLAG

if TYPE_CHECKING:
    from collections.abc import Iterator

# Root URL every mocked ``responses`` route is registered against.
BASE = "https://bpstat.bportugal.pt/data/v1"

# A single ``/series/`` metadata record, matching the real API shape.
_SERIES_META: dict[str, Any] = {
    "id": 88877,
    "label": "Value added tax",
    "short_label": "VAT",
    "description": "Budget outturn: VAT",
    "dataset_id": "abc123",
    "domain_ids": [10],
    "obs_updated_at": "2026-07-02T09:30:00Z",
}

# A second series that lives in the *same* dataset as the first one.
_SERIES_META_2: dict[str, Any] = {
    "id": 88878,
    "label": "Personal income tax",
    "short_label": "PIT",
    "description": "Budget outturn: PIT",
    "dataset_id": "abc123",
    "domain_ids": [10],
    "obs_updated_at": "2026-07-02T09:30:00Z",
}

# A minimal JSON-stat 2.0 cube: one time dimension, two monthly observations.
_JSONSTAT: dict[str, Any] = {
    "version": "2.0",
    "id": ["reference_date"],
    "size": [2],
    "value": [100.0, 200.0],
    "dimension": {
        "reference_date": {
            "category": {
                "index": {"2020-01": 0, "2020-02": 1},
                "label": {"2020-01": "2020-01-01", "2020-02": "2020-02-01"},
            }
        }
    },
}


@pytest.fixture
def base_url() -> str:
    """Return the mocked BPstat API root URL."""
    return BASE


@pytest.fixture
def series_meta() -> dict[str, Any]:
    """Return a fresh copy of the primary series metadata record."""
    return copy.deepcopy(_SERIES_META)


@pytest.fixture
def series_meta_2() -> dict[str, Any]:
    """Return a fresh copy of the secondary series metadata record."""
    return copy.deepcopy(_SERIES_META_2)


@pytest.fixture
def jsonstat_payload() -> dict[str, Any]:
    """Return a fresh copy of the minimal JSON-stat observation cube."""
    return copy.deepcopy(_JSONSTAT)


@pytest.fixture(autouse=True)
def _reset_package_logger() -> Iterator[None]:
    """Undo any CLI logging setup a test made, so tests stay independent.

    The CLI attaches handlers to the ``bpstat`` logger; left in place, they would
    keep writing to an earlier test's captured stderr.
    """
    yield
    log = logging.getLogger("bpstat")
    for handler in list(log.handlers):
        if getattr(handler, _CLI_HANDLER_FLAG, False):
            log.removeHandler(handler)
            handler.close()
    log.setLevel(logging.NOTSET)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record wrapkit's throttle and retry sleeps instead of sleeping.

    The throttle's request history is shared per host across clients, so it
    is also cleared, letting each test start with a fresh budget.

    Returns:
        The seconds each sleep asked for, in order.
    """
    recorded: list[float] = []
    fake_time = SimpleNamespace(
        sleep=recorded.append, monotonic=time.monotonic, time=time.time
    )
    monkeypatch.setattr(wrapkit.http, "time", fake_time)
    monkeypatch.setattr(wrapkit.http, "_SHARED", {})
    return recorded
