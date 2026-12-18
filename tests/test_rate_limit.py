"""This module tests the request limit: one shared throttle gates every request."""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For the callback answers
from typing import TYPE_CHECKING  # For the type-checking guard
from urllib.parse import parse_qs, urlparse  # For the series ids a request asked for

import pytest  # For approximate comparisons and raises
import responses  # For mocking the HTTP API
from wrapkit.http import RateLimitError  # For checking refused rates

from bpstat import BPStatClient  # For the client under test
from bpstat.cli import main  # For running the CLI
from bpstat.client import RATE_LIMIT  # For the stated limit

if TYPE_CHECKING:
    from typing import Any  # For the loose request type


def test_rate_limit_is_one_request_per_second():
    """This function checks that the stated limit is one request per second, marked as the client's choice."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert RATE_LIMIT.source.startswith("no published limit")


@pytest.mark.parametrize("rate", [None, 0])
def test_default_rate_is_the_limit_and_cannot_be_disabled(rate):
    """This function checks that ``None`` and ``0`` mean the limit's rate, never "no throttle"."""
    client = BPStatClient(requests_per_second=rate)

    assert client._throttle.interval == pytest.approx(RATE_LIMIT.interval)


def test_slower_rate_is_allowed():
    """This function checks that a caller may slow down below the limit."""
    client = BPStatClient(requests_per_second=0.5)

    assert client._throttle.interval == pytest.approx(2.0)


def test_faster_rate_raises():
    """This function checks that asking for more than the limit fails at construction."""
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        BPStatClient(requests_per_second=2)


@responses.activate
def test_consecutive_requests_are_spaced(base_url, sleeps):
    """This function checks that a second request waits out the rest of the one-second gap."""
    responses.get(f"{base_url}/domains/", json=[])
    client = BPStatClient()

    client.get_domains()
    client.get_domains()

    assert len(responses.calls) == 2
    assert len(sleeps) == 1
    assert 0.9 < sleeps[0] <= 1.0


@responses.activate
def test_clients_share_one_budget(base_url, sleeps):
    """This function checks that two clients of the same host draw on the same budget."""
    responses.get(f"{base_url}/domains/", json=[])

    BPStatClient().get_domains()
    BPStatClient().get_domains()

    assert len(sleeps) == 1


@responses.activate
def test_series_chunks_are_throttled(base_url, series_meta, sleeps):
    """This function checks that each chunk of 100 series ids is a separate, spaced request."""

    def reply(request: Any) -> tuple[int, dict[str, str], str]:
        """This function echoes one metadata record per requested id."""
        ids = parse_qs(urlparse(request.url).query)["series_ids"][0].split(",")
        return 200, {}, json.dumps([dict(series_meta, id=int(i)) for i in ids])

    responses.add_callback(responses.GET, f"{base_url}/series/", callback=reply)

    BPStatClient().get_series(list(range(1, 251)))

    assert len(responses.calls) == 3
    assert len(sleeps) == 2


@responses.activate
def test_every_attempt_waits_on_the_throttle(base_url, monkeypatch):
    """This function checks that retries go through the throttle like first attempts."""
    responses.get(f"{base_url}/domains/", status=503)
    responses.get(f"{base_url}/domains/", status=502)
    responses.get(f"{base_url}/domains/", json=[])
    client = BPStatClient()
    waits: list[None] = []
    real_wait = client._throttle.wait

    def counting_wait() -> None:
        """This function counts the call, then waits as usual."""
        waits.append(None)
        real_wait()

    monkeypatch.setattr(client._throttle, "wait", counting_wait)

    assert client.get_domains() == []
    assert len(responses.calls) == 3
    assert len(waits) == 3


@responses.activate
def test_retry_after_is_honoured(base_url, sleeps):
    """This function checks that a 429's numeric Retry-After is waited out in full before retrying."""
    responses.get(f"{base_url}/domains/", status=429, headers={"Retry-After": "45"})
    responses.get(f"{base_url}/domains/", json=[])

    assert BPStatClient().get_domains() == []
    assert 45.0 in sleeps
    assert len(responses.calls) == 2


def test_cli_rejects_a_faster_rate(capsys):
    """This function checks that ``--requests-per-second`` above the limit is a clean CLI error."""
    with pytest.raises(SystemExit) as info:
        main(["--requests-per-second", "5", "domains"])

    assert info.value.code == 1
    assert "exceeds the provider's limit" in capsys.readouterr().err


@responses.activate
def test_cli_passes_a_slower_rate(base_url, sleeps):
    """This function checks that a slower CLI rate reaches the client."""
    responses.get(f"{base_url}/domains/", json=[])

    main(["--requests-per-second", "0.5", "domains"])

    assert len(responses.calls) == 1
    assert sleeps == []
