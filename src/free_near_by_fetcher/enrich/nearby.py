"""Finds listed amenities near a point, and how alike two records are."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator
from enum import IntEnum

from ..categories import Category
from ..geo import haversine_m
from ..models import NormalizedFeature

SIMILAR_NAME_METRES = 200.0
_CELL_DEGREES = 0.02  # wider than the largest match radius

class Likeness(IntEnum):
    """Evidence that two records are one amenity, strongest first."""

    SAME_NAME = 0
    SIMILAR_NAME = 1
    UNNAMED = 2
    SAME_SPOT_ONLY = 3


class NearbyIndex:
    def __init__(self, features: Iterable[NormalizedFeature]) -> None:
        self._cells: dict[tuple[Category, int, int], list[NormalizedFeature]] = defaultdict(list)
        for feature in features:
            self.add(feature)

    def add(self, feature: NormalizedFeature) -> None:
        self._cells[(feature.category, *_cell(feature.lon, feature.lat))].append(feature)

    def near(
        self, category: Category, lon: float, lat: float
    ) -> Iterator[tuple[float, NormalizedFeature]]:
        cx, cy = _cell(lon, lat)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for feature in self._cells.get((category, cx + dx, cy + dy), ()):
                    yield haversine_m((lon, lat), (feature.lon, feature.lat)), feature


def _cell(lon: float, lat: float) -> tuple[int, int]:
    return int(lon // _CELL_DEGREES), int(lat // _CELL_DEGREES)
