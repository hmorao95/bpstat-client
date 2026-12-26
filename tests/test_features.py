"""This module tests date filtering, wide pivot, exports, and response caching."""

from __future__ import annotations  # For postponed evaluation of annotations

import copy  # For editing a copy of the cube
import errno  # For the error of a refused folder
import os  # For the operating system and its folder calls
import stat  # For the mode of a file
import subprocess  # For asking Windows who may open a file  # ruff: ignore[suspicious-subprocess-import] - runs icacls
from pathlib import Path  # For the path of icacls
from typing import cast  # For passing bare years where text is typed

import pandas as pd  # For expected timestamps and frames
import pytest  # For raises
import responses  # For mocking the HTTP API
from openpyxl import load_workbook  # For reading written Excel workbooks
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from bpstat import BPStatClient  # For the client under test


def _mock_one_series(base_url, series_meta, jsonstat_payload):
    """This function registers the metadata + cube routes for a single series."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)


@responses.activate
def test_int_year_bounds(base_url, series_meta, jsonstat_payload):
    """This function checks that a bare int year is read as that year, not as epoch nanoseconds."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    client = BPStatClient()
    # cast: the parameters are typed str; the int mimics what Fire passes.
    year_2020, year_2021 = cast("str", 2020), cast("str", 2021)
    assert client.get_observations(88877, start=year_2021).empty
    assert len(client.get_observations(88877, start=year_2020, end=year_2020)) == 2


@responses.activate
def test_start_filter(base_url, series_meta, jsonstat_payload):
    """This function checks that `start` keeps only observations on or after the given date."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    frame = BPStatClient().get_observations(88877, start="2020-02")

    # The cube spans 2020-01 and 2020-02; only the later row survives.
    assert frame["reference_date"].tolist() == [pd.Timestamp("2020-02-01")]
    assert frame["value"].tolist() == [200.0]


@responses.activate
def test_end_filter(base_url, series_meta, jsonstat_payload):
    """This function checks that `end` keeps only observations on or before the given date."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    frame = BPStatClient().get_observations(88877, end="2020-01")

    assert frame["reference_date"].tolist() == [pd.Timestamp("2020-01-01")]


@responses.activate
def test_end_filter_partial_date_covers_whole_period(
    base_url, series_meta, jsonstat_payload
):
    """
    This function checks that a partial `end` includes period-end-dated rows within that period.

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
def test_compact_month_bounds(base_url, series_meta, jsonstat_payload):
    """This function checks that a compact ``YYYYMM`` bound is read as that month."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    client = BPStatClient()
    from_feb = client.get_observations(88877, start="202002")
    to_jan = client.get_observations(88877, end="202001")

    assert from_feb["reference_date"].tolist() == [pd.Timestamp("2020-02-01")]
    assert to_jan["reference_date"].tolist() == [pd.Timestamp("2020-01-01")]


@responses.activate
def test_sdmx_month_bounds(base_url, series_meta, jsonstat_payload):
    """This function checks that ``2020-M02`` means February, not a time on 1 January."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    client = BPStatClient()
    from_feb = client.get_observations(88877, start="2020-M02")
    to_feb = client.get_observations(88877, end="2020-M02")

    assert from_feb["reference_date"].tolist() == [pd.Timestamp("2020-02-01")]
    assert to_feb["reference_date"].tolist() == [
        pd.Timestamp("2020-01-01"),
        pd.Timestamp("2020-02-01"),
    ]


@responses.activate
def test_full_date_end_includes_that_day(base_url, series_meta, jsonstat_payload):
    """This function checks that a full date as ``end`` keeps that day and nothing later."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    client = BPStatClient()

    assert len(client.get_observations(88877, end="2020-02-01")) == 2
    assert len(client.get_observations(88877, end="2020-01-31")) == 1


