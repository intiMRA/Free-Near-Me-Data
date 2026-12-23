"""Runs every enrichment step over the fetched amenities, in order of trust.

The source's own photo and prose always win; other sources only fill gaps.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..categories import Category
from ..config import UNKNOWN_REGION, publisher_name
from ..geo import haversine_m
from ..models import NormalizedFeature
from ..text import match_key
from . import wikimedia
from .areas import AreaIndex
from .facts import summarise
from .http_cache import CachedJsonClient
from .landmarks import WIKIDATA_SOURCE, find_landmarks
from .link_check import dead_links
from .nearby import Likeness
from .osm import OSM_CREDIT, OSM_SOURCE, download_extract, merge_osm, read_extract
from .places import (
    NAMED_AFTER_PARK,
    Place,
    PlaceIndex,
    fetch_places,
    match_radius_m,
    place_keys,
)
from .prose import ProseIndex, fetch_gazetteer, fetch_wikivoyage
from .regions import fetch_regions, region_at
from .swimming import add_swim_sites, fetch_swim_sites, note_water_quality

log = logging.getLogger("free_near_by_fetcher")

_WIKIPEDIA_LABEL = "Wikipedia (CC BY-SA 4.0)"
_LAST_NUMBER = re.compile(r"(?<!Category )\b(\d{1,5})\b(?!.*\d)")
_HERITAGE_NUMBER_BY_KEY: dict[str, re.Pattern[str]] = {
    "hnzpt_ref": _LAST_NUMBER,
    "hnzptreference": _LAST_NUMBER,
    "significance": re.compile(r"Register No\.?\s*(\d{1,5})"),
}
_PROPOSED = re.compile(r"proposed", re.IGNORECASE)
# Councils sometimes hold a different numbering in these fields, so confirm by location.
_HERITAGE_MATCH_METRES = 1000.0
# An explicit tag is stronger evidence than a name, and long beaches differ by kilometres.
_TAGGED_RADIUS_FACTOR = 4
_HERITAGE_PAGE = "https://www.heritage.org.nz/list-details/{number}"

# Named after the street or suburb they are in, so a photo of the namesake is misleading.
_NAMED_AFTER_LOCATION = frozenset(
    {Category.PARKING, Category.BIKE_PARKING, Category.EV_CHARGING}
)
# OpenStreetMap has its own `data_credit`; Wikidata is public domain.
_CREDITED_ELSEWHERE = frozenset({OSM_SOURCE, WIKIDATA_SOURCE})
_PHOTO_FIELDS: tuple[str, ...] = (
    "image_url", "image_caption", "image_credit", "image_license", "image_source_url",
)
_DESCRIPTION_FIELDS: tuple[str, ...] = ("description", "description_source", "description_url")

_NAMEABLE_AFTER_PARK = NAMED_AFTER_PARK | {Category.BIKE_PARKING, Category.PARKING}
# A match shows the setting, not the amenity: the wall a mural is on, the park a toilet is in.
_STANDS_IN_NAMED_PLACE = NAMED_AFTER_PARK | {Category.PUBLIC_ART}

@dataclass
class EnrichmentReport:
    total: int = 0
    swim_sites_added: int = 0
    osm_added: int = 0
    osm_filled: int = 0
    landmarks_added: int = 0
    dead_photos_removed: int = 0
    with_photo: int = 0
    with_description: int = 0
    with_summary: int = 0
    with_locality: int = 0


@dataclass(frozen=True)
class _Match:
    place: Place
    is_setting: bool = False  # the place contains the amenity rather than being it


def enrich(
    features: list[NormalizedFeature], http: httpx.Client, cache_dir: Path
) -> tuple[list[NormalizedFeature], EnrichmentReport]:
    client = CachedJsonClient(http, cache_dir)
    monitored = fetch_swim_sites(http, cache_dir)
    swim_sites = add_swim_sites(features, monitored)
    features = features + swim_sites
    extract = read_extract(download_extract(http, cache_dir))
    osm = merge_osm(features, extract.amenities)
    log.info("added %d amenities from OpenStreetMap", len(osm.added))
    features = features + osm.added
    note_water_quality(features, monitored)
    _name_after_park(features, AreaIndex(extract.parks))

    places = fetch_places(client)
    log.info("loaded %d Wikidata places", len(places))
    index = PlaceIndex(places)

    landmarks = find_landmarks(places, features)
    enriched = features + [feature for feature, _ in landmarks.added]
    report = EnrichmentReport(total=len(enriched), landmarks_added=len(landmarks.added))
    report.swim_sites_added = len(swim_sites)
    report.osm_added, report.osm_filled = len(osm.added), osm.filled

    report.dead_photos_removed = _drop_dead_photos(enriched, http, cache_dir)
    _locate(enriched, index, client)

    matches = {
        feature_id: _Match(listed.place, is_setting=listed.likeness is Likeness.SAME_SPOT_ONLY)
        for feature_id, listed in landmarks.already_listed.items()
    }
    matches |= {feature.id: _Match(place) for feature, place in landmarks.added}
    matches |= {f.id: m for f in features if (m := _match(f, index)) is not None}
    _add_listing_details(features, matches, index)
    log.info("matched %d amenities to a Wikidata place", len(matches))
    _add_extracts(enriched, matches, client)
    _add_prose(enriched, ProseIndex(fetch_wikivoyage(client)))
    _add_prose(enriched, ProseIndex(fetch_gazetteer(http, cache_dir)))
    _add_photos(enriched, matches, client)
    _share_between_namesakes(enriched)
    for feature in enriched:
        feature.summary = summarise(feature)
        if feature.publisher is None and feature.source not in _CREDITED_ELSEWHERE:
            feature.publisher = publisher_name(feature.source)

    report.with_photo = sum(f.image_url is not None for f in enriched)
    report.with_description = sum(f.description is not None for f in enriched)
    report.with_summary = sum(f.summary is not None for f in enriched)
    report.with_locality = sum(f.locality is not None for f in enriched)
    return enriched, report


def _name_after_park(features: Iterable[NormalizedFeature], parks: AreaIndex) -> None:
    """Name nameless facilities the way councils do: after the park they stand in."""
    for feature in features:
        if feature.name or feature.category not in _NAMEABLE_AFTER_PARK:
            continue
        park = parks.smallest_containing(feature.lon, feature.lat)
        if park is not None:
            feature.name = park.name
            feature.data_credit = OSM_CREDIT


def _drop_dead_photos(
    features: Iterable[NormalizedFeature], http: httpx.Client, cache_dir: Path
) -> int:
    with_photo = [f for f in features if f.image_url is not None]
    dead = dead_links(http, {f.image_url for f in with_photo if f.image_url}, cache_dir / "photo_links.json")
    dropped = [f for f in with_photo if f.image_url in dead]
    for feature in dropped:
        feature.image_url = feature.image_credit = None
    return len(dropped)


def _locate(
    features: Iterable[NormalizedFeature], index: PlaceIndex, client: CachedJsonClient
) -> None:
    regions = fetch_regions(client)
    for feature in features:
        if feature.region == UNKNOWN_REGION:
            feature.region = region_at(regions, feature.lon, feature.lat)
        settlement = index.nearest_settlement(feature.lon, feature.lat)
        if settlement is not None:
            feature.locality = settlement.name


def heritage_number(feature: NormalizedFeature) -> str | None:
    """New Zealand Heritage List number quoted in a council's heritage record."""
    if feature.category is not Category.HERITAGE_SITES:
        return None
    values = {k.lower(): v for k, v in feature.extra.items()}
    for key, pattern in _HERITAGE_NUMBER_BY_KEY.items():
        text = str(values.get(key, ""))
        if _PROPOSED.search(text):
            continue
        found = pattern.search(text)
        if found is not None:
            return found[1]
    return None


