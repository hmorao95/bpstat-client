"""Minimal example: fetch a few tax series and print a summary.

Run with::

    uv run python examples/quickstart.py
"""

from __future__ import annotations

from bpstat import BPStatClient

SERIES_IDS = [88877, 88878, 88899, 88900]


def main() -> None:
    """Fetch observations for a handful of series and describe them."""
    with BPStatClient(lang="EN") as client:
        frame = client.get_observations(SERIES_IDS)

    summary = frame.groupby(["series_id", "series_label"])["value"].agg(
        ["count", "min", "max"]
    )
    print(summary)


if __name__ == "__main__":
    main()
