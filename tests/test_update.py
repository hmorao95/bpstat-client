"""This module tests incremental extraction via ``BPStatClient.update_observations``."""

from __future__ import annotations  # For postponed evaluation of annotations

import pandas as pd  # For the stored frames
import pytest  # For raises
import responses  # For mocking the HTTP API

from bpstat import BPStatClient  # For the client under test


def _existing(series_id: int, last_date: str, value: float) -> pd.DataFrame:
    """
    This function builds a one-row 'already extracted' frame for a series.

    Args:
        series_id: The series the row belongs to.
        last_date: The reference date already stored (ISO string).
        value: The stored observation value.

    Returns:
        A DataFrame shaped like the output of ``get_observations``.
    """
    return pd.DataFrame(
        [
            {
                "series_id": series_id,
                "series_label": "Value added tax",
                "reference_date": pd.Timestamp(last_date),
                "value": value,
            }
        ]
    )


def _mock_series_and_cube(base_url, series_meta, jsonstat_payload):
    """This function registers the two routes ``get_observations`` needs for one series."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)


@responses.activate
def test_first_run_extracts_everything(base_url, series_meta, jsonstat_payload):
    """This function checks that with no existing data, the full series is extracted."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)

    frame = BPStatClient().update_observations(None, [88877])

    # The cube carries two observations; both are new on a first run.
    assert frame["value"].tolist() == [100.0, 200.0]


@responses.activate
def test_only_newer_rows_are_added(base_url, series_meta, jsonstat_payload):
    """This function checks that rows at or before the stored max date are not re-added."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)
    existing = _existing(88877, "2020-01-01", 100.0)  # cube's first date

    new_rows = BPStatClient().update_observations(existing, new_only=True)

    # Only the 2020-02 observation is newer than the 2020-01 cutoff.
    assert len(new_rows) == 1
    assert new_rows["reference_date"].iloc[0] == pd.Timestamp("2020-02-01")
    assert new_rows["value"].tolist() == [200.0]


@responses.activate
def test_combined_output_is_sorted(base_url, series_meta, jsonstat_payload):
    """This function checks that the default (non ``new_only``) result appends and sorts by date."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)
    existing = _existing(88877, "2020-01-01", 100.0)

    combined = BPStatClient().update_observations(existing)

    # Original row plus the one new row, in chronological order.
    assert combined["reference_date"].tolist() == [
        pd.Timestamp("2020-01-01"),
        pd.Timestamp("2020-02-01"),
    ]


@responses.activate
def test_series_ids_inferred_from_existing(base_url, series_meta, jsonstat_payload):
    """This function checks that when ``series_ids`` is omitted, ids come from the existing frame."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)
    existing = _existing(88877, "2020-01-01", 100.0)

    new_rows = BPStatClient().update_observations(existing, new_only=True)

    # The single stored series id was refreshed without being passed in.
    assert new_rows["series_id"].unique().tolist() == [88877]


@responses.activate
def test_up_to_date_returns_no_new_rows(base_url, series_meta, jsonstat_payload):
    """This function checks that if the stored max already covers the cube, nothing new is returned."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)
    existing = _existing(88877, "2020-02-01", 200.0)  # already the latest

    new_rows = BPStatClient().update_observations(existing, new_only=True)

    assert new_rows.empty


@responses.activate
def test_new_series_extracted_in_full(base_url, series_meta, jsonstat_payload):
    """This function checks that a requested id absent from existing data is extracted in full."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)
    # Existing data is for a *different* series, so 88877 has no cutoff.
    existing = _existing(99999, "2020-01-01", 5.0)

    new_rows = BPStatClient().update_observations(existing, [88877], new_only=True)

    assert new_rows["series_id"].unique().tolist() == [88877]
    assert len(new_rows) == 2


@responses.activate
def test_reads_existing_from_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that a CSV path is loaded and its dates are parsed for the cutoff."""
    _mock_series_and_cube(base_url, series_meta, jsonstat_payload)
    csv_path = tmp_path / "existing.csv"
    _existing(88877, "2020-01-01", 100.0).to_csv(csv_path, index=False)

    new_rows = BPStatClient().update_observations(csv_path, new_only=True)

    assert len(new_rows) == 1
    assert new_rows["reference_date"].iloc[0] == pd.Timestamp("2020-02-01")


def test_no_series_to_update_raises():
    """This function checks that empty existing data with no ``series_ids`` is an error."""
    with pytest.raises(ValueError, match="Provide series_ids"):
        BPStatClient().update_observations(None)


def test_missing_required_column_raises():
    """This function checks that existing data without ``reference_date`` is rejected."""
    bad = pd.DataFrame([{"series_id": 88877, "value": 1.0}])
    with pytest.raises(ValueError, match="reference_date"):
        BPStatClient().update_observations(bad)
