"""Parsing helpers for the JSON-stat 2.0 payloads returned by BPstat.

BPstat serves observations in `JSON-stat 2.0 <https://json-stat.org/>`_. Values
are stored in a single flat array; the position of each value encodes its
coordinate in an N-dimensional cube via row-major ordering (the last dimension
varies fastest). This module unrolls that cube into a tidy long-format
:class:`pandas.DataFrame`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pandas as pd

if TYPE_CHECKING:
    from collections.abc import Mapping

# Dimension ids that BPstat uses for the time axis, in priority order.
_DATE_DIM_CANDIDATES = ("reference_date", "REF_DATE", "TIME_PERIOD", "time")


def _category_index_to_key(category: Mapping[str, Any]) -> dict[int, str]:
    """Map each positional index of a dimension to its category key.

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
        return {int(pos): key for key, pos in index.items()}
    return dict(enumerate(index))


def _category_labels(category: Mapping[str, Any]) -> dict[str, str]:
    """Return the ``{key: human label}`` mapping for a dimension category."""
    labels = category.get("label", {})
    return dict(labels) if isinstance(labels, dict) else {}


def _normalise_values(
    raw_values: list[float | None] | dict[str, float | None],
) -> list[tuple[int, float | None]]:
    """Return ``(flat_index, value)`` pairs for either JSON-stat encoding.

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
    """Pre-compute, per dimension, the ``{position: label}`` lookup.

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
    """Unroll each non-null observation into a flat row dict.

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
        if value is None:
            continue
        coords = _decode_coordinates(flat_idx, sizes)
        row: dict[str, Any] = {"value": value}
        for dim_id, pos in zip(dim_ids, coords, strict=False):
            label = pos_to_label.get(dim_id, {}).get(pos, str(pos))
            if dim_id == date_dim:
                row["reference_date"] = label
            elif include_dimensions:
                row[dim_id] = label
        rows.append(row)
    return rows


def jsonstat_to_dataframe(
    data: dict[str, Any],
    *,
    include_dimensions: bool = False,
) -> pd.DataFrame:
    """Convert a JSON-stat 2.0 dataset into a long-format DataFrame.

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

    dim_ids: list[str] = list(data.get("id", []))
    sizes: list[int] = list(data.get("size", []))
    pos_to_label = _build_position_labels(dim_ids, data.get("dimension", {}))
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
        frame["reference_date"] = pd.to_datetime(
            frame["reference_date"], errors="coerce"
        )
        frame = frame.sort_values("reference_date").reset_index(drop=True)

    ordered = [c for c in ("reference_date", "value") if c in frame.columns]
    rest = [c for c in frame.columns if c not in ordered]
    return frame[ordered + rest]


def _decode_coordinates(flat_idx: int, sizes: list[int]) -> list[int]:
    """Convert a flat array index into per-dimension positions (row-major).

    Args:
        flat_idx: The index into the JSON-stat ``value`` array.
        sizes: The size of each dimension, in ``id`` order.

    Returns:
        The position within each dimension for ``flat_idx``.
    """
    coords = [0] * len(sizes)
    remainder = flat_idx
    for axis in range(len(sizes) - 1, -1, -1):
        size = sizes[axis]
        if size <= 0:
            continue
        coords[axis] = remainder % size
        remainder //= size
    return coords
