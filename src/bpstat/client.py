"""HTTP client for the Banco de Portugal BPstat data API.

The public entry point is :class:`BPStatClient`. It wraps the REST endpoints
under ``https://bpstat.bportugal.pt/data/v1`` and returns typed models or tidy
:class:`pandas.DataFrame` objects.
"""

from __future__ import annotations

import hashlib
import json
import time
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, overload
from urllib.parse import urlencode, urlsplit

import pandas as pd
import requests
from wrapkit.frames import as_polars, empty_tidy, tidy_frame
from wrapkit.http import RateLimit, RetryPolicy, Throttle, get_with_retries
from wrapkit.incremental import select_new, upsert
from wrapkit.io import write_frame
from wrapkit.log import package_logger

from bpstat.exceptions import BPStatHTTPError, SeriesNotFoundError
from bpstat.jsonstat import jsonstat_to_dataframe
from bpstat.models import Dataset, Domain, Series

if TYPE_CHECKING:
    import sys
    from collections.abc import Iterable

    import polars as pl

    if sys.version_info >= (3, 11):
        from typing import Self
    else:
        from typing_extensions import Self

DEFAULT_BASE_URL = "https://bpstat.bportugal.pt/data/v1"
DEFAULT_TIMEOUT = 30.0
DEFAULT_CACHE_TTL = 86400.0  # 24 hours, matching a daily-refresh cadence.
# update_csv re-checks this many days before each series' last stored date for
# revisions: two years, enough for revised monthly and quarterly releases.
DEFAULT_LOOKBACK_DAYS = 730

# Most series ids the API takes in one ``series_ids`` parameter; a longer list
# is answered with HTTP 400 ("no more than 100 elements").
_MAX_IDS_PER_REQUEST = 100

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
# them silent until an application (or the CLI, see ``bpstat.__main__``)
# attaches a handler, e.g. ``logging.getLogger("bpstat").setLevel("DEBUG")``.
# The API is public and keyless, so there is nothing to redact.
_log = package_logger("bpstat")


