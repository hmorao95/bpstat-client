"""A typed Python wrapper for the Banco de Portugal BPstat statistics API."""

from __future__ import annotations

# Re-export the public surface so callers can do `from bpstat import BPStatClient`
# without reaching into the private submodules.
from bpstat.client import BPStatClient
from bpstat.exceptions import (
    BPStatError,
    BPStatHTTPError,
    SeriesNotFoundError,
)
from bpstat.jsonstat import jsonstat_to_dataframe
from bpstat.models import Dataset, Domain, Series

# Keep in sync with [project.version] in pyproject.toml and CITATION.cff.
__version__ = "0.2.0"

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
