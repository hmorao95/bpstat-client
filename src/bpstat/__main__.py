"""Command-line interface for the :mod:`bpstat` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`BPStatCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. The ``--lang`` option is a constructor flag shared by every
subcommand.

Examples:
    List domains::

        bpstat domains

    Show metadata for several series::

        bpstat series 88877 88878

    Download observations to CSV (or stream them to stdout)::

        bpstat observations 88877 88878 --output out.csv
        bpstat --lang PT observations 88877
"""

from __future__ import annotations

from typing import Any

import fire

from bpstat.client import BPStatClient


class BPStatCLI:
    """Query the Banco de Portugal BPstat API from the command line."""

    def __init__(self, lang: str = "EN") -> None:
        """Capture options shared by every subcommand.

        Args:
            lang: Label language for all requests (``"EN"`` or ``"PT"``). Passed
                as a top-level flag, e.g. ``bpstat --lang PT domains``.
        """
        # Stored privately so Fire does not expose it as its own subcommand.
        self._lang = lang

    def domains(self) -> dict[int, str]:
        """List statistical domains.

        Returns:
            A mapping of ``domain id -> label`` that Fire renders as output.
        """
        with BPStatClient(lang=self._lang) as client:
            return {domain.id: domain.label for domain in client.get_domains()}

    def series(self, *series_ids: int) -> dict[int, str]:
        """Show metadata for one or more series ids.

        Args:
            *series_ids: The series ids to look up (positional arguments).

        Returns:
            A mapping of ``series id -> "label - description"``.
        """
        with BPStatClient(lang=self._lang) as client:
            return {
                s.id: f"{s.label} - {s.description}"
                for s in client.get_series(list(series_ids))
            }

    def observations(
        self,
        *series_ids: int,
        output: str | None = None,
        dimensions: bool = False,
    ) -> str:
        """Fetch observations and return them as CSV.

        Args:
            *series_ids: The series ids to fetch (positional arguments).
            output: When given, write the CSV to this path instead of stdout.
            dimensions: Include one column per non-time dimension.

        Returns:
            A confirmation message when ``output`` is set, otherwise the CSV
            text itself (which Fire prints to stdout).
        """
        with BPStatClient(lang=self._lang) as client:
            frame = client.get_observations(
                list(series_ids), include_dimensions=dimensions
            )
        if output:
            # Write to disk and return a short status line rather than the data.
            frame.to_csv(output, index=False)
            return f"Wrote {len(frame)} rows to {output}"
        # No path: hand the CSV text back so Fire streams it to stdout.
        return frame.to_csv(index=False)


def main(argv: list[str] | None = None) -> Any:
    """Entry point for the ``bpstat`` console script.

    Args:
        argv: Optional argument list; defaults to ``sys.argv`` when ``None``.
            Passing a list lets tests drive the CLI without touching argv.

    Returns:
        Whatever the invoked subcommand returns (also printed by Fire).
    """
    return fire.Fire(BPStatCLI, command=argv, name="bpstat")


if __name__ == "__main__":
    main()