def _add_listing_details(
    features: Iterable[NormalizedFeature], matches: dict[str, _Match], index: PlaceIndex
) -> None:
    """Heritage List link, only where the number is confirmed; name for nameless matches."""
    for feature in features:
        if _listed_place(feature, index) is not None:
            number = heritage_number(feature)
            feature.website = feature.website or _HERITAGE_PAGE.format(number=number)
        match = matches.get(feature.id)
        if match is not None and not feature.name:
            feature.name = match.place.name


def _listed_place(feature: NormalizedFeature, index: PlaceIndex) -> Place | None:
    number = heritage_number(feature)
    place = index.by_heritage_number(number) if number is not None else None
    if place is None:
        return None
    distance = haversine_m((feature.lon, feature.lat), (place.lon, place.lat))
    return place if distance <= _HERITAGE_MATCH_METRES else None


def _tagged_place(feature: NormalizedFeature, index: PlaceIndex) -> Place | None:
    """The Wikidata entity an OSM mapper tagged, unless it is the operator or far away."""
    place = index.by_entity_id(str(feature.extra.get("wikidata", "")))
    if place is None or place.is_organisation:
        return None
    distance = haversine_m((feature.lon, feature.lat), (place.lon, place.lat))
    limit = match_radius_m(feature.category) * _TAGGED_RADIUS_FACTOR
    return place if distance <= limit else None


def _match(feature: NormalizedFeature, index: PlaceIndex) -> _Match | None:
    tagged = _tagged_place(feature, index)
    if tagged is not None:
        return _Match(tagged, is_setting=feature.category in _STANDS_IN_NAMED_PLACE)
    listed = _listed_place(feature, index)
    if listed is not None:
        return _Match(listed)
    if not feature.name or feature.category in _NAMED_AFTER_LOCATION:
        return None
    place = index.by_name(feature.name, feature.category, feature.lon, feature.lat)
    if place is None:
        return None
    return _Match(place, is_setting=feature.category in _STANDS_IN_NAMED_PLACE)


