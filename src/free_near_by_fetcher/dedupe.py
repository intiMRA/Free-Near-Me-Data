"""Spatial de-duplication of same-category points within ~5 metres."""

from __future__ import annotations

import math

from .geo import haversine_m
from .models import NormalizedFeature
from .text import is_similar_name, match_key

DEDUPE_METRES = 5.0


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


def _fill_blanks(listed: NormalizedFeature, duplicate: NormalizedFeature) -> None:
    """A land parcel and the council's park record coincide, but only one has the name."""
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
