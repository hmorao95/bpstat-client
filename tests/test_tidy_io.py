"""This module tests the tidy shape, polars output, Parquet export and tidy updates."""

from __future__ import annotations  # For postponed evaluation of annotations

import sys  # For hiding polars from the import system
from typing import TYPE_CHECKING, Any  # For the type-checking guard and loose types

import pandas as pd  # For dtype checks and expected frames
import polars as pl  # For checking polars results
import pytest  # For fixtures and raises
import responses  # For mocking the HTTP API

from bpstat import BPStatClient  # For the client under test
from bpstat.cli import main  # For running the CLI
from bpstat.client import (
    _period_start,  # For the period-start helper
    _to_tidy,  # For the tidy conversion
)

if TYPE_CHECKING:
    from pathlib import Path  # For annotating the temporary folder

TIDY_COLUMNS = ["date", "series_id", "value", "unit"]


def _cube(dates: list[str], values: list[float], *, unit: str | None) -> dict[str, Any]:
    """
    This function builds a single-series cube with Periodicity and (optionally) unit dimensions.

    Args:
        dates: Period-end reference dates, as BPstat stamps them.
        values: One value per date.
        unit: The "Unit of measure" category label, or ``None`` to omit it.

    Returns:
        A JSON-stat 2.0 payload.
    """
    dimension: dict[str, Any] = {
        "40": {
            "label": "Periodicity",
            "category": {"index": ["4264"], "label": {"4264": "Monthly"}},
        },
        "reference_date": {
            "label": "Date",
            "category": {"index": dates},
        },
    }
    ids = ["40", "reference_date"]
    if unit is not None:
        dimension["70"] = {
            "label": "Unit of measure",
            "category": {"index": ["3331"], "label": {"3331": unit}},
        }
        ids.insert(0, "70")
    return {
        "version": "2.0",
        "id": ids,
        "size": [1] * (len(ids) - 1) + [len(dates)],
        "value": values,
        "dimension": dimension,
    }


def _mock(
    base_url: str,
    metas: list[dict[str, Any]],
    cubes: list[dict[str, Any]],
) -> None:
    """This function registers the metadata route and one cube response per series (in order)."""
    responses.get(f"{base_url}/series/", json=metas)
    for cube in cubes:
        responses.get(f"{base_url}/domains/10/datasets/abc123/", json=cube)


@pytest.fixture
def two_series(
    base_url: str, series_meta: dict[str, Any], series_meta_2: dict[str, Any]
) -> None:
    """This function mocks two monthly series; the second one has no unit dimension."""
    _mock(
        base_url,
        [series_meta, series_meta_2],
        [
            _cube(["2020-01-31", "2020-02-29"], [1.0, 2.0], unit="Millions of euros"),
            _cube(["2020-02-29", "2020-01-31"], [4.0, 3.0], unit=None),
        ],
    )


# --------------------------------------------------------------------------- #
# tidy
# --------------------------------------------------------------------------- #


@responses.activate
@pytest.mark.usefixtures("two_series")
def test_tidy_columns_dtypes_and_order() -> None:
    """This function checks that tidy=True yields exactly date, series_id, value, unit, sorted."""
    frame = BPStatClient().get_observations([88878, 88877], tidy=True)

    assert list(frame.columns) == TIDY_COLUMNS
    assert frame["date"].dtype == "datetime64[ns]"
    assert isinstance(frame["series_id"].dtype, pd.StringDtype)
    assert frame["value"].dtype == "float64"
    assert isinstance(frame["unit"].dtype, pd.StringDtype)
    # Sorted by series then date, whatever order the ids were requested in.
    assert frame["series_id"].tolist() == ["88877", "88877", "88878", "88878"]
    # Period-end dates move to the period start (monthly -> the 1st).
    assert (
        frame["date"].tolist()
        == [
            pd.Timestamp("2020-01-01"),
            pd.Timestamp("2020-02-01"),
        ]
        * 2
    )
    # The cubes are served in request order: 88878 gets the first (with a
    # unit), 88877 the second (no unit dimension, dates out of order).
    assert frame["value"].tolist() == [3.0, 4.0, 1.0, 2.0]
    assert frame["unit"].iloc[:2].isna().all()
    assert frame["unit"].iloc[2:].tolist() == ["Millions of euros"] * 2


