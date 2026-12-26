"""
This module provides the command-line interface for the :mod:`bpstat` package, powered by python-fire.

`Fire <https://github.com/google/python-fire>`_ turns the :class:`BPStatCLI`
class into a CLI: each public method becomes a subcommand and its parameters
become flags. ``--lang``, ``--log-level``, ``--log-file`` and
``--requests-per-second`` are constructor flags shared by every subcommand.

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

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING, Any  # For the type-checking guard and loose types

import requests  # For catching request errors as expected failures
from wrapkit.cli import (
    as_text,  # For text arguments
    run,  # For the shared Fire runner
    set_parse_fns,  # For keeping date bounds as typed
)
from wrapkit.log import (
    LOG_LEVELS,  # For the accepted log levels
    PlainFormatter,  # For the plain log formatter, re-exported
    configure_logging,  # For the CLI's logging set-up
    package_logger,  # For the package logger
)

from bpstat.client import (
    DEFAULT_LOOKBACK_DAYS,  # For the default look-back
    BPStatClient,  # For the client the commands build
)
from bpstat.exceptions import BPStatError  # For the package's errors

if TYPE_CHECKING:
    import pandas as pd  # For annotating the frames to print

# The package logger (the client logs to it); the CLI attaches its handlers here.
_log = package_logger("bpstat")

# Levels accepted by the ``--log-level`` flag.
_LOG_LEVELS = LOG_LEVELS

# Marks the handlers the CLI installs, so reconfiguring replaces them instead of
# stacking duplicates.
_CLI_HANDLER_FLAG = "_bpstat_cli_handler"

# Boolean subcommand flags, pinned to ``True`` so a bare flag works in any
# position (``bpstat observations --tidy 88877``).
_BOOL_FLAGS = ("dimensions", "wide", "tidy")

# The log-file formatter: always renders tracebacks without color.
_PlainFormatter = PlainFormatter


def _configure_logging(level: str = "WARNING", log_file: str | None = None) -> None:
    """
    This function attaches the CLI's console (and optional file) handlers to the package logger.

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
    # Validated here, not only in wrapkit: Fire may hand over a non-string
    # (``--log-level 10``), which this message reports as given.
    name = str(level).upper()
    if name not in _LOG_LEVELS:
        msg = f"log_level must be one of {', '.join(_LOG_LEVELS)}, got {level!r}."
        raise ValueError(msg)
    configure_logging(_log, name, log_file, flag=_CLI_HANDLER_FLAG)


# Return a CLI date bound as text, leaving ``None`` alone. ``main`` tells Fire to
# keep ``--start`` and ``--end`` as typed; a value from elsewhere, such as the
# int ``2025``, becomes text here: pandas would read a bare int as nanoseconds
# since 1970 (keeping every row).
_as_text = as_text


def _csv_text(frame: pd.DataFrame) -> str:
    """
    This function renders a frame as the CSV text that Fire prints.

    Printing turns a line feed into the system's line end and Fire adds the
    last one: pandas' own would leave blank lines in redirected output on
    Windows.

    Args:
        frame: The observations.

    Returns:
        The CSV text, without a line end after the last row.
    """
    return frame.to_csv(index=False, lineterminator="\n").removesuffix("\n")


def _ids(series_ids: tuple[Any, ...]) -> list[int]:
    """
    This function flattens the positional series ids Fire hands over into a list of ints.

    Fire reads ``bpstat series 1,2`` (or ``[1,2]``) as one tuple (list)
    argument rather than two ids, so nested tuples and lists are unpacked.

    Args:
        series_ids: The positional ids, each an id or a tuple/list of ids.

    Returns:
        The ids, in order, as ints.

    Raises:
        ValueError: If an id is not a whole number.
    """
    flat: list[Any] = []
    for sid in series_ids:
        if isinstance(sid, (tuple, list)):
            flat.extend(sid)
        else:
            flat.append(sid)
    ids: list[int] = []
    for sid in flat:
        # Digits only: int() would truncate a float, and bool is an int.
        if isinstance(sid, bool) or not str(sid).strip().isdigit():
            msg = f"series ids must be whole numbers, got {sid!r}."
            raise ValueError(msg)
        ids.append(int(str(sid)))
    return ids


