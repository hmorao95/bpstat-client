"""
This module tests the library's logging and the CLI's ``--log-level`` / ``--log-file``.

HTTP is mocked with ``responses`` and log files live under ``tmp_path``, so
nothing touches the network or the home directory.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import logging  # For the package logger and log levels
from typing import TYPE_CHECKING, Any  # For the type-checking guard and loose types

import colorlog  # For recognising the coloured console formatter
import pytest  # For log capture and fixtures
import responses  # For mocking the HTTP API

from bpstat import BPStatClient  # For the client under test
from bpstat.cli import (
    _CLI_HANDLER_FLAG,  # For finding the CLI's handlers
    _configure_logging,  # For the logging set-up under test
    main,  # For running commands
)

if TYPE_CHECKING:
    from pathlib import Path  # For annotating the temporary folder


def _mock_observations(
    base_url: str, meta: dict[str, Any], cube: dict[str, Any]
) -> None:
    """This function registers the metadata and observation endpoints for one series."""
    responses.get(f"{base_url}/series/", json=[meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=cube)


# --------------------------------------------------------------------------- #
# Library
# --------------------------------------------------------------------------- #


def test_library_is_silent_by_default() -> None:
    """This function checks that importing the package only attaches a NullHandler to its logger."""
    log = logging.getLogger("bpstat")
    assert any(isinstance(h, logging.NullHandler) for h in log.handlers)


@responses.activate
def test_request_and_status_are_logged(
    base_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that each GET logs the path, the query, the HTTP status and the elapsed time."""
    responses.get(f"{base_url}/domains/", json=[])
    with caplog.at_level(logging.DEBUG, logger="bpstat"):
        BPStatClient().get_domains()
    assert "GET /domains/ lang=EN" in caplog.text
    assert "HTTP 200 for /domains/ in" in caplog.text