def _add_extracts(
    features: Iterable[NormalizedFeature], matches: dict[str, _Match], client: CachedJsonClient
) -> None:
    wanted = {
        f.id: match.place.article_title
        for f in features
        if f.description is None
        and (match := matches.get(f.id)) is not None
        and not match.is_setting
        and match.place.article_title is not None
    }
    extracts = wikimedia.fetch_extracts(client, wanted.values())
    for feature in features:
        title = wanted.get(feature.id)
        if title is None or title not in extracts:
            continue
        feature.description = extracts[title]
        feature.description_source = _WIKIPEDIA_LABEL
        feature.description_url = wikimedia.article_url(title)


def _add_prose(features: Iterable[NormalizedFeature], prose: ProseIndex) -> None:
    for feature in features:
        if feature.description is not None or not feature.name:
            continue
        if feature.category in _STANDS_IN_NAMED_PLACE | _NAMED_AFTER_LOCATION:
            continue
        found = prose.find(feature.name, feature.category, feature.lon, feature.lat)
        if found is not None:
            feature.description = found.text
            feature.description_source = found.source
            feature.description_url = found.url


def _share_between_namesakes(features: list[NormalizedFeature]) -> None:
    """One park is often several land parcels and a dozen facilities, but only one of the
    records has the council's photo and description."""
    parks: dict[str, list[NormalizedFeature]] = defaultdict(list)
    for feature in features:
        has_content = feature.image_url is not None or feature.description is not None
        if feature.category is Category.PARKS_AND_RESERVES and feature.name and has_content:
            for key in place_keys(feature.name)[:1]:
                parks[key].append(feature)
    # Resolve first, then copy, so content can't hop from park to park.
    copies: list[tuple[NormalizedFeature, NormalizedFeature, tuple[str, ...]]] = []
    for feature in features:
        is_park = feature.category is Category.PARKS_AND_RESERVES
        if not feature.name or not (is_park or feature.category in NAMED_AFTER_PARK):
            continue
        near = [
            (haversine_m((feature.lon, feature.lat), (p.lon, p.lat)), p.id, p)
            for key in place_keys(feature.name)
            for p in parks.get(key, ())
            if p is not feature
        ]
        near = [n for n in near if n[0] <= match_radius_m(feature.category)]
        for fields in (_PHOTO_FIELDS, _DESCRIPTION_FIELDS) if is_park else (_PHOTO_FIELDS,):
            givers = [n for n in near if getattr(n[2], fields[0]) is not None]
            if givers and getattr(feature, fields[0]) is None:
                copies.append((feature, min(givers, key=lambda n: n[:2])[2], fields))
    for feature, giver, fields in copies:
        for name in fields:
            setattr(feature, name, getattr(giver, name))
        if feature.category is not Category.PARKS_AND_RESERVES:
            feature.image_caption = giver.image_caption or giver.name


def _add_photos(
    features: Iterable[NormalizedFeature], matches: dict[str, _Match], client: CachedJsonClient
) -> None:
    chosen: dict[str, str] = {}
    captions: dict[str, str] = {}
    unmatched: list[NormalizedFeature] = []
    for feature in features:
        if feature.image_url is not None:
            continue
        match = matches.get(feature.id)
        if match is not None and match.place.image_file is not None:
            chosen[feature.id] = match.place.image_file
            if match.is_setting or _is_differently_named(feature, match.place):
                captions[feature.id] = match.place.name
        elif feature.name and _is_searchable(feature.name, feature.category):
            unmatched.append(feature)

    tiles = {wikimedia.tile_for(f.lon, f.lat) for f in unmatched}
    log.info("searching %d Commons tiles for %d amenities", len(tiles), len(unmatched))
    commons = wikimedia.CommonsIndex(wikimedia.fetch_geotagged_files(client, tiles))
    for feature in unmatched:
        assert feature.name is not None
        file = commons.find(feature.name, feature.category, feature.lon, feature.lat)
        if file is not None:
            chosen[feature.id] = file.name
            if feature.category in _STANDS_IN_NAMED_PLACE:
                captions[feature.id] = feature.name

    photos = wikimedia.fetch_photos(client, chosen.values())
    for feature in features:
        photo = photos.get(chosen.get(feature.id, ""))
        if photo is None:
            continue
        feature.image_url = photo.url
        feature.image_credit = photo.credit
        feature.image_license = photo.license
        feature.image_source_url = photo.source_url
        feature.image_caption = captions.get(feature.id)


def _is_differently_named(feature: NormalizedFeature, place: Place) -> bool:
    return feature.name is None or match_key(feature.name) != match_key(place.name)


def _is_searchable(name: str, category: Category) -> bool:
    return category not in _NAMED_AFTER_LOCATION and any(
        wikimedia.is_specific(key) for key in place_keys(name)
    )
