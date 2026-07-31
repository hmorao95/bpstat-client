"""Exception types raised by the :mod:`bpstat` package."""

from __future__ import annotations


class BPStatError(Exception):
    """Base class for all errors raised by this package."""


class BPStatHTTPError(BPStatError):
    """Raised when the BPstat API responds with a non-success status code."""

    def __init__(self, status_code: int, url: str, message: str = "") -> None:
        """Store request context alongside the human-readable message.

        Args:
            status_code: HTTP status code returned by the API.
            url: URL that produced the error.
            message: Optional detail extracted from the response body.
        """
        self.status_code = status_code
        self.url = url
        detail = f": {message}" if message else ""
        super().__init__(f"BPstat request to {url} failed [{status_code}]{detail}")


class SeriesNotFoundError(BPStatError):
    """Raised when a requested series id has no metadata on BPstat."""

    def __init__(self, series_id: int) -> None:
        """Record the missing series id.

        Args:
            series_id: The series identifier that could not be resolved.
        """
        self.series_id = series_id
        super().__init__(f"No metadata returned for series id {series_id}")
