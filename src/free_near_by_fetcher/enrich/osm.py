"""Amenities mapped by OpenStreetMap contributors, to fill gaps councils leave.

Read from Geofabrik's daily NZ extract: the public query API is for interactive use.
OSM data is ODbL, so everything it contributes to carries ``OSM_CREDIT``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import osmium

from ..categories import Category
from ..config import UNKNOWN_REGION
from ..dedupe import DEDUPE_METRES
from ..geo import representative_point
from ..models import NormalizedFeature
from ..text import as_sentence, is_similar_name, match_key
from .areas import AreaIndex, NamedArea
from .nearby import SIMILAR_NAME_METRES, Likeness, NearbyIndex
from .places import NAMED_AFTER_PARK, match_radius_m

log = logging.getLogger("free_near_by_fetcher")

OSM_SOURCE = "openstreetmap"
OSM_CREDIT = "© OpenStreetMap contributors"

_EXTRACT_URL = "https://download.geofabrik.de/australia-oceania/new-zealand-latest.osm.pbf"
_EXTRACT_FILE = "new-zealand.osm.pbf"
_DOWNLOAD_TIMEOUT_SECONDS = 60.0  # per read, not for the whole 400 MB

_WGS84_EPSG = 4326
_NOT_PUBLIC = frozenset({"private", "no", "customers", "members", "permit", "residents"})
# Dedications to private individuals rather than places to visit.
_PERSONAL_MEMORIALS = frozenset({"bench", "grave", "plaque", "tree"})
_MIN_DESCRIPTION_LENGTH = 25


@dataclass(frozen=True)
class OsmRule:
    category: Category
    tags: Mapping[str, str]
    # Two pins this close are one amenity even if the names differ. None where the
    # neighbour could be a different place, so only a name can tell.
    same_within_m: float | None
    needs_name: bool = False
    # Taken only when tagged as open or inside a public park.
    is_often_private: bool = False
    # Mapped for navigation or as rubble too, so it takes a sign that people visit.
    is_rarely_a_sight: bool = False


_SIGHT_KEYS = ("heritage", "ref:nz:heritage", "tourism", "website", "wikidata", "wikipedia")
_NOT_VISITABLE = frozenset(
    {
        # Tagged free although they charge admission: West Coast Wildlife Centre and Pūkaha.
        "w228660440", "w1075469997",
        # Abbey Caves, closed after a fatal flood in 2023.
        "n7178361425",
        # Offshore lights: Brothers, Bean Rock, Karori Rock, Reef, Stephens and Dog Islands.
        "n1052815113", "n1052816627", "n1052816956", "n1052818017", "w989227844", "w992530306",
    }
)
# What mappers write about a place instead of tagging it. "Closed at night" and winter
# closures are fine, so "closed" counts only with a reason or an open end.
_WARNED_OFF = re.compile(
    r"\bprivate(?:/locked|,? (?:but|hut|access|ground|camping|car park|road|land|property))"
    r"|, private\b|\bprivate (?:reserve|viewing)|no public access|keep out|asbestos"
    r"|(?:currently|officially|indefinitely) closed|[\[(](?:closed|demolished)[\])]"
    r"|^site (?:of|if) the former|\(removed"
    r"|closed (?:due|indefinitely|until|since|as of|to the public"
    r"|for (?:safety|construction|renovations|\w*strengthening|overnight))",
    re.I,
)
_HAS_AMOUNT = re.compile(r"[1-9]")


# First match wins, so the specific rules come before the general ones.
_RULES: tuple[OsmRule, ...] = (
    OsmRule(Category.SKATE_PARKS, {"leisure": "pitch", "sport": "skateboard"}, 80),
    OsmRule(Category.COMMUNITY_GARDENS, {"leisure": "garden", "garden:type": "community"}, 60),
    OsmRule(Category.PLAYGROUNDS, {"leisure": "playground"}, 60),
    OsmRule(Category.PUBLIC_TOILETS, {"amenity": "toilets"}, 50),
    OsmRule(Category.DRINKING_FOUNTAINS, {"amenity": "drinking_water"}, 20),
    OsmRule(Category.BBQS, {"amenity": "bbq"}, 20),
    OsmRule(Category.PICNIC_AREAS, {"tourism": "picnic_site"}, 40),
    OsmRule(Category.PICNIC_AREAS, {"leisure": "picnic_table"}, 20),
    OsmRule(Category.OUTDOOR_FITNESS, {"leisure": "fitness_station"}, 40),
    OsmRule(Category.DOG_OFFLEASH, {"leisure": "dog_park"}, 100),
    OsmRule(Category.LIBRARIES, {"amenity": "library"}, 60, needs_name=True),
    OsmRule(Category.COMMUNITY_CENTRES_HALLS, {"amenity": "community_centre"}, 60, needs_name=True),
    OsmRule(Category.LOOKOUTS_VIEWPOINTS, {"tourism": "viewpoint"}, 30),
    OsmRule(Category.WATERFALLS, {"waterway": "waterfall"}, 100),
    OsmRule(Category.WATERFALLS, {"natural": "waterfall"}, 100),
    OsmRule(Category.PUBLIC_ART, {"tourism": "artwork"}, 10),
    OsmRule(Category.MONUMENTS_MEMORIALS, {"historic": "memorial"}, 30, needs_name=True),
    OsmRule(Category.MONUMENTS_MEMORIALS, {"historic": "monument"}, 30, needs_name=True),
    OsmRule(Category.BEACHES, {"natural": "beach"}, None, needs_name=True),
    OsmRule(Category.CAMPING, {"tourism": "camp_site", "fee": "no"}, 150, needs_name=True),
    OsmRule(Category.BOAT_RAMPS, {"leisure": "slipway"}, 50),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "basketball"}, 40),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "netball"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "tennis"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "volleyball"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "beachvolleyball"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "table_tennis"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "pickleball"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "chess"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "boules"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "cricket_nets"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "pitch", "sport": "climbing"}, 40, is_often_private=True),
    OsmRule(Category.SPORTS_COURTS, {"leisure": "disc_golf_course"}, 200),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "soccer"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "rugby"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "rugby_union"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "rugby_league"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "cricket"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "softball"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "field_hockey"}, 80, is_often_private=True),
    OsmRule(Category.SPORTS_FIELDS, {"leisure": "pitch", "sport": "athletics"}, 80, is_often_private=True),
    OsmRule(Category.PUMP_TRACKS, {"cycling": "pump_track"}, 80),
    OsmRule(Category.PUMP_TRACKS, {"leisure": "track", "sport": "bmx"}, 80, is_often_private=True),
    OsmRule(Category.PUMP_TRACKS, {"leisure": "pitch", "sport": "bmx"}, 80, is_often_private=True),
    OsmRule(Category.HOT_POOLS, {"amenity": "public_bath", "fee": "no"}, 60, needs_name=True),
    OsmRule(Category.FREE_HUTS, {"tourism": "wilderness_hut", "fee": "no"}, 200, needs_name=True),
    OsmRule(Category.CAMPING, {"tourism": "caravan_site", "fee": "no"}, 150),
    OsmRule(Category.PARKING, {"amenity": "parking", "fee": "no"}, 60),
    OsmRule(Category.SWIMMING_POOLS, {"leisure": "swimming_pool", "fee": "no"}, 60, needs_name=True),
    OsmRule(Category.PARKS_AND_RESERVES, {"leisure": "garden", "fee": "no"}, None, needs_name=True),
    OsmRule(Category.MUSEUMS_GALLERIES, {"amenity": "arts_centre", "fee": "no"}, 40, needs_name=True),
    OsmRule(Category.FREE_ATTRACTIONS, {"tourism": "zoo", "fee": "no"}, 60, needs_name=True),
    # A hot stream people bathe in, so it needs the hot pool advice.
    OsmRule(Category.HOT_POOLS, {"tourism": "attraction", "name": "Kerosene Creek"}, 60),
    OsmRule(Category.FREE_ATTRACTIONS, {"tourism": "attraction", "fee": "no"}, 60, needs_name=True),
    OsmRule(Category.HERITAGE_SITES, {"man_made": "lighthouse"}, 60, needs_name=True, is_rarely_a_sight=True),
    OsmRule(
        Category.HERITAGE_SITES,
        {"historic": "wreck", "wreck:visible_at_low_tide": "yes"},
        60,
        needs_name=True,
    ),
    OsmRule(Category.HERITAGE_SITES, {"historic": "ruins"}, 60, needs_name=True, is_rarely_a_sight=True),
    OsmRule(Category.LOOKOUTS_VIEWPOINTS, {"leisure": "bird_hide"}, 30),
    OsmRule(Category.COMMUNITY_PANTRIES, {"amenity": "food_sharing"}, 20),
    OsmRule(Category.COMMUNITY_PANTRIES, {"amenity": "give_box"}, 20),
    OsmRule(Category.SHELTERS, {"amenity": "shelter", "shelter_type": "picnic_shelter"}, 20),
    OsmRule(Category.SHELTERS, {"amenity": "shelter", "shelter_type": "weather_shelter"}, 20),
    OsmRule(Category.SHELTERS, {"amenity": "shelter", "shelter_type": "sun_shelter"}, 20, is_often_private=True),
    OsmRule(Category.SHELTERS, {"amenity": "shelter", "shelter_type": "gazebo"}, 20, is_often_private=True),
    OsmRule(Category.SHELTERS, {"amenity": "shelter", "shelter_type": "basic_hut"}, 20),
    OsmRule(Category.SHELTERS, {"amenity": "shelter", "shelter_type": "lean_to"}, 20, needs_name=True),
    OsmRule(Category.SWIMMING_SPOTS, {"leisure": "swimming_area"}, 150),
    OsmRule(Category.SWIMMING_SPOTS, {"leisure": "bathing_place"}, 150),
    OsmRule(Category.SHOWERS, {"amenity": "shower"}, 20),
    OsmRule(Category.DUMP_STATIONS, {"amenity": "sanitary_dump_station"}, 100),
    OsmRule(Category.BOOK_EXCHANGES, {"amenity": "public_bookcase"}, 10),
    OsmRule(Category.BIKE_REPAIR_STATIONS, {"amenity": "bicycle_repair_station"}, 20),
    OsmRule(Category.MUSEUMS_GALLERIES, {"tourism": "museum", "fee": "no"}, 40, needs_name=True),
    OsmRule(Category.MUSEUMS_GALLERIES, {"tourism": "gallery", "fee": "no"}, 40, needs_name=True),
    OsmRule(Category.BIKE_PARKING, {"amenity": "bicycle_parking"}, 10),
    OsmRule(Category.PARKS_AND_RESERVES, {"leisure": "park"}, None, needs_name=True),
    OsmRule(Category.PARKS_AND_RESERVES, {"leisure": "nature_reserve"}, None, needs_name=True),
)
_KEYS = tuple(dict.fromkeys(key for rule in _RULES for key in rule.tags))

# A nameless council parcel under a named OSM park is that park.
_UNNAMED_METRES = 60.0

_KEPT_TAGS = frozenset(
    {
        "artist_name", "artwork_type", "backcountry", "bicycle_parking", "bottle", "capacity",
        "changing_table", "covered", "dog", "height", "historic", "hot_water", "inscription", "lit", "man_made", "maxstay", "shelter_type", "sport",
        "start_date", "surface", "wikidata",
    }
)
# Facts about which thing it is, unlike "covered" or "changing_table".
_IDENTITY_TAGS = frozenset({"artist_name", "inscription", "start_date", "wikidata"})
_WEBSITE_KEYS = ("website", "contact:website", "url")


_OPEN_ACCESS = frozenset({"yes", "permissive", "public"})
_SCHOOL_VALUES = frozenset({"school", "kindergarten", "college", "university"})
# Open to visitors even inside school grounds, unlike a school's own courts and toilets.
_VISITED_AT_SCHOOLS = frozenset(
    {Category.HERITAGE_SITES, Category.MONUMENTS_MEMORIALS, Category.MUSEUMS_GALLERIES}
)
_PARK_VALUES = frozenset({"park", "nature_reserve", "garden"})


@dataclass
class OsmExtract:
    amenities: list[tuple[NormalizedFeature, OsmRule]]
    parks: list[NamedArea]


@dataclass
class OsmMerge:
    added: list[NormalizedFeature]
    filled: int  # listed amenities that gained a detail


def _is_public(tags: Mapping[str, str]) -> bool:
    return tags.get("access") not in _NOT_PUBLIC


def _is_charged(tags: Mapping[str, str]) -> bool:
    fee = tags.get("fee", "")
    return fee == "yes" or any(_HAS_AMOUNT.search(v) for v in (fee, tags.get("charge", "")))


def _is_warned_off(tags: Mapping[str, str]) -> bool:
    if "contamination" in tags or tags.get("hazard") == "contamination":
        return True
    return any(_WARNED_OFF.search(tags.get(k, "")) for k in ("name", "description", "note"))


def rule_for(tags: Mapping[str, str]) -> OsmRule | None:
    if not _is_public(tags) or _is_charged(tags) or _is_warned_off(tags):
        return None
    if tags.get("memorial") in _PERSONAL_MEMORIALS:
        return None
    for rule in _RULES:
        if all(v in tags.get(k, "").split(";") for k, v in rule.tags.items()):
            is_unproven = rule.is_rarely_a_sight and not any(k in tags for k in _SIGHT_KEYS)
            is_nameless = rule.needs_name and not tags.get("name")
            return None if is_unproven or is_nameless else rule
    return None


def to_feature(
    osm_id: str, tags: Mapping[str, str], lon: float, lat: float
) -> tuple[NormalizedFeature, OsmRule] | None:
    rule = rule_for(tags)
    if rule is None or osm_id in _NOT_VISITABLE:
        return None
    description = as_sentence(tags.get("description", ""))
    website = next((tags[k] for k in _WEBSITE_KEYS if tags.get(k, "").startswith("http")), None)
    paid = _yes_no(tags.get("fee"))
    feature = NormalizedFeature(
        id=f"{OSM_SOURCE}:{rule.category}:{osm_id}",
        category=rule.category,
        name=tags.get("name"),
        source=OSM_SOURCE,
        region=UNKNOWN_REGION,
        accessible=_yes_no(tags.get("wheelchair")),
        lon=round(lon, 7),
        lat=round(lat, 7),
        hours="Open 24 hours" if tags.get("opening_hours") == "24/7" else tags.get("opening_hours"),
        paid=paid,
        free=None if paid is None else not paid,
        description=description if len(description) >= _MIN_DESCRIPTION_LENGTH else None,
        website=website,
        data_credit=OSM_CREDIT,
        extra={k: v for k, v in tags.items() if k in _KEPT_TAGS},
    )
    if feature.description is not None:
        feature.description_source = OSM_CREDIT
        feature.description_url = _object_url(osm_id)
    return feature, rule


def _object_url(osm_id: str) -> str:
    kind = {"n": "node", "w": "way", "r": "relation"}[osm_id[0]]
    return f"https://www.openstreetmap.org/{kind}/{osm_id[1:]}"


def _yes_no(value: str | None) -> bool | None:
    return {"yes": True, "no": False}.get(value or "")


def merge_osm(
    existing: Iterable[NormalizedFeature],
    mapped: Iterable[tuple[NormalizedFeature, OsmRule]],
) -> OsmMerge:
    """Add what councils don't list; fill blanks in what they do."""
    index = NearbyIndex(existing)
    result = OsmMerge(added=[], filled=0)
    for feature, rule in mapped:
        same = [
            (likeness, distance, other.id, other)
            for distance, other in index.near(rule.category, feature.lon, feature.lat)
            if (likeness := _likeness(feature, other, rule, distance)) is not None
        ]
        if not same:
            index.add(feature)
            result.added.append(feature)
            continue
        likeness, _, _, listed = min(same, key=lambda s: s[:3])
        is_filled = _fill_blanks(listed, feature, likeness)
        result.filled += is_filled and listed.source != OSM_SOURCE
    return result


