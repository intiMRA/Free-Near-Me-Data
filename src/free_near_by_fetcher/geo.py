"""Geometry helpers: CRS handling and geometry -> representative point.

ArcGIS ``f=geojson`` normally returns WGS84 already, but some servers emit
NZTM (EPSG:2193) coordinates or advertise a non-4326 CRS. We detect that and
reproject. Every non-point geometry is reduced to a single representative
point (the mean of its vertices) so the app can drop a pin.
"""

from __future__ import annotations

import math
from typing import Any

from pyproj import Transformer

# Cached NZTM (EPSG:2193) -> WGS84 (EPSG:4326) transformer. always_xy so we
# pass/receive (lon/easting, lat/northing) order consistently.
_NZTM_TO_WGS84 = Transformer.from_crs("EPSG:2193", "EPSG:4326", always_xy=True)

Coord = tuple[float, float]


def _crs_epsg(collection: dict[str, Any]) -> int | None:
    """Best-effort EPSG code from a GeoJSON ``crs`` member, else None."""
    crs = collection.get("crs")
    if not isinstance(crs, dict):
        return None
    name = str((crs.get("properties") or {}).get("name", ""))
    for code in ("2193", "4326", "3857"):
        if code in name:
            return int(code)
    return None


def _looks_like_nztm(x: float, y: float) -> bool:
    """Heuristic: NZTM eastings/northings are large positive metres."""
    return 1_000_000 <= x <= 2_600_000 and 4_700_000 <= y <= 6_300_000


def _iter_positions(geom: Any) -> list[Coord]:
    """Recursively collect all [x, y] positions from a GeoJSON geometry."""
    if not isinstance(geom, dict):
        return []
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    out: list[Coord] = []

    def walk(node: Any) -> None:
        if (
            isinstance(node, (list, tuple))
            and len(node) >= 2
            and all(isinstance(v, (int, float)) for v in node[:2])
        ):
            out.append((float(node[0]), float(node[1])))
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child)

    if gtype == "GeometryCollection":
        for g in geom.get("geometries") or []:
            out.extend(_iter_positions(g))
    else:
        walk(coords)
    return out


def representative_point(
    geom: dict[str, Any] | None, collection_epsg: int | None
) -> Coord | None:
    """Return a single (lon, lat) WGS84 point for any geometry, or None.

    ``collection_epsg`` is the CRS declared by the FeatureCollection (if any).
    We reproject when the source is NZTM, either because the CRS says so or
    because the raw coordinates clearly look like NZTM metres.
    """
    positions = _iter_positions(geom or {})
    if not positions:
        return None

    xs = [p[0] for p in positions]
    ys = [p[1] for p in positions]
    x = sum(xs) / len(xs)
    y = sum(ys) / len(ys)

    is_nztm = collection_epsg == 2193 or (
        collection_epsg is None and _looks_like_nztm(x, y)
    )
    if is_nztm:
        lon, lat = _NZTM_TO_WGS84.transform(x, y)
    else:
        lon, lat = x, y

    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    # Sanity clamp to NZ-ish bounds; reject anything wildly off.
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
        return None
    return (lon, lat)


def collection_epsg(collection: dict[str, Any]) -> int | None:
    """Public wrapper for reading a FeatureCollection's declared CRS."""
    return _crs_epsg(collection)


def haversine_m(a: Coord, b: Coord) -> float:
    """Great-circle distance in metres between two (lon, lat) points."""
    lon1, lat1 = a
    lon2, lat2 = b
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))
