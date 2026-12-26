"""
This module tests the fire-powered ``bpstat`` CLI in :mod:`bpstat.cli`.

``main(argv)`` returns whatever the invoked subcommand returns (Fire also
prints it), so the tests assert on those return values plus the mocked request
URLs rather than on Fire's stdout formatting.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import logging  # For the package logger

import pandas as pd  # For reading written CSV files
import pytest  # For parametrised cases, fixtures and monkeypatching
import requests  # For a simulated connection error
import responses  # For mocking the HTTP API
from openpyxl import load_workbook  # For reading written Excel workbooks
from wrapkit.log import RedactFilter  # For registering a secret to mask

from bpstat import cli  # For the CLI module under test
from bpstat.cli import main  # For running commands
from bpstat.client import BPStatClient  # For patching the client's export methods


@responses.activate
def test_cli_domains(base_url):
    """This function checks that ``bpstat domains`` returns an ``{id: label}`` mapping."""
    # Stub the domains endpoint with two records.
    responses.get(
        f"{base_url}/domains/",
        json=[
            {"id": 1, "label": "Public finance"},
            {"id": 2, "label": "External statistics"},
        ],
    )

    # Drive the CLI exactly as the console script would, via an argv list.
    result = main(["domains"])

    # Fire returns the method's value, which we can assert on directly.
    assert result == {1: "Public finance", 2: "External statistics"}


@responses.activate
def test_cli_series(base_url, series_meta):
    """This function checks that ``bpstat series <id>`` returns ``{id: "label - description"}``."""
    responses.get(f"{base_url}/series/", json=[series_meta])

    # Fire parses the positional "88877" token into an int for *series_ids.
    result = main(["series", "88877"])

    assert result == {88877: "Value added tax - Budget outturn: VAT"}


@responses.activate
def test_cli_observations_to_stdout(base_url, series_meta, jsonstat_payload):
    """This function checks that without ``--output``, observations come back as CSV text."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    result = main(["observations", "88877"])

    # The returned string is the CSV Fire would print: header + two rows.
    assert "series_id,series_label,reference_date,value" in result
    assert result.count("88877") == 2


