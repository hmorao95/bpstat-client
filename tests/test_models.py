"""Tests for the typed data models in :mod:`bpstat.models`."""

from __future__ import annotations

from bpstat.models import Dataset, Domain, Series


def test_domain_from_dict_full():
    """A complete payload populates every :class:`Domain` field."""
    domain = Domain.from_dict(
        {
            "id": "10",  # ids arrive as strings from some endpoints
            "label": "Public finance",
            "short_label": "PF",
            "description": "Government accounts",
            "parent_id": 11,
            "has_series": True,
            "num_series": 42,
            "num_datasets": 3,
        }
    )

    assert domain.id == 10  # coerced to int
    assert domain.parent_id == 11
    assert domain.num_series == 42
    # The original payload is retained verbatim for field access.
    assert domain.raw["short_label"] == "PF"


def test_domain_from_dict_defaults():
    """Missing optional keys fall back to safe defaults."""
    # Only the required id is supplied; everything else should default.
    domain = Domain.from_dict({"id": 1})

    assert not domain.label  # missing text -> ""
    assert domain.parent_id is None  # no parent key -> None
    assert domain.has_series is False  # falsy default, not a KeyError
    assert domain.num_datasets == 0  # missing count -> 0


def test_dataset_from_dict_injects_domain():
    """The owning ``domain_id`` is supplied by the caller, not the payload."""
    dataset = Dataset.from_dict({"id": "abc", "num_series": 7}, domain_id=10)

    assert dataset.id == "abc"
    assert dataset.domain_id == 10
    assert dataset.num_series == 7


def test_series_from_dict_and_primary_domain():
    """Series ids and domain ids are coerced; the first domain is primary."""
    series = Series.from_dict(
        {
            "id": 88877,
            "label": "VAT",
            "dataset_id": "abc123",
            "domain_ids": ["10", "12"],  # mixed/stringy ids
        }
    )

    assert series.id == 88877
    assert series.domain_ids == [10, 12]
    assert series.primary_domain_id == 10


def test_series_primary_domain_none_when_empty():
    """A series with no domains reports ``None`` as its primary domain."""
    series = Series.from_dict({"id": 1, "domain_ids": []})

    # Empty domain list must not raise (no IndexError) — it returns None.
    assert series.primary_domain_id is None


def test_models_are_frozen():
    """Models are immutable, so accidental mutation raises."""
    domain = Domain.from_dict({"id": 1})

    # ``frozen=True`` dataclasses reject attribute assignment.
    try:
        domain.id = 2
    except AttributeError:
        pass
    else:  # pragma: no cover - only runs if immutability breaks
        msg = "Domain should be immutable"
        raise AssertionError(msg)