@responses.activate
def test_get_observations_logs_summary(
    base_url: str,
    series_meta: dict[str, Any],
    jsonstat_payload: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that get_observations logs each series at DEBUG and a summary at INFO."""
    _mock_observations(base_url, series_meta, jsonstat_payload)
    with caplog.at_level(logging.DEBUG, logger="bpstat"):
        BPStatClient().get_observations(88877)
    assert "Series 88877: 2 observations" in caplog.text
    info = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert "Fetched 2 observations for 1 series" in info


@responses.activate
def test_to_csv_logs_the_write(
    base_url: str,
    series_meta: dict[str, Any],
    jsonstat_payload: dict[str, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that exporting a file logs the row count and path at INFO."""
    _mock_observations(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "vat.csv"
    with caplog.at_level(logging.INFO, logger="bpstat"):
        BPStatClient().to_csv(path, 88877)
    assert f"Wrote 2 rows to {path}" in caplog.text


@responses.activate
def test_update_csv_logs_each_outcome(
    base_url: str,
    series_meta: dict[str, Any],
    jsonstat_payload: dict[str, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that update_csv logs creating the file, then finding nothing new."""
    _mock_observations(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"
    client = BPStatClient()
    with caplog.at_level(logging.INFO, logger="bpstat"):
        client.update_csv(path, 88877)
        client.update_csv(path)
    assert f"Created {path} with 2 rows" in caplog.text
    assert f"{path} is already up to date" in caplog.text


@responses.activate
def test_update_csv_logs_the_upsert(
    base_url: str,
    series_meta: dict[str, Any],
    jsonstat_payload: dict[str, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that when new observations arrive, update_csv logs how many it upserted."""
    _mock_observations(base_url, series_meta, jsonstat_payload)
    path = tmp_path / "tax.csv"
    path.write_text(
        "series_id,series_label,reference_date,value\n"
        "88877,Value added tax,2020-01-01,100.0\n",
        encoding="utf-8",
    )
    with caplog.at_level(logging.INFO, logger="bpstat"):
        BPStatClient().update_csv(path)
    assert f"Added or revised 1 observations in {path} (2 rows total)" in caplog.text


# --------------------------------------------------------------------------- #
# _configure_logging
# --------------------------------------------------------------------------- #


def test_configure_logging_rejects_unknown_level() -> None:
    """This function checks that a misspelled level is a clear error, not a silent default."""
    with pytest.raises(ValueError, match="log_level must be one of"):
        _configure_logging("loud")


def test_configure_logging_does_not_stack_handlers() -> None:
    """This function checks that reconfiguring replaces the CLI handlers instead of adding more."""
    _configure_logging("INFO")
    _configure_logging("DEBUG")
    log = logging.getLogger("bpstat")
    ours = [h for h in log.handlers if getattr(h, _CLI_HANDLER_FLAG, False)]
    assert len(ours) == 1
    assert log.level == logging.DEBUG


def test_configure_logging_console_goes_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that console log lines go to stderr so stdout stays pipeable."""
    _configure_logging("INFO")
    logging.getLogger("bpstat").info("hello from the log")
    captured = capsys.readouterr()
    assert "hello from the log" in captured.err
    assert "hello from the log" not in captured.out


def test_configure_logging_file_gets_debug(tmp_path: Path) -> None:
    """This function checks that the log file records DEBUG lines even when the console is quieter."""
    log_file = tmp_path / "run.log"
    _configure_logging("WARNING", str(log_file))
    logging.getLogger("bpstat").debug("detail for the file")
    text = log_file.read_text(encoding="utf-8")
    assert "bpstat - DEBUG - detail for the file" in text


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "command",
    [
        ["--log-level", "info", "domains"],
        ["domains", "--log-level", "info"],
    ],
)
@responses.activate
def test_cli_log_level_flag(
    command: list[str], base_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that --log-level works before or after the subcommand."""
    responses.get(f"{base_url}/domains/", json=[{"id": 1, "label": "x"}])
    assert main(command) == {1: "x"}
    assert logging.getLogger("bpstat").level == logging.INFO
    # Log lines never land on stdout.
    assert "INFO" not in capsys.readouterr().out


@responses.activate
def test_cli_is_quiet_by_default(
    base_url: str,
    series_meta: dict[str, Any],
    jsonstat_payload: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """This function checks that without --log-level the CLI prints no log lines (WARNING threshold)."""
    _mock_observations(base_url, series_meta, jsonstat_payload)
    main(["observations", "88877"])
    assert "Fetched" not in capsys.readouterr().err


@responses.activate
def test_cli_log_file_gets_the_run(
    base_url: str,
    series_meta: dict[str, Any],
    jsonstat_payload: dict[str, Any],
    tmp_path: Path,
) -> None:
    """This function checks that --log-file appends the full DEBUG log of a command."""
    _mock_observations(base_url, series_meta, jsonstat_payload)
    log_file = tmp_path / "bpstat.log"
    main(["observations", "88877", "--log-file", str(log_file)])
    text = log_file.read_text(encoding="utf-8")
    assert "bpstat - DEBUG - GET /series/" in text
    assert "bpstat - INFO - Fetched 2 observations for 1 series" in text


@responses.activate
def test_main_writes_traceback_to_log_file(base_url: str, tmp_path: Path) -> None:
    """This function checks that on an expected error the log file keeps the full traceback."""
    responses.get(f"{base_url}/domains/", status=500, body="boom")
    log_file = tmp_path / "bpstat.log"
    with pytest.raises(SystemExit):
        main(["--log-file", str(log_file), "domains"])
    text = log_file.read_text(encoding="utf-8")
    assert "Command failed" in text
    assert "Traceback" in text


def test_log_file_has_no_color_codes(tmp_path: Path) -> None:
    """This function checks that a traceback colored on the console reaches the log file without ANSI codes."""
    log_file = tmp_path / "color.log"
    _configure_logging("DEBUG", str(log_file))
    log = logging.getLogger("bpstat")
    for handler in log.handlers:
        if isinstance(handler.formatter, colorlog.ColoredFormatter):
            handler.formatter.force_color = True

    def fail() -> None:
        msg = "test failure"
        raise RuntimeError(msg)

    try:
        fail()
    except RuntimeError as exc:
        log.debug("with traceback", exc_info=exc)
    text = log_file.read_text(encoding="utf-8")
    assert "RuntimeError: test failure" in text
    assert "\x1b[" not in text