def _lookback_days(value: Any) -> int:
    """
    This function validates the ``--lookback-days`` flag as a whole number of days.

    Args:
        value: What Fire parsed (an int, or text it could not read as one).

    Returns:
        The number of days.

    Raises:
        ValueError: If ``value`` is not a whole number.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    msg = f"--lookback-days must be a whole number of days, got {value!r}."
    raise ValueError(msg)


class BPStatCLI:
    """This class queries the Banco de Portugal BPstat API from the command line."""

    def __init__(
        self,
        lang: str = "EN",
        log_level: str = "WARNING",
        log_file: str | None = None,
        requests_per_second: float | None = None,
    ) -> None:
        """
        This method captures options shared by every subcommand and sets up logging.

        Args:
            lang: Label language for all requests (``"EN"`` or ``"PT"``).
            log_level: Console log threshold: ``DEBUG``, ``INFO``, ``WARNING``
                (default, quiet) or ``ERROR``. Log lines go to stderr, so command
                output on stdout stays clean.
            log_file: Append a full DEBUG log with timestamps to this file.
            requests_per_second: Request rate; default one per second, the
                most allowed. A slower rate is fine; a faster one is an error.
        """
        _configure_logging(log_level, str(log_file) if log_file else None)
        # Stored privately so Fire does not expose them as their own subcommands.
        self._lang = lang
        self._requests_per_second = requests_per_second

    def _client(self) -> BPStatClient:
        """
        This method builds a client configured with the shared options.

        Returns:
            A new :class:`BPStatClient` using the CLI's ``--lang``
            and ``--requests-per-second`` values.
        """
        return BPStatClient(
            lang=self._lang,
            requests_per_second=self._requests_per_second,
        )

    def domains(self) -> dict[int, str]:
        """
        This method lists statistical domains as ``{id: label}``.

        Returns:
            A mapping of domain id to domain label.
        """
        with self._client() as client:
            return {domain.id: domain.label for domain in client.get_domains()}

    def series(self, *series_ids: int) -> dict[int, str]:
        """
        This method shows metadata for one or more series ids.

        Args:
            *series_ids: BPstat series ids.

        Returns:
            A mapping of series id to ``"label - description"``.
        """
        with self._client() as client:
            return {
                s.id: f"{s.label} - {s.description}"
                for s in client.get_series(_ids(series_ids))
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
        """
        This method fetches observations and returns them as CSV text (printed to stdout).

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
                _ids(series_ids),
                start=_as_text(start),
                end=_as_text(end),
                include_dimensions=dimensions,
                wide=wide,
                tidy=tidy,
            )
        return _csv_text(frame)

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
        """
        This method writes observations to a CSV file (``bpstat to-csv PATH IDS...``).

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
                _ids(series_ids),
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
        """
        This method writes observations to an Excel workbook (``bpstat to-excel PATH IDS...``).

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
                _ids(series_ids),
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
        """
        This method writes observations to a Parquet file (``bpstat to-parquet PATH IDS...``).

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
                _ids(series_ids),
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
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ) -> str:
        """
        This method incrementally updates a long-format CSV in place.

        Args:
            path: The CSV to create or extend.
            *series_ids: Series to refresh; defaults to those already in the file.
            dimensions: Add one column per non-time dimension.
            tidy: Keep the file in the tidy shape (use the same shape each run).
            lookback_days: Days before each series' last stored date that are
                re-checked for revisions.

        Returns:
            A status line with the number of observations added or revised.
        """
        ids = _ids(series_ids) or None
        days = _lookback_days(lookback_days)
        with self._client() as client:
            changed = client.update_csv(
                path,
                ids,
                include_dimensions=dimensions,
                tidy=tidy,
                lookback_days=days,
            )
        return f"Added or revised {len(changed)} observations in {path}"

    def new_observations(
        self,
        existing: str,
        *series_ids: int,
        dimensions: bool = False,
        tidy: bool = False,
    ) -> str:
        """
        This method prints (as CSV) only the observations newer than those in a CSV.

        Args:
            existing: A CSV previously written by this library.
            *series_ids: Series to check; defaults to those already in the file.
            dimensions: Add one column per non-time dimension.
            tidy: ``existing`` is in the tidy shape.

        Returns:
            The missing observations rendered as CSV text.
        """
        ids = _ids(series_ids) or None
        with self._client() as client:
            new_rows = client.new_observations(
                existing, ids, include_dimensions=dimensions, tidy=tidy
            )
        return _csv_text(new_rows)


def main(argv: list[str] | None = None) -> Any:
    """
    This function runs the CLI and returns the subcommand's value.

    The ``bpstat`` console script calls :func:`cli` instead, which drops this
    return value so a successful command exits 0.

    Errors end the run with :class:`SystemExit` code 1, raised by
    :func:`wrapkit.cli.run`. An expected error (API failure, network failure,
    unknown series, invalid arguments, an output path that cannot be written)
    prints a concise ``Error: ...`` line; any other error prints its traceback.
    Both are masked by the :class:`~wrapkit.log.RedactFilter` instances on the
    ``bpstat`` logger, and the traceback also goes to the log at DEBUG (shown
    with ``--log-level DEBUG`` and always written to ``--log-file``).

    Args:
        argv: Optional argument list; defaults to ``sys.argv`` when ``None``.
            Passing a list lets tests drive the CLI without touching argv.

    Returns:
        Whatever the invoked subcommand returns (also printed by Fire).
    """
    # Fire would read a month such as 2026.10 as the number 2026.1, January.
    # Set here, not on import, as it loads fire.
    set_parse_fns(BPStatCLI, {"start": str, "end": str})
    return run(
        BPStatCLI,
        name="bpstat",
        logger=_log,
        expected=(BPStatError, ValueError, requests.RequestException, OSError),
        argv=argv,
        bool_flags=_BOOL_FLAGS,
    )


def cli() -> None:
    """
    This function is the entry point for the ``bpstat`` console script.

    The generated console script calls ``sys.exit(cli())``. Passing
    :func:`main`'s return value there would make Python print it to stderr a
    second time and exit with status 1 on every successful command, so this
    wrapper returns ``None``. Errors still exit 1 (``main`` raises
    :class:`SystemExit`).
    """
    main()
