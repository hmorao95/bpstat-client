"""
This module tests :class:`bpstat.BPStatClient` using mocked HTTP responses.

Every network call is intercepted with the ``responses`` library, so the suite
runs fully offline and deterministically.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For a non-JSON error body
from typing import TYPE_CHECKING  # For the type-checking guard
from urllib.parse import parse_qs, urlparse  # For the series ids a request asked for

import pytest  # For raises and fixtures
import requests  # For a caller-supplied session
import responses  # For mocking the HTTP API

from bpstat import (
    BPStatClient,  # For the client under test
    SeriesNotFoundError,  # For checking unknown series ids
)
from bpstat.exceptions import BPStatHTTPError  # For checking HTTP errors

if TYPE_CHECKING:
    from typing import Any  # For loose client options


@responses.activate
def test_get_domains_parses_models(base_url):
    """This function checks that ``get_domains`` maps each JSON object to a :class:`Domain`."""
    responses.get(
        f"{base_url}/domains/",
        json=[{"id": 10, "label": "Public finance", "has_series": True}],
    )

    domains = BPStatClient().get_domains()

    assert len(domains) == 1
    assert domains[0].id == 10
    assert domains[0].has_series is True


def _datasets_collection(base_url, *extensions):
    """
    This function builds a dataset listing in the API's shape, a JSON-stat collection.

    Args:
        base_url (str): The API base URL.
        *extensions (dict): The ``extension`` of each dataset (id, series count).

    Returns:
        dict: The decoded answer of ``/domains/10/datasets/``.
    """
    url = f"{base_url}/domains/10/datasets/"
    items = [
        {
            "label": f"Dataset {extension['id']}",
            "class": "dataset",
            "href": f"{url}{extension['id']}?lang=EN",
            "extension": {**extension, "obs_updated_at": "2026-01-02T10:00:00Z"},
        }
        for extension in extensions
    ]
    return {
        "version": "2.0",
        "href": f"{url}?lang=EN",
        "link": {"item": items},
        "class": "collection",
    }


@responses.activate
def test_get_datasets_of_a_domain_without_datasets(base_url):
    """This function checks that a collection without links gives an empty list."""
    responses.get(
        f"{base_url}/domains/10/datasets/", json=_datasets_collection(base_url)
    )

    assert BPStatClient().get_datasets(10) == []


@responses.activate
def test_get_datasets_injects_domain_id(base_url):
    """This function checks that ``get_datasets`` stamps the owning ``domain_id`` onto each dataset."""
    responses.get(
        f"{base_url}/domains/10/datasets/",
        json=_datasets_collection(
            base_url,
            {"id": "abc123", "num_series": 5},
            {"id": "def456", "num_series": 8},
        ),
    )

    datasets = BPStatClient().get_datasets(10)

    assert [d.id for d in datasets] == ["abc123", "def456"]
    assert [d.num_series for d in datasets] == [5, 8]
    assert datasets[0].label == "Dataset abc123"
    # The API payload does not echo the domain, so the client fills it in.
    assert datasets[0].domain_id == 10


@responses.activate
def test_get_series_accepts_single_id(base_url, series_meta):
    """This function checks that a scalar id is normalised into a one-element request and result."""
    responses.get(f"{base_url}/series/", json=[series_meta])

    series = BPStatClient().get_series(88877)

    assert [s.id for s in series] == [88877]
    # The scalar id must reach the API as the ``series_ids`` query parameter.
    assert "series_ids=88877" in str(responses.calls[0].request.url)


@responses.activate
def test_get_series_one(base_url, series_meta):
    """This function checks that ``get_series_one`` returns the record whose id matches the request."""
    responses.get(f"{base_url}/series/", json=[series_meta])

    series = BPStatClient().get_series_one(88877)

    assert series.id == 88877
    assert series.primary_domain_id == 10


@responses.activate
def test_get_series_one_missing_raises(base_url):
    """This function checks that an empty metadata response surfaces as :class:`SeriesNotFoundError`."""
    responses.get(f"{base_url}/series/", json=[])

    with pytest.raises(SeriesNotFoundError):
        BPStatClient().get_series_one(999)


@responses.activate
def test_get_observations_happy_path(base_url, series_meta, jsonstat_payload):
    """This function checks that metadata is resolved, then the cube is fetched and tidied."""
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    frame = BPStatClient().get_observations(88877)

    assert frame["series_id"].unique().tolist() == [88877]
    assert frame["value"].tolist() == [100.0, 200.0]
    assert list(frame.columns) == [
        "series_id",
        "series_label",
        "reference_date",
        "value",
    ]


def _requested_ids(url):
    """This function returns the ``series_ids`` a request URL asked for."""
    return parse_qs(urlparse(url).query)["series_ids"][0].split(",")


@responses.activate
def test_get_series_requests_at_most_100_ids_at_a_time(base_url, series_meta):
    """This function checks that more than 100 ids go out in chunks of 100 (the API's limit), combined."""
    ids = list(range(1, 251))

    def reply(request):
        """This function echoes one metadata record per requested id, rejecting long lists."""
        requested = _requested_ids(request.url)
        if len(requested) > 100:
            return 400, {}, '{"detail": "no more than 100 elements"}'
        records = [dict(series_meta, id=int(sid)) for sid in requested]
        return 200, {}, json.dumps(records)

    responses.add_callback(responses.GET, f"{base_url}/series/", callback=reply)

    series = BPStatClient().get_series(ids)

    assert [s.id for s in series] == ids
    sizes = [len(_requested_ids(call.request.url)) for call in responses.calls]
    assert sizes == [100, 100, 50]


@responses.activate
def test_get_observations_multiple_series(
    base_url, series_meta, series_meta_2, jsonstat_payload
):
    """This function checks that two series produce one request each and are concatenated in order."""
    responses.get(f"{base_url}/series/", json=[series_meta, series_meta_2])
    # Both series share dataset ``abc123``; each still triggers its own fetch.
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    frame = BPStatClient().get_observations([88877, 88878])

    # Requested order is preserved across the concatenated frame.
    assert frame["series_id"].tolist() == [88877, 88877, 88878, 88878]
    assert frame["series_label"].iloc[-1] == "Personal income tax"


@responses.activate
def test_get_observations_include_dimensions(base_url, series_meta, jsonstat_payload):
    """This function checks that the ``include_dimensions`` flag is forwarded to the parser."""
    # Add a size-1 non-time dimension that should surface as a column.
    jsonstat_payload["id"] = ["region", "reference_date"]
    jsonstat_payload["size"] = [1, 2]
    jsonstat_payload["dimension"]["region"] = {
        "category": {"index": {"PT": 0}, "label": {"PT": "Portugal"}}
    }
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    frame = BPStatClient().get_observations(88877, include_dimensions=True)

    assert "region" in frame.columns
    assert set(frame["region"]) == {"Portugal"}


@responses.activate
def test_get_observations_unknown_id_raises(base_url):
    """This function checks that requesting observations for an unknown id raises before any cube fetch."""
    responses.get(f"{base_url}/series/", json=[])

    with pytest.raises(SeriesNotFoundError):
        BPStatClient().get_observations(999)


@responses.activate
def test_get_observations_empty_returns_typed_frame(
    base_url, series_meta, jsonstat_payload
):
    """This function checks that when every series yields no rows, an empty typed frame is returned."""
    jsonstat_payload["value"] = []  # No observations at all.
    responses.get(f"{base_url}/series/", json=[series_meta])
    responses.get(f"{base_url}/domains/10/datasets/abc123/", json=jsonstat_payload)

    frame = BPStatClient().get_observations(88877)

    assert frame.empty
    assert list(frame.columns) == [
        "series_id",
        "series_label",
        "reference_date",
        "value",
    ]


@responses.activate
def test_lang_parameter_is_sent(base_url):
    """This function checks that the configured language is attached to every request as ``lang``."""
    responses.get(f"{base_url}/domains/", json=[])

    BPStatClient(lang="PT").get_domains()

    assert "lang=PT" in str(responses.calls[0].request.url)


@responses.activate
def test_http_error_is_wrapped(base_url):
    """This function checks that non-2xx responses raise :class:`BPStatHTTPError` with context."""
    responses.get(f"{base_url}/domains/", status=503, body="unavailable")

    with pytest.raises(BPStatHTTPError) as exc:
        BPStatClient().get_domains()

    assert exc.value.status_code == 503
    # A snippet of the response body is preserved for debugging.
    assert "unavailable" in str(exc.value)


@responses.activate
def test_context_manager_closes(base_url):
    """This function checks that the client is usable as a context manager and yields itself."""
    responses.get(f"{base_url}/domains/", json=[])

    with BPStatClient() as client:
        assert client.get_domains() == []


def test_injected_session_is_not_closed():
    """This function checks that a caller-supplied session is left open when the client is closed."""
    session = requests.Session()
    client = BPStatClient(session=session)

    client.close()

    # Ownership stays with the caller, so the session remains usable.
    assert client._owns_session is False
    assert session.adapters  # not torn down


@responses.activate
def test_base_url_trailing_slash_is_normalised():
    """This function checks that a trailing slash on ``base_url`` does not create a double slash."""
    custom: dict[str, Any] = {"base_url": "https://example.test/api/"}
    responses.get("https://example.test/api/domains/", json=[])

    BPStatClient(**custom).get_domains()

    # ``//domains`` would indicate the trailing slash was not stripped.
    assert "//domains" not in str(responses.calls[0].request.url).replace(
        "https://", ""
    )


def test_repr_shows_language_and_timeout():
    """This function checks that ``repr`` names the language and the timeout."""
    with BPStatClient(lang="PT", timeout=5) as client:
        assert repr(client) == "BPStatClient(lang='PT', timeout=5)"


def test_throttle_is_shared_by_host_and_port():
    """This function checks that clients of one host share a budget; the port is part of the host."""
    with BPStatClient() as client:
        assert client._throttle_key() == "bpstat.bportugal.pt"
    with BPStatClient(base_url="http://localhost:8080/api/") as local:
        assert local.base_url == "http://localhost:8080/api"
        assert local._throttle_key() == "localhost:8080"


@responses.activate
def test_user_agent_of_a_callers_session_is_kept(base_url):
    """This function checks that a caller's own User-Agent is kept; requests' stock one is replaced."""
    responses.get(f"{base_url}/domains/", json=[])
    responses.get(f"{base_url}/domains/", json=[])
    session = requests.Session()
    session.headers["User-Agent"] = "custom/1.0"
    BPStatClient(session=session).get_domains()
    BPStatClient().get_domains()
    assert responses.calls[0].request.headers["User-Agent"] == "custom/1.0"
    agent = responses.calls[1].request.headers["User-Agent"]
    assert agent.startswith("Mozilla/5.0 (compatible; bpstat-client/")


@responses.activate
def test_connection_error_keeps_its_type(base_url):
    """This function checks that a dropped connection, once retries are spent, keeps its requests type."""
    for _ in range(5):
        responses.get(f"{base_url}/domains/", body=requests.ConnectionError("down"))
    with pytest.raises(requests.ConnectionError, match="down"):
        BPStatClient().get_domains()
    assert len(responses.calls) == 5
