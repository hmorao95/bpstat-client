"""Tests for the fire-powered ``bpstat`` CLI in :mod:`bpstat.__main__`.

``main(argv)`` returns whatever the invoked subcommand returns (Fire also
prints it), so the tests assert on those return values plus the mocked request
URLs rather than on Fire's stdout formatting.
"""

from __future__ import annotations

import pytest
import responses

from bpstat.__main__ import main


@responses.activate
def test_cli_domains(base_url):
    """``bpstat domains`` returns an ``{id: label}`` mapping."""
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
    """``bpstat series <id>`` returns ``{id: "label - description"}``."""
    responses.get(f"{base_url}/series/", json=[series_meta])

    # Fire parses the positional "88877" token into an int for *series_ids.
    result = main(["series", "88877"])

    assert result == {88877: "Value added tax - Budget outturn: VAT"}


@responses.activate
def test_cli_observations_to_stdout(base_url, series_meta, jsonstat_payload):
    """Without ``--output``, observations come back as CSV text."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    result = main(["observations", "88877"])

    # The returned string is the CSV Fire would print: header + two rows.
    assert "series_id,series_label,reference_date,value" in result
    assert result.count("88877") == 2


@responses.activate
def test_cli_to_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """``bpstat to-csv PATH IDS`` writes a CSV and returns a status line."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    out_path = tmp_path / "vat.csv"

    # Fire maps the hyphenated command "to-csv" to the to_csv method.
    result = main(["to-csv", str(out_path), "88877"])

    assert out_path.exists()
    assert "Wrote 2 rows" in result


@responses.activate
def test_cli_update_csv(base_url, series_meta, jsonstat_payload, tmp_path):
    """``bpstat update-csv`` reports how many observations it added."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    path = tmp_path / "tax.csv"

    result = main(["update-csv", str(path), "88877"])

    assert path.exists()
    assert "Added 2 observations" in result


@responses.activate
def test_cli_observations_dimensions_flag(base_url, series_meta, jsonstat_payload):
    """The ``--dimensions`` boolean flag adds non-time dimension columns."""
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
def test_cli_lang_flag_is_forwarded(base_url):
    """The constructor ``--lang`` flag reaches the outgoing request."""
    responses.get(f"{base_url}/domains/", json=[])

    # --lang is a class-constructor flag, so it precedes the subcommand.
    main(["--lang=PT", "domains"])

    assert "lang=PT" in str(responses.calls[0].request.url)


def test_cli_unknown_command_errors():
    """An unknown subcommand makes Fire exit (FireExit is a SystemExit)."""
    with pytest.raises(SystemExit):
        main(["nonexistent"])


@responses.activate
def test_cli_api_error_exits_cleanly(base_url, capsys):
    """An API failure prints a one-line error and exits with code 1."""
    responses.get(f"{base_url}/domains/", status=500, body="boom")

    with pytest.raises(SystemExit) as info:
        main(["domains"])

    assert info.value.code == 1
    assert capsys.readouterr().err.startswith("Error: ")