@responses.activate
@pytest.mark.parametrize(("start", "end"), [("2020-M13", None), (None, "2020-M13")])
def test_unreadable_bound_raises(base_url, series_meta, jsonstat_payload, start, end):
    """This function checks that a bound that names no period raises ``ValueError``."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    with pytest.raises(ValueError, match="Cannot parse period"):
        BPStatClient().get_observations(88877, start=start, end=end)


@responses.activate
@pytest.mark.parametrize(
    ("start", "end"),
    [("2020-11-30", "2020-01-01"), ("2021", "2020"), ("2020-03", "2020-02-29")],
)
@pytest.mark.parametrize("method", ["to_csv", "to_excel", "to_parquet"])
def test_start_after_end_keeps_the_file(tmp_path, method, start, end):
    """This function checks that exchanged dates raise before any request, and a file of that name stays as it was."""
    path = tmp_path / {"to_csv": "a.csv", "to_excel": "a.xlsx"}.get(method, "a.parquet")
    path.write_bytes(b"an earlier extract")
    client = BPStatClient()

    with pytest.raises(ValueError, match=rf"start \({start}\) is after end \({end}\)"):
        getattr(client, method)(path, 88877, start=start, end=end)

    assert path.read_bytes() == b"an earlier extract"
    assert len(responses.calls) == 0


@responses.activate
@pytest.mark.parametrize(
    ("start", "end", "rows"),
    [
        ("2020-02-01", "2020-02-01", 1),
        ("2020-02", "2020", 1),
        ("2020", "2020-01", 1),
        ("2020", "2020", 2),
    ],
)
def test_bounds_that_overlap_are_valid(
    base_url, series_meta, jsonstat_payload, start, end, rows
):
    """This function checks that a start is compared with the end of the period that ``end`` names."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)

    frame = BPStatClient().get_observations(88877, start=start, end=end)

    assert len(frame) == rows


@responses.activate
def test_wide_pivot(base_url, series_meta, series_meta_2, jsonstat_payload):
    """This function checks that `wide=True` gives one column per series id, indexed by date."""
    responses.get(f"{base_url}/series/", json=[series_meta, series_meta_2])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    frame = BPStatClient().get_observations([88877, 88878], wide=True)

    assert list(frame.columns) == ["reference_date", 88877, 88878]
    assert len(frame) == 2  # one row per date
    assert frame[88877].tolist() == [100.0, 200.0]


def test_wide_and_dimensions_conflict():
    """This function checks that requesting both wide and dimension columns is rejected up front."""
    with pytest.raises(ValueError, match="mutually exclusive"):
        BPStatClient().get_observations(88877, wide=True, include_dimensions=True)


@responses.activate
def test_to_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that `to_csv` writes the observations and returns the row count."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    out = tmp_path / "vat.csv"

    rows = BPStatClient().to_csv(out, 88877)

    assert rows == 2
    assert len(pd.read_csv(out)) == 2


