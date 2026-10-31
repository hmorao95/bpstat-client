"""Command-line interface for the :mod:`bpstat` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`BPStatCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. ``--lang``, ``--cache-dir``, ``--log-level`` and ``--log-file``
are constructor flags shared by every subcommand.

Examples:
    List domains::

        bpstat domains

    Show metadata for several series::

        bpstat series 88877 88878

    Stream observations to stdout, or write them to CSV / Excel::

        bpstat observations 88877 --start 2000 --wide
        bpstat to-csv vat.csv 88877 88878
        bpstat to-excel vat.xlsx 88877
        bpstat to-parquet vat.parquet 88877 --tidy

    The tidy shape shared with the other wrappers::

        bpstat observations 88877 --tidy

    Keep a CSV up to date incrementally::

        bpstat update-csv tax.csv 88877 88878

    Show progress on stderr, and keep a full debug log::

        bpstat to-csv vat.csv 88877 --log-level info --log-file bpstat.log
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from bpstat.client import BPStatClient
from bpstat.exceptions import BPStatError

# The package logger (the client logs to it); the CLI attaches its handlers here.
_log = logging.getLogger("bpstat")

# Levels accepted by the ``--log-level`` flag.
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_bpstat_cli_handler"


class _PlainFormatter(logging.Formatter):
    """
    A file formatter that always renders tracebacks without color.

    ``logging`` caches a record's formatted traceback in ``exc_text`` for the
    next handler. The colored console formatter (on Python 3.13+) renders it
    with ANSI color codes, which would then leak into the log file; this
    formatter ignores the cache and formats the traceback itself.
    """

    def format(self, record: logging.LogRecord) -> str:
        """
        Format a record, re-rendering any traceback as plain text.

        Args:
            record (logging.LogRecord): The record to format.

        Returns:
            str: The formatted line(s).
        """
        cached, record.exc_text = record.exc_text, None
        try:
            return super().format(record)
        finally:
            record.exc_text = cached


def _configure_logging(level: str = "WARNING", log_file: str | None = None) -> None:
    """Attach the CLI's console (and optional file) handlers to the package logger.

    Only the command line calls this; the library itself never configures
    logging. The console handler writes colored records to stderr, so stdout
    keeps only the command's output and can still be piped. The file handler,
    when requested, appends every record down to DEBUG with full timestamps,
    whatever the console level. Calling it again replaces the handlers it added
    earlier rather than stacking duplicates.

    Args:
        level: Console threshold, one of ``DEBUG``, ``INFO``, ``WARNING`` or
            ``ERROR`` (case-insensitive).
        log_file: Path of a log file to append to, or ``None`` for console
            logging only.

    Raises:
        ValueError: If ``level`` is not one of the accepted names.
    """
    # Imported lazily, like fire: only the CLI needs colored output.
    import colorlog

    name = str(level).upper()
    if name not in _LOG_LEVELS:
        msg = f"log_level must be one of {', '.join(_LOG_LEVELS)}, got {level!r}."
        raise ValueError(msg)
    console_level = getattr(logging, name)

    # Drop the handlers a previous call installed, keep anything else.
    for handler in list(_log.handlers):
        if getattr(handler, _CLI_HANDLER_FLAG, False):
            _log.removeHandler(handler)
            handler.close()

    console = colorlog.StreamHandler(sys.stderr)
    console.setLevel(console_level)
    console.setFormatter(
        colorlog.ColoredFormatter(
            "%(log_color)s%(asctime)s - %(levelname)s%(reset)s %(message)s",
            datefmt="%H:%M:%S",
            log_colors={
                "DEBUG": "cyan",
                "INFO": "green",
                "WARNING": "yellow",
                "ERROR": "red",
                "CRITICAL": "red,bg_white",
            },
        )
    )
    handlers: list[logging.Handler] = [console]

    if log_file:
        file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(
            _PlainFormatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
        )
        handlers.append(file_handler)

    for handler in handlers:
        setattr(handler, _CLI_HANDLER_FLAG, True)
        _log.addHandler(handler)
    # The logger must pass the most verbose level any handler wants.
    _log.setLevel(logging.DEBUG if log_file else console_level)


def _as_text(value: object) -> str | None:
    """Return a CLI date bound as text, leaving ``None`` alone.

    Python Fire converts number-like values, so ``--start 2025`` arrives as the
    int ``2025`` while ``--start 2025-01`` stays a string. The client parses the
    bounds with pandas, which reads a bare int as nanoseconds since 1970 (so
    ``--start 2025`` kept every row); passing the text on keeps a bare year
    meaning that year.

    Args:
        value: The raw value Fire parsed for a ``start``/``end`` flag.

    Returns:
        ``None`` if no value was given, otherwise ``str(value)``.
    """
    return None if value is None else str(value)


class BPStatCLI:
    """Query the Banco de Portugal BPstat API from the command line."""

    def __init__(
        self,
        lang: str = "EN",
        cache_dir: str | None = None,
        log_level: str = "WARNING",
        log_file: str | None = None,
    ) -> None:
        """Capture options shared by every subcommand and set up logging.

        Args:
            lang: Label language for all requests (``"EN"`` or ``"PT"``).
            cache_dir: Optional directory for an on-disk response cache.
            log_level: Console log threshold: ``DEBUG``, ``INFO``, ``WARNING``
                (default, quiet) or ``ERROR``. Log lines go to stderr, so command
                output on stdout stays clean.
            log_file: Append a full DEBUG log with timestamps to this file.
        """
        _configure_logging(log_level, str(log_file) if log_file else None)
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
        tidy: bool = False,
    ) -> str:
        """Fetch observations and return them as CSV text (printed to stdout).

        Args:
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.
            tidy: Use the tidy shape (``date``, ``series_id``, ``value``,
                ``unit``).

        Returns:
            The observations rendered as CSV text.
        """
        with self._client() as client:
            frame = client.get_observations(
                list(series_ids),
                start=_as_text(start),
                end=_as_text(end),
                include_dimensions=dimensions,
                wide=wide,
                tidy=tidy,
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
        tidy: bool = False,
    ) -> str:
        """Write observations to a CSV file (``bpstat to-csv PATH IDS...``).

        Args:
            output: Destination CSV path.
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.
            tidy: Use the tidy shape (``date``, ``series_id``, ``value``,
                ``unit``).

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_csv(
                output,
                list(series_ids),
                start=_as_text(start),
                end=_as_text(end),
                include_dimensions=dimensions,
                wide=wide,
                tidy=tidy,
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
        tidy: bool = False,
    ) -> str:
        """Write observations to an Excel workbook (``bpstat to-excel PATH IDS...``).

        Args:
            output: Destination ``.xlsx`` path.
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.
            tidy: Use the tidy shape (``date``, ``series_id``, ``value``,
                ``unit``).

        Returns:
            A status line with the number of rows written.
        """
        with self._client() as client:
            rows = client.to_excel(
                output,
                list(series_ids),
                start=_as_text(start),
                end=_as_text(end),
                include_dimensions=dimensions,
                wide=wide,
                tidy=tidy,
            )
        return f"Wrote {rows} rows to {output}"

    def to_parquet(
        self,
        output: str,
        *series_ids: int,
        start: str | None = None,
        end: str | None = None,
        dimensions: bool = False,
        wide: bool = False,
        tidy: bool = False,
    ) -> str:
        """Write observations to a Parquet file (``bpstat to-parquet PATH IDS...``).

        Args:
            output: Destination ``.parquet`` path.
            *series_ids: BPstat series ids.
            start: Optional inclusive lower date bound.
            end: Optional inclusive upper date bound (partial periods expand).
            dimensions: Add one column per non-time dimension.
            wide: Pivot to one column per series id.
            tidy: Use the tidy shape (``date``, ``series_id``, ``value``,
                ``unit``).

        Returns:
            A status line naming the file written.
        """
        with self._client() as client:
            path = client.to_parquet(
                output,
                list(series_ids),
                start=_as_text(start),
                end=_as_text(end),
                include_dimensions=dimensions,
                wide=wide,
                tidy=tidy,
            )
        return f"Wrote {path}"

    def update_csv(
        self,
        path: str,
        *series_ids: int,
        dimensions: bool = False,
        tidy: bool = False,
    ) -> str:
        """Incrementally update a long-format CSV in place.

        Args:
            path: The CSV to create or extend.
            *series_ids: Series to refresh; defaults to those already in the file.
            dimensions: Add one column per non-time dimension.
            tidy: Keep the file in the tidy shape (use the same shape each run).

        Returns:
            A status line with the number of observations added.
        """
        ids = list(series_ids) or None
        with self._client() as client:
            new_rows = client.update_csv(
                path, ids, include_dimensions=dimensions, tidy=tidy
            )
        return f"Added {len(new_rows)} observations to {path}"

    def new_observations(
        self,
        existing: str,
        *series_ids: int,
        dimensions: bool = False,
        tidy: bool = False,
    ) -> str:
        """Print (as CSV) only the observations newer than those in a CSV.

        Args:
            existing: A CSV previously written by this library.
            *series_ids: Series to check; defaults to those already in the file.
            dimensions: Add one column per non-time dimension.
            tidy: ``existing`` is in the tidy shape.

        Returns:
            The missing observations rendered as CSV text.
        """
        ids = list(series_ids) or None
        with self._client() as client:
            new_rows = client.new_observations(
                existing, ids, include_dimensions=dimensions, tidy=tidy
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
        # The traceback still goes to the log (shown with --log-level DEBUG and
        # always written to --log-file).
        _log.debug("Command failed", exc_info=True)
        print(f"Error: {exc}", file=sys.stderr)  # ruff: ignore[print] - CLI error output
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
