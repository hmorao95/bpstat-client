"""
This module provides parsing helpers for the JSON-stat 2.0 payloads returned by BPstat.

BPstat serves observations in `JSON-stat 2.0 <https://json-stat.org/>`_. Values
are stored in a single flat array; the position of each value encodes its
coordinate in an N-dimensional cube via row-major ordering (the last dimension
varies fastest). This module unrolls that cube into a tidy long-format
:class:`pandas.DataFrame`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING, Any  # For the type-checking guard and loose types

import pandas as pd  # For the long-format frames built here

if TYPE_CHECKING:
    from collections.abc import Mapping  # For annotating JSON mappings

# Dimension ids that BPstat uses for the time axis, in priority order.
_DATE_DIM_CANDIDATES = ("reference_date", "REF_DATE", "TIME_PERIOD", "time")


def _category_index_to_key(category: Mapping[str, Any]) -> dict[int, str]:
    """
    This function maps each positional index of a dimension to its category key.

    JSON-stat allows ``category.index`` to be either an object mapping keys to
    positions, or an array of keys. Both are normalised here to
    ``{position: key}``.

    Args:
        category: The ``dimension[dim]["category"]`` object.

    Returns:
        A mapping from integer position to category key.
    """
    index = category.get("index", {})
    if isinstance(index, dict):
        # Object form is ``{key: position}``; invert it to ``{position: key}``.
        return {int(pos): key for key, pos in index.items()}
    # Array form is already ordered by position, so enumerate gives the map.
    return dict(enumerate(index))


def _category_labels(category: Mapping[str, Any]) -> dict[str, str]:
    """
    This function returns the ``{key: human label}`` mapping for a dimension category.

    Returns:
        The category's labels by key, or an empty dict when it has none.
    """
    labels = category.get("label", {})
    return dict(labels) if isinstance(labels, dict) else {}


def _normalise_values(
    raw_values: list[float | None] | dict[str, float | None],
) -> list[tuple[int, float | None]]:
    """
    This function returns ``(flat_index, value)`` pairs for either JSON-stat encoding.

    JSON-stat allows ``value`` to be a dense array or a sparse object keyed by
    the (stringified) flat index. Both are normalised so callers stay agnostic
    to the encoding.

    Args:
        raw_values: The ``value`` member of a JSON-stat payload.

    Returns:
        A list of ``(index, value)`` pairs.
    """
    if isinstance(raw_values, dict):
        return [(int(k), v) for k, v in raw_values.items()]
    return list(enumerate(raw_values))


def _build_position_labels(
    dim_ids: list[str],
    dimensions: dict[str, Any],
) -> dict[str, dict[int, str]]:
    """
    This function pre-computes, per dimension, the ``{position: label}`` lookup.

    Args:
        dim_ids: Dimension ids in cube order.
        dimensions: The ``dimension`` member of a JSON-stat payload.

    Returns:
        A mapping from dimension id to its position-to-label lookup.
    """
    lookup: dict[str, dict[int, str]] = {}
    for dim_id in dim_ids:
        category = dimensions.get(dim_id, {}).get("category", {})
        idx_to_key = _category_index_to_key(category)
        key_to_label = _category_labels(category)
        lookup[dim_id] = {
            pos: key_to_label.get(key, key) for pos, key in idx_to_key.items()
        }
    return lookup


def _cube_to_rows(
    value_items: list[tuple[int, float | None]],
    dim_ids: list[str],
    sizes: list[int],
    pos_to_label: dict[str, dict[int, str]],
    date_dim: str | None,
    *,
    include_dimensions: bool,
) -> list[dict[str, Any]]:
    """
    This function unrolls each non-null observation into a flat row dict.

    Args:
        value_items: ``(flat_index, value)`` pairs from :func:`_normalise_values`.
        dim_ids: Dimension ids in cube order.
        sizes: Dimension sizes in cube order.
        pos_to_label: Per-dimension position-to-label lookups.
        date_dim: The dimension id that carries the time axis, if any.
        include_dimensions: When ``True``, keep non-time dimension labels.

    Returns:
        One row dict per non-null observation.
    """
    rows: list[dict[str, Any]] = []
    for flat_idx, value in value_items:
        # Null observations carry no information; drop them entirely.
        if value is None:
            continue
        # Turn the flat position back into one category index per dimension.
        coords = _decode_coordinates(flat_idx, sizes)
        row: dict[str, Any] = {"value": value}
        for dim_id, pos in zip(dim_ids, coords, strict=False):
            # Fall back to the raw position if a label is somehow missing.
            label = pos_to_label.get(dim_id, {}).get(pos, str(pos))
            if dim_id == date_dim:
                # The time axis becomes the reference_date column...
                row["reference_date"] = label
            elif include_dimensions:
                # ...other dimensions are kept only when explicitly requested.
                row[dim_id] = label
        rows.append(row)
    return rows


def jsonstat_to_dataframe(
    data: dict[str, Any],
    *,
    include_dimensions: bool = False,
) -> pd.DataFrame:
    """
    This function converts a JSON-stat 2.0 dataset into a long-format DataFrame.

    Args:
        data: The decoded JSON-stat payload (a ``version == "2.0"`` object).
        include_dimensions: When ``True``, add one column per non-time
            dimension holding the category label of each observation. When
            ``False`` (default), only ``reference_date`` and ``value`` are kept,
            which is the common case for single-series requests.

    Returns:
        A DataFrame with columns ``reference_date`` (``datetime64``) and
        ``value`` (``float``), optionally followed by dimension label columns.
        Null observations are dropped. An empty frame is returned when the
        payload carries no values.
    """
    raw_values: list[float | None] | dict[str, float | None] = data.get("value", [])
    if not raw_values:
        return pd.DataFrame(columns=["reference_date", "value"])

    # `id` and `size` are parallel: dim_ids[i] has sizes[i] categories.
    dim_ids: list[str] = list(data.get("id", []))
    sizes: list[int] = list(data.get("size", []))
    pos_to_label = _build_position_labels(dim_ids, data.get("dimension", {}))
    # Find the time axis (usually "reference_date") to route into its own column.
    date_dim = next((d for d in dim_ids if d in _DATE_DIM_CANDIDATES), None)

    rows = _cube_to_rows(
        _normalise_values(raw_values),
        dim_ids,
        sizes,
        pos_to_label,
        date_dim,
        include_dimensions=include_dimensions,
    )

    frame = pd.DataFrame(rows)
    if "reference_date" in frame.columns:
        # Parse dates (unparseable labels become NaT) and order chronologically.
        frame["reference_date"] = pd.to_datetime(
            frame["reference_date"], errors="coerce"
        )
        frame = frame.sort_values("reference_date").reset_index(drop=True)

    # Put reference_date and value first, keeping any dimension columns after.
    ordered = [c for c in ("reference_date", "value") if c in frame.columns]
    rest = [c for c in frame.columns if c not in ordered]
    return frame[ordered + rest]


def _decode_coordinates(flat_idx: int, sizes: list[int]) -> list[int]:
    """
    This function converts a flat array index into per-dimension positions (row-major).

    Args:
        flat_idx: The index into the JSON-stat ``value`` array.
        sizes: The size of each dimension, in ``id`` order.

    Returns:
        The position within each dimension for ``flat_idx``.
    """
    coords = [0] * len(sizes)
    remainder = flat_idx
    # Walk axes from last to first because the last dimension varies fastest;
    # each step peels off one coordinate via divmod against that axis' size.
    for axis in range(len(sizes) - 1, -1, -1):
        size = sizes[axis]
        if size <= 0:
            # Guard against a degenerate zero-sized axis (avoids modulo by zero).
            continue
        coords[axis] = remainder % size
        remainder //= size
    return coords
