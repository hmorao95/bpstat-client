"""HTTP client for the Banco de Portugal BPstat data API.

The public entry point is :class:`BPStatClient`. It wraps the REST endpoints
under ``https://bpstat.bportugal.pt/data/v1`` and returns typed models or tidy
:class:`pandas.DataFrame` objects.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlencode

import pandas as pd
import requests

from bpstat.exceptions import BPStatHTTPError, SeriesNotFoundError
from bpstat.jsonstat import jsonstat_to_dataframe
from bpstat.models import Dataset, Domain, Series

if TYPE_CHECKING:
    import sys
    from collections.abc import Iterable

    if sys.version_info >= (3, 11):
        from typing import Self
    else:
        from typing_extensions import Self

DEFAULT_BASE_URL = "https://bpstat.bportugal.pt/data/v1"
DEFAULT_TIMEOUT = 30.0
DEFAULT_CACHE_TTL = 86400.0  # 24 hours, matching a daily-refresh cadence.

# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI, see ``bpstat.__main__``)
# attaches a handler, e.g. ``logging.getLogger("bpstat").setLevel("DEBUG")``.
# The API is public and keyless, so there is nothing to redact.
_log = logging.getLogger("bpstat")
_log.addHandler(logging.NullHandler())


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

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        lang: str = "EN",
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
        cache_dir: str | Path | None = None,
        cache_ttl: float = DEFAULT_CACHE_TTL,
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
                elapses; ``None`` (default) disables caching.
            cache_ttl: Cache lifetime in seconds (default 24 h). Ignored unless
                ``cache_dir`` is set.
        """
        # Strip a trailing slash so path joins never produce a double slash.
        self.base_url = base_url.rstrip("/")
        self.lang = lang
        self.timeout = timeout
        # Reuse the caller's session when given (enables shared pools/retries);
        # otherwise create one we own and are responsible for closing.
        self._session = session or requests.Session()
        self._owns_session = session is None
        # Opt-in on-disk cache; create the directory eagerly so writes succeed.
        self._cache_dir = Path(cache_dir) if cache_dir is not None else None
        self._cache_ttl = cache_ttl
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)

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
        response = self._session.get(url, params=query, timeout=self.timeout)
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

        Args:
            series_ids: A single id or an iterable of ids.

        Returns:
            One :class:`Series` per id that BPstat knows about, preserving the
            requested order. Unknown ids are silently skipped by the API.
        """
        ids = _normalise_ids(series_ids)
        # The API takes a single comma-separated `series_ids` query parameter.
        payload = self._get("/series/", {"series_ids": ",".join(map(str, ids))})
        return [Series.from_dict(item) for item in payload]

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

    def get_observations(
        self,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
    ) -> pd.DataFrame:
        """Fetch observations for one or more series as a tidy DataFrame.

        Metadata is resolved first to locate each series' domain and dataset,
        then observations are fetched (one request per series) and concatenated.

        Args:
            series_ids: A single id or an iterable of ids.
            start: Keep only observations on or after this date (any value
                :func:`pandas.to_datetime` accepts, e.g. ``"2000"`` or
                ``"2000-01"``). ``None`` means no lower bound.
            end: Keep only observations on or before this date. ``None`` means
                no upper bound.
            include_dimensions: Forwarded to
                :func:`bpstat.jsonstat.jsonstat_to_dataframe`; adds one column
                per non-time dimension. Mutually exclusive with ``wide``.
            wide: When ``True``, pivot to one column per ``series_id`` indexed by
                ``reference_date`` (reset to a column). When ``False`` (default),
                return long format.

        Returns:
            A long-format DataFrame with columns ``series_id``,
            ``series_label``, ``reference_date`` and ``value`` (plus dimension
            columns when requested), or a wide frame when ``wide=True``.

        Raises:
            SeriesNotFoundError: If a requested id has no metadata.
            ValueError: If ``wide`` and ``include_dimensions`` are both set.
        """
        if wide and include_dimensions:
            msg = "wide=True and include_dimensions=True are mutually exclusive"
            raise ValueError(msg)

        ids = _normalise_ids(series_ids)
        # Resolve all metadata in one request, then index by id for O(1) lookup
        # while iterating `ids` in the caller's requested order.
        metadata = {s.id: s for s in self.get_series(ids)}

        frames: list[pd.DataFrame] = []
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
            if frame.empty:
                continue
            # Prepend identity columns so the concatenated frame is self-describing.
            frame.insert(0, "series_label", series.label)
            frame.insert(0, "series_id", series.id)
            frames.append(frame)

        if not frames:
            _log.info("Fetched 0 observations for %d series", len(ids))
            # Return an empty but correctly-typed frame rather than a bare one.
            return pd.DataFrame(
                columns=["series_id", "series_label", "reference_date", "value"]
            )
        result = pd.concat(frames, ignore_index=True)
        result = _filter_dates(result, start, end)
        _log.info("Fetched %d observations for %d series", len(result), len(ids))
        return _to_wide(result) if wide else result

    def to_csv(
        self,
        path: str | Path,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
    ) -> int:
        """Fetch observations and write them to a CSV file.

        Args:
            path: Destination CSV path.
            series_ids: A single id or an iterable of ids.
            start: Lower date bound (see :meth:`get_observations`).
            end: Upper date bound (see :meth:`get_observations`).
            include_dimensions: Keep non-time dimension columns.
            wide: Write wide format (one column per series).

        Returns:
            The number of rows written.
        """
        frame = self.get_observations(
            series_ids,
            start=start,
            end=end,
            include_dimensions=include_dimensions,
            wide=wide,
        )
        frame.to_csv(path, index=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def to_excel(
        self,
        path: str | Path,
        series_ids: int | Iterable[int],
        *,
        start: str | None = None,
        end: str | None = None,
        include_dimensions: bool = False,
        wide: bool = False,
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

        Returns:
            The number of rows written.
        """
        frame = self.get_observations(
            series_ids,
            start=start,
            end=end,
            include_dimensions=include_dimensions,
            wide=wide,
        )
        frame.to_excel(path, index=False)
        _log.info("Wrote %d rows to %s", len(frame), path)
        return len(frame)

    def new_observations(
        self,
        existing: pd.DataFrame | str | Path | None,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
    ) -> pd.DataFrame:
        """Return only the observations newer than what ``existing`` holds.

        This is the file-free building block behind :meth:`update_csv`: give it
        what you already have and it returns just the missing rows. It is
        equivalent to :meth:`update_observations` with ``new_only=True``.

        Args:
            existing: A long DataFrame, a CSV path, or ``None`` for a first run.
            series_ids: Series to refresh; inferred from ``existing`` when
                ``None``.
            include_dimensions: Keep non-time dimension columns.

        Returns:
            Only the new rows.
        """
        return self.update_observations(
            existing,
            series_ids,
            include_dimensions=include_dimensions,
            new_only=True,
        )

    def update_csv(
        self,
        path: str | Path,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
    ) -> pd.DataFrame:
        """Incrementally update a long-format CSV file in place.

        On the first run (file missing) the full history is written. Later runs
        read the file, append only observations newer than what it holds, and
        write the merged result back. The file is left untouched when nothing is
        new.

        Args:
            path: The CSV file to create or update.
            series_ids: Series to refresh; required on the first run, otherwise
                inferred from the file.
            include_dimensions: Keep non-time dimension columns.

        Returns:
            The newly added rows (empty when the file was already current).
        """
        csv_path = Path(path)
        existing: str | None = str(csv_path) if csv_path.exists() else None
        # new_only=True fetches once and trims to just the fresh rows.
        new_rows = self.update_observations(
            existing,
            series_ids,
            include_dimensions=include_dimensions,
            new_only=True,
        )
        if new_rows.empty and existing is not None:
            # Nothing changed and the file exists: leave it as-is.
            _log.info("%s is already up to date", csv_path)
            return new_rows
        # Merge the fresh rows with what's on disk (if any) and rewrite the file.
        existing_df = _load_existing(existing)
        parts = [frame for frame in (existing_df, new_rows) if not frame.empty]
        combined = pd.concat(parts, ignore_index=True) if parts else new_rows
        combined = combined.sort_values(["series_id", "reference_date"]).reset_index(
            drop=True
        )
        combined.to_csv(csv_path, index=False)
        if existing is None:
            _log.info("Created %s with %d rows", csv_path, len(combined))
        else:
            _log.info(
                "Added %d new observations to %s (%d rows total)",
                len(new_rows),
                csv_path,
                len(combined),
            )
        return new_rows

    def update_observations(
        self,
        existing: pd.DataFrame | str | Path | None,
        series_ids: int | Iterable[int] | None = None,
        *,
        include_dimensions: bool = False,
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
        existing_df = _load_existing(existing)

        # Decide which series to refresh.
        if series_ids is not None:
            ids = _normalise_ids(series_ids)
        elif not existing_df.empty:
            ids = [int(sid) for sid in existing_df["series_id"].unique()]
        else:
            msg = "Provide series_ids when there is no existing data to update."
            raise ValueError(msg)

        # Latest date already stored per series (used as an exclusive cutoff).
        last_seen: dict[int, pd.Timestamp] = {}
        if not existing_df.empty:
            maxima = (
                existing_df.dropna(subset=["reference_date"])
                .groupby("series_id")["reference_date"]
                .max()
            )
            # ``.items()`` types the key as ``Hashable``; the values are the
            # series ids we grouped by, so coercion to ``int`` is safe.
            last_seen = {int(cast("Any", sid)): ts for sid, ts in maxima.items()}

        fresh = self.get_observations(ids, include_dimensions=include_dimensions)

        # Drop anything not strictly newer than the per-series cutoff. Series
        # with no cutoff (never seen before) are kept in full.
        if not fresh.empty and last_seen:
            # Map each row to its series' cutoff (NaT for never-seen series);
            # keep rows with no cutoff, or strictly after it (boundary excluded).
            cutoff = fresh["series_id"].map(last_seen)
            keep = cutoff.isna() | (fresh["reference_date"] > cutoff)
            fresh = fresh[keep].reset_index(drop=True)
        _log.debug(
            "%d new observations across %d series versus the existing data",
            len(fresh),
            len(ids),
        )

        if new_only:
            return fresh

        # Only concatenate non-empty frames: joining an empty (all-object)
        # frame would emit a pandas FutureWarning about all-NA concatenation.
        parts = [frame for frame in (existing_df, fresh) if not frame.empty]
        if not parts:
            return existing_df
        combined = pd.concat(parts, ignore_index=True)
        return combined.sort_values(["series_id", "reference_date"]).reset_index(
            drop=True
        )


def _load_existing(existing: pd.DataFrame | str | Path | None) -> pd.DataFrame:
    """Normalise the ``existing`` argument into a validated DataFrame.

    Args:
        existing: A DataFrame, a CSV path, or ``None``.

    Returns:
        A DataFrame whose ``reference_date`` column (if present and non-empty)
        is parsed to ``datetime64``. An empty, correctly-typed frame is
        returned for ``None``.

    Raises:
        ValueError: If required columns are missing from a non-empty input.
    """
    empty_cols = ["series_id", "series_label", "reference_date", "value"]
    if existing is None:
        return pd.DataFrame(columns=empty_cols)

    # Accept either an in-memory frame or a CSV path on disk.
    frame = (
        pd.read_csv(existing) if isinstance(existing, (str, Path)) else existing.copy()
    )

    if frame.empty:
        return frame

    required = {"series_id", "reference_date"}
    missing = required - set(frame.columns)
    if missing:
        msg = f"existing data is missing required column(s): {sorted(missing)}"
        raise ValueError(msg)

    # Comparisons rely on a real datetime dtype regardless of the source.
    frame["reference_date"] = pd.to_datetime(frame["reference_date"], errors="coerce")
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
        mask &= dates >= pd.Timestamp(str(start))
    if end is not None:
        # A partial `end` must expand to the *end* of its period; otherwise
        # "2025" would mean 2025-01-01 and exclude period-end-dated rows (BPstat
        # observations are stamped at month/quarter/year end).
        mask &= dates <= _period_end(str(end))
    return frame[mask].reset_index(drop=True)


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
