"""
This module provides shared pytest fixtures and sample payloads for the bpstat test-suite.

The fixtures here return copies of representative BPstat API payloads so that
individual tests can mutate them freely without leaking state into one another.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import copy  # For fresh copies of the sample payloads
from typing import Any  # For loose payload types

import pytest  # For fixtures
from requests.adapters import HTTPAdapter  # For refusing requests without a stand-in
from wrapkit.testing import cli_logger_fixture  # For resetting the CLI log handlers

from bpstat.cli import _CLI_HANDLER_FLAG  # For the flag the CLI marks its handlers with

# wrapkit's fixtures: fresh throttles, recorded sleeps, CLI logger reset.
pytest_plugins = ["wrapkit.testing"]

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
    "label": "Tax on oil products",
    "short_label": "Oil products",
    "description": "Budget outturn: tax on oil products",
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
    """This function returns the mocked BPstat API root URL."""
    return BASE


@pytest.fixture
def series_meta() -> dict[str, Any]:
    """This function returns a fresh copy of the primary series metadata record."""
    return copy.deepcopy(_SERIES_META)


@pytest.fixture
def series_meta_2() -> dict[str, Any]:
    """This function returns a fresh copy of the secondary series metadata record."""
    return copy.deepcopy(_SERIES_META_2)


@pytest.fixture
def jsonstat_payload() -> dict[str, Any]:
    """This function returns a fresh copy of the minimal JSON-stat observation cube."""
    return copy.deepcopy(_JSONSTAT)


# Undo any CLI logging setup a test made, so tests stay independent: the CLI
# attaches handlers to the ``bpstat`` logger; left in place, they would keep
# writing to an earlier test's captured stderr.
_reset_package_logger = cli_logger_fixture("bpstat", _CLI_HANDLER_FLAG)


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    This function fails a test that sends a request which nothing stands in for.

    ``responses`` replaces the same method while it is active, so only a
    request from a test without ``@responses.activate`` gets here.
    """

    def refuse(self: HTTPAdapter, request: Any, **kwargs: Any) -> None:
        """This function fails the test before anything is sent."""
        pytest.fail(f"No stand-in for {request.method} {request.url}")

    monkeypatch.setattr(HTTPAdapter, "send", refuse)


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """
    This function records wrapkit's throttle and retry sleeps instead of sleeping.

    The throttle's request history is shared per host across clients, so it
    is also cleared, letting each test start with a fresh budget. The clock
    moves only by the recorded sleeps.

    Returns:
        The seconds each sleep asked for, in order.
    """
    return wrapkit_sleeps
