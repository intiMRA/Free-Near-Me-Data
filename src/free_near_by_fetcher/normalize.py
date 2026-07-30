"""Turn a raw GeoJSON feature's attributes into a NormalizedFeature."""

from __future__ import annotations

import hashlib
from typing import Any

from .geo import representative_point
from .models import NormalizedFeature, Source

# Strong, explicit name keys tried first (lower-cased), in priority order.
_NAME_KEYS: tuple[str, ...] = (
    "name",
    "asset_name",
    "assetname",
    "label",
    "site_name",
    "sitename",
    "park_name",
    "parkname",
    "reserve_name",
    "facility_name",
    "location_name",
    "feature_name",
    "common_name",
)

# Weak fallbacks tried only after strong keys AND the "*name*" substring pass, so a
# real name field (e.g. `name_`) always beats an address/description/type.
_WEAK_NAME_KEYS: tuple[str, ...] = (
    "reserve",
    "facility",
    "location",
    "title",
    "assetdescription",
    "asset_description",
    "description",
    "type",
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

# Non-informative values not worth surfacing as a first-class field even when a key
# matches (e.g. an asset-status column that reads "Not Applicable").
_JUNK_VALUES: frozenset[str] = frozenset({
    "not applicable", "n/a", "n.a.", "na", "none", "null", "nil",
    "unknown", "tbc", "tba", "in use", "in service", "-", ".",
})

# --- Richer-schema heuristics -----------------------------------------------
# Every mapping below is a best-effort read across councils' varied attribute
# names. Values found are surfaced as first-class fields; the raw attribute
# stays in `extra` regardless.

# Keys whose value describes opening hours. Matched as substrings, so avoid broad
# tokens (e.g. bare "operating") that also hit status columns like `asset_operating_status`.
_HOURS_HINTS: tuple[str, ...] = (
    "hours",
    "opening",
    "openhours",
    "open_hours",
    "operating_hours",
    "operatinghours",
)

# Keys whose value is an explicit fee / cost string.
_FEE_HINTS: tuple[str, ...] = ("fee", "cost", "charge", "price", "tariff", "pricing")

# Keys that indicate whether a place is paid vs free (parking especially).
_PAID_HINTS: tuple[str, ...] = ("paid", "metered", "meter", "payrequired", "pay_required")
_FREE_HINTS: tuple[str, ...] = ("free", "isfree", "nocharge", "no_charge")

# Keys carrying a parking/usage time limit.
_TIME_LIMIT_HINTS: tuple[str, ...] = (
    "timelimit",
    "time_limit",
    "timelim",
    "maxstay",
    "max_stay",
    "duration",
    "limit",
    "restrictiontime",
    "timerestriction",
    "time_restriction",
    "parkingtime",
    "maxtime",
    "max_time",
    "period",
)

# Keys carrying a general restriction / bylaw string.
_RESTRICTION_HINTS: tuple[str, ...] = (
    "restriction",
    "restrictions",
    "restrict",
    "bylaw",
    "controltype",
    "control_type",
    "parkingtype",
    "parking_type",
    "purpose",
    "signtext",
    "sign_text",
    "regulation",
    "usage",
)
# Substrings — avoid broad tokens like "condition" that hit `condition_rating` (asset
# maintenance state, not a usage restriction).

# Keys carrying a surface material.
_SURFACE_HINTS: tuple[str, ...] = ("surface", "surfacetype", "surface_type", "material")

# Keys carrying a subtype/type label (skate style, court sport, track grade…).
_KIND_HINTS: tuple[str, ...] = (
    "type",
    "subtype",
    "assettype",
    "asset_type",
    "category",
    "class",
    "classification",
    "facilitytype",
    "facility_type",
    "sport",
    "activity",
    "trackgrade",
    "grade",
    "difficulty",
)

# Keys carrying a human description / blurb (best first). Deliberately excludes
# maintenance-note keys (`notes`) and type-echo keys (`asset_search_description`).
_DESCRIPTION_HINTS: tuple[str, ...] = (
    "description",
    "sitedescription",
    "site_description",
    "asset_description",
    "introduction",
)

# A description must be at least this long to be worth surfacing — shorter values
# are almost always a category echo ("Public Toilets") rather than real prose.
_MIN_DESCRIPTION_LENGTH = 25

# Keys carrying a photo/image URL (only accepted when the value is an http(s) URL).
_IMAGE_HINTS: tuple[str, ...] = (
    "photographurl",
    "imageurl",
    "image_url",
    "picture_url",
    "introductionthumbnail",
    "photo_link",
    "photo",
    "staticmapurl",
)

# Image hosts that don't serve the image publicly (hotlink-blocked 403, dead host,
# or 404), so an `image_url` pointing at them would never load — dropped rather than
# stored as a broken link.
_BROKEN_IMAGE_HOSTS: tuple[str, ...] = (
    "wellington.govt.nz",   # 403 hotlink protection
    "gismap.ccc.govt.nz",   # host does not resolve
    "whakatane.govt.nz",    # 404
)

# Keys carrying a user-facing "more info" link (http(s) only).
_WEBSITE_HINTS: tuple[str, ...] = (
    "weblink",
    "weblinks",
    "link",
    "staticlink",
    "url",
    "website",
    "dogweblink",
    "eplan_url",
)

# Truthy/falsey vocab specific to paid/free flags (superset of access vocab).
_PAID_TRUE = {"yes", "true", "y", "1", "paid", "metered", "pay", "chargeable", "t"}
_PAID_FALSE = {"no", "false", "n", "0", "free", "unmetered", "f", "none"}
# Substrings in an arbitrary value that reveal cost even without a clean flag.
_PAID_VALUE_HINT = ("metered", "pay and display", "pay & display", "paid", "ticket")
_FREE_VALUE_HINT = ("free parking", "no charge", "unmetered", "free of charge")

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
    # Any key containing "name" (catches variants like `name_`) before weak fallbacks.
    for k, v in low.items():
        if "name" in k and isinstance(v, str) and v.strip():
            return v.strip()
    for key in _WEAK_NAME_KEYS:
        if key in low:
            val = low[key]
            if isinstance(val, str) and val.strip():
                return val.strip()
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


def _is_junk_value(text: str) -> bool:
    """True for placeholder/status values not worth showing, incl. `[REFE]`-style codes."""
    stripped = text.strip()
    return stripped.lower() in _JUNK_VALUES or stripped.startswith("[")


def _first_str(low: dict[str, Any], hints: tuple[str, ...]) -> str | None:
    """First informative string value whose key contains any of ``hints``."""
    for k, v in low.items():
        if not any(h in k for h in hints):
            continue
        if isinstance(v, str) and v.strip() and not _is_junk_value(v):
            return v.strip()
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
    return None


def _first_by_key(low: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """First informative string among the given exact keys, in priority order."""
    for key in keys:
        value = low.get(key)
        if isinstance(value, str) and value.strip() and not _is_junk_value(value):
            return value.strip()
    return None


def _first_url(low: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """First http(s) URL among the given exact keys, in priority order.

    Exact keys (not substrings) so a website hint like ``url`` can't grab an
    image key such as ``photographurl``.
    """
    for key in keys:
        value = low.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text.lower().startswith(("http://", "https://")):
            return text
    return None


def _flag(low: dict[str, Any], hints: tuple[str, ...]) -> bool | None:
    """Read a boolean-ish flag from the first key matching ``hints``."""
    for k, v in low.items():
        if not any(h in k for h in hints):
            continue
        if isinstance(v, bool):
            return v
        if isinstance(v, (int, float)):
            return bool(v)
        if isinstance(v, str):
            s = v.strip().lower()
            if s in _PAID_TRUE:
                return True
            if s in _PAID_FALSE:
                return False
    return None


def _guess_paid_free(low: dict[str, Any]) -> tuple[bool | None, bool | None]:
    """Return (paid, free) as complementary booleans where derivable.

    Tries dedicated paid/free flags first, then infers from any value that
    mentions metering / pay-and-display / free parking. The two are kept
    consistent (if one is known, the other is set to its negation).
    """
    paid = _flag(low, _PAID_HINTS)
    free = _flag(low, _FREE_HINTS)

    if paid is None and free is None:
        blob = " ".join(
            str(v).lower() for v in low.values() if isinstance(v, (str, int, float))
        )
        if any(h in blob for h in _FREE_VALUE_HINT):
            free = True
        elif any(h in blob for h in _PAID_VALUE_HINT):
            paid = True

    if paid is not None and free is None:
        free = not paid
    elif free is not None and paid is None:
        paid = not free
    return paid, free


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

    paid, free = _guess_paid_free(low)
    name = _guess_name(low)

    # Keep only substantial descriptions that add something beyond the name.
    description = _first_by_key(low, _DESCRIPTION_HINTS)
    if description is not None and (
        len(description) < _MIN_DESCRIPTION_LENGTH
        or (name is not None and description.casefold() == name.casefold())
    ):
        description = None

    # Drop image links hosted where they won't actually load.
    image_url = _first_url(low, _IMAGE_HINTS)
    if image_url is not None and any(host in image_url for host in _BROKEN_IMAGE_HOSTS):
        image_url = None

    return NormalizedFeature(
        id=_guess_id(low, source, lon, lat),
        category=source.category,
        name=name,
        source=source.council,
        region=source.region,
        accessible=_guess_accessible(low),
        lon=round(lon, 7),
        lat=round(lat, 7),
        hours=_first_str(low, _HOURS_HINTS),
        fee=_first_str(low, _FEE_HINTS),
        free=free,
        paid=paid,
        time_limit=_first_str(low, _TIME_LIMIT_HINTS),
        restriction=_first_str(low, _RESTRICTION_HINTS),
        surface=_first_str(low, _SURFACE_HINTS),
        kind=_first_str(low, _KIND_HINTS),
        description=description,
        image_url=image_url,
        website=_first_url(low, _WEBSITE_HINTS),
        extra=_clean_extra(attrs),
    )
