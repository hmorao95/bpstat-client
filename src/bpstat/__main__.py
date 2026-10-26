"""Command-line interface for the :mod:`bpstat` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`BPStatCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. ``--lang`` and ``--cache-dir`` are constructor flags shared by
every subcommand (place them before the subcommand name).

Examples:
    List domains::

        bpstat domains

    Show metadata for several series::

        bpstat series 88877 88878

    Stream observations to stdout, or write them to CSV / Excel::

        bpstat observations 88877 --start 2000 --wide
        bpstat to-csv vat.csv 88877 88878
        bpstat to-excel vat.xlsx 88877

    Keep a CSV up to date incrementally::

        bpstat update-csv tax.csv 88877 88878
"""

from __future__ import annotations

import sys
from typing import Any

from bpstat.client import BPStatClient
from bpstat.exceptions import BPStatError


class BPStatCLI:
    """Query the Banco de Portugal BPstat API from the command line."""

    def __init__(self, lang: str = "EN", cache_dir: str | None = None) -> None:
        """Capture options shared by every subcommand.

        Args:
            lang: Label language for all requests (``"EN"`` or ``"PT"``).
            cache_dir: Optional directory for an on-disk response cache.
        """
        # Stored privately so Fire does not expose them as their own subcommands.
        self._lang = lang
        self._cache_dir = cache_dir

    def _client(self) -> BPStatClient:
        """Build a client configured with the shared options.

        Returns:
            A new :class:`BPStatClient` using the CLI's ``--lang`` and
            ``--cache-dir`` values.
        """
        return BPStatClient(lang=self._lang, cache_dir=self._cache_dir)

    def domains(self) -> dict[int, str]:
        """List statistical domains as ``{id: label}``.

        Returns:
            A mapping of domain id to domain label.
        """
        with self._client() as client:
            return {domain.id: domain.label for domain in client.get_domains()}

    def series(self, *series_ids: int) -> dict[int, str]:
        """Show metadata for one or more series ids.

        Args:
            *series_ids: BPstat series ids.

        Returns:
            A mapping of series id to ``"label - description"``.
        """
        with self._client() as client:
            return {
                s.id: f"{s.label} - {s.description}"
                for s in client.get_series(list(series_ids))
            }

    def observations(
        self,
        *series_ids: int,
        start: str | None = None,
        end: str | None = None,
        dimensions: bool = False,
        wide: bool = False,
    ) -> str:
        """Fetch observations and return them as CSV text (printed to stdout).

        Args:
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.

        Returns:
            The observations rendered as CSV text.
        """
        with self._client() as client:
            frame = client.get_observations(
                list(series_ids),
                start=start,
                end=end,
                include_dimensions=dimensions,
                wide=wide,
            )
        return frame.to_csv(index=False)

    def to_csv(
        self,
        output: str,
        *series_ids: int,
        start: str | None = None,
        end: str | None = None,
        dimensions: bool = False,
        wide: bool = False,
    ) -> str:
        """Write observations to a CSV file (``bpstat to-csv PATH IDS...``).

        Args:
            output: Destination CSV path.
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_csv(
                output,
                list(series_ids),
                start=start,
                end=end,
                include_dimensions=dimensions,
                wide=wide,
            )
        return f"Wrote {rows} rows to {output}"

    def to_excel(
        self,
        output: str,
        *series_ids: int,
        start: str | None = None,
        end: str | None = None,
        dimensions: bool = False,
        wide: bool = False,
    ) -> str:
        """Write observations to an Excel workbook (``bpstat to-excel PATH IDS...``).

        Args:
            output: Destination ``.xlsx`` path.
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_excel(
                output,
                list(series_ids),
                start=start,
                end=end,
                include_dimensions=dimensions,
                wide=wide,
            )
        return f"Wrote {rows} rows to {output}"

    def update_csv(
        self,
        path: str,
        *series_ids: int,
        dimensions: bool = False,
    ) -> str:
        """Incrementally update a long-format CSV in place.

        Args:
            path: The CSV to create or extend.
            *series_ids: Series to refresh; defaults to those already in the file.
            dimensions: Add one column per non-time dimension.

        Returns:
            A status line with the number of observations added.
        """
        ids = list(series_ids) or None
        with self._client() as client:
            new_rows = client.update_csv(path, ids, include_dimensions=dimensions)
        return f"Added {len(new_rows)} observations to {path}"

    def new_observations(
        self,
        existing: str,
        *series_ids: int,
        dimensions: bool = False,
    ) -> str:
        """Print (as CSV) only the observations newer than those in a CSV.

        Args:
            existing: A CSV previously written by this library.
            *series_ids: Series to check; defaults to those already in the file.
            dimensions: Add one column per non-time dimension.

        Returns:
            The missing observations rendered as CSV text.
        """
        ids = list(series_ids) or None
        with self._client() as client:
            new_rows = client.new_observations(
                existing, ids, include_dimensions=dimensions
            )
        return new_rows.to_csv(index=False)


def main(argv: list[str] | None = None) -> Any:
    """Entry point for the ``bpstat`` console script.

    Args:
        argv: Optional argument list; defaults to ``sys.argv`` when ``None``.
            Passing a list lets tests drive the CLI without touching argv.

    Returns:
        Whatever the invoked subcommand returns (also printed by Fire).

    Raises:
        SystemExit: With code 1 after printing a concise message for an expected
            error (API failure, unknown series, invalid arguments).
    """
    import fire  # Imported lazily so importing the library does not load Fire.

    try:
        return fire.Fire(BPStatCLI, command=argv, name="bpstat")
    except (BPStatError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)  # ruff: ignore[print] - CLI error output
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
