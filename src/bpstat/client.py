"""HTTP client for the Banco de Portugal BPstat data API.

The public entry point is :class:`BPStatClient`. It wraps the REST endpoints
under ``https://bpstat.bportugal.pt/data/v1`` and returns typed models or tidy
:class:`pandas.DataFrame` objects.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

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
    ) -> None:
        """Configure the client.

        Args:
            base_url: Root URL of the BPstat data API.
            lang: Language code for labels (``"EN"`` or ``"PT"``).
            timeout: Per-request timeout in seconds.
            session: An existing :class:`requests.Session` to reuse. When
                omitted, the client creates and owns one.
        """
        # Strip a trailing slash so path joins never produce a double slash.
        self.base_url = base_url.rstrip("/")
        self.lang = lang
        self.timeout = timeout
        # Reuse the caller's session when given (enables shared pools/retries);
        # otherwise create one we own and are responsible for closing.
        self._session = session or requests.Session()
        self._owns_session = session is None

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
        response = self._session.get(url, params=query, timeout=self.timeout)
        if not response.ok:
            # Wrap transport-level failures in our own type, keeping a short
            # slice of the body (full HTML error pages would be noise).
            raise BPStatHTTPError(
                response.status_code, response.url, response.text[:200]
            )
        return response.json()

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
        include_dimensions: bool = False,
    ) -> pd.DataFrame:
        """Fetch observations for one or more series as a tidy DataFrame.

        Metadata is resolved first to locate each series' domain and dataset,
        then observations are fetched (one request per series) and concatenated.

        Args:
            series_ids: A single id or an iterable of ids.
            include_dimensions: Forwarded to
                :func:`bpstat.jsonstat.jsonstat_to_dataframe`; adds one column
                per non-time dimension.

        Returns:
            A long-format DataFrame with columns ``series_id``,
            ``series_label``, ``reference_date`` and ``value`` (plus dimension
            columns when requested), sorted by series then date.

        Raises:
            SeriesNotFoundError: If a requested id has no metadata.
        """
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
            if frame.empty:
                continue
            # Prepend identity columns so the concatenated frame is self-describing.
            frame.insert(0, "series_label", series.label)
            frame.insert(0, "series_id", series.id)
            frames.append(frame)

        if not frames:
            # Return an empty but correctly-typed frame rather than a bare one.
            return pd.DataFrame(
                columns=["series_id", "series_label", "reference_date", "value"]
            )
        return pd.concat(frames, ignore_index=True)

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
        """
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
