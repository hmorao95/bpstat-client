"""Typed data models for BPstat API resources.

These are thin, immutable views over the JSON returned by the BPstat REST API.
Each model keeps the raw payload in :attr:`raw` so callers can reach fields that
are not surfaced as attributes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Domain:
    """A BPstat statistical domain (a top-level thematic grouping of series)."""

    id: int
    label: str
    short_label: str
    description: str
    parent_id: int | None
    has_series: bool
    num_series: int
    num_datasets: int
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Domain:
        """Build a :class:`Domain` from an API payload.

        Args:
            data: A single domain object from ``/domains/``.

        Returns:
            The parsed domain.
        """
        return cls(
            # Some endpoints return ids as strings; normalise to int here.
            id=int(data["id"]),
            # Text fields default to "" so downstream string ops never see None.
            label=data.get("label", ""),
            short_label=data.get("short_label", ""),
            description=data.get("description", ""),
            # Top-level domains have no parent, so leave this None when absent.
            parent_id=data.get("parent_id"),
            has_series=bool(data.get("has_series")),
            num_series=int(data.get("num_series", 0)),
            num_datasets=int(data.get("num_datasets", 0)),
            # Stash the untouched payload for fields not surfaced as attributes.
            raw=data,
        )


@dataclass(frozen=True, slots=True)
class Dataset:
    """A dataset that groups series sharing the same dimensional structure."""

    id: str
    label: str
    domain_id: int
    num_series: int
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any], domain_id: int) -> Dataset:
        """Build a :class:`Dataset` from an API payload.

        Args:
            data: A single dataset object from ``/domains/{id}/datasets/``.
            domain_id: The owning domain id (not always echoed in the payload).

        Returns:
            The parsed dataset.
        """
        return cls(
            # Dataset ids are opaque hex strings; keep them as-is (as str).
            id=str(data["id"]),
            label=data.get("label", ""),
            # The datasets endpoint omits the owning domain, so it is passed in.
            domain_id=domain_id,
            num_series=int(data.get("num_series", 0)),
            raw=data,
        )


@dataclass(frozen=True, slots=True)
class Series:
    """Metadata describing a single BPstat time series."""

    id: int
    label: str
    short_label: str
    description: str
    dataset_id: str
    domain_ids: list[int]
    obs_updated_at: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Series:
        """Build a :class:`Series` from an API payload.

        Args:
            data: A single series object from ``/series/``.

        Returns:
            The parsed series metadata.
        """
        return cls(
            id=int(data["id"]),
            label=data.get("label", ""),
            short_label=data.get("short_label", ""),
            description=data.get("description", ""),
            dataset_id=str(data.get("dataset_id", "")),
            # A series can belong to several domains; coerce each id to int.
            domain_ids=[int(d) for d in data.get("domain_ids", [])],
            # ISO timestamp of the latest observation refresh; may be absent.
            obs_updated_at=data.get("obs_updated_at"),
            raw=data,
        )

    @property
    def primary_domain_id(self) -> int | None:
        """The first domain id, or ``None`` when the series has none."""
        # Observations are fetched under one domain; the first is the canonical one.
        return self.domain_ids[0] if self.domain_ids else None