@responses.activate
def test_to_excel(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that `to_excel` writes an .xlsx workbook via the openpyxl engine."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    out = tmp_path / "vat.xlsx"

    rows = BPStatClient().to_excel(out, 88877)

    assert rows == 2
    assert out.exists()
    assert len(pd.read_excel(out)) == 2


def test_to_excel_writes_formulas_as_text(monkeypatch, tmp_path):
    """
    This function checks that text starting with ``=``, in a cell or a header, is stored as text.

    The sheet keeps pandas' default name and the index stays out.
    """
    payload = '=HYPERLINK("http://x","y")'
    frame = pd.DataFrame({"=1+1": [payload], "value": [1.5]})
    monkeypatch.setattr(
        BPStatClient, "get_observations", lambda self, *args, **kwargs: frame
    )
    out = tmp_path / "vat.xlsx"

    rows = BPStatClient().to_excel(out, 88877)

    assert rows == 1
    sheet = load_workbook(out)["Sheet1"]
    header, cell = sheet["A1"], sheet["A2"]
    assert (header.value, header.data_type) == ("=1+1", "s")
    assert (cell.value, cell.data_type) == (payload, "s")
    assert sheet["B1"].value == "value"
    assert sheet.max_column == 2


@pytest.mark.parametrize(
    ("frame", "message"),
    [
        # openpyxl refuses control characters.
        (pd.DataFrame({"series_label": ["a", "b\x01"]}), "cannot be used"),
        # One row more than fits below the header.
        (pd.DataFrame({"value": range(1_048_576)}), "to_csv or to_parquet"),
    ],
    ids=["refused value", "too many rows"],
)
def test_to_excel_that_fails_keeps_the_file(monkeypatch, tmp_path, frame, message):
    """This function checks that a workbook that cannot be written leaves the earlier one as it was."""
    monkeypatch.setattr(
        BPStatClient, "get_observations", lambda self, *args, **kwargs: frame
    )
    out = tmp_path / "vat.xlsx"
    out.write_bytes(b"an earlier extract")

    with pytest.raises(Exception, match=message):
        BPStatClient().to_excel(out, 88877)

    assert out.read_bytes() == b"an earlier extract"
    assert list(tmp_path.iterdir()) == [out]


def test_to_excel_into_a_missing_folder(monkeypatch, tmp_path):
    """This function checks that a missing folder is an ``OSError`` that names it, as for the other formats."""
    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    with pytest.raises(OSError, match=r"non-existent directory.*missing"):
        BPStatClient().to_excel(tmp_path / "missing" / "vat.xlsx", 88877)


@pytest.mark.skipif(os.name != "nt", reason="icacls is a Windows program")
def test_to_excel_gives_the_access_rights_of_the_folder(monkeypatch, tmp_path):
    """This function checks that on Windows whoever may open a file written directly in a folder may open a workbook there."""
    # pytest's own folder is private, so the group Users is let into one inside it.
    folder = tmp_path / "shared"
    folder.mkdir()

    def icacls(name, *change):
        """This function returns the rights that Windows lists for a file, without its name."""
        program = Path(os.environ["SYSTEMROOT"], "System32", "icacls.exe")
        listed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - a fixed Windows program
            [program, name, *change], cwd=folder, capture_output=True, check=True
        )
        return listed.stdout.split()[1:]

    icacls(".", "/grant", "*S-1-5-32-545:(OI)(CI)(RX)")
    direct, new = folder / "direct.xlsx", folder / "new.xlsx"
    direct.write_bytes(b"old")
    rights = icacls(direct.name)
    assert any(right.endswith(b":(I)(RX)") for right in rights)
    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    for path in (new, direct):
        BPStatClient().to_excel(path, 88877)
        assert len(pd.read_excel(path)) == 1
        assert icacls(path.name) == rights


def test_to_excel_where_new_files_are_refused(monkeypatch, tmp_path):
    """This function checks that a refused folder raises at once and leaves the earlier workbook, and nothing else."""
    out = tmp_path / "vat.xlsx"
    out.write_bytes(b"an earlier extract")
    asked = []

    def refuse(folder, *_args, **_kwargs):
        """This function refuses a folder, and fails the test when a second name is tried."""
        asked.append(folder)
        assert len(asked) == 1, "a second name was tried"
        raise PermissionError(errno.EACCES, "Access is denied", str(folder))

    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    monkeypatch.setattr(os, "mkdir", refuse)
    with pytest.raises(PermissionError, match="Access is denied"):
        BPStatClient().to_excel(out, 88877)

    assert out.read_bytes() == b"an earlier extract"
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize("exists", [True, False])
def test_to_excel_through_a_link(monkeypatch, tmp_path, exists):
    """This function checks that a link stays a link, and that the file it points to is written, there before or not."""
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    target, link = folder / "data", tmp_path / "vat.xlsx"
    if exists:
        target.write_bytes(b"an earlier extract")
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this account may not create links")
    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    BPStatClient().to_excel(link, 88877)

    assert link.is_symlink()
    assert len(pd.read_excel(target)) == 1
    assert list(folder.iterdir()) == [target]


@pytest.mark.skipif(os.name == "nt", reason="Windows has rights, not modes")
def test_to_excel_keeps_the_mode_of_the_earlier_file(monkeypatch, tmp_path):
    """This function checks that a replaced workbook keeps its mode, and that a new one has that of any new file."""
    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    direct, out = tmp_path / "direct.xlsx", tmp_path / "vat.xlsx"
    direct.write_bytes(b"an earlier extract")

    BPStatClient().to_excel(out, 88877)
    assert out.stat().st_mode == direct.stat().st_mode

    out.chmod(0o600)
    BPStatClient().to_excel(out, 88877)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_to_excel_refuses_a_read_only_file(monkeypatch, tmp_path):
    """This function checks that a read-only workbook is refused in its own name and stays as it was."""
    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    out = tmp_path / "vat.xlsx"
    out.write_bytes(b"an earlier extract")
    out.chmod(0o400)
    if os.access(out, os.W_OK):
        pytest.skip("this account may write to a read-only file")

    with pytest.raises(PermissionError) as refused:
        BPStatClient().to_excel(out, 88877)

    out.chmod(0o600)
    assert Path(refused.value.filename) == out
    assert out.read_bytes() == b"an earlier extract"
    assert list(tmp_path.iterdir()) == [out]