def _likeness(
    feature: NormalizedFeature, other: NormalizedFeature, rule: OsmRule, distance: float
) -> Likeness | None:
    ours, theirs = match_key(feature.name or ""), match_key(other.name or "")
    is_same_spot = rule.same_within_m is not None and distance <= rule.same_within_m
    if not ours or not theirs:
        is_near = is_same_spot or (rule.same_within_m is None and distance <= _UNNAMED_METRES)
        return Likeness.UNNAMED if is_near else None
    radius = match_radius_m(rule.category) if rule.same_within_m is None else rule.same_within_m
    if ours == theirs and distance <= radius:
        return Likeness.SAME_NAME
    if distance <= min(radius, SIMILAR_NAME_METRES) and is_similar_name(ours, theirs):
        return Likeness.SIMILAR_NAME
    # Two mapped records with different names were recorded as two places.
    if other.source == OSM_SOURCE:
        return None
    # A council may name a toilet after its park and a mapper after its street.
    is_facility_here = is_same_spot and rule.category in NAMED_AFTER_PARK
    # Separate statues really do stand this close together.
    is_touching = distance <= DEDUPE_METRES and rule.category is not Category.PUBLIC_ART
    return Likeness.SAME_SPOT_ONLY if is_facility_here or is_touching else None


def _fill_blanks(
    listed: NormalizedFeature, mapped: NormalizedFeature, likeness: Likeness
) -> bool:
    # Position alone is enough to share opening hours, not to say what the place is.
    is_certain = likeness is not Likeness.SAME_SPOT_ONLY
    changed = False
    attrs = ("name", "hours", "accessible", "paid", "free") + (("website",) if is_certain else ())
    for attr in attrs:
        if getattr(listed, attr) in (None, "") and getattr(mapped, attr) is not None:
            setattr(listed, attr, getattr(mapped, attr))
            changed = True
    if is_certain and listed.description is None and mapped.description is not None:
        listed.description = mapped.description
        listed.description_source = mapped.description_source
        listed.description_url = mapped.description_url
        changed = True
    for key, value in mapped.extra.items():
        if key not in listed.extra and (is_certain or key not in _IDENTITY_TAGS):
            listed.extra[key] = value
            changed = True
    if changed:
        listed.data_credit = OSM_CREDIT
    return changed


