"""
This module provides the HTTP client for the Banco de Portugal BPstat data API.

The public entry point is :class:`BPStatClient`. It wraps the REST endpoints
under ``https://bpstat.bportugal.pt/data/v1`` and returns typed models or tidy
:class:`pandas.DataFrame` objects.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import os  # For telling Windows apart when a folder is made
import secrets  # For a folder name that is not in use
import shutil  # For the mode of a replaced file and removing that folder
import unicodedata  # For stripping accents from labels
from pathlib import Path  # For the paths of written files
from typing import (
    TYPE_CHECKING,  # For the type-checking guard
    Any,  # For loose JSON types
    Literal,  # For the as_polars overloads
    cast,  # For typing decoded JSON
    overload,  # For typing pandas and polars results apart
    override,  # For marking overridden base-client methods
)
from urllib.parse import (
    urlencode,  # For logging the query as it is sent
    urlsplit,  # For keying the throttle by host
)

import pandas as pd  # For the observation frames
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.frames import (
    as_polars,  # For converting results to polars
    empty_tidy,  # For an empty tidy frame
    period_end,  # For reading an end bound
    period_start,  # For reading a start bound
    tidy_frame,  # For the shared tidy shape
)
from wrapkit.http import (
    RateLimit,  # For BPstat's rate limit
    RetryPolicy,  # For the default retry policy
)
from wrapkit.incremental import (
    SchemaChangeError,  # For explaining a stored file with other columns
    key_strings,  # For comparing stored and fetched labels as text
    update_frame,  # For updating a stored CSV in place
)
from wrapkit.io import write_frame  # For writing CSV files
from wrapkit.log import package_logger  # For the package logger

from bpstat.exceptions import (
    BPStatError,  # For the package's base error
    BPStatHTTPError,  # For HTTP error answers
    SeriesNotFoundError,  # For unknown series ids
)
from bpstat.jsonstat import jsonstat_to_dataframe  # For parsing JSON-stat cubes
from bpstat.models import Dataset, Domain, Series  # For the models the listings return

if TYPE_CHECKING:
    from collections.abc import Iterable  # For annotating iterables of ids

    import polars as pl  # For annotating polars results
    import requests  # For annotating the session and responses

DEFAULT_BASE_URL = "https://bpstat.bportugal.pt/data/v1"
DEFAULT_TIMEOUT = 30.0
# update_csv re-checks this many days before each series' last stored date for
# revisions: two years, enough for revised monthly and quarterly releases.
DEFAULT_LOOKBACK_DAYS = 730

# Most series ids the API takes in one ``series_ids`` parameter; a longer list
# is answered with HTTP 400 ("no more than 100 elements").
_MAX_IDS_PER_REQUEST = 100

# Most series whose observations come in one answer; the others would be on
# further pages, which overlap by one series.
_MAX_SERIES_PER_CUBE = 10

# Rows of an Excel sheet, header included.
_EXCEL_ROWS = 1_048_576

# BPstat publishes no request limit. Its API guide only asks users to avoid
# unnecessary requests ("Evitar pedidos desnecessários"), and a web application
# firewall sits in front of the API, so the client keeps to one request per
# second. Every client of the same host shares this budget in the process.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    source=(
        "no published limit; client default (the API guide asks to avoid "
        "unnecessary requests: https://bpstat.bportugal.pt/api/media/files/"
        "scripts/menu/api.html, read 2026-12-05)"
    ),
)

# Retries for transient failures (429, 5xx, dropped connections). A numeric
# Retry-After is honoured in full up to two minutes; every attempt waits on
# the throttle.
RETRY_POLICY = RetryPolicy()

# The package logger. As a library it only emits records; its NullHandler keeps
# them silent until an application (or the CLI, see ``bpstat.cli``)
# attaches a handler, e.g. ``logging.getLogger("bpstat").setLevel("DEBUG")``.
# The API is public and keyless, so there is nothing to redact.
_log = package_logger("bpstat")


class BPStatClient(BaseClient):
    """
    This class is a thin, typed wrapper over the BPstat REST API.

    Example:
        >>> client = BPStatClient()
        >>> df = client.get_observations(88877)
        >>> df.columns.tolist()
        ['reference_date', 'value']

    The client can be used as a context manager to ensure the underlying HTTP
    session is closed::

        with BPStatClient() as client:
            frame = client.get_observations([88877, 88878])
    """

    distribution = "bpstat-client"
    project_url = "https://github.com/hmorao95/bpstat-client"
    default_base_url = DEFAULT_BASE_URL
    default_timeout = DEFAULT_TIMEOUT
    rate_limit = RATE_LIMIT
    retry_policy = RETRY_POLICY
    logger = _log
    error_class = BPStatError
    # Answers are decoded as requests decides (JSON by its own detection).
    response_encoding = None
    # A caller's session keeps its own User-Agent; the client's is sent only
    # instead of requests' stock one.
    force_user_agent = False

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        lang: str = "EN",
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        requests_per_second: float | None = None,
    ) -> None:
        """
        This method configures the client.

        Args:
            base_url: Root URL of the BPstat data API.
            lang: Language code for labels (``"EN"`` or ``"PT"``).
            timeout: Per-request timeout in seconds.
            session: An existing :class:`requests.Session` to reuse. When
                omitted, the client creates and owns one.
            requests_per_second: Request rate. ``None`` (default) or ``0``
                means :data:`RATE_LIMIT`, one request per second; a slower rate
                is allowed. Every client of the same host shares one budget.

        Raises:
            RateLimitError: If ``requests_per_second`` is faster than
                :data:`RATE_LIMIT` (``wrapkit.http.RateLimitError``).
        """  # ruff: ignore[extraneous-docstring-exception] - RateLimitError propagates from wrapkit Throttle
        self.lang = lang
        # BaseClient owns the session (closed by close() and ``with`` when it
        # created it), the User-Agent, the timeout, the retries and the
        # throttle: one per host, shared by every client in the process,
        # gating every network request (retries included). It is given no
        # cache folder: every call goes to the API.
        super().__init__(
            # Strip a trailing slash so path joins never produce a double slash.
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            session=session,
            requests_per_second=requests_per_second,
        )

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method shows the language and the timeout in ``repr``.

        Returns:
            ``lang``, then BaseClient's fields (``timeout``).
        """
        return {"lang": self.lang, **super()._repr_fields()}

    @override
    def _throttle_key(self) -> str | None:
        """
        This method shares the request budget by the base URL's host and port.

        Returns:
            The base URL's network location, or the base URL itself when it
            has none.
        """
        return urlsplit(self.base_url).netloc or self.base_url

    # -- low-level ---------------------------------------------------------

    @override
    def _announce(
        self,
        method: str,
        label: str,
        pairs: list[tuple[str, Any]],
        body: object = None,
    ) -> None:
        """
        This method logs a request at DEBUG with its query URL-encoded, as it is sent.

        Args:
            method: The HTTP method.
            label: The path, as the caller gave it.
            pairs: The query parameters, ``lang`` first (the API is keyless).
            body: Always ``None``: every request is a GET.
        """
        del body
        self.logger.debug("%s %s %s", method, label, urlencode(pairs))

    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method turns an error status into the package's exception.

        Args:
            resp: The answer.
            label: The path.

        Raises:
            BPStatHTTPError: If the response status is not a success code.
        """
        del label
        if not resp.ok:
            # Keep a short slice of the body (full HTML error pages would be
            # noise).
            raise BPStatHTTPError(resp.status_code, resp.url, resp.text[:200])

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """
        This method performs a GET request and returns the decoded JSON body.

        Args:
            path: Path relative to :attr:`base_url` (leading slash optional).
            params: Extra query parameters; ``lang`` is added automatically.

        Returns:
            The decoded JSON payload.

        Raises:
            BPStatHTTPError: If the response status is not a success code.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _check
        # `lang` is sent on every request; caller params can override/extend it.
        query = {"lang": self.lang, **(params or {})}
        # Every call goes to the API; no answer is stored on disk.
        return self._send("GET", path, params=query, label=path).json()

    # -- discovery ---------------------------------------------------------

    def get_domains(self) -> list[Domain]:
        """
        This method lists all statistical domains.

        Returns:
            Every domain exposed by BPstat.
        """
        payload = self._get("/domains/")
        return [Domain.from_dict(item) for item in payload]

    def get_datasets(self, domain_id: int) -> list[Dataset]:
        """
        This method lists the datasets belonging to a domain.

        Args:
            domain_id: The domain whose datasets to list.

        Returns:
            The datasets within ``domain_id``. BPstat lists ten at a time, so
            a domain with more takes one request per ten.

        Raises:
            BPStatError: If a further page only repeats earlier datasets.
        """
        found: dict[str, Dataset] = {}
        page = 1
        params: dict[str, Any] = {}
        while True:
            payload = self._get(f"/domains/{domain_id}/datasets/", params)
            # The answer is a JSON-stat collection: the datasets are its links.
            items = payload.get("link", {}).get("item", [])
            if page > 1 and not items:
                # A full page may announce another one that turns out empty.
                return list(found.values())
            before = len(found)
            found.update(
                (d.id, d) for d in (Dataset.from_dict(i, domain_id) for i in items)
            )
            if page > 1 and len(found) == before:
                # Without this check, a service that ignored the page number
                # would be asked for ever.
                msg = f"BPstat gave no further dataset on page {page} of domain {domain_id}."
                raise BPStatError(msg)
            if not _next_page(payload):
                return list(found.values())
            page += 1
            params = {"page": page}

    # -- series metadata ---------------------------------------------------

    def get_series(self, series_ids: int | Iterable[int]) -> list[Series]:
        """
        This method fetches metadata for one or more series.

        More than 100 ids are requested in chunks of 100 (the API rejects
        longer lists) and the results are combined.

        Args:
            series_ids: A single id or an iterable of ids.

        Returns:
            One :class:`Series` per id that BPstat knows about, preserving the
            requested order; an id given twice comes once. Unknown ids are
            silently skipped by the API, so pair the result by
            :attr:`Series.id <bpstat.Series.id>`, not by position.
        """
        ids = _normalise_ids(series_ids)
        found: dict[int, Series] = {}
        # The API takes a single comma-separated `series_ids` query parameter,
        # of at most _MAX_IDS_PER_REQUEST ids.
        for start in range(0, len(ids), _MAX_IDS_PER_REQUEST):
            chunk = ids[start : start + _MAX_IDS_PER_REQUEST]
            payload = self._get("/series/", {"series_ids": ",".join(map(str, chunk))})
            found.update((s.id, s) for s in map(Series.from_dict, payload))
        # The API answers in ascending order of id, whatever order was asked.
        return [found[sid] for sid in ids if sid in found]

    def get_series_one(self, series_id: int) -> Series:
        """
        This method fetches metadata for exactly one series.

        Args:
            series_id: The series id to resolve.

        Returns:
            The series metadata.

        Raises:
            SeriesNotFoundError: If BPstat returns no metadata for the id.
        """
        results = self.get_series(series_id)
        for series in results:
            if series.id == series_id:
                return series
        raise SeriesNotFoundError(series_id)

    # -- observations ------------------------------------------------------

    def get_dataset_jsonstat(
        self,
        domain_id: int,
        dataset_id: str,
        series_ids: int | Iterable[int],
    ) -> dict[str, Any]:
        """
        This method fetches the raw JSON-stat payload for series within a dataset.

        Args:
            domain_id: The domain that owns the dataset.
            dataset_id: The dataset identifier.
            series_ids: The series to include in the response, ten at most:
                BPstat gives no more in one answer.

        Returns:
            The decoded JSON-stat 2.0 object.

        Raises:
            ValueError: If more than ten series are asked for.
            BPStatError: If BPstat answers with a part of the series only.

        Note:
            When several series from the same dataset are requested together,
            they are distinguished only by a non-time dimension in the returned
            cube. Parsing that cube with ``include_dimensions=False`` collapses
            the series into duplicated dates. Prefer :meth:`get_observations`
            (one request per series) unless you handle the dimensions yourself.
        """
        ids = _normalise_ids(series_ids)
        if len(ids) > _MAX_SERIES_PER_CUBE:
            msg = (
                f"BPstat gives at most {_MAX_SERIES_PER_CUBE} series in one answer, "
                f"got {len(ids)}: ask for them in groups, or use get_observations, "
                "which takes any number."
            )
            raise ValueError(msg)
        payload = self._get(
            f"/domains/{domain_id}/datasets/{dataset_id}/",
            {"series_ids": ",".join(map(str, ids))},
        )
        # The answer names the series it holds. A single one has no others to miss.
        held = {s["id"] for s in (payload.get("extension") or {}).get("series", [])}
        if len(ids) > 1 and _next_page(payload) and not held.issuperset(ids):
            msg = (
                f"BPstat answered with part of the series only (dataset {dataset_id}, "
                f"{len(ids)} series asked for): ask for fewer at a time."
            )
            raise BPStatError(msg)
        return cast("dict[str, Any]", payload)

    @overload
    def get_observations(
        self,
        series_ids: int | Iterable[int],
        *,
        start: str | None = ...,
        end: str | None = ...,
        include_dimensions: bool = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def get_observations(
        self,
        series_ids: int | Iterable[int],
        *,
        start: str | None = ...,
        end: str | None = ...,
        include_dimensions: bool = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def get_observations(  # ruff: ignore[too-many-parameters] - keyword-only output options
        self,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches observations for one or more series as a tidy DataFrame.

        Metadata is resolved first to locate each series' domain and dataset,
        then observations are fetched (one request per series) and concatenated.

        Args:
            series_ids: A single id or an iterable of ids.
            start: Keep only observations on or after this date: a year
                (``"2000"``), a quarter (``"2000-Q1"``), a month
                (``"2000-01"``, ``"200001"`` or ``"2000-M01"``) or a date.
                ``None`` means no lower bound; a value that cannot be read
                raises ``ValueError``.
            end: Keep only observations up to the end of this year, quarter,
                month or day, written like ``start``. ``None`` means no upper
                bound.
            include_dimensions: Forwarded to
                :func:`bpstat.jsonstat.jsonstat_to_dataframe`; adds one column
                per non-time dimension. Mutually exclusive with ``wide``.
            wide: When ``True``, pivot to one column per ``series_id`` indexed by
                ``reference_date`` (reset to a column). When ``False`` (default),
                return long format.
            tidy: When ``True``, return the long shape shared by the author's
                other API wrappers: ``date`` (the period *start*, derived from
                BPstat's period-end ``reference_date`` and the series'
                ``Periodicity`` dimension), ``series_id`` (string), ``value``
                (``float64``) and ``unit`` (the series' ``Unit of measure``
                dimension, ``<NA>`` when absent), sorted by ``series_id`` then
                ``date``. Cannot be combined with ``wide`` or
                ``include_dimensions``.
            as_polars: When ``True``, return a :class:`polars.DataFrame`
                (requires the ``polars`` extra); works with ``tidy`` too.

        Returns:
            A long-format DataFrame with columns ``series_id``,
            ``series_label``, ``reference_date`` and ``value`` (plus dimension
            columns when requested), a wide frame when ``wide=True``, or the
            tidy shape when ``tidy=True``.

        Raises:
            SeriesNotFoundError: If a requested id has no metadata.
            ValueError: If ``wide`` and ``include_dimensions`` are both set, or
                ``tidy`` is combined with either; if ``start`` lies after
                ``end``, before any request.
        """
        if wide and include_dimensions:
            msg = "wide=True and include_dimensions=True are mutually exclusive"
            raise ValueError(msg)
        if tidy and (wide or include_dimensions):
            msg = "tidy=True cannot be combined with wide or include_dimensions"
            raise ValueError(msg)

        ids = _normalise_ids(series_ids)
        # Read before any request, so that a mistake in them costs none.
        lower, upper = _date_bounds(start, end)
        # Resolve all metadata in one request, then index by id for O(1) lookup
        # while iterating `ids` in the caller's requested order.
        metadata = {s.id: s for s in self.get_series(ids)}

        frames: list[pd.DataFrame] = []
        # Per-series unit and periodicity labels, read from the cube (tidy only).
        units: dict[int, str | None] = {}
        periodicities: dict[int, str | None] = {}
        for series_id in ids:
            series = metadata.get(series_id)
            if series is None:
                # The API silently drops unknown ids; surface that explicitly.
                raise SeriesNotFoundError(series_id)
            domain_id = series.primary_domain_id
            if domain_id is None:
                # No domain means no observations endpoint to hit; skip it.
                continue
            # One request per series: a single-series cube collapses every
            # non-time dimension to size 1, so values map cleanly to this id
            # (requesting several at once would interleave them ambiguously).
            payload = self.get_dataset_jsonstat(domain_id, series.dataset_id, series_id)
            frame = jsonstat_to_dataframe(
                payload, include_dimensions=include_dimensions
            )
            _log.debug("Series %d: %d observations", series_id, len(frame))
            units[series.id] = _cube_attribute(payload, _UNIT_LABELS)
            periodicities[series.id] = _cube_attribute(payload, _PERIODICITY_LABELS)
            if frame.empty:
                continue
            # Prepend identity columns so the concatenated frame is self-describing.
            frame.insert(0, "series_label", series.label)
            frame.insert(0, "series_id", series.id)
            frames.append(frame)

        if not frames:
            _log.info("Fetched 0 observations for %d series", len(ids))
            # Return an empty but correctly-typed frame rather than a bare one.
            result = pd.DataFrame(
                columns=["series_id", "series_label", "reference_date", "value"]
            )
        else:
            result = pd.concat(frames, ignore_index=True)
            result = _filter_dates(result, lower, upper)
            _log.info("Fetched %d observations for %d series", len(result), len(ids))
        if tidy:
            result = _to_tidy(result, units, periodicities)
        elif wide:
            result = _to_wide(result)
        return _as_polars(result) if as_polars else result

    def to_csv(  # ruff: ignore[too-many-parameters] - keyword-only output options
        self,
        path: str | Path,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
        tidy: bool = False,
    ) -> int:
        """
        This method fetches observations and writes them to a CSV file.

        Args:
            path: Destination CSV path.
            series_ids: A single id or an iterable of ids.
            start: Lower date bound (see :meth:`get_observations`).
            end: Upper date bound (see :meth:`get_observations`).
            include_dimensions: Keep non-time dimension columns.
            wide: Write wide format (one column per series).
            tidy: Write the tidy shape (see :meth:`get_observations`).

        Returns:
            The number of rows written.
        """
        frame = self.get_observations(
            series_ids,
            start=start,
            end=end,
            include_dimensions=include_dimensions,
            wide=wide,
            tidy=tidy,
        )
        write_frame(frame, path, "csv")
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_excel(  # ruff: ignore[too-many-parameters] - keyword-only output options
        self,
        path: str | Path,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
        tidy: bool = False,
    ) -> int:
        """
        This method fetches observations and writes them to an Excel workbook.

        Requires the ``openpyxl`` engine (installed as a dependency).

        Args:
            path: Destination ``.xlsx`` path.
            series_ids: A single id or an iterable of ids.
            start: Lower date bound (see :meth:`get_observations`).
            end: Upper date bound (see :meth:`get_observations`).
            include_dimensions: Keep non-time dimension columns.
            wide: Write wide format (one column per series).
            tidy: Write the tidy shape (see :meth:`get_observations`).

        Returns:
            The number of rows written. More than a sheet holds (1,048,575
            below the header) raises ``ValueError``.
        """
        frame = self.get_observations(
            series_ids,
            start=start,
            end=end,
            include_dimensions=include_dimensions,
            wide=wide,
            tidy=tidy,
        )
        _write_excel(frame, path)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_parquet(  # ruff: ignore[too-many-parameters] - keyword-only output options
        self,
        path: str | Path,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
        tidy: bool = False,
    ) -> Path:
        """
        This method fetches observations and writes them to a Parquet file.

        Uses the ``pyarrow`` engine (installed as a dependency).

        Args:
            path: Destination ``.parquet`` path.
            series_ids: A single id or an iterable of ids.
            start: Lower date bound (see :meth:`get_observations`).
            end: Upper date bound (see :meth:`get_observations`).
            include_dimensions: Keep non-time dimension columns.
            wide: Write wide format (one column per series).
            tidy: Write the tidy shape (see :meth:`get_observations`).

        Returns:
            The path that was written.
        """
        frame = self.get_observations(
            series_ids,
            start=start,
            end=end,
            include_dimensions=include_dimensions,
            wide=wide,
            tidy=tidy,
        )
        if wide:
            # Parquet column names must be strings; wide columns are series ids.
            frame.columns = [str(c) for c in frame.columns]
        parquet_path = write_frame(frame, path, "parquet")
        _log.info("Wrote %d rows to %s", len(frame), parquet_path)
        return parquet_path

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path | None,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        This method returns only the observations newer than what ``existing`` holds.

        Give it what you already have and it returns just the missing rows
        (strictly newer dates; unlike :meth:`update_csv`, it does not look back
        for revised values). It is equivalent to :meth:`update_observations`
        with ``new_only=True``.

        Args:
            existing: A long DataFrame, a CSV path, or ``None`` for a first run.
            series_ids: Series to refresh; inferred from ``existing`` when
                ``None``.
            include_dimensions: Keep non-time dimension columns.
            tidy: ``existing`` and the result use the tidy shape (see
                :meth:`get_observations`).

        Returns:
            Only the new rows.
        """
        return self.update_observations(
            existing,
            series_ids,
            include_dimensions=include_dimensions,
            tidy=tidy,
            new_only=True,
        )

    def update_csv(
        self,
        path: str | Path,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
        tidy: bool = False,
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    ) -> pd.DataFrame:
        """
        This method incrementally updates a long-format CSV file in place.

        On the first run (file missing) the full history is written. Later runs
        read the file and, for each series, compare the fetched observations
        from ``lookback_days`` before its last stored date onwards (before
        today, when that date lies in the future) with what the file holds,
        since Banco de Portugal revises recent figures. The rows are upserted
        on series and date: new dates are appended and revised values
        overwrite the stored ones; older history is kept as stored. Series not
        yet in the file are added in full.

        A series whose label, unit or dimension labels differ from the stored
        ones is compared in full, with a warning in the log, so that all its
        rows get the new ones: the client's ``lang`` was changed, or Banco de
        Portugal renamed or converted the series. A changed unit (tidy shape)
        is a revision; a changed label alone is not, and is written with the
        next new or revised row. Series that are not refreshed keep their
        labels, and so do stored dates that BPstat no longer gives.

        The file is left untouched when nothing is new or revised. The update
        is wrapkit's ``update_frame``, which writes the file with the same
        bytes on every run. With ``include_dimensions`` a series may come from
        a dataset with other dimensions: its columns are added, empty in the
        other rows. A stored file made with other options
        (``include_dimensions`` switched on or off), or a stored series whose
        own dimensions have changed, raises
        ``wrapkit.incremental.SchemaChangeError``.

        Args:
            path: The CSV file to create or update.
            series_ids: Series to refresh; required on the first run, otherwise
                inferred from the file.
            include_dimensions: Keep non-time dimension columns.
            tidy: Keep the file in the tidy shape (see
                :meth:`get_observations`); use the same shape for a given file.
            lookback_days: Days before each series' last stored date that are
                re-checked for revisions (two years by default; ``0`` re-checks
                only the last stored date).

        Returns:
            The rows newly added or revised (empty when the file was already
            current).

        Raises:
            ValueError: If ``lookback_days`` is negative.
            SchemaChangeError: If the stored file has other columns.
        """
        if lookback_days < 0:
            msg = f"lookback_days must be zero or more, got {lookback_days!r}"
            raise ValueError(msg)
        csv_path = Path(path)
        existing: str | None = str(csv_path) if csv_path.exists() else None
        existing_df = _load_existing(existing, tidy=tidy)
        date_col = _date_column(tidy=tidy)
        fresh = self._fetch_after(
            existing_df,
            series_ids,
            include_dimensions=include_dimensions,
            tidy=tidy,
            lookback_days=lookback_days,
        )
        # A changed unit label is a revision too (only the tidy shape has one).
        # Long series ids are integers and sort as numbers; tidy ones are
        # strings and sort as text.
        try:
            result = update_frame(
                csv_path,
                fresh,
                ["series_id", date_col],
                value_cols=["value", "unit"] if tidy else ["value"],
                number_cols=["value"],
                date_cols=[date_col],
                numeric_cols=[] if tidy else ["series_id"],
                # Columns of other series' dimensions may come and go.
                allow_schema_change=include_dimensions
                and _same_dimensions(existing_df, fresh),
            )
        except SchemaChangeError as exc:
            msg = (
                f"{csv_path} has the columns {', '.join(existing_df.columns)}, but "
                f"this request gives {', '.join(fresh.columns)}. Use the "
                "include_dimensions option the file was made with, or another file."
            )
            raise SchemaChangeError(msg) from exc
        if result.created:
            _log.info("Created %s with %d rows", csv_path, result.rows)
        elif not result.written:
            _log.info("%s is already up to date", csv_path)
        else:
            _log.info(
                "Added or revised %d observations in %s (%d rows total)",
                len(result.changes),
                csv_path,
                result.rows,
            )
        return result.changes

    def update_observations(
        self,
        existing: pd.DataFrame | str | Path | None,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
        tidy: bool = False,
        new_only: bool = False,
    ) -> pd.DataFrame:
        """
        This method incrementally fetches only observations newer than those already held.

        For every target series the latest ``reference_date`` present in
        ``existing`` is computed; the series is re-fetched and only rows
        strictly after that date are kept. Series absent from ``existing`` are
        extracted in full. Repeated runs are therefore incremental: data that
        is already stored is never re-added to the result.

        This assumes each stored series is contiguous up to its latest date;
        gaps *below* a series' maximum date are not backfilled.

        Args:
            existing: Previously extracted observations, as a DataFrame, a path
                to a CSV written by this library, or ``None`` for a first run.
                Must contain ``series_id`` and ``reference_date`` columns.
            series_ids: Series to refresh. When ``None``, the distinct
                ``series_id`` values in ``existing`` are used; ids passed here
                that are absent from ``existing`` are extracted in full.
            include_dimensions: Forwarded to :meth:`get_observations`.
            tidy: Work in the tidy shape (see :meth:`get_observations`):
                ``existing`` must then have ``series_id`` and ``date``, and the
                cutoff is applied to ``date``.
            new_only: When ``True``, return only the newly fetched rows;
                otherwise (default) return ``existing`` concatenated with them,
                sorted by series then date.

        Returns:
            The new rows alone (``new_only=True``) or the combined dataset.

        Raises:
            SeriesNotFoundError: If a requested id has no metadata.
            ValueError: If ``existing`` lacks the required columns, or if no
                series can be determined (empty ``existing`` and no
                ``series_ids``).

        Note:
            BPstat's dataset endpoint ignores server-side date filters, so the
            full series is fetched over the wire and trimmed client-side; the
            saving is in the rows returned/appended, not in bandwidth.
        """  # ruff: ignore[extraneous-docstring-exception] - SeriesNotFoundError propagates from get_observations
        existing_df = _load_existing(existing, tidy=tidy)
        date_col = _date_column(tidy=tidy)
        fresh = self._fetch_after(
            existing_df,
            series_ids,
            include_dimensions=include_dimensions,
            tidy=tidy,
            lookback_days=None,
        )

        if new_only:
            return fresh

        # Only concatenate non-empty frames: joining an empty (all-object)
        # frame would emit a pandas FutureWarning about all-NA concatenation.
        parts = [frame for frame in (existing_df, fresh) if not frame.empty]
        if not parts:
            return existing_df
        combined = pd.concat(parts, ignore_index=True)
        return combined.sort_values(["series_id", date_col]).reset_index(drop=True)

    def _fetch_after(
        self,
        existing_df: pd.DataFrame,
        series_ids: int | Iterable[int] | None,
        *,
        include_dimensions: bool,
        tidy: bool,
        lookback_days: int | None,
    ) -> pd.DataFrame:
        """
        This method fetches the target series, keeping rows past each stored series' cutoff.

        The cutoff is the latest date ``existing_df`` holds for the series.
        With ``lookback_days=None`` only rows strictly after it are kept;
        otherwise rows on or after ``lookback_days`` before it (or before
        today, if that is earlier) are kept, so that revised values can be
        compared, and all rows of a series whose labels differ from the
        stored ones. Series absent from ``existing_df`` are kept in full.

        Args:
            existing_df: The stored rows, as returned by :func:`_load_existing`.
            series_ids: Series to refresh; inferred from ``existing_df`` when
                ``None``.
            include_dimensions: Forwarded to :meth:`get_observations`.
            tidy: Work in the tidy shape (the cutoff applies to ``date``).
            lookback_days: Days re-checked before the cutoff, or ``None`` for a
                strictly-newer cutoff.

        Returns:
            The fetched rows past each series' cutoff.

        Raises:
            ValueError: If no series can be determined (empty ``existing_df``
                and no ``series_ids``).
        """
        date_col = _date_column(tidy=tidy)

        # Decide which series to refresh.
        if series_ids is not None:
            ids = _normalise_ids(series_ids)
        elif not existing_df.empty:
            ids = [int(sid) for sid in existing_df["series_id"].unique()]
        else:
            msg = "Provide series_ids when there is no existing data to update."
            raise ValueError(msg)

        # Latest date already stored per series (the per-series cutoff).
        last_seen: dict[int, pd.Timestamp] = {}
        if not existing_df.empty:
            maxima = (
                existing_df.dropna(subset=[date_col])
                .groupby("series_id")[date_col]
                .max()
            )
            # ``.items()`` types the key as ``Hashable``; the values are the
            # series ids we grouped by, so coercion to ``int`` is safe.
            last_seen = {int(cast("Any", sid)): ts for sid, ts in maxima.items()}

        fresh = self.get_observations(
            ids, include_dimensions=include_dimensions, tidy=tidy
        )

        # Series with no cutoff (never seen before) are kept in full.
        if not fresh.empty and last_seen:
            # Map each row to its series' cutoff (NaT for never-seen series).
            # The tidy shape holds series_id as a string, hence the int cast.
            cutoff = pd.to_datetime(fresh["series_id"].astype(int).map(last_seen))
            if lookback_days is None:
                # Keep only strictly newer rows: the boundary is already stored.
                after = fresh[date_col] > cutoff
            else:
                # Keep the whole window to compare. Counted from a date in the
                # future, it would leave out the periods being revised.
                today = pd.Timestamp.now().normalize()
                last = cutoff.mask(cutoff > today, today)
                after = fresh[date_col] >= last - pd.Timedelta(days=lookback_days)
                after |= _relabelled(existing_df, fresh, date_col)
            keep = cutoff.isna() | after
            fresh = fresh[keep].reset_index(drop=True)
        _log.debug(
            "%d observations across %d series past the existing data's cutoff",
            len(fresh),
            len(ids),
        )
        return fresh


def _write_excel(frame: pd.DataFrame, path: str | Path) -> None:
    """
    This function writes ``frame`` to an ``.xlsx`` workbook, with formulas kept as text.

    The data comes from a third-party API, and openpyxl (like xlsxwriter, which
    pandas would pick instead when it is installed) stores any text starting
    with ``=`` as a live formula, so a label such as ``=HYPERLINK(...)`` would
    run when the file is opened. The engine is fixed to openpyxl and every cell
    it marked as a formula, header row included, is turned back into the text
    it came from. This keeps pandas' default sheet name, ``Sheet1``, which
    :func:`wrapkit.io.write_frame` (sheet ``data``) would change.

    As there, the workbook is written in a temporary folder next to ``path``
    and moved over it when complete, so a failed write leaves an earlier file
    as it was. The folder is not made with ``tempfile``: on Windows, from Python
    3.12.4 on, such a folder is private, and a file moved out of it stays closed
    to other accounts; where new files are refused, ``tempfile`` tries one name
    after the other there without end.

    The rest is as by a write in place: of a symbolic link, the file it points
    to is replaced, not the link; a file that is replaced keeps its mode; one
    that is read-only or locked is refused. What is no ordinary file, such as
    ``/dev/stdout`` or ``NUL``, is written directly.

    Args:
        frame: The observations to write, without the index.
        path: Destination ``.xlsx`` path.

    Raises:
        ValueError: If ``frame`` has more rows than a sheet can hold.
        OSError: If the folder of ``path`` does not exist or refuses new files,
            or if ``path`` may not be written.
    """
    if len(frame) >= _EXCEL_ROWS:
        msg = (
            f"An Excel sheet holds {_EXCEL_ROWS - 1} rows below its header, got "
            f"{len(frame)}: use to_csv or to_parquet."
        )
        raise ValueError(msg)
    path = Path(path).expanduser()

    def write(workbook: Path) -> None:
        with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="Sheet1")
            for row in writer.sheets["Sheet1"].iter_rows():
                for cell in row:
                    if cell.data_type == "f":
                        cell.data_type = "s"

    if path.exists() and not path.is_file():
        write(path)
        return
    target = path.resolve() if path.is_symlink() else path
    if not target.parent.is_dir():
        msg = f"Cannot save file into a non-existent directory: '{target.parent}'"
        raise OSError(msg)
    existed = target.exists()
    if existed:
        # A read-only or locked file is refused here, as by a write in place.
        with target.open("ab"):
            pass
    folder = target.with_name(f".bpstat-{secrets.token_hex(8)}")
    # On Windows the mode 0o700 would make the folder private, as tempfile does.
    folder.mkdir(mode=0o777 if os.name == "nt" else 0o700)
    try:
        whole = folder / path.name
        write(whole)
        if existed:
            shutil.copymode(target, whole)
        whole.replace(target)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _load_existing(
    existing: pd.DataFrame | str | Path | None, *, tidy: bool = False
) -> pd.DataFrame:
    """
    This function normalises the ``existing`` argument into a validated DataFrame.

    Args:
        existing: A DataFrame, a CSV path, or ``None``.
        tidy: ``existing`` is in the tidy shape (``date`` rather than
            ``reference_date``; ``series_id`` and ``unit`` as strings).

    Returns:
        A DataFrame whose date column (if present and non-empty) is parsed to
        ``datetime64``. An empty, correctly-typed frame is returned for
        ``None`` and for an empty (zero-byte) CSV file.

    Raises:
        ValueError: If required columns are missing from a non-empty input.
    """
    date_col = _date_column(tidy=tidy)
    empty_cols = (
        list(_TIDY_COLUMNS)
        if tidy
        else ["series_id", "series_label", "reference_date", "value"]
    )
    if existing is None:
        return pd.DataFrame(columns=empty_cols)

    # Accept either an in-memory frame or a CSV path on disk.
    if isinstance(existing, (str, Path)):
        # Read ``value`` as text and convert it with astype, which gives back
        # exactly the floats to_csv wrote. pandas' default CSV parser (and
        # pd.to_numeric before pandas 3.1) can be one unit in the last place
        # off, which would look like a revision; float_precision="round_trip"
        # is deprecated in pandas 3.1. Other columns keep their parsed dtypes.
        # A zero-byte file holds no rows yet, like a missing one.
        if Path(existing).stat().st_size == 0:
            return pd.DataFrame(columns=empty_cols)
        # Only an empty field is missing: a label or dimension code such as
        # "NA" or "null" stays text instead of turning into NaN.
        frame = pd.read_csv(
            existing, dtype={"value": str}, keep_default_na=False, na_values=[""]
        )
        if "value" in frame.columns:
            frame["value"] = frame["value"].astype("float64")
    else:
        frame = existing.copy()

    if frame.empty:
        return frame

    required = {"series_id", date_col}
    missing = required - set(frame.columns)
    if missing:
        msg = f"existing data is missing required column(s): {sorted(missing)}"
        raise ValueError(msg)

    # Comparisons rely on a real datetime dtype regardless of the source.
    frame[date_col] = pd.to_datetime(frame[date_col], errors="coerce")
    if tidy:
        # Match the fresh tidy dtypes so concatenation and sorting line up after
        # a CSV round-trip (which reads series_id back as an integer).
        frame[date_col] = frame[date_col].astype("datetime64[ns]")
        for col in ("series_id", "unit"):
            if col in frame.columns:
                frame[col] = frame[col].astype(pd.StringDtype())
    return frame


def _relabelled(stored: pd.DataFrame, fresh: pd.DataFrame, date_col: str) -> pd.Series:
    """
    This function finds the fetched rows of series that carry other labels in the stored rows.

    The label, the unit and the dimension labels belong to the whole series.
    When they change, with ``lang`` or at Banco de Portugal, rows of the
    look-back window alone would leave the series with two of them (and, if it
    was converted, with values in two units).

    Args:
        stored: The stored rows, as returned by :func:`_load_existing`.
        fresh: The fetched rows, each series in full.
        date_col: The date column of both.

    Returns:
        Whether each row of ``fresh`` belongs to such a series.
    """
    keys = ["series_id", date_col]
    labels = [
        col
        for col in fresh.columns
        if col in stored.columns and col not in {*keys, "value"}
    ]
    # As text: a label such as "2016" is a number when read from the CSV.
    now, then = (
        key_strings(frame, [*keys, *labels], date_cols=[date_col])
        for frame in (fresh, stored)
    )
    both = now.merge(then, on=keys, suffixes=("", "_stored"))
    differs = pd.Series(data=False, index=both.index)
    for col in labels:
        differs |= both[col] != both[f"{col}_stored"]
    names = both.loc[differs, "series_id"].unique()
    if len(names):
        _log.warning(
            "Series %s: other label, unit or dimension labels than in the stored "
            "rows (another lang, or changed by Banco de Portugal); the whole "
            "series is compared with the file",
            ", ".join(names),
        )
    return now["series_id"].isin(names)


def _same_dimensions(stored: pd.DataFrame, fresh: pd.DataFrame) -> bool:
    """
    This function tells whether two frames with dimensions differ only in those of other series.

    Datasets differ in their dimensions, so the columns depend on the series
    asked for.

    Args:
        stored: The stored rows.
        fresh: The fetched rows, with dimensions.

    Returns:
        False if ``stored`` was made without dimensions, or if a series in
        both has values in other dimension columns.
    """
    held, fetched = (
        frame.drop(columns=["series_label", "reference_date", "value"], errors="ignore")
        .set_index("series_id")
        .notna()
        .groupby(level=0)
        .any()
        for frame in (stored, fresh)
    )
    if held.columns.empty:
        return False
    return all(
        set(held.columns[held.loc[sid]]) == set(fetched.columns[fetched.loc[sid]])
        for sid in held.index.intersection(fetched.index)
    )


def _date_bounds(
    start: str | None, end: str | None
) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    """
    This function reads ``start`` and ``end``, and refuses a start after the end.

    Without the check, exchanged dates give no rows, and an export would write
    them over an earlier file.

    Args:
        start: Inclusive lower bound, or ``None``.
        end: Inclusive upper bound, or ``None``.

    Returns:
        The inclusive lower and the *exclusive* upper bound, each ``None`` when
        not given. A bound that cannot be read raises ``ValueError``.

    Raises:
        ValueError: If ``start`` lies after the period that ``end`` names.
    """
    # A partial `start` (e.g. "2025") resolves to the start of the period,
    # which is already the inclusive lower bound we want. wrapkit reads the
    # label because pandas takes "2024-M06" for 1 January at 00:00:06.
    # str(): the bound may be a bare int such as 2025.
    lower = None if start is None else period_start(str(start))
    # A partial `end` must expand to the *end* of its period; otherwise "2025"
    # would mean 2025-01-01 and exclude period-end-dated rows (BPstat
    # observations are stamped at month/quarter/year end).
    upper = None if end is None else _end_after(str(end))
    if lower is not None and upper is not None and lower >= upper:
        msg = f"start ({start}) is after end ({end})."
        raise ValueError(msg)
    return lower, upper


def _filter_dates(
    frame: pd.DataFrame,
    lower: pd.Timestamp | None,
    upper: pd.Timestamp | None,
) -> pd.DataFrame:
    """
    This function restricts a long frame to a reference-date window.

    Args:
        frame: A long frame with a datetime ``reference_date`` column.
        lower: Inclusive lower bound, or ``None``.
        upper: Exclusive upper bound, or ``None``.

    Returns:
        The filtered frame (unchanged when both bounds are ``None``).
    """
    if lower is None and upper is None:
        return frame
    dates = frame["reference_date"]
    # Build a boolean mask, tightening it for whichever bounds were given.
    mask = pd.Series(data=True, index=frame.index)
    if lower is not None:
        mask &= dates >= lower
    if upper is not None:
        mask &= dates < upper
    return frame[mask].reset_index(drop=True)


def _end_after(value: str) -> pd.Timestamp:
    """
    This function returns the exclusive upper bound of an inclusive ``end`` value.

    A year, quarter or month ends with its last day, so ``"2025"`` gives
    2026-01-01 and ``"2025-06"`` gives 2025-07-01. A full date covers that day,
    so ``"2025-06-15"`` gives 2025-06-16.

    Args:
        value: A year, quarter, month or date string.

    Returns:
        The first midnight after the period ``value`` names; an unreadable
        value raises ``ValueError``.
    """
    after = period_end(value)
    if after > period_start(value):
        return after
    # wrapkit returns a full date as given; the bound includes that day.
    return after.normalize() + pd.Timedelta(days=1)


def _to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function pivots a long frame to one column per series, indexed by date.

    Args:
        frame: A long frame with ``series_id``, ``reference_date`` and
            ``value`` columns.

    Returns:
        A wide frame: ``reference_date`` plus one value column per series id.
    """
    if frame.empty:
        return frame
    # Each (series_id, reference_date) pair is unique in long form, so "first"
    # just returns that value; reset_index keeps the date as a column.
    wide = frame.pivot_table(
        index="reference_date",
        columns="series_id",
        values="value",
        aggfunc="first",
    )
    return wide.reset_index()


def _next_page(payload: dict[str, Any]) -> bool:
    """
    This function tells whether an answer is a page with another one after it.

    Args:
        payload: A decoded JSON-stat collection or cube.

    Returns:
        Whether ``extension.next_page`` holds an address; the last page has none.
    """
    return bool((payload.get("extension") or {}).get("next_page"))


def _normalise_ids(series_ids: int | Iterable[int]) -> list[int]:
    """
    This function coerces a single id or an iterable of ids into a list of ints.

    Args:
        series_ids: Either one id or an iterable of ids.

    Returns:
        The integer ids in the order given, each once.

    Raises:
        ValueError: If there is no id.
    """
    # A lone int is the common case; wrap it so callers can pass either form.
    # Text is one id too (its characters are not), and so is a NumPy integer.
    if isinstance(series_ids, (int, str)) or pd.api.types.is_integer(series_ids):
        return [int(series_ids)]
    # Otherwise coerce each element (e.g. numpy ints from a DataFrame) to int.
    ids = list(dict.fromkeys(int(sid) for sid in series_ids))
    if not ids:
        msg = "series_ids is empty: give at least one series id."
        raise ValueError(msg)
    return ids


# --------------------------------------------------------------------------- #
# Tidy output and polars
# --------------------------------------------------------------------------- #

# Column order of the tidy shape shared by the author's API wrappers.
_TIDY_COLUMNS = ("date", "series_id", "value", "unit")

# Cube dimension labels (EN and PT, accent-free and lower-case) that carry a
# series' unit of measure and its periodicity.
_UNIT_LABELS = ("unit of measure", "unidade de medida")
_PERIODICITY_LABELS = ("periodicity", "periodicidade")

# Last month of the first half-year.
_MID_YEAR = 6

# Periodicity-label keywords mapped to a pandas period alias, checked in order
# ("semi-annual" must win over "annual"). "H" stands for half-years, which
# pandas has no period for and is handled by hand.
_PERIOD_ALIASES = (
    ("semi", "H"),
    ("semest", "H"),
    ("month", "M"),
    ("mensal", "M"),
    ("quarter", "Q"),
    ("trimest", "Q"),
    ("annual", "Y"),
    ("year", "Y"),
    ("anual", "Y"),
)


def _fold(text: object) -> str:
    """
    This function returns ``text`` lower-cased and stripped of accents, for label matching.

    Args:
        text: Any label.

    Returns:
        The folded text.
    """
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _cube_attribute(payload: dict[str, Any], names: tuple[str, ...]) -> str | None:
    """
    This function returns the single category label of the cube dimension called ``names``.

    In a single-series BPstat cube every non-time dimension has one category;
    this reads the one whose dimension label (EN or PT) matches, e.g. the
    "Unit of measure" or "Periodicity" dimension.

    Args:
        payload: A decoded JSON-stat cube for one series.
        names: Accepted folded dimension labels.

    Returns:
        The category label, or ``None`` when the dimension is absent or has
        more than one category.
    """
    dimensions = payload.get("dimension", {})
    if not isinstance(dimensions, dict):
        return None
    for dim in dimensions.values():
        if not isinstance(dim, dict) or _fold(dim.get("label", "")) not in names:
            continue
        labels = dim.get("category", {}).get("label", {})
        if isinstance(labels, dict) and len(labels) == 1:
            return str(next(iter(labels.values())))
    return None


def _period_alias(periodicity: str | None) -> str | None:
    """
    This function maps a BPstat periodicity label to a period alias (``None`` if unknown).

    Args:
        periodicity: The series' periodicity label, in EN or PT.

    Returns:
        ``"M"``, ``"Q"``, ``"H"`` or ``"Y"``; ``None`` for daily, weekly or
        unrecognised periodicities (the date is then kept as it is).
    """
    folded = _fold(periodicity or "")
    return next((alias for key, alias in _PERIOD_ALIASES if key in folded), None)


def _period_start(dates: pd.Series, periodicity: str | None) -> pd.Series:
    """
    This function moves BPstat's period-end dates to the start of their period.

    Args:
        dates: ``reference_date`` values of one series (period end).
        periodicity: That series' periodicity label.

    Returns:
        The period-start dates (``datetime64[ns]``); daily, weekly and unknown
        periodicities keep the date, at midnight.
    """
    dates = pd.to_datetime(dates).astype("datetime64[ns]")
    alias = _period_alias(periodicity)
    if alias is None:
        return dates.dt.normalize()
    if alias == "H":
        # First day of the half-year: January or July.
        month = (dates.dt.month > _MID_YEAR).map({True: 7, False: 1})
        return pd.to_datetime(
            pd.DataFrame({"year": dates.dt.year, "month": month, "day": 1})
        ).astype("datetime64[ns]")
    return dates.dt.to_period(alias).dt.start_time.astype("datetime64[ns]")


def _to_tidy(
    frame: pd.DataFrame,
    units: dict[int, str | None],
    periodicities: dict[int, str | None],
) -> pd.DataFrame:
    """
    This function converts a long observations frame into the shared tidy shape.

    Args:
        frame: Long output of :meth:`BPStatClient.get_observations`.
        units: Unit-of-measure label per series id.
        periodicities: Periodicity label per series id.

    Returns:
        A frame with exactly ``date``, ``series_id``, ``value`` and ``unit``,
        sorted by ``series_id`` then ``date``.
    """
    if frame.empty:
        return empty_tidy(["series_id"])
    ids = frame["series_id"].astype(int)
    dates = pd.Series(pd.NaT, index=frame.index, dtype="datetime64[ns]")
    for series_id in ids.unique():
        rows = ids == series_id
        dates[rows] = _period_start(
            frame.loc[rows, "reference_date"], periodicities.get(int(series_id))
        )
    tidy = pd.DataFrame(
        {
            "date": dates,
            "series_id": ids.astype(str),
            "value": frame["value"],
            "unit": ids.map(lambda sid: units.get(int(sid))),
        }
    )
    # wrapkit applies the shared column order, dtypes (a missing or blank unit
    # is <NA>) and the sort by series_id, then date.
    return tidy_frame(tidy, ["series_id"])


def _date_column(*, tidy: bool) -> str:
    """
    This function returns the date column of the long (``reference_date``) or tidy shape.

    Args:
        tidy: Whether the frame is in the tidy shape.

    Returns:
        ``"date"`` or ``"reference_date"``.
    """
    return "date" if tidy else "reference_date"


def _as_polars(frame: pd.DataFrame) -> pl.DataFrame:
    """
    This function converts a pandas frame to polars, importing polars only when asked.

    Args:
        frame: The frame to convert.

    Returns:
        The same data as a :class:`polars.DataFrame`; an ``ImportError`` naming
        the ``polars`` extra is raised if polars is not installed.
    """
    return as_polars(frame, "bpstat-client")
