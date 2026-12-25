"""Turn a raw GeoJSON feature's attributes into a NormalizedFeature."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

from .categories import Category
from .config import publisher_name
from .geo import representative_point
from .images import usable_image_url
from .models import NormalizedFeature, Source
from .text import as_sentence, clean_name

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
    "sitedescription",
    "location_name",
    "feature_name",
    "common_name",
    "assetnm",
    "sitenme",
    "locationsite",
    "phys_desc",
    "reserves",
    "sba",
    "discription",
    "ground",
    "toilet_location_display",
    "heritageresource",
    "bldg_object",
    "named_walkway",
    "name_1",
)

# Values some layers put in a name field when the feature has no name of its own.
_NON_NAMES = {
    "no data at present", "not applicable", "reserve zone", "track", "unknown", "unnamed", "untitled",
}
# Groupings in an asset register rather than places: "Northern Ward Tables", "Streetscape - Orakei".
_ASSET_GROUP = re.compile(
    r"^streetscape\b|^(?:northern|eastern|western|southern) ward\b|^te hiku (?:picnic tables|bbqs)$", re.I
)

# Weak fallbacks tried only after strong keys AND the "*name*" substring pass, so a
# real name field (e.g. `name_`) always beats an address/description/type.
_WEAK_NAME_KEYS: tuple[str, ...] = (
    "title",
    "reserve",
    "facility",
    "location",
    "assetdescription",
    "asset_description",
    "description",
    "address",
    "streetname",
    "street_name",
    "road_name",
    "road_id",
    "type",
)

# "*name*" keys that label something other than the place itself. Without this,
# Auckland parks are named after the street they are on.
_NOT_PLACE_NAME = re.compile(r"street|road|user|owner|company|dataset|te_reo")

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

# ArcGIS's placeholder when a layer never had its GlobalIDs populated.
_UNSET_GUID = "{00000000-0000-0000-0000-000000000000}"

# Substrings that hint a key carries accessibility info.
_ACCESS_HINTS: tuple[str, ...] = (
    "accessib",
    "wheelchair",
    "wheel_chair",
    "mobility",
    "disabled",
    "disability",
    "accessway",
)

_TRUE_WORDS = {"yes", "true", "y", "1", "accessible", "available", "t"}
_FALSE_WORDS = {"no", "false", "n", "0", "not accessible", "none", "f"}

# --- Richer-schema heuristics -----------------------------------------------
# Every mapping below is a best-effort read across councils' varied attribute
# names. Values found are surfaced as first-class fields; the raw attribute
# stays in `extra` regardless.

# "Feedback" isn't a fee, and land-title columns hold legal codes ("[FSIM] Recreation Reserve").
_NOT_A_FACT_KEY = re.compile(r"feedback|^charger?_(?:type|provider)$|^topology_type$|^condition(?:_?(?:rating|grade|assessment|score))?$|_condition$")
_NOT_A_FACT = re.compile(r"^(?:https?:|\[[A-Z0-9]{4}\])")  # links and land-title action codes
_NO_FACT = frozenset(
    {"", "false", "n/a", "na", "none", "not applicable", "null", "<null>", "true", "unknown"}
)

# Measurements, not parking meters: "PERIMETER" would otherwise mark a park as paid.
_NOT_A_METER = re.compile(r"(?:peri|dia|para)meter")

# Status columns that say a place is planned, gone or shut.
_STATUS_KEY = re.compile(r"status$|^conditionsofuse$")
_UNAVAILABLE_STATUS = re.compile(r"^proposed|^removed|decommis|closed\b|\bclosure\b", re.I)
_CLOSED_NOTE = re.compile(
    r"\b(?:campsite|campground|(?<!vehicle )access) (?:is )?"
    r"(?:currently |permanently |temporarily )?closed\b"
    # "Temporarily closed for lambing until late spring" reopens by itself.
    r"|(?<!access is )\b(?:permanently|temporarily) closed\b(?! for \w+ until)"
    r"|\bclosed until further notice\b",
    re.I,
)
_NO_CAMPING_NOTE = re.compile(r"\bclosed for camping\b", re.I)
_PRIVATE_NAME = re.compile(r"\(private\)|\bprivate (?:reserved?|court|land|car ?park)\b", re.I)

# Freedom-camping bylaw layers map where camping is banned as well as where it is allowed.
_NO_CAMPING_KIND = re.compile(r"^(?:no camping|prohibited)\b", re.I)
# On-street parking layers list every marked bay, including those the public can't park in.
# WREMO is Wellington's emergency management office; a "drainage" bay is kept clear for a drain.
_RESERVED_BAY = re.compile(
    r"\b(?:residents?|leased|loading|bus|coach|taxi|car share|diplomatic|police|ambulance"
    r"|emergency|authorised|private|clearway|pick up|drainage|no parking|wremo)\b",
    re.I,
)
# The Department of Conservation's campsite grades that carry a nightly fee; Basic ones are free.
_PAID_CAMPSITE = re.compile(r"^(?:standard|scenic|serviced|great walk)\b", re.I)
# Charged without a meter at the bay: a coupon, a number-plate payment or a weekly lease.
_CHARGED_BAY = re.compile(r"\bcoupon\b|\bpay by plate\b|\$\d+ ?/ ?week\b|\bprice\b", re.I)

# Environment Canterbury's public access survey, split over several source keys.
_ACCESS_SURVEY_PREFIX = "canterbury_"
_NOT_PUBLIC = re.compile(
    r"private (?:property|land|path|access)|no public access|(?:anglers?|fisherman) access", re.I
)

# Keys whose value describes opening hours.
_HOURS_HINTS: tuple[str, ...] = (
    "hours",
    "opening",
    "openhours",
    "open_hours",
    "operating",
    "opening_hours",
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
    "condition",
    "usage",
)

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
    "web_description",
    "about",
    "details",
    "description",
    "sitedescription",
    "site_description",
    "asset_description",
    "introduction",
    "comments",
)

# Registers whose descriptions tell staff where an asset is: "TABL-NE cnr of netball club".
_STAFF_DESCRIPTIONS = frozenset({"auckland_park_furniture"})
# Publishers whose `notes` are written for visitors; elsewhere they are maintenance logs.
_NOTES_ARE_PROSE = frozenset({"marlborough"})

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
    "photo_url",
    "image",
    "photo",
    "staticmapurl",
)

# Keys carrying a user-facing "more info" link (http(s) only).
_WEBSITE_HINTS: tuple[str, ...] = (
    "weblink",
    "weblinks",
    "link",
    "staticlink",
    "url",
    "website",
    "webpage",
    "web_page",
    "interneturl",
    "hyperlink",
    "walkingandtrampingwebpage",
    "mountainbikingtrackwebpage",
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
        if (value := _name_value(low.get(key))) is not None:
            return value
    # Any key containing "name" (catches variants like `name_`) before weak fallbacks.
    for k, v in low.items():
        if "name" not in k or _NOT_PLACE_NAME.search(k):
            continue
        if (value := _name_value(v)) is not None:
            return value
    for key in _WEAK_NAME_KEYS:
        if (value := _name_value(low.get(key))) is not None:
            return value
    return None


def _name_value(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    is_name = text.lower().rstrip(".") not in _NON_NAMES and not _ASSET_GROUP.search(text)
    return text if text and is_name else None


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
        if key in low and low[key] not in (None, "", _UNSET_GUID):
            return f"{source.council}:{source.category}:{low[key]}"
    digest = hashlib.sha1(
        f"{source.council}:{source.category}:{lon:.6f}:{lat:.6f}".encode()
    ).hexdigest()[:12]
    return f"{source.council}:{source.category}:{digest}"


def _first_str(low: dict[str, Any], hints: tuple[str, ...]) -> str | None:
    """First non-empty string value whose key contains any of ``hints``."""
    for k, v in low.items():
        # "number_of_restrictions" counts restrictions and "asset_operating_status" isn't
        # opening hours: neither describes what the hint is looking for.
        if k.startswith("number_of") or k.endswith("status") or not any(h in k for h in hints):
            continue
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
    return None


def _first_fact(low: dict[str, Any], hints: tuple[str, ...]) -> str | None:
    """First value a visitor can use, skipping placeholders and columns that only sound alike."""
    readable = {
        key: value
        for key, value in low.items()
        if not _NOT_A_FACT_KEY.search(key)
        and str(value).strip().lower().rstrip(".") not in _NO_FACT
        and not _NOT_A_FACT.match(str(value).strip())
    }
    return _first_str(readable, hints)


def _first_restriction(low: dict[str, Any]) -> str | None:
    """A bare number is a code from the council's own lookup table, not a rule."""
    return _first_fact(
        {key: value for key, value in low.items() if not str(value).strip().isdigit()},
        _RESTRICTION_HINTS,
    )