def download_extract(client: httpx.Client, cache_dir: Path) -> Path:
    path = cache_dir / _EXTRACT_FILE
    if path.exists():
        return path
    log.info("downloading the OpenStreetMap NZ extract (~400 MB)")
    partial = path.with_suffix(".partial")
    with client.stream(
        "GET", _EXTRACT_URL, timeout=_DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True
    ) as resp:
        resp.raise_for_status()
        with partial.open("wb") as file:
            for chunk in resp.iter_bytes():
                file.write(chunk)
    partial.replace(path)
    return path


def read_extract(path: Path) -> OsmExtract:
    has_key = osmium.filter.KeyFilter(*_KEYS)
    extract = OsmExtract(amenities=[], parks=[])
    schools: list[NamedArea] = []
    often_private: set[str] = set()
    for obj in osmium.FileProcessor(str(path)).with_areas(has_key).with_filter(has_key):
        located = _outline(obj)
        if located is None:
            continue
        osm_id, geometry = located
        point = representative_point(geometry, _WGS84_EPSG)
        if point is None:
            continue
        tags = {t.k: t.v for t in obj.tags}
        converted = to_feature(osm_id, tags, *point)
        if converted is not None:
            extract.amenities.append(converted)
            if converted[1].is_often_private and tags.get("access") not in _OPEN_ACCESS:
                often_private.add(converted[0].id)
        is_park = tags.get("leisure") in _PARK_VALUES and "name" in tags and _is_public(tags)
        is_school = tags.get("amenity") in _SCHOOL_VALUES
        if (is_park or is_school) and geometry["type"] == "MultiPolygon":
            rings = [ring for polygon in geometry["coordinates"] for ring in polygon]
            area = NamedArea(tags.get("name", ""), rings)
            (extract.parks if is_park else schools).append(area)
    extract.amenities = _open_to_public(extract, AreaIndex(schools), often_private)
    return extract


