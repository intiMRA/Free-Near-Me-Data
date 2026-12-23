"""Geometry helpers: CRS handling and geometry -> representative point.

ArcGIS ``f=geojson`` normally returns WGS84 already, but some servers emit
NZTM (EPSG:2193) coordinates or advertise a non-4326 CRS. We detect that and
reproject. Every non-point geometry is reduced to a single representative
point so the app can drop one pin: the area-weighted centroid for polygons
(parks, reserves, sports fields, dog off-leash areas) and the along-line
midpoint for lines (walking/cycle tracks) — not a naive vertex mean, which
would drift toward wherever the vertices happen to be densest.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

from pyproj import Transformer

# Cached NZTM (EPSG:2193) -> WGS84 (EPSG:4326) transformer. always_xy so we
# pass/receive (lon/easting, lat/northing) order consistently.
_NZTM_TO_WGS84 = Transformer.from_crs("EPSG:2193", "EPSG:4326", always_xy=True)

Coord = tuple[float, float]

_DEGENERATE_AREA = 1e-16  # square degrees: about 1 mm across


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


def _ring_positions(ring: Any) -> list[Coord]:
    """Coordinates of a single ring/line as ``[(x, y), ...]`` (drops z/m)."""
    out: list[Coord] = []
    if not isinstance(ring, (list, tuple)):
        return out
    for node in ring:
        if (
            isinstance(node, (list, tuple))
            and len(node) >= 2
            and isinstance(node[0], (int, float))
            and isinstance(node[1], (int, float))
        ):
            out.append((float(node[0]), float(node[1])))
    return out


def _mean(pts: list[Coord]) -> Coord | None:
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def contains(rings: Iterable[Sequence[Sequence[float]]], x: float, y: float) -> bool:
    """Even-odd rule across every ring, so holes and islands both work."""
    return sum(crossing > x for crossing in _crossings(rings, y)) % 2 == 1


def _crossings(rings: Iterable[Sequence[Sequence[float]]], y: float) -> list[float]:
    """Sorted x of every place the rings cross the horizontal line at ``y``."""
    return sorted(
        (x2 - x1) * (y - y1) / (y2 - y1) + x1
        for ring in rings
        for (x1, y1), (x2, y2) in zip(ring, ring[1:])
        if (y1 > y) != (y2 > y)
    )


def _inside(rings: list[list[Coord]], point: Coord) -> Coord:
    """The point itself, or for a crescent-shaped polygon the middle of its widest part level
    with it."""
    if contains(rings, *point):
        return point
    crossings = _crossings(rings, point[1])
    spans = list(zip(crossings[::2], crossings[1::2]))
    if not spans:
        return point
    west, east = max(spans, key=lambda s: s[1] - s[0])
    return ((west + east) / 2, point[1])


def _polygon_centroid(rings: Any) -> Coord | None:
    """Area-weighted (shoelace) centroid of one polygon, moved inside it if necessary.

    Falls back to the ring's vertex mean for a degenerate (zero-area) ring.
    """
    if not isinstance(rings, (list, tuple)) or not rings:
        return None
    outer = _ring_positions(rings[0])
    if len(outer) < 3:
        return _mean(outer)
    # Work relative to the first vertex: in degrees, a small polygon's area is lost to
    # rounding against full coordinates and the pin lands kilometres away.
    ox, oy = outer[0]
    area2 = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(len(outer) - 1):
        x0, y0 = outer[i][0] - ox, outer[i][1] - oy
        x1, y1 = outer[i + 1][0] - ox, outer[i + 1][1] - oy
        cross = x0 * y1 - x1 * y0
        area2 += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(area2) < _DEGENERATE_AREA:
        return _mean(outer)
    centroid = (ox + cx / (3.0 * area2), oy + cy / (3.0 * area2))
    return _inside([_ring_positions(ring) for ring in rings], centroid)


def _line_midpoint(line: Any) -> Coord | None:
    """Point at half the total length along a (multi-segment) line."""
    pts = _ring_positions(line)
    if not pts:
        return None
    if len(pts) == 1:
        return pts[0]
    seg_len = [
        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1)
    ]
    total = sum(seg_len)
    if total <= 0:
        return _mean(pts)
    half = total / 2.0
    acc = 0.0
    for i, length in enumerate(seg_len):
        if acc + length >= half:
            t = 0.0 if length == 0 else (half - acc) / length
            x = pts[i][0] + t * (pts[i + 1][0] - pts[i][0])
            y = pts[i][1] + t * (pts[i + 1][1] - pts[i][1])
            return (x, y)
        acc += length
    return pts[-1]


def _largest_by_extent(parts: list[list[Coord]]) -> list[Coord]:
    """The part with the largest bounding-box area (proxy for the biggest part)."""
    best: list[Coord] = []
    best_area = -1.0
    for part in parts:
        if not part:
            continue
        xs = [p[0] for p in part]
        ys = [p[1] for p in part]
        area = (max(xs) - min(xs)) * (max(ys) - min(ys))
        if area > best_area:
            best_area = area
            best = part
    return best


def _raw_representative(geom: dict[str, Any]) -> Coord | None:
    """Representative point in the geometry's *own* CRS, chosen by type.

    Point -> the point; (Multi)Polygon -> area centroid of the largest ring;
    (Multi)LineString -> midpoint of the longest part; anything unexpected ->
    mean of all vertices (the previous behaviour, kept as a safety net).
    """
    gtype = geom.get("type")
    coords = geom.get("coordinates")

    if gtype == "Point":
        pos = _ring_positions([coords])
        return pos[0] if pos else None
    if gtype == "MultiPoint":
        return _mean(_ring_positions(coords))
    if gtype == "Polygon":
        return _polygon_centroid(coords)
    if gtype == "MultiPolygon":
        if not isinstance(coords, (list, tuple)):
            return None
        outers = [
            _ring_positions(poly[0])
            if isinstance(poly, (list, tuple)) and poly
            else []
            for poly in coords
        ]
        biggest = _largest_by_extent(outers)
        for poly in coords:
            if (
                isinstance(poly, (list, tuple))
                and poly
                and _ring_positions(poly[0]) == biggest
            ):
                return _polygon_centroid(poly)
        return _mean(_iter_positions(geom))
    if gtype == "LineString":
        return _line_midpoint(coords)
    if gtype == "MultiLineString":
        if not isinstance(coords, (list, tuple)):
            return None
        return _line_midpoint(_largest_by_extent([_ring_positions(ln) for ln in coords]))
    if gtype == "GeometryCollection":
        for g in geom.get("geometries") or []:
            pt = _raw_representative(g) if isinstance(g, dict) else None
            if pt is not None:
                return pt
        return None
    return _mean(_iter_positions(geom))


def representative_point(
    geom: dict[str, Any] | None, collection_epsg: int | None
) -> Coord | None:
    """Return a single (lon, lat) WGS84 point for any geometry, or None.

    Derives a *representative* point per geometry type: the point itself for
    points, the area-weighted centroid for polygons, and the along-line
    midpoint for lines — so parks, reserves, sports fields, dog off-leash
    areas, and walking/cycle tracks all drop a sensible pin instead of being
    discarded.

    ``collection_epsg`` is the CRS declared by the FeatureCollection (if any).
    We reproject when the source is NZTM, either because the CRS says so or
    because the raw coordinates clearly look like NZTM metres.
    """
    if not isinstance(geom, dict):
        return None
    point = _raw_representative(geom)
    if point is None:
        return None
    x, y = point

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


def is_in_new_zealand(lon: float, lat: float) -> bool:
    return -53 <= lat <= -29 and (165 <= lon or lon <= -175)
