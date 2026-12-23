"""Config loading: fetch_urls.json -> list[Source]."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from .categories import Category
from .models import Source

log = logging.getLogger("free_near_by_fetcher")

# Categories dropped wholesale. Every layer filed under the cemeteries category
# publishes individual burial/interment records (one feature per grave, named after
# the deceased) rather than "find a cemetery" grounds — no everyday use, so we don't
# fetch the category at all.
DENYLISTED_CATEGORIES: set[Category] = {
    Category.CEMETERIES,
}

# (category, council) sources the ArcGIS crawl mis-filed: the layer exists but is
# the wrong *granularity* for the amenity — it publishes sub-features (cadastral
# parcels, vegetation polygons, burials) rather than the named place a user looks
# for. They arrive ~100% unnamed and are dropped here at load time, so a future
# re-crawl that re-adds them to fetch_urls.json can't reintroduce the noise.
DENYLISTED_SOURCES: dict[tuple[Category, str], str] = {
    (Category.PARKS_AND_RESERVES, "greater_wellington"): "cadastral reserve parcels, not named parks",
    (Category.PARKS_AND_RESERVES, "hawkes_bay_regional"): "vegetation-management polygons, not named parks",
    (Category.SWIMMING_POOLS, "christchurch"): "BuildingControl private pool-fencing register, not public pools",
    (Category.SPORTS_COURTS, "wellington"): "play-area layer (playgrounds), not sports courts",
    (Category.PARKS_AND_RESERVES, "hastings"): "park rubbish-bin asset layer, not parks",
    (Category.WALKING_TRACKS, "tasman"): "indicative walkways in the district plan, not built tracks",
    (Category.MONUMENTS_MEMORIALS, "auckland"): "museum viewshaft contours, not monuments",
    (Category.MONUMENTS_MEMORIALS, "christchurch"): "Furniture asset layer — 90% park furniture, not monuments",
}

# Council slug -> NZ region. Used to tag every normalized feature so the app
# can filter by region. Unknown councils fall back to "Unknown".
COUNCIL_REGIONS: dict[str, str] = {
    "marlborough_parks": "Marlborough",
    "marlborough_tracks": "Marlborough",
    "waimakariri_venues": "Canterbury",
    "waipa": "Waikato",
    "canterbury_coast": "Canterbury",
    "canterbury_lakes": "Canterbury",
    "canterbury_rivers": "Canterbury",
    "northland_national_surf": "Northland",
    "northland_other_surf": "Northland",
    "upper_hutt_landmarks": "Wellington",
    "wellington_murals": "Wellington",
    "wellington_walkways": "Wellington",
    "auckland": "Auckland",
    "wellington": "Wellington",
    "porirua": "Wellington",
    "lower_hutt": "Wellington",
    "upper_hutt": "Wellington",
    "kapiti_coast": "Wellington",
    "greater_wellington": "Wellington",
    "christchurch": "Canterbury",
    "environment_canterbury": "Canterbury",
    "selwyn": "Canterbury",
    "waimakariri": "Canterbury",
    "ashburton": "Canterbury",
    "timaru": "Canterbury",
    "palmerston_north": "Manawatu-Whanganui",
    "manawatu": "Manawatu-Whanganui",
    "whanganui": "Manawatu-Whanganui",
    "horowhenua": "Manawatu-Whanganui",
    "marlborough": "Marlborough",
    "nelson": "Nelson",
    "tasman": "Tasman",
    "gisborne": "Gisborne",
    "kaikoura": "Canterbury",
    "mackenzie": "Canterbury",
    "waimate": "Canterbury",
    "hurunui": "Canterbury",
    "napier": "Hawke's Bay",
    "hastings": "Hawke's Bay",
    "central_hawkes_bay": "Hawke's Bay",
    "wairoa": "Hawke's Bay",
    "hawkes_bay_regional": "Hawke's Bay",
    "new_plymouth": "Taranaki",
    "south_taranaki": "Taranaki",
    "stratford": "Taranaki",
    "taranaki_regional": "Taranaki",
    "taupo": "Waikato",
    "south_waikato": "Waikato",
    "hamilton": "Waikato",
    "waikato": "Waikato",
    "waikato_regional": "Waikato",
    "waipa": "Waikato",
    "matamata_piako": "Waikato",
    "thames_coromandel": "Waikato",
    "hauraki": "Waikato",
    "otorohanga": "Waikato",
    "waitomo": "Waikato",
    "tauranga": "Bay of Plenty",
    "rotorua": "Bay of Plenty",
    "western_bay_of_plenty": "Bay of Plenty",
    "whakatane": "Bay of Plenty",
    "kawerau": "Bay of Plenty",
    "opotiki": "Bay of Plenty",
    "bay_of_plenty": "Bay of Plenty",
    "whangarei": "Northland",
    "far_north": "Northland",
    "kaipara": "Northland",
    "northland_regional": "Northland",
    "dunedin": "Otago",
    "queenstown_lakes": "Otago",
    "central_otago": "Otago",
    "clutha": "Otago",
    "waitaki": "Otago",
    "otago_regional": "Otago",
    "invercargill": "Southland",
    "gore": "Southland",
    "southland": "Southland",
    "southland_regional": "Southland",
    "carterton": "Wellington",
    "masterton": "Wellington",
    "south_wairarapa": "Wellington",
    "rangitikei": "Manawatu-Whanganui",
    "ruapehu": "Manawatu-Whanganui",
    "tararua": "Manawatu-Whanganui",
    "manawatu_whanganui": "Manawatu-Whanganui",
    "west_coast_regional": "West Coast",
    "buller": "West Coast",
    "grey": "West Coast",
    "westland": "West Coast",
    "chatham_islands": "Chatham Islands",
}


# Publishers of photos, as credited beside them.
_COUNCIL_NAMES = {
    "department_of_conservation": "Department of Conservation",
    "christchurch": "Christchurch City Council",
    "marlborough": "Marlborough District Council",
    "marlborough_parks": "Marlborough District Council",
    "hamilton": "Hamilton City Council",
    "upper_hutt": "Upper Hutt City Council",
    "upper_hutt_landmarks": "Upper Hutt City Council",
    "waimakariri": "Waimakariri District Council",
    "waimakariri_venues": "Waimakariri District Council",
    "whangarei": "Whangarei District Council",
    "south_waikato": "South Waikato District Council",
    "wellington": "Wellington City Council",
    "wellington_murals": "Wellington City Council",
}


def publisher_name(source: str) -> str:
    return _COUNCIL_NAMES.get(source, source.replace("_", " ").title())


UNKNOWN_REGION = "Unknown"


def region_for(council: str) -> str:
    return COUNCIL_REGIONS.get(council, UNKNOWN_REGION)


def load_sources(config_path: Path) -> list[Source]:
    """Parse the ``category -> {council -> url}`` config into flat Sources."""
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{config_path} must be a JSON object at the top level")

    sources: list[Source] = []
    for category, councils in raw.items():
        if not isinstance(councils, dict):
            raise ValueError(f"category {category!r} must map to an object")
        try:
            cat = Category(category)
        except ValueError as exc:
            raise ValueError(f"unknown category {category!r} in {config_path}") from exc
        if cat in DENYLISTED_CATEGORIES:
            log.info("skipping denylisted category %s", cat)
            continue
        for council, url in councils.items():
            if not isinstance(url, str):
                raise ValueError(f"{category}.{council} url must be a string")
            if reason := DENYLISTED_SOURCES.get((cat, council)):
                log.info("skipping denylisted source %s/%s (%s)", cat, council, reason)
                continue
            sources.append(
                Source(
                    category=cat,
                    council=council,
                    region=region_for(council),
                    url=url,
                )
            )
    return sources