def _open_to_public(
    extract: OsmExtract, schools: AreaIndex, often_private: set[str]
) -> list[tuple[NormalizedFeature, OsmRule]]:
    """Mappers rarely tag access on a school's playground, a club's courts or a garden's gazebo."""
    parks = AreaIndex(extract.parks)
    return [
        (feature, rule)
        for feature, rule in extract.amenities
        if (
            feature.category in _VISITED_AT_SCHOOLS
            or schools.smallest_containing(feature.lon, feature.lat) is None
        )
        and (
            feature.id not in often_private
            or parks.smallest_containing(feature.lon, feature.lat) is not None
        )
    ]


def _outline(obj: object) -> tuple[str, dict[str, Any]] | None:
    """Id and GeoJSON geometry. A closed way is skipped: it also arrives as an area."""
    if isinstance(obj, osmium.osm.Node):
        point = [obj.location.lon, obj.location.lat]
        return f"n{obj.id}", {"type": "Point", "coordinates": point}
    if isinstance(obj, osmium.osm.Area):
        polygons = [
            [_points(outer), *(_points(inner) for inner in obj.inner_rings(outer))]
            for outer in obj.outer_rings()
        ]
        prefix = "w" if obj.from_way() else "r"
        return f"{prefix}{obj.orig_id()}", {"type": "MultiPolygon", "coordinates": polygons}
    if isinstance(obj, osmium.osm.Way) and not obj.is_closed():
        return f"w{obj.id}", {"type": "LineString", "coordinates": _points(obj.nodes)}
    return None


def _points(nodes: Iterable[osmium.osm.NodeRef]) -> list[list[float]]:
    return [[n.location.lon, n.location.lat] for n in nodes if n.location.valid()]
