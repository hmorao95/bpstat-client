"""Tests for date filtering, wide pivot, exports, and response caching."""

from __future__ import annotations

from typing import cast

import pandas as pd
import pytest
import responses

from bpstat import BPStatClient


def _mock_one_series(base_url, series_meta, jsonstat_payload):
    """Register the metadata + cube routes for a single series."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)


@responses.activate
def test_int_year_bounds(base_url, series_meta, jsonstat_payload):
    """A bare int year is read as that year, not as epoch nanoseconds."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    client = BPStatClient()
    # cast: the parameters are typed str; the int mimics what Fire passes.
    year_2020, year_2021 = cast("str", 2020), cast("str", 2021)
    assert client.get_observations(88877, start=year_2021).empty
    assert len(client.get_observations(88877, start=year_2020, end=year_2020)) == 2


@responses.activate
def test_start_filter(base_url, series_meta, jsonstat_payload):
    """`start` keeps only observations on or after the given date."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    frame = BPStatClient().get_observations(88877, start="2020-02")

    # The cube spans 2020-01 and 2020-02; only the later row survives.
    assert frame["reference_date"].tolist() == [pd.Timestamp("2020-02-01")]
    assert frame["value"].tolist() == [200.0]


@responses.activate
def test_end_filter(base_url, series_meta, jsonstat_payload):
    """`end` keeps only observations on or before the given date."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    frame = BPStatClient().get_observations(88877, end="2020-01")

    assert frame["reference_date"].tolist() == [pd.Timestamp("2020-01-01")]


@responses.activate
def test_end_filter_partial_date_covers_whole_period(
    base_url, series_meta, jsonstat_payload
):
    """A partial `end` includes period-end-dated rows within that period.

    BPstat stamps observations at period end (e.g. 2020-12-31), so ``end="2020"``
    must keep all of 2020, not stop at 2020-01-01.
    """
    # Two year/quarter-end dates, both inside 2020.
    jsonstat_payload["dimension"]["reference_date"]["category"] = {
        "index": {"2020-06": 0, "2020-12": 1},
        "label": {"2020-06": "2020-06-30", "2020-12": "2020-12-31"},
    }
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    through_2020 = BPStatClient().get_observations(88877, end="2020")
    through_june = BPStatClient().get_observations(88877, end="2020-06")

    # end="2020" keeps both period-end rows; end="2020-06" keeps only June.
    assert len(through_2020) == 2
    assert through_june["reference_date"].tolist() == [pd.Timestamp("2020-06-30")]


@responses.activate
def test_wide_pivot(base_url, series_meta, series_meta_2, jsonstat_payload):
    """`wide=True` gives one column per series id, indexed by date."""
    responses.get(f"{base_url}/series/", json=[series_meta, series_meta_2])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    frame = BPStatClient().get_observations([88877, 88878], wide=True)

    assert list(frame.columns) == ["reference_date", 88877, 88878]
    assert len(frame) == 2  # one row per date
    assert frame[88877].tolist() == [100.0, 200.0]


def test_wide_and_dimensions_conflict():
    """Requesting both wide and dimension columns is rejected up front."""
    with pytest.raises(ValueError, match="mutually exclusive"):
        BPStatClient().get_observations(88877, wide=True, include_dimensions=True)


@responses.activate
def test_to_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """`to_csv` writes the observations and returns the row count."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    out = tmp_path / "vat.csv"

    rows = BPStatClient().to_csv(out, 88877)

    assert rows == 2
    assert len(pd.read_csv(out)) == 2


@responses.activate
def test_to_excel(base_url, series_meta, jsonstat_payload, tmp_path):
    """`to_excel` writes an .xlsx workbook via the openpyxl engine."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    out = tmp_path / "vat.xlsx"

    rows = BPStatClient().to_excel(out, 88877)

    assert rows == 2
    assert out.exists()
    assert len(pd.read_excel(out)) == 2


@responses.activate
def test_update_csv_first_run_then_incremental(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """First `update_csv` writes everything; a second run adds nothing new."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"

    first = BPStatClient().update_csv(path, [88877])
    assert len(first) == 2  # full history written
    assert len(pd.read_csv(path)) == 2

    # Re-running against the now-current file yields no new rows.
    second = BPStatClient().update_csv(path)
    assert second.empty
    assert len(pd.read_csv(path)) == 2


@responses.activate
def test_new_observations_delegates(base_url, series_meta, jsonstat_payload, tmp_path):
    """`new_observations` returns only the rows missing from `existing`."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    # Existing store already holds the first month.
    existing = pd.DataFrame(
        [
            {
                "series_id": 88877,
                "series_label": "Value added tax",
                "reference_date": pd.Timestamp("2020-01-01"),
                "value": 100.0,
            }
        ]
    )

    new_rows = BPStatClient().new_observations(existing)

    assert len(new_rows) == 1
    assert new_rows["reference_date"].iloc[0] == pd.Timestamp("2020-02-01")


@responses.activate
def test_cache_serves_second_call(base_url, tmp_path):
    """With a cache dir, a repeated request is served from disk, not the wire."""
    responses.get(f"{base_url}/domains/", json=[{"id": 1, "label": "x"}])
    client = BPStatClient(cache_dir=tmp_path)

    client.get_domains()
    client.get_domains()

    # Only the first call hit the network; the second was a cache hit.
    assert len(responses.calls) == 1


@responses.activate
@pytest.mark.parametrize("off", [None, ""])
def test_cache_off_for_none_and_empty(base_url, tmp_path, monkeypatch, off):
    """``None`` and ``""`` both disable the cache; ``""`` must not cache in cwd."""
    monkeypatch.chdir(tmp_path)
    responses.get(f"{base_url}/domains/", json=[{"id": 1, "label": "x"}])
    client = BPStatClient(cache_dir=off)

    client.get_domains()
    client.get_domains()

    # Both calls went to the network and nothing was written to the cwd.
    assert len(responses.calls) == 2
    assert list(tmp_path.iterdir()) == []


@responses.activate
def test_cache_expires(base_url, tmp_path):
    """A zero TTL forces every request back to the network."""
    responses.get(f"{base_url}/domains/", json=[{"id": 1, "label": "x"}])
    client = BPStatClient(cache_dir=tmp_path, cache_ttl=0)

    client.get_domains()
    client.get_domains()

    # TTL of 0 means the cached copy is never considered fresh.
    assert len(responses.calls) == 2
