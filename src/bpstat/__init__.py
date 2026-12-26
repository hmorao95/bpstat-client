"""This module is a typed Python wrapper for the Banco de Portugal BPstat statistics API."""

from __future__ import annotations  # For postponed evaluation of annotations

# Re-export the public surface so callers can do `from bpstat import BPStatClient`
# without reaching into the private submodules.
from bpstat.client import BPStatClient  # For re-exporting the client
from bpstat.exceptions import (
    BPStatError,  # For re-exporting the base error
    BPStatHTTPError,  # For re-exporting the HTTP error
    SeriesNotFoundError,  # For re-exporting the missing-series error
)
from bpstat.jsonstat import jsonstat_to_dataframe  # For re-exporting the parser
from bpstat.models import Dataset, Domain, Series  # For re-exporting the data models

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.10.1"

# __all__ defines the supported API and what `from bpstat import *` exposes.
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
