"""Named areas such as parks, and which of them a point is inside."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from ..geo import contains

Ring = list[list[float]]

_CELL_DEGREES = 0.02


@dataclass(frozen=True)
class NamedArea:
    name: str
    rings: list[Ring]

    def contains(self, lon: float, lat: float) -> bool:
        return contains(self.rings, lon, lat)

    def bounds(self) -> tuple[float, float, float, float]:
        points = [p for ring in self.rings for p in ring]
        lons, lats = [p[0] for p in points], [p[1] for p in points]
        return min(lons), min(lats), max(lons), max(lats)


class AreaIndex:
    def __init__(self, areas: Iterable[NamedArea]) -> None:
        self._cells: dict[tuple[int, int], list[tuple[float, NamedArea]]] = defaultdict(list)
        for area in areas:
            west, south, east, north = area.bounds()
            size = (east - west) * (north - south)
            for cx in range(_cell(west), _cell(east) + 1):
                for cy in range(_cell(south), _cell(north) + 1):
                    self._cells[cx, cy].append((size, area))

    def smallest_containing(self, lon: float, lat: float) -> NamedArea | None:
        """The most specific area: the garden within the regional park."""
        candidates = sorted(self._cells.get((_cell(lon), _cell(lat)), ()), key=lambda c: c[0])
        return next((area for _, area in candidates if area.contains(lon, lat)), None)


def _cell(degrees: float) -> int:
    return int(degrees // _CELL_DEGREES)