@responses.activate
@pytest.mark.usefixtures("two_series")
def test_default_output_unchanged() -> None:
    """This function checks that without tidy the long shape is the same as before."""
    frame = BPStatClient().get_observations([88877, 88878])
    assert list(frame.columns) == [
        "series_id",
        "series_label",
        "reference_date",
        "value",
    ]
    assert frame["reference_date"].iloc[0] == pd.Timestamp("2020-01-31")


@responses.activate
def test_tidy_without_periodicity_keeps_date(
    base_url: str, series_meta: dict[str, Any], jsonstat_payload: dict[str, Any]
) -> None:
    """This function checks that an unknown periodicity keeps the date; no unit gives <NA>."""
    _mock(base_url, [series_meta], [jsonstat_payload])
    frame = BPStatClient().get_observations(88877, tidy=True)
    assert frame["date"].tolist() == [
        pd.Timestamp("2020-01-01"),
        pd.Timestamp("2020-02-01"),
    ]
    assert frame["unit"].isna().all()


def test_tidy_empty_frame_has_columns() -> None:
    """This function checks that an empty result still has the tidy columns."""
    empty = pd.DataFrame(
        columns=["series_id", "series_label", "reference_date", "value"]
    )
    frame = _to_tidy(empty, {}, {})
    assert frame.empty
    assert list(frame.columns) == TIDY_COLUMNS


@pytest.mark.parametrize(
    ("periodicity", "expected"),
    [
        ("Monthly", "2020-06-01"),
        ("Quarterly", "2020-04-01"),
        ("Semi-annual", "2020-01-01"),
        ("Annual", "2020-01-01"),
        ("Trimestral", "2020-04-01"),
        ("Daily", "2020-06-30"),
        (None, "2020-06-30"),
    ],
)
def test_period_start(periodicity: str | None, expected: str) -> None:
    """This function checks that period-end dates map to their period start for each periodicity."""
    dates = pd.Series(pd.to_datetime(["2020-06-30"]))
    assert _period_start(dates, periodicity).iloc[0] == pd.Timestamp(expected)


def test_period_start_second_half() -> None:
    """This function checks that a second-half date maps to 1 July."""
    dates = pd.Series(pd.to_datetime(["2020-12-31"]))
    assert _period_start(dates, "Semestral").iloc[0] == pd.Timestamp("2020-07-01")


def test_tidy_rejects_wide_and_dimensions() -> None:
    """This function checks that tidy cannot be combined with wide or include_dimensions."""
    client = BPStatClient()
    with pytest.raises(ValueError, match="tidy=True cannot"):
        client.get_observations(1, tidy=True, wide=True)
    with pytest.raises(ValueError, match="tidy=True cannot"):
        client.get_observations(1, tidy=True, include_dimensions=True)


# --------------------------------------------------------------------------- #
# polars
# --------------------------------------------------------------------------- #


@responses.activate
@pytest.mark.usefixtures("two_series")
def test_as_polars() -> None:
    """This function checks that as_polars returns a polars frame with the same columns (tidy too)."""
    client = BPStatClient()
    frame = client.get_observations(88877, as_polars=True)
    assert isinstance(frame, pl.DataFrame)
    assert frame.columns == ["series_id", "series_label", "reference_date", "value"]
    tidy = client.get_observations(88878, tidy=True, as_polars=True)
    assert isinstance(tidy, pl.DataFrame)
    assert tidy.columns == TIDY_COLUMNS


