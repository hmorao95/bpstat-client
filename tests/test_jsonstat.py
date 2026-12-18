"""This module tests the JSON-stat 2.0 parser in :mod:`bpstat.jsonstat`."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import Any  # For loose payload types

import pandas as pd  # For dtype checks
import pytest  # For warning filters

from bpstat.jsonstat import (
    _decode_coordinates,  # For the index decoder under test
    jsonstat_to_dataframe,  # For the parser under test
)


def _sample_payload() -> dict[str, Any]:
    """
    This function builds a minimal 1x3 JSON-stat cube (one dummy dim, three dates).

    Returns:
        A JSON-stat 2.0 payload whose second observation is ``None`` so the
        null-dropping behaviour can be exercised.
    """
    return {
        "version": "2.0",
        "id": ["region", "reference_date"],
        "size": [1, 3],
        "value": [10.0, None, 30.0],
        "dimension": {
            "region": {
                "category": {
                    "index": {"PT": 0},
                    "label": {"PT": "Portugal"},
                }
            },
            "reference_date": {
                "category": {
                    "index": {"2020-01": 0, "2020-02": 1, "2020-03": 2},
                    "label": {
                        "2020-01": "2020-01-01",
                        "2020-02": "2020-02-01",
                        "2020-03": "2020-03-01",
                    },
                }
            },
        },
    }


def test_parses_values_and_dates():
    """This function checks that values and reference dates are extracted; nulls are dropped."""
    frame = jsonstat_to_dataframe(_sample_payload())

    assert list(frame.columns) == ["reference_date", "value"]
    # The middle (``None``) observation is skipped, leaving two rows.
    assert len(frame) == 2
    assert frame["value"].tolist() == [10.0, 30.0]
    assert pd.api.types.is_datetime64_any_dtype(frame["reference_date"])


def test_sorted_by_date():
    """This function checks that rows are returned in ascending reference-date order."""
    frame = jsonstat_to_dataframe(_sample_payload())

    assert frame["reference_date"].is_monotonic_increasing


def test_include_dimensions_adds_label_columns():
    """This function checks that non-time dimensions become label columns when requested."""
    frame = jsonstat_to_dataframe(_sample_payload(), include_dimensions=True)

    assert "region" in frame.columns
    assert set(frame["region"]) == {"Portugal"}


def test_dimensions_excluded_by_default():
    """This function checks that by default only ``reference_date`` and ``value`` are kept."""
    frame = jsonstat_to_dataframe(_sample_payload())

    assert "region" not in frame.columns


def test_empty_payload_returns_empty_frame():
    """This function checks that a payload with no values yields an empty, well-typed frame."""
    frame = jsonstat_to_dataframe({"value": []})

    assert frame.empty
    assert list(frame.columns) == ["reference_date", "value"]


def test_missing_value_key_returns_empty_frame():
    """This function checks that a payload lacking the ``value`` key is treated as empty."""
    frame = jsonstat_to_dataframe({})

    assert frame.empty


def test_index_as_array_form():
    """This function checks that the ``category.index`` array form is parsed like the object form."""
    payload = _sample_payload()
    # Some endpoints encode the index as an ordered array rather than a map.
    payload["dimension"]["reference_date"]["category"]["index"] = [
        "2020-01",
        "2020-02",
        "2020-03",
    ]

    frame = jsonstat_to_dataframe(payload)

    assert len(frame) == 2


# pandas emits a "could not infer format" warning for the mixed labels here,
# which is exactly the fallback behaviour under test.
@pytest.mark.filterwarnings("ignore::UserWarning")
def test_unparseable_date_becomes_nat():
    """This function checks that a non-date category label is coerced to ``NaT`` rather than raising."""
    payload = _sample_payload()
    labels = payload["dimension"]["reference_date"]["category"]["label"]
    labels["2020-01"] = "not-a-date"

    frame = jsonstat_to_dataframe(payload)

    # The malformed label yields NaT, which sorts to the end.
    assert frame["reference_date"].isna().any()


def test_sparse_object_value_form():
    """This function checks that the sparse ``value`` object form is parsed like the dense array form."""
    payload = _sample_payload()
    # JSON-stat sparse encoding: only non-null positions are listed, keyed by
    # their (stringified) flat index. Position 1 is omitted (i.e. null).
    payload["value"] = {"0": 10.0, "2": 30.0}

    frame = jsonstat_to_dataframe(payload)

    assert frame["value"].tolist() == [10.0, 30.0]
    assert len(frame) == 2


def test_decode_coordinates_row_major():
    """This function checks that flat indices decode to per-dimension positions, last axis fastest."""
    # sizes [2, 3]: index 4 -> (1, 1) because the last dim varies fastest.
    assert _decode_coordinates(4, [2, 3]) == [1, 1]
    assert _decode_coordinates(0, [2, 3]) == [0, 0]
    assert _decode_coordinates(5, [2, 3]) == [1, 2]


def test_decode_coordinates_ignores_zero_sized_axis():
    """This function checks that a zero-sized axis is skipped without a division error."""
    # The zero-sized axis stays at position 0 and does not raise.
    assert _decode_coordinates(3, [0, 4]) == [0, 3]
