from __future__ import annotations

import pytest

from free_near_by_fetcher.geo import contains, haversine_m, representative_point

LON, LAT = 174.7633, -36.8485


@pytest.mark.parametrize("metres", [1, 3, 10, 100, 1000])
def test_small_polygon_in_degrees_keeps_its_position(metres: float) -> None:
    d = metres / 111_320
    ring = [[LON, LAT], [LON + d, LAT], [LON + d, LAT + d], [LON, LAT + d], [LON, LAT]]
    point = representative_point({"type": "Polygon", "coordinates": [ring]}, 4326)
    assert point is not None
    assert haversine_m(point, (LON + d / 2, LAT + d / 2)) < 0.1


def test_crescent_pin_is_inside_the_crescent() -> None:
    ring = [[0, 0], [4, 0], [4, 1], [1, 1], [1, 3], [4, 3], [4, 4], [0, 4], [0, 0]]
    point = representative_point({"type": "Polygon", "coordinates": [ring]}, 4326)
    assert point is not None
    assert contains([ring], *point)