@responses.activate
@pytest.mark.usefixtures("two_series")
def test_as_polars_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that without polars, the error says how to install the extra."""
    monkeypatch.setitem(sys.modules, "polars", None)
    with pytest.raises(ImportError, match=r"bpstat-client\[polars\]"):
        BPStatClient().get_observations(88877, as_polars=True)


# --------------------------------------------------------------------------- #
# Parquet
# --------------------------------------------------------------------------- #


@responses.activate
@pytest.mark.parametrize("tidy", [False, True])
def test_to_parquet_round_trip(
    base_url: str,
    series_meta: dict[str, Any],
    tmp_path: Path,
    tidy: bool,
) -> None:
    """This function checks that reading the Parquet file back gives the same frame."""
    cube = _cube(["2020-01-31", "2020-02-29"], [1.0, 2.0], unit="EUR")
    _mock(base_url, [series_meta], [cube, cube])
    client = BPStatClient()
    path = client.to_parquet(tmp_path / "x.parquet", 88877, tidy=tidy)
    expected = client.get_observations(88877, tidy=tidy)
    pd.testing.assert_frame_equal(pd.read_parquet(path), expected)


@responses.activate
def test_to_parquet_wide(
    base_url: str, series_meta: dict[str, Any], tmp_path: Path
) -> None:
    """This function checks that wide frames get string column names so Parquet accepts them."""
    _mock(base_url, [series_meta], [_cube(["2020-01-31"], [1.0], unit="EUR")])
    path = BPStatClient().to_parquet(tmp_path / "w.parquet", 88877, wide=True)
    assert list(pd.read_parquet(path).columns) == ["reference_date", "88877"]


# --------------------------------------------------------------------------- #
# update_csv / new_observations in the tidy shape
# --------------------------------------------------------------------------- #


@responses.activate
def test_update_csv_tidy(
    base_url: str, series_meta: dict[str, Any], tmp_path: Path
) -> None:
    """This function checks the first run, appending only new rows, an idempotent rerun and the CSV dtype round-trip."""
    short = _cube(["2020-01-31"], [1.0], unit="EUR")
    full = _cube(["2020-01-31", "2020-02-29"], [1.0, 2.0], unit="EUR")
    responses.get(f"{base_url}/series/", json=[series_meta])
    for cube in (short, full, full, full):
        responses.get(f"{base_url}/domains/10/datasets/abc123/", json=cube)
    client = BPStatClient()
    csv = tmp_path / "t.csv"

    first = client.update_csv(csv, 88877, tidy=True)
    assert list(first.columns) == TIDY_COLUMNS
    assert len(first) == 1

    added = client.update_csv(csv, tidy=True)  # ids inferred from the file
    assert added["date"].tolist() == [pd.Timestamp("2020-02-01")]
    stored = pd.read_csv(csv)
    assert list(stored.columns) == TIDY_COLUMNS
    assert stored["date"].tolist() == ["2020-01-01", "2020-02-01"]

    before = csv.read_bytes()
    assert client.update_csv(csv, tidy=True).empty
    assert csv.read_bytes() == before

    # new_observations against the stored CSV: nothing missing.
    assert client.new_observations(str(csv), tidy=True).empty


@responses.activate
def test_update_csv_tidy_upserts_revisions(
    base_url: str, series_meta: dict[str, Any], tmp_path: Path
) -> None:
    """This function checks that a revised tidy value overwrites the stored row instead of being dropped."""
    before = _cube(["2020-01-31", "2020-02-29"], [1.0, 2.0], unit="EUR")
    after = _cube(["2020-01-31", "2020-02-29"], [1.0, 2.5], unit="EUR")
    responses.get(f"{base_url}/series/", json=[series_meta])
    for cube in (before, after):
        responses.get(f"{base_url}/domains/10/datasets/abc123/", json=cube)
    client = BPStatClient()
    csv = tmp_path / "t.csv"
    client.update_csv(csv, 88877, tidy=True)

    changed = client.update_csv(csv, tidy=True)

    assert changed["date"].tolist() == [pd.Timestamp("2020-02-01")]
    stored = pd.read_csv(csv)
    assert list(stored.columns) == TIDY_COLUMNS
    assert stored["value"].tolist() == [1.0, 2.5]


MONTH_ENDS = ["2020-01-31", "2020-02-29", "2020-03-31", "2020-04-30"]


@responses.activate
def test_update_csv_tidy_keeps_one_unit(
    base_url: str,
    series_meta: dict[str, Any],
    series_meta_2: dict[str, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that a run in another language gives a series its new unit in every row."""
    english, portuguese = "Millions of euros", "Milhões de euros"
    responses.get(f"{base_url}/series/", json=[series_meta, series_meta_2])
    for cube in (
        _cube(MONTH_ENDS[:3], [1.0, 2.0, 3.0], unit=english),
        _cube(MONTH_ENDS[:3], [7.0, 8.0, 9.0], unit=english),
        _cube(MONTH_ENDS, [1.0, 2.0, 3.0, 4.0], unit=portuguese),
        _cube(MONTH_ENDS, [1.0, 2.0, 3.0, 4.0], unit=portuguese),
    ):
        responses.get(f"{base_url}/domains/10/datasets/abc123/", json=cube)
    csv = tmp_path / "t.csv"
    BPStatClient().update_csv(csv, [88877, 88878], tidy=True)
    client = BPStatClient(lang="PT")

    # The look-back alone would reach March and April only.
    changed = client.update_csv(csv, 88877, tidy=True, lookback_days=31)

    stored = pd.read_csv(csv)
    assert stored["series_id"].tolist() == [88877] * 4 + [88878] * 3
    # The series left out keeps its unit.
    assert stored["unit"].tolist() == [portuguese] * 4 + [english] * 3
    assert stored["value"].tolist() == [1.0, 2.0, 3.0, 4.0, 7.0, 8.0, 9.0]
    # A changed unit is a revision.
    assert len(changed) == 4
    assert "Series 88877: other label" in caplog.text

    caplog.clear()
    assert client.update_csv(csv, 88877, tidy=True, lookback_days=31).empty
    assert not caplog.text


