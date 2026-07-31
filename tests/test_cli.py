"""Tests for the ``bpstat`` command-line interface in :mod:`bpstat.__main__`."""

from __future__ import annotations

import pytest
import responses

from bpstat.__main__ import main


@responses.activate
def test_cli_domains(base_url, capsys):
    """``bpstat domains`` prints one ``id<TAB>label`` line per domain."""
    responses.get(
        f"{base_url}/domains/",
        json=[
            {"id": 1, "label": "Public finance"},
            {"id": 2, "label": "External statistics"},
        ],
    )

    exit_code = main(["domains"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "1\tPublic finance" in out
    assert "2\tExternal statistics" in out


@responses.activate
def test_cli_series(base_url, series_meta, capsys):
    """``bpstat series <id>`` prints the label and description."""
    responses.get(f"{base_url}/series/", json=[series_meta])

    exit_code = main(["series", "88877"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "88877\tValue added tax" in out
    assert "Budget outturn: VAT" in out


@responses.activate
def test_cli_observations_to_stdout(base_url, series_meta, jsonstat_payload, capsys):
    """Without ``--output``, observations are streamed as CSV to stdout."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    exit_code = main(["observations", "88877"])

    out = capsys.readouterr().out
    assert exit_code == 0
    # Header plus the two observation rows are present.
    assert "series_id,series_label,reference_date,value" in out
    assert out.count("88877") == 2


@responses.activate
def test_cli_observations_to_file(
    base_url, series_meta, jsonstat_payload, tmp_path, capsys
):
    """With ``--output``, observations are written to the given CSV path."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)
    out_path = tmp_path / "vat.csv"

    exit_code = main(["observations", "88877", "--output", str(out_path)])

    assert exit_code == 0
    assert out_path.exists()
    # The row count is reported on stderr, not stdout.
    assert "Wrote 2 rows" in capsys.readouterr().err


@responses.activate
def test_cli_lang_flag_is_forwarded(base_url):
    """The global ``--lang`` flag reaches the underlying request."""
    responses.get(f"{base_url}/domains/", json=[])

    main(["--lang", "PT", "domains"])

    assert "lang=PT" in responses.calls[0].request.url


def test_cli_requires_subcommand():
    """Invoking the CLI with no subcommand exits with an error."""
    # argparse raises SystemExit(2) when a required subcommand is missing.
    with pytest.raises(SystemExit):
        main([])
