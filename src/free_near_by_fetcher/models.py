"""Typed data models for the fetcher."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .categories import Category


@dataclass(frozen=True)
class Source:
    """One council layer to fetch for a given category."""

    category: Category
    council: str
    region: str
    url: str


# Optional first-class fields, in the order they appear in GeoJSON properties.
# Each is (dataclass attribute, output property key).
_OPTIONAL_PROPS: tuple[tuple[str, str], ...] = (
    ("hours", "hours"),
    ("fee", "fee"),
    ("free", "free"),
    ("paid", "paid"),
    ("time_limit", "time_limit"),
    ("restriction", "restriction"),
    ("surface", "surface"),
    ("kind", "type"),
    ("description", "description"),
    ("image_url", "image_url"),
    ("website", "website"),
)


@dataclass
class NormalizedFeature:
    """A single amenity, normalized to a WGS84 point + flat properties.

    Beyond the always-present core (``id``/``category``/``name``/``source``/
    ``region``/coordinate), every optional field is a *best-effort* heuristic
    mapping from each council's differently-named attributes. Anything unmapped
    stays in ``extra`` so no source detail is lost. Optional fields are emitted
    into the GeoJSON properties only when set, keeping the artifact compact.
    """

    id: str
    category: Category
    name: str | None
    source: str  # council slug
    region: str
    accessible: bool | None
    lon: float
    lat: float
    hours: str | None = None
    fee: str | None = None
    free: bool | None = None
    paid: bool | None = None
    time_limit: str | None = None
    restriction: str | None = None
    surface: str | None = None
    kind: str | None = None  # a "type"/subtype label (skate style, court sport…)
    description: str | None = None
    image_url: str | None = None
    website: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_geojson(self) -> dict[str, Any]:
        props: dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "name": self.name,
            "source": self.source,
            "region": self.region,
            "accessible": self.accessible,
        }
        for attr, key in _OPTIONAL_PROPS:
            value = getattr(self, attr)
            if value is not None:
                props[key] = value
        props["extra"] = self.extra
        return {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [self.lon, self.lat]},
            "properties": props,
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
    per_category: dict[Category, int] = field(default_factory=dict)
    per_source: dict[str, int] = field(default_factory=dict)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (source_key, err)
    deduped: int = 0
