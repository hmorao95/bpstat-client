"""
This module is a minimal example: it fetches a few tax series and prints a summary.

Run with::

    uv run python examples/quickstart.py
"""

from __future__ import annotations  # For postponed evaluation of annotations

from bpstat import BPStatClient  # For the client the example uses

SERIES_IDS = [88877, 88878, 88899, 88900]


def main() -> None:
    """This function fetches observations for a handful of series and describes them."""
    with BPStatClient(lang="EN") as client:
        frame = client.get_observations(SERIES_IDS)

    summary = frame.groupby(["series_id", "series_label"])["value"].agg(
        ["count", "min", "max"]
    )
    print(summary)


if __name__ == "__main__":
    main()
