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

# Sources whose terms don't allow republishing under an open licence.
_NON_COMMERCIAL = "Northland Regional Council's terms are non-commercial, which an open dataset can't carry"
_UNLICENSED = "the publisher gives a disclaimer but no licence"
_NO_LICENCE_STATED = "neither the layer nor its publisher's portal states an open licence for it"
_NO_DERIVATIVES = "Bay of Plenty Regional Council licenses it CC BY-ND, which forbids the changes an open dataset makes"
_BASE_MAP_LICENCE_ONLY = "Rangitīkei's only licence statement covers the LINZ base map, not its own records"

# (category, council) sources the ArcGIS crawl mis-filed: the layer exists but is
# the wrong *granularity* for the amenity — it publishes sub-features (cadastral
# parcels, vegetation polygons, burials) rather than the named place a user looks
# for. They arrive ~100% unnamed and are dropped here at load time, so a future
# re-crawl that re-adds them to fetch_urls.json can't reintroduce the noise.
# Sources left out for their licence are listed here too, for the same durability.
DENYLISTED_SOURCES: dict[tuple[Category, str], str] = {
    (Category.PARKS_AND_RESERVES, "greater_wellington"): "cadastral reserve parcels, not named parks",
    (Category.PARKS_AND_RESERVES, "hawkes_bay_regional"): "vegetation-management polygons, not named parks",
    (Category.SWIMMING_POOLS, "christchurch"): "BuildingControl private pool-fencing register, not public pools",
    (Category.SPORTS_COURTS, "wellington"): "play-area layer (playgrounds), not sports courts",
    (Category.WALKING_TRACKS, "tasman"): "indicative walkways in the district plan, not built tracks",
    (Category.MONUMENTS_MEMORIALS, "auckland"): "museum viewshaft contours, not monuments",
    (Category.MONUMENTS_MEMORIALS, "christchurch"): "Furniture asset layer — 90% park furniture, not monuments",
    (Category.HERITAGE_SITES, "northland_regional"): _NON_COMMERCIAL,
    (Category.BOAT_RAMPS, "northland_regional"): _NON_COMMERCIAL,
    (Category.BEACHES, "northland_regional"): _NON_COMMERCIAL,
    (Category.SURF_BREAKS, "northland_regional"): _NON_COMMERCIAL,
    (Category.SURF_BREAKS, "northland_national_surf"): _NON_COMMERCIAL,
    (Category.SURF_BREAKS, "northland_other_surf"): _NON_COMMERCIAL,
    (Category.PUBLIC_TOILETS, "thames_coromandel"): _UNLICENSED,
    (Category.LIBRARIES, "thames_coromandel"): _UNLICENSED,
    (Category.COMMUNITY_CENTRES_HALLS, "thames_coromandel"): _UNLICENSED,
    (Category.PLAYGROUNDS, "whangarei"): _UNLICENSED,
    (Category.PUBLIC_TOILETS, "whangarei"): _UNLICENSED,
    (Category.PUBLIC_TOILETS, "kaipara"): _UNLICENSED,
    (Category.PUBLIC_TOILETS, "rangitikei"): _BASE_MAP_LICENCE_ONLY,
    (Category.LIBRARIES, "rangitikei"): _BASE_MAP_LICENCE_ONLY,
    (Category.COMMUNITY_CENTRES_HALLS, "rangitikei"): _BASE_MAP_LICENCE_ONLY,
    (Category.HERITAGE_SITES, "rangitikei"): _BASE_MAP_LICENCE_ONLY,
    (Category.DUMP_STATIONS, "rangitikei"): _BASE_MAP_LICENCE_ONLY,
    (Category.PARKS_AND_RESERVES, "bay_of_plenty"): _NO_DERIVATIVES,
    (Category.HERITAGE_SITES, "bay_of_plenty"): _NO_DERIVATIVES,
    (Category.WATERFALLS, "bay_of_plenty"): _NO_LICENCE_STATED,
    (Category.COMMUNITY_CENTRES_HALLS, "marlborough"): "the layer's terms forbid use outside the council",
    (Category.HERITAGE_SITES, "co_lab"): _NO_LICENCE_STATED,
    (Category.WALKING_TRACKS, "co_lab"): _NO_LICENCE_STATED,
    (Category.PLAYGROUNDS, "taupo"): _NO_LICENCE_STATED,
    (Category.PARKING, "taupo"): _NO_LICENCE_STATED,
    (Category.COMMUNITY_CENTRES_HALLS, "palmerston_north"): _NO_LICENCE_STATED,
    (Category.PARKS_AND_RESERVES, "whakatane"): _NO_LICENCE_STATED,
    (Category.PLAYGROUNDS, "whakatane"): _NO_LICENCE_STATED,
    (Category.SKATE_PARKS, "whakatane"): _NO_LICENCE_STATED,
    (Category.PUBLIC_TOILETS, "whakatane"): _NO_LICENCE_STATED,
    (Category.COMMUNITY_CENTRES_HALLS, "whakatane"): _NO_LICENCE_STATED,
    (Category.PARKING, "porirua"): _NO_LICENCE_STATED,
    (Category.PUBLIC_TOILETS, "south_waikato"): _NO_LICENCE_STATED,
    (Category.LIBRARIES, "south_waikato"): _NO_LICENCE_STATED,
    (Category.COMMUNITY_CENTRES_HALLS, "south_waikato"): _NO_LICENCE_STATED,
    (Category.SWIMMING_POOLS, "south_waikato"): _NO_LICENCE_STATED,
    (Category.BOAT_RAMPS, "south_waikato"): _NO_LICENCE_STATED,
    (Category.DOG_OFFLEASH, "nelson"): "dog-control layer with only prohibited and on-lead areas, no off-leash ones",
}