def _urls(low: dict[str, Any], keys: tuple[str, ...]) -> Iterator[str]:
    """Every http(s) URL among the given exact keys, in priority order.

    Exact keys (not substrings) so a website hint like ``url`` can't grab an
    image key such as ``photographurl``.
    """
    for key in keys:
        value = low.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if text.lower().startswith(("http://", "https://")):
            yield text


def _opening_hours(low: dict[str, Any]) -> str | None:
    """Published hours. A flag such as ``is24Hours: "True"`` means round the clock."""
    if any("24" in key and str(value).lower() in _TRUE_WORDS for key, value in low.items()):
        return "Open 24 hours"
    hours = _first_str(low, _HOURS_HINTS)
    if hours is None or hours.lower() in _FALSE_WORDS | _TRUE_WORDS:
        return None
    return "Open 24 hours" if hours.lower() == "all" else hours


def _is_off_limits(category: Category, kind: str | None) -> bool:
    """Whether the publisher's own classification says the public can't use this place."""
    if kind is None:
        return False
    if category is Category.CAMPING:
        return _NO_CAMPING_KIND.search(kind) is not None
    return category is Category.PARKING and _RESERVED_BAY.search(kind) is not None


def _is_charged(category: Category, kind: str | None) -> bool:
    """Whether the classification names a charge: a paid bay without a meter, or a paid campsite grade."""
    if kind is None:
        return False
    if category is Category.CAMPING:
        return _PAID_CAMPSITE.search(kind) is not None
    return category is Category.PARKING and _CHARGED_BAY.search(kind) is not None


