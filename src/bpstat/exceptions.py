"""This module defines the exception types raised by the :mod:`bpstat` package."""

from __future__ import annotations  # For postponed evaluation of annotations


class BPStatError(Exception):
    """This class is the base class for all errors raised by this package."""


class BPStatHTTPError(BPStatError):
    """This class is raised when the BPstat API responds with a non-success status code."""

    def __init__(self, status_code: int, url: str, message: str = "") -> None:
        """
        This method stores request context alongside the human-readable message.

        Args:
            status_code: HTTP status code returned by the API.
            url: URL that produced the error.
            message: Optional detail extracted from the response body.
        """
        # Keep the status code and URL as attributes so callers can branch on
        # them programmatically instead of parsing the formatted message.
        self.status_code = status_code
        self.url = url
        # Only append the body detail when there is one, to avoid a dangling ": ".
        detail = f": {message}" if message else ""
        super().__init__(f"BPstat request to {url} failed [{status_code}]{detail}")


class SeriesNotFoundError(BPStatError):
    """This class is raised when a requested series id has no metadata on BPstat."""

    def __init__(self, series_id: int) -> None:
        """
        This method records the missing series id.

        Args:
            series_id: The series identifier that could not be resolved.
        """
        # Retained so callers catching the error know which id was missing.
        self.series_id = series_id
        super().__init__(f"No metadata returned for series id {series_id}")
