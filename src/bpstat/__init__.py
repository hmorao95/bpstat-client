"""A typed Python wrapper for the Banco de Portugal BPstat statistics API."""

from __future__ import annotations

from bpstat.client import BPStatClient
from bpstat.exceptions import (
    BPStatError,
    BPStatHTTPError,
    SeriesNotFoundError,
)
from bpstat.jsonstat import jsonstat_to_dataframe
from bpstat.models import Dataset, Domain, Series

__version__ = "0.1.0"

__all__ = [
    "BPStatClient",
    "BPStatError",
    "BPStatHTTPError",
    "Dataset",
    "Domain",
    "Series",
    "SeriesNotFoundError",
    "__version__",
    "jsonstat_to_dataframe",
]