def test_to_excel_to_a_device(monkeypatch):
    """This function checks that a device, which no file can replace, is written directly."""
    monkeypatch.setattr(
        BPStatClient,
        "get_observations",
        lambda self, *args, **kwargs: pd.DataFrame({"value": [1.0]}),
    )
    assert BPStatClient().to_excel(os.devnull, 88877) == 1


@responses.activate
def test_update_csv_first_run_then_incremental(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that the first `update_csv` writes everything; a second run adds nothing new."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"

    first = BPStatClient().update_csv(path, [88877])
    assert len(first) == 2  # full history written
    assert len(pd.read_csv(path)) == 2

    # Re-running against the now-current file yields no new rows.
    second = BPStatClient().update_csv(path)
    assert second.empty
    assert len(pd.read_csv(path)) == 2


def _revised(jsonstat_payload, values):
    """
    This function returns the fixture cube with new values and a third month (2020-03).

    Args:
        jsonstat_payload: The two-month fixture cube.
        values: Three values, one per month.

    Returns:
        The revised and extended cube.
    """
    cube = copy.deepcopy(jsonstat_payload)
    category = cube["dimension"]["reference_date"]["category"]
    category["index"]["2020-03"] = 2
    category["label"]["2020-03"] = "2020-03-01"
    cube["size"] = [3]
    cube["value"] = values
    return cube


@responses.activate
def test_update_csv_upserts_revisions(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that a later run picks up a revised past value as well as the new month."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    route = f"{base_url}/domains/10/datasets/abc123/"
    responses.get(route, json=jsonstat_payload)
    # BdP revises February (200 -> 250) and publishes March.
    responses.get(route, json=_revised(jsonstat_payload, [100.0, 250.0, 300.0]))
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    client.update_csv(path, [88877])

    changed = client.update_csv(path)

    assert changed["reference_date"].tolist() == [
        pd.Timestamp("2020-02-01"),
        pd.Timestamp("2020-03-01"),
    ]
    stored = pd.read_csv(path)
    # The revised row replaces the stored one; nothing is duplicated.
    assert stored["reference_date"].tolist() == [
        "2020-01-01",
        "2020-02-01",
        "2020-03-01",
    ]
    assert stored["value"].tolist() == [100.0, 250.0, 300.0]


@responses.activate
def test_update_csv_lookback_window(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that revisions older than ``lookback_days`` before the last date are left alone."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    route = f"{base_url}/domains/10/datasets/abc123/"
    responses.get(route, json=jsonstat_payload)
    # Both stored months are revised; only the last stored date is in the window.
    responses.get(route, json=_revised(jsonstat_payload, [150.0, 250.0, 300.0]))
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    client.update_csv(path, [88877])

    changed = client.update_csv(path, lookback_days=0)

    assert changed["value"].tolist() == [250.0, 300.0]
    assert pd.read_csv(path)["value"].tolist() == [100.0, 250.0, 300.0]


@responses.activate
def test_update_csv_full_precision_value_is_not_a_revision(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that a float that pandas' default CSV parser reads 1 ULP off is not "revised"."""
    # 0.04097352393619469 reads back as 0.0409735239361947 by default.
    jsonstat_payload["value"] = [0.04097352393619469, 200.0]
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    client.update_csv(path, [88877])
    before = path.read_bytes()

    assert client.update_csv(path).empty
    assert path.read_bytes() == before


@responses.activate
def test_update_csv_zero_byte_file_is_a_first_run(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that an empty (zero-byte) file counts as no stored data, not a parse error."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"
    path.touch()

    added = BPStatClient().update_csv(path, [88877])

    assert len(added) == 2
    assert len(pd.read_csv(path)) == 2


@responses.activate
def test_update_csv_refuses_other_columns(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that a stored file with other columns raises and is left as it is."""
    _mock_one_series(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    client.update_csv(path, [88877])
    assert b"\r\n" not in path.read_bytes()
    stored = pd.read_csv(path)
    stored["note"] = "x"
    stored.to_csv(path, index=False)
    written = path.read_bytes()

    with pytest.raises(SchemaChangeError, match="note"):
        client.update_csv(path)
    assert path.read_bytes() == written


@responses.activate
def test_update_csv_keeps_na_text(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that a stored label "NA" is kept as text, not read back as missing."""
    series_meta["label"] = "NA"
    responses.get(f"{base_url}/series/", json=[series_meta])
    route = f"{base_url}/domains/10/datasets/abc123/"
    responses.get(route, json=jsonstat_payload)
    responses.get(route, json=_revised(jsonstat_payload, [100.0, 200.0, 300.0]))
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    client.update_csv(path, [88877])

    client.update_csv(path, lookback_days=0)

    # January, outside the look-back window, is rewritten as read.
    labels = pd.read_csv(path, keep_default_na=False)["series_label"].tolist()
    assert labels == ["NA", "NA", "NA"]


@responses.activate
def test_update_csv_keeps_one_label(
    base_url, series_meta, jsonstat_payload, tmp_path, caplog
):
    """This function checks that a series with another label carries it in every row once something is new."""
    renamed = dict(series_meta, label="Imposto sobre o valor acrescentado")
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/series/", json=[renamed])
    route = f"{base_url}/domains/10/datasets/abc123/"
    responses.get(route, json=jsonstat_payload)
    responses.get(route, json=jsonstat_payload)
    responses.get(route, json=_revised(jsonstat_payload, [100.0, 200.0, 300.0]))
    path = tmp_path / "tax.csv"
    BPStatClient().update_csv(path, [88877])
    before = path.read_bytes()
    client = BPStatClient(lang="PT")

    # Another label alone is not a revision: the file is left as it is.
    assert client.update_csv(path, lookback_days=0).empty
    assert path.read_bytes() == before

    added = client.update_csv(path, lookback_days=0)

    assert added["value"].tolist() == [300.0]
    stored = pd.read_csv(path)
    assert stored["series_label"].tolist() == [renamed["label"]] * 3
    assert "Series 88877: other label" in caplog.text


@responses.activate
def test_update_csv_looks_back_from_today_for_future_dates(
    base_url, series_meta, jsonstat_payload, tmp_path, monkeypatch
):
    """This function checks that the look-back of a series that runs into the future starts today."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    route = f"{base_url}/domains/10/datasets/abc123/"
    responses.get(route, json=_revised(jsonstat_payload, [100.0, 200.0, 300.0]))
    responses.get(route, json=_revised(jsonstat_payload, [110.0, 220.0, 330.0]))
    today = pd.Timestamp("2020-02-01 15:00")
    monkeypatch.setattr(pd.Timestamp, "now", lambda tz=None: today)
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    client.update_csv(path, [88877])

    client.update_csv(path, lookback_days=0)

    assert pd.read_csv(path)["value"].tolist() == [100.0, 220.0, 330.0]


def _cube_with(dimensions, values):
    """
    This function builds a monthly single-series cube with the given non-time dimensions.

    Args:
        dimensions: The category label of each dimension, by dimension id.
        values: One value per month from January 2020.

    Returns:
        A JSON-stat 2.0 payload.
    """
    months = [f"2020-{n:02d}-01" for n in range(1, len(values) + 1)]
    axes = {
        dim: {"category": {"index": ["1"], "label": {"1": label}}}
        for dim, label in dimensions.items()
    }
    return {
        "version": "2.0",
        "id": [*axes, "reference_date"],
        "size": [1] * len(axes) + [len(values)],
        "value": values,
        "dimension": {**axes, "reference_date": {"category": {"index": months}}},
    }


# Two series of datasets with other dimensions, as BPstat numbers them.
_TAX = {"40": "Monthly", "48": "Value added tax"}
_RATE = {"12": "US dollar", "40": "Daily"}


def _mock_two_datasets(base_url, series_meta, tax, rate):
    """This function registers the series 1 (dataset tax) and 2 (dataset rate) and their cubes."""
    metas = [
        dict(series_meta, id=1, dataset_id="tax"),
        dict(series_meta, id=2, dataset_id="rate"),
    ]
    responses.get(f"{base_url}/series/", json=metas)
    for cube in tax:
        responses.get(f"{base_url}/domains/10/datasets/tax/", json=cube)
    for cube in rate:
        responses.get(f"{base_url}/domains/10/datasets/rate/", json=cube)


@responses.activate
def test_update_csv_dimensions_of_another_dataset(base_url, series_meta, tmp_path):
    """This function checks that a file with dimensions takes a series of another dataset, and refreshes one alone."""
    tax, rate = _cube_with(_TAX, [1.0, 2.0]), _cube_with(_RATE, [8.0, 9.0])
    longer = _cube_with(_TAX, [1.0, 2.0, 3.0])
    _mock_two_datasets(base_url, series_meta, [tax, tax, tax, longer], [rate])
    client = BPStatClient()
    at_once, grown = tmp_path / "at_once.csv", tmp_path / "grown.csv"
    client.update_csv(at_once, [1, 2], include_dimensions=True)
    client.update_csv(grown, 1, include_dimensions=True)

    added = client.update_csv(grown, [1, 2], include_dimensions=True)

    assert added["value"].tolist() == [8.0, 9.0]
    expected = pd.read_csv(at_once)
    pd.testing.assert_frame_equal(pd.read_csv(grown)[expected.columns], expected)

    # Series 2 is not asked for: its rows and its dimension stay.
    added = client.update_csv(grown, 1, include_dimensions=True)
    assert added["value"].tolist() == [3.0]
    stored = pd.read_csv(grown)
    assert stored["value"].tolist() == [1.0, 2.0, 3.0, 8.0, 9.0]
    assert stored["12"].dropna().tolist() == ["US dollar"] * 2
    assert stored["48"].dropna().tolist() == ["Value added tax"] * 3


@responses.activate
@pytest.mark.parametrize(
    ("first", "then"),
    [
        ({"include_dimensions": True}, {}),
        ({}, {"include_dimensions": True}),
    ],
)
def test_update_csv_refuses_dimensions_switched(
    base_url, series_meta, tmp_path, first, then
):
    """This function checks that include_dimensions switched on or off is refused, also for a series new to the file."""
    _mock_two_datasets(
        base_url, series_meta, [_cube_with(_TAX, [1.0])], [_cube_with(_RATE, [8.0])]
    )
    client = BPStatClient()
    path = tmp_path / "tax.csv"
    client.update_csv(path, 1, **first)
    before = path.read_bytes()

    for ids in (1, 2, [1, 2]):
        with pytest.raises(SchemaChangeError, match="include_dimensions") as info:
            client.update_csv(path, ids, **then)
        # wrapkit's message names an option that update_csv does not have.
        assert "allow_schema_change" not in str(info.value)
    assert path.read_bytes() == before


@responses.activate
def test_update_csv_refuses_changed_dimensions(base_url, series_meta, tmp_path):
    """This function checks that a stored series whose dimensions have changed is refused, not mixed."""
    renamed = {"40": "Monthly", "99": "Value added tax"}
    cubes = [_cube_with(_TAX, [1.0]), _cube_with(renamed, [1.0, 2.0])]
    _mock_two_datasets(base_url, series_meta, cubes, [])
    client = BPStatClient()
    path = tmp_path / "tax.csv"
    client.update_csv(path, 1, include_dimensions=True)
    before = path.read_bytes()

    with pytest.raises(SchemaChangeError, match="99"):
        client.update_csv(path, 1, include_dimensions=True)
    assert path.read_bytes() == before


def test_update_csv_rejects_negative_lookback(tmp_path):
    """This function checks that a negative look-back is an error, not a silent no-op."""
    with pytest.raises(ValueError, match="lookback_days"):
        BPStatClient().update_csv(tmp_path / "tax.csv", 88877, lookback_days=-1)


@responses.activate
def test_new_observations_delegates(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that `new_observations` returns only the rows missing from `existing`."""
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
def test_every_call_goes_to_the_api(base_url, tmp_path, monkeypatch):
    """This function checks that a repeated request is sent again, and nothing is written to disk."""
    monkeypatch.chdir(tmp_path)
    responses.get(f"{base_url}/domains/", json=[{"id": 1, "label": "x"}])
    client = BPStatClient()

    client.get_domains()
    client.get_domains()

    # Both calls went to the network and nothing was written to the cwd.
    assert len(responses.calls) == 2
    assert list(tmp_path.iterdir()) == []
