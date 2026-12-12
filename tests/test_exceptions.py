"""Tests for the exception types in :mod:`bpstat.exceptions`."""

from __future__ import annotations

import pytest

from bpstat.exceptions import BPStatError, BPStatHTTPError, SeriesNotFoundError


@pytest.mark.parametrize("error_type", [BPStatHTTPError, SeriesNotFoundError])
def test_errors_derive_from_base(error_type):
    """Every package error can be caught as :class:`BPStatError`."""
    assert issubclass(error_type, BPStatError)


def test_http_error_keeps_context():
    """The status code and URL stay available, and the detail is appended."""
    error = BPStatHTTPError(404, "https://example.test/x", "not here")

    assert error.status_code == 404
    assert error.url == "https://example.test/x"
    assert (
        str(error) == "BPstat request to https://example.test/x failed [404]: not here"
    )


def test_http_error_without_detail():
    """Without a body detail the message has no dangling separator."""
    assert str(BPStatHTTPError(500, "u")) == "BPstat request to u failed [500]"


def test_series_not_found_keeps_id():
    """The missing series id is kept on the error and named in the message."""
    error = SeriesNotFoundError(12345)

    assert error.series_id == 12345
    assert "12345" in str(error)