@responses.activate
def test_cli_printed_csv_has_no_blank_lines(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that the text Fire prints has plain line ends and none at the end (Fire adds one)."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    path = tmp_path / "tax.csv"
    path.write_text(
        "series_id,series_label,reference_date,value\n"
        "88877,Value added tax,2020-01-01,100.0\n",
        encoding="utf-8",
    )
    new_row = "88877,Value added tax,2020-02-01,200.0"

    for argv in (["observations", "88877"], ["new-observations", str(path)]):
        text = main(argv)
        assert "\r" not in text
        assert text.endswith(new_row)


@responses.activate
def test_cli_to_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that ``bpstat to-csv PATH IDS`` writes a CSV and returns a status line."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    out_path = tmp_path / "vat.csv"

    # Fire maps the hyphenated command "to-csv" to the to_csv method.
    result = main(["to-csv", str(out_path), "88877"])

    assert out_path.exists()
    assert "Wrote 2 rows" in result


@responses.activate
def test_cli_update_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """This function checks that ``bpstat update-csv`` reports how many observations it added or revised."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    path = tmp_path / "tax.csv"

    result = main(["update-csv", str(path), "88877"])

    assert path.exists()
    assert "Added or revised 2 observations" in result


@responses.activate
def test_cli_update_csv_lookback_days(
    base_url, series_meta, jsonstat_payload, tmp_path
):
    """This function checks that ``--lookback-days`` reaches the client: 0 skips an older revision."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    route = f"{base_url}/domains/10/datasets/abc123/"
    responses.get(route, json=jsonstat_payload)
    revised = dict(jsonstat_payload, value=[150.0, 200.0])  # January revised
    responses.get(route, json=revised)
    path = tmp_path / "tax.csv"
    main(["update-csv", str(path), "88877"])

    result = main(["update-csv", str(path), "--lookback-days", "0"])

    assert result == f"Added or revised 0 observations in {path}"
    assert pd.read_csv(path)["value"].tolist() == [100.0, 200.0]


@responses.activate
def test_cli_observations_dimensions_flag(base_url, series_meta, jsonstat_payload):
    """This function checks that the ``--dimensions`` boolean flag adds non-time dimension columns."""
    # Give the cube a size-1 region dimension to surface as a column.
    jsonstat_payload["id"] = ["region", "reference_date"]
    jsonstat_payload["size"] = [1, 2]
    jsonstat_payload["dimension"]["region"] = {
        "category": {"index": {"PT": 0}, "label": {"PT": "Portugal"}}
    }
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    result = main(["observations", "88877", "--dimensions"])

    # The extra "region" column only appears when the flag is passed.
    assert "region" in result


@responses.activate
@pytest.mark.parametrize(
    ("bounds", "rows"),
    [
        (["--start", "2021"], 0),
        (["--start", "2020", "--end", "2020"], 2),
        (["--end", "2019"], 0),
    ],
)
def test_cli_bare_year_bounds_filter_by_year(
    base_url, series_meta, jsonstat_payload, bounds, rows
):
    """This function checks that a bare year (which Fire passes as an int) filters by that year."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    result = main(["observations", "88877", *bounds])

    # The cube spans 2020-01 and 2020-02; --start 2021 used to keep both.
    assert result.count("88877") == rows


@pytest.mark.parametrize(
    "command",
    [
        ["observations", "88877"],
        ["to-csv", "out.csv", "88877"],
        ["to-excel", "out.xlsx", "88877"],
    ],
)
def test_cli_date_bounds_reach_client_as_text(monkeypatch, command):
    """This function checks that every date-bounded command hands bare years on as strings."""
    seen = {}

    class _Recorder:
        """This class is a fake client recording the date bounds it is called with."""

        def __init__(self, **kwargs):
            """This method accepts the CLI's constructor options."""

        def __enter__(self):
            """This method acts as its own context manager, like the real client."""
            return self

        def __exit__(self, *exc_info):
            """This method does nothing, as there is nothing to close."""

        @staticmethod
        def get_observations(*args, **kwargs):
            """This method stores ``start``/``end`` and returns an empty frame."""
            seen.update(start=kwargs["start"], end=kwargs["end"])
            return pd.DataFrame()

        @staticmethod
        def to_csv(*args, **kwargs):
            """This method stores ``start``/``end`` and reports zero rows written."""
            seen.update(start=kwargs["start"], end=kwargs["end"])
            return 0

        to_excel = to_csv

    monkeypatch.setattr(cli, "BPStatClient", _Recorder)
    main([*command, "--start", "2025", "--end", "202512"])

    assert seen == {"start": "2025", "end": "202512"}


@responses.activate
@pytest.mark.parametrize("flag", ["--start", "--end"])
def test_cli_month_written_with_a_dot(base_url, series_meta, jsonstat_payload, flag):
    """This function checks that ``2020.10`` is October: read as a number, it would lose its last zero."""
    category = jsonstat_payload["dimension"]["reference_date"]["category"]
    category["label"] = {"2020-01": "2020-01-31", "2020-02": "2020-10-31"}
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    dotted = main(["observations", "88877", flag, "2020.10"])

    assert dotted == main(["observations", "88877", flag, "2020-10"])
    assert dotted.count("88877") == {"--start": 1, "--end": 2}[flag]


@responses.activate
def test_cli_start_after_end_exits_cleanly(tmp_path, capsys):
    """This function checks that exchanged dates print an error, exit 1 and leave the file alone."""
    path = tmp_path / "vat.csv"
    path.write_bytes(b"an earlier extract")

    with pytest.raises(SystemExit) as info:
        main(["to-csv", str(path), "88877", "--start", "2021", "--end", "2020"])

    assert info.value.code == 1
    assert capsys.readouterr().err.startswith("Error: start (2021) is after end (2020)")
    assert path.read_bytes() == b"an earlier extract"


@responses.activate
def test_cli_lang_flag_is_forwarded(base_url):
    """This function checks that the constructor ``--lang`` flag reaches the outgoing request."""
    responses.get(f"{base_url}/domains/", json=[])

    # --lang is a class-constructor flag, so it precedes the subcommand.
    main(["--lang=PT", "domains"])

    assert "lang=PT" in str(responses.calls[0].request.url)


@responses.activate
@pytest.mark.parametrize("ids", [["1,2"], ["[1,2]"], ["1", "2"]])
def test_cli_series_accepts_comma_separated_ids(base_url, series_meta, ids):
    """This function checks that ``bpstat series 1,2`` (a tuple for Fire) asks for both ids."""
    responses.get(
        f"{base_url}/series/",
        json=[dict(series_meta, id=1), dict(series_meta, id=2)],
    )

    result = main(["series", *ids])

    assert set(result) == {1, 2}
    assert "series_ids=1%2C2" in str(responses.calls[0].request.url)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["series", "abc"], "series ids must be whole numbers"),
        (["series", "1.5"], "series ids must be whole numbers"),
        (
            ["update-csv", "x.csv", "1", "--lookback-days", "x"],
            "--lookback-days must be a whole number",
        ),
    ],
)
def test_cli_invalid_arguments_exit_cleanly(argv, message, capsys, tmp_path):
    """This function checks that a malformed id or ``--lookback-days`` prints an error, no traceback."""
    argv = [str(tmp_path / a) if a.endswith(".csv") else a for a in argv]

    with pytest.raises(SystemExit) as info:
        main(argv)

    assert info.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: ")
    assert message in err
    assert "Traceback" not in err


@responses.activate
def test_cli_network_error_exits_cleanly(base_url, capsys):
    """This function checks that an offline run (connection error) prints a one-line error, exit code 1."""
    responses.get(
        f"{base_url}/domains/", body=requests.ConnectionError("network is down")
    )

    with pytest.raises(SystemExit) as info:
        main(["domains"])

    assert info.value.code == 1
    # Connection errors are retried (a WARNING each) before the error line.
    err = capsys.readouterr().err
    assert err.splitlines()[-1].startswith("Error: ")
    assert "network is down" in err
    assert len(responses.calls) == 5