# Council slug -> NZ region. Used to tag every normalized feature so the app
# can filter by region. Unknown councils fall back to "Unknown".
COUNCIL_REGIONS: dict[str, str] = {
    "gisborne_kaiti_hill": "Gisborne",
    "gisborne_motu_trails": "Gisborne",
    "taranaki_regional_pukeiti": "Taranaki",
    "greater_wellington_regional_parks": "Wellington",
    "hawkes_bay_regional_parks": "Hawke's Bay",
    "marlborough_parks": "Marlborough",
    "auckland_park_furniture": "Auckland",
    "marlborough_tracks": "Marlborough",
    "marlborough_responsible_camping": "Marlborough",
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
    "clutha_rural": "Otago",
    "south_taranaki": "Taranaki",
    "south_wairarapa": "Wellington",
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


# Publishers as credited beside their photos and data.
PUBLISHER_NAMES = {
    "auckland": "Auckland Council",
    "auckland_park_furniture": "Auckland Council",
    "bay_of_plenty": "Bay of Plenty Regional Council",
    "canterbury_coast": "Environment Canterbury",
    "canterbury_lakes": "Environment Canterbury",
    "canterbury_rivers": "Environment Canterbury",
    "christchurch": "Christchurch City Council",
    "clutha": "Clutha District Council",
    "co_lab": "Co-Lab, for the Waikato councils",
    "department_of_conservation": "Department of Conservation",
    "environment_canterbury": "Environment Canterbury",
    "far_north": "Far North District Council",
    "gisborne": "Gisborne District Council",
    "greater_wellington": "Greater Wellington Regional Council",
    "hamilton": "Hamilton City Council",
    "hastings": "Hastings District Council",
    "herenga_nuku_aotearoa_the_outdoor_access_commission": "Herenga Nuku Aotearoa, the Outdoor Access Commission",
    "kaipara": "Kaipara District Council",
    "kapiti_coast": "Kāpiti Coast District Council",
    "lawa": "LAWA and regional councils",
    "marlborough": "Marlborough District Council",
    "marlborough_parks": "Marlborough District Council",
    "manawatu": "Manawatū District Council",
    "gisborne_kaiti_hill": "Gisborne District Council",
    "gisborne_motu_trails": "Gisborne District Council",
    "taranaki_regional_pukeiti": "Taranaki Regional Council",
    "greater_wellington_regional_parks": "Greater Wellington Regional Council",
    "hawkes_bay_regional_parks": "Hawke's Bay Regional Council",
    "hauraki": "Hauraki District Council",
    "marlborough_tracks": "Marlborough District Council",
    "marlborough_responsible_camping": "Marlborough District Council",
    "national_institute_of_water_and_atmospheric_research_limited": "NIWA",
    "nelson": "Nelson City Council",
    "clutha_rural": "Clutha District Council",
    "south_taranaki": "South Taranaki District Council",
    "south_wairarapa": "South Wairarapa District Council",
    "new_plymouth": "New Plymouth District Council",
    "northland_national_surf": "Northland Regional Council",
    "northland_other_surf": "Northland Regional Council",
    "northland_regional": "Northland Regional Council",
    "palmerston_north": "Palmerston North City Council",
    "porirua": "Porirua City Council",
    "queenstown_lakes": "Queenstown Lakes District Council",
    "rangitikei": "Rangitīkei District Council",
    "selwyn": "Selwyn District Council",
    "south_waikato": "South Waikato District Council",
    "tararua": "Tararua District Council",
    "tasman": "Tasman District Council",
    "taupo": "Taupō District Council",
    "thames_coromandel": "Thames-Coromandel District Council",
    "upper_hutt": "Upper Hutt City Council",
    "upper_hutt_landmarks": "Upper Hutt City Council",
    "waikato_regional": "Waikato Regional Council",
    "waimakariri": "Waimakariri District Council",
    "waimakariri_venues": "Waimakariri District Council",
    "waipa": "Waipā District Council",
    "waka_kotahi_nzta": "NZ Transport Agency Waka Kotahi",
    "wellington": "Wellington City Council",
    "wellington_murals": "Wellington City Council",
    "wellington_walkways": "Wellington City Council",
    "western_bay_of_plenty": "Western Bay of Plenty District Council",
    "whakatane": "Whakatāne District Council",
    "whangarei": "Whangārei District Council",
}


def publisher_name(source: str) -> str:
    return PUBLISHER_NAMES.get(source, source.replace("_", " ").title())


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
