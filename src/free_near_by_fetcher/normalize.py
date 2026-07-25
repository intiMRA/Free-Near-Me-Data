"""Turn a raw GeoJSON feature's attributes into a NormalizedFeature."""

from __future__ import annotations

import hashlib
from typing import Any

from .geo import representative_point
from .models import NormalizedFeature, Source

# Attribute keys (lower-cased) tried in order when guessing a display name.
_NAME_KEYS: tuple[str, ...] = (
    "name",
    "asset_name",
    "assetname",
    "assetdescription",
    "asset_description",
    "label",
    "site_name",
    "sitename",
    "park_name",
    "parkname",
    "reserve_name",
    "reserve",
    "facility_name",
    "facility",
    "location_name",
    "location",
    "title",
    "description",
    "type",
    "feature_name",
    "common_name",
    "address",
)

# Keys used to detect an id, in priority order.
_ID_KEYS: tuple[str, ...] = (
    "globalid",
    "global_id",
    "objectid",
    "object_id",
    "oid",
    "fid",
    "id",
    "asset_id",
    "assetid",
)

# Substrings that hint a key carries accessibility info.
_ACCESS_HINTS: tuple[str, ...] = (
    "accessib",
    "wheelchair",
    "mobility",
    "disabled",
    "disability",
    "accessway",
)

_TRUE_WORDS = {"yes", "true", "y", "1", "accessible", "available", "t"}
_FALSE_WORDS = {"no", "false", "n", "0", "not accessible", "none", "f"}

# Housekeeping / geometry fields we never want in `extra`.
_DROP_KEYS = {
    "shape",
    "shape__area",
    "shape__length",
    "shape_area",
    "shape_length",
    "st_area(shape)",
    "st_length(shape)",
    "geometry",
}


def _lower_map(attrs: dict[str, Any]) -> dict[str, Any]:
    """Map lower-cased key -> value (first wins on collision)."""
    out: dict[str, Any] = {}
    for k, v in attrs.items():
        lk = str(k).lower()
        out.setdefault(lk, v)
    return out


def _guess_name(low: dict[str, Any]) -> str | None:
    for key in _NAME_KEYS:
        if key in low:
            val = low[key]
            if isinstance(val, str) and val.strip():
                return val.strip()
    # Fallback: any key containing "name".
    for k, v in low.items():
        if "name" in k and isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _guess_accessible(low: dict[str, Any]) -> bool | None:
    for k, v in low.items():
        if not any(h in k for h in _ACCESS_HINTS):
            continue
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return bool(v)
        if isinstance(v, str):
            s = v.strip().lower()
            if s in _TRUE_WORDS:
                return True
            if s in _FALSE_WORDS or s == "":
                return False
    return None


def _guess_id(low: dict[str, Any], source: Source, lon: float, lat: float) -> str:
    for key in _ID_KEYS:
        if key in low and low[key] not in (None, ""):
            return f"{source.council}:{source.category}:{low[key]}"
    digest = hashlib.sha1(
        f"{source.council}:{source.category}:{lon:.6f}:{lat:.6f}".encode()
    ).hexdigest()[:12]
    return f"{source.council}:{source.category}:{digest}"


def _clean_extra(attrs: dict[str, Any]) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    for k, v in attrs.items():
        if str(k).lower() in _DROP_KEYS:
            continue
        if v is None or v == "":
            continue
        extra[str(k)] = v
    return extra


def normalize_feature(
    feature: dict[str, Any], source: Source, collection_epsg: int | None
) -> NormalizedFeature | None:
    """Normalize one GeoJSON feature, or None if it has no usable geometry."""
    point = representative_point(feature.get("geometry"), collection_epsg)
    if point is None:
        return None
    lon, lat = point

    attrs = feature.get("properties")
    if not isinstance(attrs, dict):
        attrs = {}
    low = _lower_map(attrs)

    return NormalizedFeature(
        id=_guess_id(low, source, lon, lat),
        category=source.category,
        name=_guess_name(low),
        source=source.council,
        region=source.region,
        accessible=_guess_accessible(low),
        lon=round(lon, 7),
        lat=round(lat, 7),
        extra=_clean_extra(attrs),
    )
