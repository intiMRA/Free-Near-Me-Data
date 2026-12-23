"""Regional-council lookup for national sources that have no council of their own."""

from __future__ import annotations

from typing import Any

from ..config import UNKNOWN_REGION
from .areas import NamedArea
from .http_cache import CachedJsonClient

_REGIONS_URL = (
    "https://services2.arcgis.com/vKb0s8tBIA3bdocZ/arcgis/rest/services/"
    "Regional_Council_2023/FeatureServer/0/query"
)
_NAME_FIELD = "REGC2023_V1_00_NAME_ASCII"
_OUTSIDE_REGIONS = "Area Outside Region"
# ~200 m of boundary simplification keeps the polygons small.
_SIMPLIFY_DEGREES = "0.002"

def fetch_regions(client: CachedJsonClient) -> list[NamedArea]:
    data = client.get(
        _REGIONS_URL,
        {
            "where": "1=1",
            "outFields": _NAME_FIELD,
            "outSR": "4326",
            "maxAllowableOffset": _SIMPLIFY_DEGREES,
            "geometryPrecision": "4",
            "f": "geojson",
        },
    )
    return [_parse_region(f) for f in data["features"]]


def _parse_region(feature: dict[str, Any]) -> NamedArea:
    name = feature["properties"][_NAME_FIELD]
    geometry = feature["geometry"]
    polygons = (
        geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    )
    return NamedArea(
        name="Chatham Islands" if name == _OUTSIDE_REGIONS else name.removesuffix(" Region"),
        rings=[ring for polygon in polygons for ring in polygon],
    )


def region_at(regions: list[NamedArea], lon: float, lat: float) -> str:
    return next((r.name for r in regions if r.contains(lon, lat)), UNKNOWN_REGION)