@responses.activate
def test_cli_unwritable_output_exits_cleanly(
    base_url, series_meta, jsonstat_payload, tmp_path, capsys
):
    """This function checks that an output path in a missing folder prints a one-line error, exit code 1."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    output = tmp_path / "missing" / "vat.csv"

    with pytest.raises(SystemExit) as info:
        main(["to-csv", str(output), "88877"])

    assert info.value.code == 1
    assert capsys.readouterr().err.startswith("Error: ")


def test_cli_unknown_command_errors():
    """This function checks that an unknown subcommand makes Fire exit (FireExit is a SystemExit)."""
    with pytest.raises(SystemExit):
        main(["nonexistent"])


@responses.activate
def test_cli_api_error_exits_cleanly(base_url, capsys):
    """This function checks that an API failure prints a one-line error and exits with code 1."""
    responses.get(f"{base_url}/domains/", status=500, body="boom")

    with pytest.raises(SystemExit) as info:
        main(["domains"])

    assert info.value.code == 1
    # A 500 is retried (a WARNING each) before the error line.
    assert capsys.readouterr().err.splitlines()[-1].startswith("Error: ")


@responses.activate
def test_console_script_exits_zero_on_success(base_url, monkeypatch, capsys):
    """
    This function checks that the console entry returns ``None``, so ``sys.exit(cli())`` exits 0.

    The generated script runs ``sys.exit(cli())``; a non-``None`` value there
    would be printed to stderr and make the process exit 1.
    """
    responses.get(f"{base_url}/domains/", json=[{"id": 1, "label": "Finance"}])
    monkeypatch.setattr("sys.argv", ["bpstat", "domains"])

    with pytest.raises(SystemExit) as info:
        raise SystemExit(cli.cli())

    assert info.value.code is None
    out, err = capsys.readouterr()
    assert "Finance" in out
    assert "Finance" not in err


@responses.activate
def test_console_script_exits_one_on_error(base_url, monkeypatch, capsys):
    """This function checks that the console entry still exits 1 with a one-line error on an API failure."""
    responses.get(f"{base_url}/domains/", status=500, body="boom")
    monkeypatch.setattr("sys.argv", ["bpstat", "domains"])

    with pytest.raises(SystemExit) as info:
        cli.cli()

    assert info.value.code == 1
    assert capsys.readouterr().err.splitlines()[-1].startswith("Error: ")


def test_console_script_points_at_cli():
    """This function checks that ``[project.scripts]`` names :func:`bpstat.cli.cli`, not ``main``."""
    import tomllib  # For reading pyproject.toml
    from pathlib import Path  # For the pyproject.toml path

    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    scripts = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts == {"bpstat": "bpstat.cli:cli"}


def test_python_m_runs_the_cli():
    """This function checks that ``python -m bpstat`` dispatches to the same :func:`bpstat.cli.cli`."""
    from bpstat import __main__ as entry  # For the __main__ module

    assert entry.cli is cli.cli


def test_cli_to_excel_writes_formulas_as_text(monkeypatch, tmp_path):
    """This function checks that ``to-excel`` stores text starting with ``=``, header included, as text."""
    payload = '=HYPERLINK("http://x","y")'
    frame = pd.DataFrame({"=1+1": [payload], "value": [1.5]})
    monkeypatch.setattr(
        BPStatClient, "get_observations", lambda self, *args, **kwargs: frame
    )
    out = tmp_path / "vat.xlsx"

    result = main(["to-excel", str(out), "88877"])

    assert result == f"Wrote 1 rows to {out}"
    sheet = load_workbook(out)["Sheet1"]
    header, cell = sheet["A1"], sheet["A2"]
    assert (header.value, header.data_type) == ("=1+1", "s")
    assert (cell.value, cell.data_type) == (payload, "s")


def test_cli_unexpected_error_is_masked(monkeypatch, capsys):
    """This function checks that an unexpected error exits 1 with its traceback, registered secrets masked."""
    hidden = "s3cr3t-token-value"  # registered below, so it must never be printed
    redact = RedactFilter()
    redact.register(hidden)

    def boom(self):
        """This function fails the way no expected error does, quoting the registered value."""
        msg = f"lost the connection to https://x/?token={hidden}"
        raise RuntimeError(msg)

    monkeypatch.setattr(BPStatClient, "get_domains", boom)
    log = logging.getLogger("bpstat")
    log.addFilter(redact)
    try:
        with pytest.raises(SystemExit) as info:
            main(["domains"])
    finally:
        log.removeFilter(redact)

    assert info.value.code == 1
    err = capsys.readouterr().err
    assert "Traceback" in err
    assert "RuntimeError: lost the connection to https://x/?token=***" in err
    assert hidden not in err
