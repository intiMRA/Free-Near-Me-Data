"""Spatial de-duplication of same-category points within ~5 metres."""

from __future__ import annotations

import math

from .categories import Category
from .geo import haversine_m
from .models import NormalizedFeature
from .text import is_similar_name, match_key

DEDUPE_METRES = 5.0

# Councils record each fitness station, track segment and picnic table as its own asset.
_LISTED_IN_PARTS = frozenset({Category.OUTDOOR_FITNESS, Category.WALKING_TRACKS, Category.PICNIC_AREAS})
_PART_METRES = 300.0


class Deduper:
    """Drops points of the same category within ``radius_m`` of a kept point.

    Uses a coarse spatial hash (cells ~= the dedupe radius) and only compares
    against the 3x3 neighbourhood of cells, so it stays near-linear even for
    tens of thousands of points.
    """

    def __init__(self, radius_m: float = DEDUPE_METRES) -> None:
        self.radius_m = radius_m
        self._deg_lat = radius_m / 111_320.0
        self._buckets: dict[tuple[str, int, int], list[NormalizedFeature]] = {}

    def _cell(self, category: str, lon: float, lat: float) -> tuple[str, int, int]:
        deg_lon = self.radius_m / (111_320.0 * max(0.01, math.cos(math.radians(lat))))
        return (
            category,
            int(math.floor(lon / max(deg_lon, 1e-9))),
            int(math.floor(lat / max(self._deg_lat, 1e-9))),
        )

    def find_duplicate(self, feat: NormalizedFeature) -> NormalizedFeature | None:
        cat, cx, cy = self._cell(feat.category, feat.lon, feat.lat)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in self._buckets.get((cat, cx + dx, cy + dy), ()):
                    if haversine_m((feat.lon, feat.lat), (other.lon, other.lat)) <= (
                        self.radius_m
                    ):
                        return other
        return None

    def add(self, feat: NormalizedFeature) -> None:
        self._buckets.setdefault(self._cell(feat.category, feat.lon, feat.lat), []).append(
            feat
        )


def with_unique_ids(features: list[NormalizedFeature]) -> list[NormalizedFeature]:
    """Suffix any repeated id with its position, since clients key on it."""
    seen: set[str] = set()
    for feat in features:
        if feat.id in seen:
            feat.id = f"{feat.id}:{feat.lon:.6f},{feat.lat:.6f}"
        while feat.id in seen:
            feat.id += "+"
        seen.add(feat.id)
    return features


# What a dropped duplicate can still tell about the kept record.
_FACTS = ("accessible", "hours", "fee", "free", "paid", "time_limit", "restriction", "surface")
_IDENTITY = ("name", "kind", "description", "website")
_PHOTO = ("image_url", "image_credit")
_CREDIT_SEPARATOR = " · "


def _joint_credit(*publishers: str | None) -> str | None:
    """Everyone whose details a merged record may use, each named once."""
    names = [name for p in publishers if p for name in p.split(_CREDIT_SEPARATOR)]
    return _CREDIT_SEPARATOR.join(dict.fromkeys(names)) or None


def _fill_blanks(listed: NormalizedFeature, duplicate: NormalizedFeature) -> None:
    """A land parcel and the council's park record coincide, but only one has the name."""
    listed.publisher = _joint_credit(listed.publisher, duplicate.publisher)
    is_same_place = (
        not listed.name
        or not duplicate.name
        or is_similar_name(match_key(listed.name), match_key(duplicate.name))
    )
    for attr in _FACTS + (_IDENTITY if is_same_place else ()):
        if getattr(listed, attr) is None:
            setattr(listed, attr, getattr(duplicate, attr))
    if not is_same_place:
        return
    if listed.image_url is None:
        for attr in _PHOTO:
            setattr(listed, attr, getattr(duplicate, attr))
    listed.extra = duplicate.extra | listed.extra


def _is_same_text(one: str | None, other: str | None) -> bool:
    """Different descriptions mean different tracks that share an area's name."""
    return not one or not other or one == other


def merge_parts(features: list[NormalizedFeature]) -> list[NormalizedFeature]:
    """Keep one pin per 300 m of a named fitness trail, track or picnic area, not one per asset."""
    kept: list[NormalizedFeature] = []
    parts: dict[tuple[str, Category, str], list[NormalizedFeature]] = {}
    for feat in features:
        if feat.name and feat.category in _LISTED_IN_PARTS:
            same_name = parts.setdefault((feat.source, feat.category, feat.name), [])
            here = (feat.lon, feat.lat)
            whole = next(
                (
                    other
                    for other in same_name
                    if haversine_m(here, (other.lon, other.lat)) <= _PART_METRES
                    and _is_same_text(other.description, feat.description)
                ),
                None,
            )
            if whole is not None:
                _fill_blanks(whole, feat)
                continue
            same_name.append(feat)
        kept.append(feat)
    return kept


def dedupe(features: list[NormalizedFeature], radius_m: float = DEDUPE_METRES) -> tuple[
    list[NormalizedFeature], int
]:
    """Return (kept_features, removed_count); a kept feature absorbs its duplicates' details."""
    deduper = Deduper(radius_m)
    kept: list[NormalizedFeature] = []
    removed = 0
    for feat in features:
        listed = deduper.find_duplicate(feat)
        if listed is not None:
            _fill_blanks(listed, feat)
            removed += 1
            continue
        deduper.add(feat)
        kept.append(feat)
    return kept, removed