@responses.activate
def test_update_csv_tidy_converted_series(
    base_url: str, series_meta: dict[str, Any], tmp_path: Path
) -> None:
    """This function checks that values before the look-back follow a unit that Banco de Portugal changes."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    for cube in (
        _cube(MONTH_ENDS[:3], [1000.0, 2000.0, 3000.0], unit="Thousands of euros"),
        _cube(MONTH_ENDS[:3], [1.0, 2.0, 3.0], unit="Millions of euros"),
    ):
        responses.get(f"{base_url}/domains/10/datasets/abc123/", json=cube)
    csv = tmp_path / "t.csv"
    client = BPStatClient()
    client.update_csv(csv, 88877, tidy=True)

    client.update_csv(csv, tidy=True, lookback_days=0)

    stored = pd.read_csv(csv)
    assert stored["value"].tolist() == [1.0, 2.0, 3.0]
    assert set(stored["unit"]) == {"Millions of euros"}


@responses.activate
def test_update_csv_tidy_repairs_mixed_units(
    base_url: str, series_meta: dict[str, Any], tmp_path: Path
) -> None:
    """This function checks that a file which an earlier version left with two units gets one again."""
    cube = _cube(MONTH_ENDS[:3], [1.0, 2.0, 3.0], unit="Millions of euros")
    _mock(base_url, [series_meta], [cube])
    csv = tmp_path / "t.csv"
    csv.write_text(
        "date,series_id,value,unit\n"
        "2020-01-01,88877,1.0,Milhões de euros\n"
        "2020-02-01,88877,2.0,Milhões de euros\n"
        "2020-03-01,88877,3.0,Millions of euros\n",
        encoding="utf-8",
    )

    changed = BPStatClient().update_csv(csv, tidy=True, lookback_days=0)

    assert set(pd.read_csv(csv)["unit"]) == {"Millions of euros"}
    assert len(changed) == 2


def test_load_existing_tidy_requires_date(tmp_path: Path) -> None:
    """This function checks that a long-shape file passed with tidy=True is rejected clearly."""
    csv = tmp_path / "long.csv"
    pd.DataFrame({"series_id": [1], "reference_date": ["2020-01-31"]}).to_csv(
        csv, index=False
    )
    with pytest.raises(ValueError, match="date"):
        BPStatClient().new_observations(str(csv), tidy=True)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


@responses.activate
def test_cli_tidy_parquet_and_update_csv(
    base_url: str, series_meta: dict[str, Any], tmp_path: Path
) -> None:
    """This function checks --tidy, to-parquet and update-csv --tidy through the Fire CLI."""
    cube = _cube(["2020-01-31", "2020-02-29"], [1.0, 2.0], unit="EUR")
    _mock(base_url, [series_meta], [cube])

    text = main(["observations", "88877", "--tidy"])
    assert text.splitlines()[0] == "date,series_id,value,unit"
    assert "2020-01-01,88877,1.0,EUR" in text

    out = tmp_path / "x.parquet"
    status = main(["to-parquet", str(out), "88877", "--tidy"])
    assert status == f"Wrote {out}"
    assert list(pd.read_parquet(out).columns) == TIDY_COLUMNS

    csv = tmp_path / "u.csv"
    assert main(["update-csv", str(csv), "88877", "--tidy"]) == (
        f"Added or revised 2 observations in {csv}"
    )
    assert main(["new-observations", str(csv), "--tidy"]).strip() == (
        "date,series_id,value,unit"
    )