class BPStatClient:
    """A thin, typed wrapper over the BPstat REST API.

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

    def __init__(  # ruff: ignore[too-many-arguments] - keyword-only options
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        lang: str = "EN",
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        cache_dir: str | Path | None = None,
        cache_ttl: float = DEFAULT_CACHE_TTL,
        requests_per_second: float | None = None,
    ) -> None:
        """Configure the client.

        Args:
            base_url: Root URL of the BPstat data API.
            lang: Language code for labels (``"EN"`` or ``"PT"``).
            timeout: Per-request timeout in seconds.
            session: An existing :class:`requests.Session` to reuse. When
                omitted, the client creates and owns one.
            cache_dir: Directory for an on-disk response cache. When set, GET
                responses are stored there and reused until ``cache_ttl``
                elapses; ``None`` (default) or ``""`` disables caching.
            cache_ttl: Cache lifetime in seconds (default 24 h). Ignored unless
                ``cache_dir`` is set.
            requests_per_second: Request rate. ``None`` (default) or ``0``
                means :data:`RATE_LIMIT`, one request per second; a slower rate
                is allowed. Every client of the same host shares one budget.

        Raises:
            RateLimitError: If ``requests_per_second`` is faster than
                :data:`RATE_LIMIT` (``wrapkit.http.RateLimitError``).
        """  # ruff: ignore[docstring-extraneous-exception] - RateLimitError propagates from wrapkit Throttle
        # Strip a trailing slash so path joins never produce a double slash.
        self.base_url = base_url.rstrip("/")
        self.lang = lang
        self.timeout = timeout
        # Reuse the caller's session when given (enables shared pools/retries);
        # otherwise create one we own and are responsible for closing.
        self._session = session or requests.Session()
        self._owns_session = session is None
        # Opt-in on-disk cache; create the directory eagerly so writes succeed.
        # Any falsy value (None or "") means off: Path("") would be the current
        # directory, so "" must not silently cache there.
        self._cache_dir = Path(cache_dir) if cache_dir else None
        self._cache_ttl = cache_ttl
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        # One throttle per host, shared by every client in the process, gates
        # every network request (retries included); cache hits do not wait.
        self._throttle = Throttle(
            requests_per_second,
            _log,
            limit=RATE_LIMIT,
            key=urlsplit(self.base_url).netloc or self.base_url,
        )

    def __enter__(self) -> Self:
        """Return ``self`` for use in a ``with`` block."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close the session on context-manager exit."""
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP session if this client created it."""
        if self._owns_session:
            self._session.close()

    # -- low-level ---------------------------------------------------------

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """Perform a GET request and return the decoded JSON body.

        Args:
            path: Path relative to :attr:`base_url` (leading slash optional).
            params: Extra query parameters; ``lang`` is added automatically.

        Returns:
            The decoded JSON payload.

        Raises:
            BPStatHTTPError: If the response status is not a success code.
        """
        # lstrip so an accidental leading slash on `path` doesn't double up.
        url = f"{self.base_url}/{path.lstrip('/')}"
        # `lang` is sent on every request; caller params can override/extend it.
        query = {"lang": self.lang, **(params or {})}

        # Serve a fresh cached copy before touching the network, if enabled.
        cache_file = self._cache_path(url, query)
        cached = self._read_cache(cache_file)
        if cached is not None:
            return cached

        _log.debug("GET %s %s", path, urlencode(query))
        started = time.monotonic()
        response = get_with_retries(
            self._session,
            url,
            policy=RETRY_POLICY,
            throttle=self._throttle,
            logger=_log,
            label=path,
            params=query,
            timeout=self.timeout,
        )
        _log.debug(
            "HTTP %s for %s in %.2fs",
            response.status_code,
            path,
            time.monotonic() - started,
        )
        if not response.ok:
            # Wrap transport-level failures in our own type, keeping a short
            # slice of the body (full HTML error pages would be noise).
            raise BPStatHTTPError(
                response.status_code, response.url, response.text[:200]
            )
        data = response.json()
        self._write_cache(cache_file, data)
        return data

    def _cache_path(self, url: str, query: dict[str, Any]) -> Path | None:
        """Return the cache file for a request, or ``None`` when disabled.

        Args:
            url: The absolute request URL.
            query: The query parameters that will be sent.

        Returns:
            The path the response would be cached at, or ``None`` if caching is
            off.
        """
        if self._cache_dir is None:
            return None
        # Hash the full URL + sorted query so the key is stable and filesystem-safe.
        key = f"{url}?{urlencode(sorted(query.items()))}"
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self._cache_dir / f"{digest}.json"

    def _read_cache(self, cache_file: Path | None) -> Any:
        """Return cached JSON when present and still fresh, else ``None``.

        Args:
            cache_file: The candidate cache path (or ``None`` when disabled).

        Returns:
            The decoded payload on a fresh hit, otherwise ``None``.
        """
        # A non-positive TTL means "never serve from cache"; treat it as a miss
        # directly rather than relying on `age >= ttl`, which is fragile when
        # the file mtime and ``time.time()`` differ by less than one tick.
        if cache_file is None or self._cache_ttl <= 0 or not cache_file.exists():
            return None
        age = time.time() - cache_file.stat().st_mtime
        if age >= self._cache_ttl:
            _log.debug("Cache expired: %s (age %.0fs)", cache_file.name, age)
            return None
        _log.debug("Cache hit: %s (age %.0fs)", cache_file.name, age)
        return json.loads(cache_file.read_text(encoding="utf-8"))

    @staticmethod
    def _write_cache(cache_file: Path | None, data: Any) -> None:
        """Persist a response to the cache when caching is enabled.

        Args:
            cache_file: Where to write (or ``None`` to skip).
            data: The JSON-serialisable payload to store.
        """
        if cache_file is not None:
            cache_file.write_text(json.dumps(data), encoding="utf-8")

    # -- discovery ---------------------------------------------------------

    def get_domains(self) -> list[Domain]:
        """List all statistical domains.

        Returns:
            Every domain exposed by BPstat.
        """
        payload = self._get("/domains/")
        return [Domain.from_dict(item) for item in payload]

    def get_datasets(self, domain_id: int) -> list[Dataset]:
        """List the datasets belonging to a domain.

        Args:
            domain_id: The domain whose datasets to list.

        Returns:
            The datasets within ``domain_id``.
        """
        payload = self._get(f"/domains/{domain_id}/datasets/")
        return [Dataset.from_dict(item, domain_id) for item in payload]

    # -- series metadata ---------------------------------------------------

    def get_series(self, series_ids: int | Iterable[int]) -> list[Series]:
        """Fetch metadata for one or more series.

        More than 100 ids are requested in chunks of 100 (the API rejects
        longer lists) and the results are combined.

        Args:
            series_ids: A single id or an iterable of ids.

        Returns:
            One :class:`Series` per id that BPstat knows about, preserving the
            requested order. Unknown ids are silently skipped by the API.
        """
        ids = _normalise_ids(series_ids)
        results: list[Series] = []
        # The API takes a single comma-separated `series_ids` query parameter,
        # of at most _MAX_IDS_PER_REQUEST ids.
        # (An empty list still makes the one request it always made.)
        for start in range(0, max(len(ids), 1), _MAX_IDS_PER_REQUEST):
            chunk = ids[start : start + _MAX_IDS_PER_REQUEST]
            payload = self._get("/series/", {"series_ids": ",".join(map(str, chunk))})
            results.extend(Series.from_dict(item) for item in payload)
        return results

    def get_series_one(self, series_id: int) -> Series:
        """Fetch metadata for exactly one series.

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
        """Fetch the raw JSON-stat payload for series within a dataset.

        Args:
            domain_id: The domain that owns the dataset.
            dataset_id: The dataset identifier.
            series_ids: The series to include in the response.

        Returns:
            The decoded JSON-stat 2.0 object.

        Note:
            When several series from the same dataset are requested together,
            they are distinguished only by a non-time dimension in the returned
            cube. Parsing that cube with ``include_dimensions=False`` collapses
            the series into duplicated dates. Prefer :meth:`get_observations`
            (one request per series) unless you handle the dimensions yourself.
        """
        ids = _normalise_ids(series_ids)
        payload = self._get(
            f"/domains/{domain_id}/datasets/{dataset_id}/",
            {"series_ids": ",".join(map(str, ids))},
        )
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

    def get_observations(  # ruff: ignore[too-many-arguments] - keyword-only output options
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
        """Fetch observations for one or more series as a tidy DataFrame.

        Metadata is resolved first to locate each series' domain and dataset,
        then observations are fetched (one request per series) and concatenated.

        Args:
            series_ids: A single id or an iterable of ids.
            start: Keep only observations on or after this date (any value
                :func:`pandas.to_datetime` accepts, e.g. ``"2000"`` or
                ``"2000-01"``, or a compact ``"200001"`` month). ``None``
                means no lower bound.
            end: Keep only observations on or before this date. ``None`` means
                no upper bound.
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
                ``tidy`` is combined with either.
        """
        if wide and include_dimensions:
            msg = "wide=True and include_dimensions=True are mutually exclusive"
            raise ValueError(msg)
        if tidy and (wide or include_dimensions):
            msg = "tidy=True cannot be combined with wide or include_dimensions"
            raise ValueError(msg)

        ids = _normalise_ids(series_ids)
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
            result = _filter_dates(result, start, end)
            _log.info("Fetched %d observations for %d series", len(result), len(ids))
        if tidy:
            result = _to_tidy(result, units, periodicities)
        elif wide:
            result = _to_wide(result)
        return _as_polars(result) if as_polars else result

    def to_csv(  # ruff: ignore[too-many-arguments] - keyword-only output options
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
        """Fetch observations and write them to a CSV file.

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

    def to_excel(  # ruff: ignore[too-many-arguments] - keyword-only output options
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
        """Fetch observations and write them to an Excel workbook.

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
        frame.to_excel(path, index=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_parquet(  # ruff: ignore[too-many-arguments] - keyword-only output options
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
        """Fetch observations and write them to a Parquet file.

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
        """Return only the observations newer than what ``existing`` holds.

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
        """Incrementally update a long-format CSV file in place.

        On the first run (file missing) the full history is written. Later runs
        read the file and, for each series, compare the fetched observations
        from ``lookback_days`` before its last stored date onwards with what
        the file holds, since Banco de Portugal revises recent figures. The
        rows are upserted on series and date: new dates are appended and
        revised values overwrite the stored ones; older history is kept as
        stored. Series not yet in the file are added in full. The file is left
        untouched when nothing is new or revised.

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
        keys = ["series_id", date_col]
        # A changed unit label is a revision too (only the tidy shape has one).
        values = ["value", "unit"] if tidy else ["value"]
        changed = select_new(fresh, existing_df, keys, values, date_cols=[date_col])
        if changed.empty and existing is not None:
            # Nothing new or revised and the file exists: leave it as-is.
            _log.info("%s is already up to date", csv_path)
            return changed
        if existing_df.empty:
            combined = changed.sort_values(keys).reset_index(drop=True)
        else:
            # The fresh row wins on a key clash. Long series ids are integers
            # and sort as numbers; tidy ones are strings and sort as text.
            combined = upsert(
                existing_df,
                changed,
                keys,
                date_cols=[date_col],
                numeric_cols=[] if tidy else ["series_id"],
            )
        combined.to_csv(csv_path, index=False)
        if existing is None:
            _log.info("Created %s with %d rows", csv_path, len(combined))
        else:
            _log.info(
                "Added or revised %d observations in %s (%d rows total)",
                len(changed),
                csv_path,
                len(combined),
            )
        return changed

    def update_observations(
        self,
        existing: pd.DataFrame | str | Path | None,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
        tidy: bool = False,
        new_only: bool = False,
    ) -> pd.DataFrame:
        """Incrementally fetch only observations newer than those already held.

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
        """  # ruff: ignore[docstring-extraneous-exception] - SeriesNotFoundError propagates from get_observations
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
        """Fetch the target series, keeping rows past each stored series' cutoff.

        The cutoff is the latest date ``existing_df`` holds for the series.
        With ``lookback_days=None`` only rows strictly after it are kept;
        otherwise rows on or after ``lookback_days`` before it are kept, so
        that revised values can be compared. Series absent from
        ``existing_df`` are kept in full.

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
            # Without a look-back keep only strictly newer rows (the boundary
            # is already stored); with one, keep the whole window to compare.
            after = (
                fresh[date_col] > cutoff
                if lookback_days is None
                else fresh[date_col] >= cutoff - pd.Timedelta(days=lookback_days)
            )
            keep = cutoff.isna() | after
            fresh = fresh[keep].reset_index(drop=True)
        _log.debug(
            "%d observations across %d series past the existing data's cutoff",
            len(fresh),
            len(ids),
        )
        return fresh


def _load_existing(
    existing: pd.DataFrame | str | Path | None, *, tidy: bool = False
) -> pd.DataFrame:
    """Normalise the ``existing`` argument into a validated DataFrame.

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


def _filter_dates(
    frame: pd.DataFrame,
    start: str | None,
    end: str | None,
) -> pd.DataFrame:
    """Restrict a long frame to a ``[start, end]`` reference-date window.

    Args:
        frame: A long frame with a datetime ``reference_date`` column.
        start: Inclusive lower bound, or ``None``.
        end: Inclusive upper bound, or ``None``.

    Returns:
        The filtered frame (unchanged when both bounds are ``None``).
    """
    if frame.empty or (start is None and end is None):
        return frame
    dates = frame["reference_date"]
    # Build a boolean mask, tightening it for whichever bounds were given.
    mask = pd.Series(data=True, index=frame.index)
    if start is not None:
        # A partial `start` (e.g. "2025") resolves to the start of the period,
        # which is already the inclusive lower bound we want.
        # str(): a bare int such as 2025 would otherwise be read as nanoseconds
        # since the epoch, keeping every row.
        mask &= dates >= pd.Timestamp(_iso_month(str(start)))
    if end is not None:
        # A partial `end` must expand to the *end* of its period; otherwise
        # "2025" would mean 2025-01-01 and exclude period-end-dated rows (BPstat
        # observations are stamped at month/quarter/year end).
        mask &= dates <= _period_end(_iso_month(str(end)))
    return frame[mask].reset_index(drop=True)


def _iso_month(value: str) -> str:
    """Rewrite a compact ``YYYYMM`` month as ``YYYY-MM``.

    pandas cannot parse ``"202402"`` (it is not read as February 2024), but it
    reads ``"2024-02"``. Other values are returned unchanged.

    Args:
        value: A date bound as given by the caller.

    Returns:
        ``value``, with a six-digit ``YYYYMM`` month rewritten as ``YYYY-MM``.
    """
    if len(value) == len("YYYYMM") and value.isascii() and value.isdigit():
        return f"{value[:4]}-{value[4:]}"
    return value


def _period_end(value: str) -> pd.Timestamp:
    """Expand a (possibly partial) date to the last instant of its period.

    ``"2025"`` becomes ``2025-12-31 23:59:59...``, ``"2025-06"`` becomes the end
    of June, and a full date is returned as the end of that day. Values pandas
    cannot read as a period fall back to a plain timestamp.

    Args:
        value: A year, month, or date string.

    Returns:
        The inclusive upper bound for ``value``.
    """
    try:
        return pd.Period(value).end_time
    except (ValueError, pd.errors.OutOfBoundsDatetime):
        return pd.Timestamp(value)


def _to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """Pivot a long frame to one column per series, indexed by date.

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


def _normalise_ids(series_ids: int | Iterable[int]) -> list[int]:
    """Coerce a single id or an iterable of ids into a list of ints.

    Args:
        series_ids: Either one id or an iterable of ids.

    Returns:
        A list of integer ids.
    """
    # A lone int is the common case; wrap it so callers can pass either form.
    if isinstance(series_ids, int):
        return [series_ids]
    # Otherwise coerce each element (e.g. numpy ints from a DataFrame) to int.
    return [int(sid) for sid in series_ids]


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
    """Return ``text`` lower-cased and stripped of accents, for label matching.

    Args:
        text: Any label.

    Returns:
        The folded text.
    """
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _cube_attribute(payload: dict[str, Any], names: tuple[str, ...]) -> str | None:
    """Return the single category label of the cube dimension called ``names``.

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
    """Map a BPstat periodicity label to a period alias (``None`` if unknown).

    Args:
        periodicity: The series' periodicity label, in EN or PT.

    Returns:
        ``"M"``, ``"Q"``, ``"H"`` or ``"Y"``; ``None`` for daily, weekly or
        unrecognised periodicities (the date is then kept as it is).
    """
    folded = _fold(periodicity or "")
    return next((alias for key, alias in _PERIOD_ALIASES if key in folded), None)


def _period_start(dates: pd.Series, periodicity: str | None) -> pd.Series:
    """Move BPstat's period-end dates to the start of their period.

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
    """Convert a long observations frame into the shared tidy shape.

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
    """Return the date column of the long (``reference_date``) or tidy shape.

    Args:
        tidy: Whether the frame is in the tidy shape.

    Returns:
        ``"date"`` or ``"reference_date"``.
    """
    return "date" if tidy else "reference_date"


def _as_polars(frame: pd.DataFrame) -> pl.DataFrame:
    """Convert a pandas frame to polars, importing polars only when asked.

    Args:
        frame: The frame to convert.

    Returns:
        The same data as a :class:`polars.DataFrame`; an ``ImportError`` naming
        the ``polars`` extra is raised if polars is not installed.
    """
    return as_polars(frame, "bpstat-pt-api")
