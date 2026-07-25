"""Spatial de-duplication of same-category points within ~5 metres."""

from __future__ import annotations

import math

from .geo import haversine_m
from .models import NormalizedFeature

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

    def is_duplicate(self, feat: NormalizedFeature) -> bool:
        cat, cx, cy = self._cell(feat.category, feat.lon, feat.lat)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in self._buckets.get((cat, cx + dx, cy + dy), ()):
                    if haversine_m((feat.lon, feat.lat), (other.lon, other.lat)) <= (
                        self.radius_m
                    ):
                        return True
        return False

    def add(self, feat: NormalizedFeature) -> None:
        self._buckets.setdefault(self._cell(feat.category, feat.lon, feat.lat), []).append(
            feat
        )


def dedupe(features: list[NormalizedFeature], radius_m: float = DEDUPE_METRES) -> tuple[
    list[NormalizedFeature], int
]:
    """Return (kept_features, removed_count)."""
    deduper = Deduper(radius_m)
    kept: list[NormalizedFeature] = []
    removed = 0
    for feat in features:
        if deduper.is_duplicate(feat):
            removed += 1
            continue
        deduper.add(feat)
        kept.append(feat)
    return kept, removed