def _is_unavailable(low: dict[str, Any], name: str | None, category: Category) -> bool:
    """Whether the publisher says nobody can use this place."""
    # A private home on a heritage list is still there to be seen from the street.
    if category is not Category.HERITAGE_SITES and name and _PRIVATE_NAME.search(name):
        return True
    texts = [(key, value) for key, value in low.items() if isinstance(value, str)]
    return any(
        _CLOSED_NOTE.search(value)
        or (category is Category.CAMPING and _NO_CAMPING_NOTE.search(value))
        or (_STATUS_KEY.search(key) and _UNAVAILABLE_STATUS.search(value))
        for key, value in texts
    )


def _crosses_private_land(low: dict[str, Any], source: Source) -> bool:
    """Whether Environment Canterbury's site notes say the way in isn't open to everyone."""
    return source.council.startswith(_ACCESS_SURVEY_PREFIX) and any(
        _NOT_PUBLIC.search(value) for value in low.values() if isinstance(value, str)
    )


def _first_description(low: dict[str, Any], name: str | None, council: str) -> str | None:
    """First text that is real prose and adds something beyond the name."""
    if council in _STAFF_DESCRIPTIONS:
        return None
    keys = _DESCRIPTION_HINTS + (("notes",) if council in _NOTES_ARE_PROSE else ())
    for key in keys:
        value = low.get(key)
        text = as_sentence(value) if isinstance(value, str) else ""
        if len(text) >= _MIN_DESCRIPTION_LENGTH and text.casefold() != (name or "").casefold():
            return text
    return None


def _first_image(low: dict[str, Any]) -> str | None:
    usable = (usable_image_url(url) for url in _urls(low, _IMAGE_HINTS))
    return next((url for url in usable if url is not None), None)


def _first_website(low: dict[str, Any]) -> str | None:
    """First link to an actual page; a bare council homepage tells the user nothing."""
    return next((url for url in _urls(low, _WEBSITE_HINTS) if _is_page(url)), None)


def _is_page(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.path not in ("", "/") or bool(parts.query)


def _flag(low: dict[str, Any], hints: tuple[str, ...]) -> bool | None:
    """Read a boolean-ish flag from the first key matching ``hints``."""
    for k, v in low.items():
        if not any(h in _NOT_A_METER.sub("", k) for h in hints):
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


def _guess_paid_free(
    low: dict[str, Any], category: Category
) -> tuple[bool | None, bool | None]:
    """Return (paid, free) as complementary booleans where derivable.

    Tries dedicated paid/free flags first, then infers from any value that
    mentions metering / pay-and-display / free parking. The two are kept
    consistent (if one is known, the other is set to its negation).

    Only car parks are charged by such a flag. Elsewhere the same words mean other things
    ("smokefree logo", "ticket office"), so only an outright "free of charge" counts.
    """
    if category is not Category.PARKING:
        is_free = any(h in str(v).lower() for v in low.values() for h in _FREE_VALUE_HINT)
        return (False, True) if is_free else (None, None)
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
    """Normalize one GeoJSON feature, or None if it can't be placed or isn't public."""
    point = representative_point(feature.get("geometry"), collection_epsg)
    if point is None:
        return None
    lon, lat = point

    attrs = feature.get("properties")
    if not isinstance(attrs, dict):
        attrs = {}
    low = _lower_map(attrs)
    if _crosses_private_land(low, source):
        return None

    kind = _first_fact(low, _KIND_HINTS)
    if _is_off_limits(source.category, kind):
        return None
    paid, free = _guess_paid_free(low, source.category)
    if _is_charged(source.category, kind):
        paid, free = True, False
    raw_name = _guess_name(low)
    name = clean_name(raw_name) if raw_name is not None else None
    if _is_unavailable(low, name, source.category):
        return None

    image_url = _first_image(low)

    return NormalizedFeature(
        id=_guess_id(low, source, lon, lat),
        category=source.category,
        name=name,
        source=source.council,
        region=source.region,
        accessible=_guess_accessible(low),
        lon=round(lon, 7),
        lat=round(lat, 7),
        hours=_opening_hours(low),
        fee=_first_fact(low, _FEE_HINTS),
        free=free,
        paid=paid,
        time_limit=_first_fact(low, _TIME_LIMIT_HINTS),
        restriction=_first_restriction(low),
        surface=_first_fact(low, _SURFACE_HINTS),
        kind=kind,
        description=_first_description(low, name, source.council),
        image_url=image_url,
        image_credit=publisher_name(source.council) if image_url is not None else None,
        website=_first_website(low),
        publisher=publisher_name(source.council),
        extra=_clean_extra(attrs),
    )
