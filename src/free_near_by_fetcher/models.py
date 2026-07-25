"""Typed data models for the fetcher."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Source:
    """One council layer to fetch for a given category."""

    category: str
    council: str
    region: str
    url: str


@dataclass
class NormalizedFeature:
    """A single amenity, normalized to a WGS84 point + flat properties."""

    id: str
    category: str
    name: str | None
    source: str  # council slug
    region: str
    accessible: bool | None
    lon: float
    lat: float
    extra: dict[str, Any] = field(default_factory=dict)

    def to_geojson(self) -> dict[str, Any]:
        return {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [self.lon, self.lat]},
            "properties": {
                "id": self.id,
                "category": self.category,
                "name": self.name,
                "source": self.source,
                "region": self.region,
                "accessible": self.accessible,
                "extra": self.extra,
            },
        }


@dataclass
class FetchResult:
    """Outcome of fetching a single :class:`Source`."""

    source: Source
    features: list[NormalizedFeature] = field(default_factory=list)
    raw_count: int = 0
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class RunSummary:
    """Aggregate stats for a whole run, for the CLI summary print-out."""

    total: int = 0
    per_category: dict[str, int] = field(default_factory=dict)
    per_source: dict[str, int] = field(default_factory=dict)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (source_key, err)
    deduped: int = 0
