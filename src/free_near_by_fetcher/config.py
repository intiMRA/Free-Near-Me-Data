"""Config loading: fetch_urls.json -> list[Source]."""

from __future__ import annotations

import json
from pathlib import Path

from .models import Source

# Council slug -> NZ region. Used to tag every normalized feature so the app
# can filter by region. Unknown councils fall back to "Unknown".
COUNCIL_REGIONS: dict[str, str] = {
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
    "napier": "Hawke's Bay",
    "hastings": "Hawke's Bay",
    "new_plymouth": "Taranaki",
    "south_taranaki": "Taranaki",
    "taupo": "Waikato",
    "south_waikato": "Waikato",
    "hamilton": "Waikato",
    "waikato": "Waikato",
    "waipa": "Waikato",
    "tauranga": "Bay of Plenty",
    "rotorua": "Bay of Plenty",
    "western_bay_of_plenty": "Bay of Plenty",
    "whakatane": "Bay of Plenty",
    "bay_of_plenty": "Bay of Plenty",
    "whangarei": "Northland",
    "far_north": "Northland",
    "dunedin": "Otago",
    "queenstown_lakes": "Otago",
    "central_otago": "Otago",
    "invercargill": "Southland",
}


def region_for(council: str) -> str:
    return COUNCIL_REGIONS.get(council, "Unknown")


def load_sources(config_path: Path) -> list[Source]:
    """Parse the ``category -> {council -> url}`` config into flat Sources."""
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{config_path} must be a JSON object at the top level")

    sources: list[Source] = []
    for category, councils in raw.items():
        if not isinstance(councils, dict):
            raise ValueError(f"category {category!r} must map to an object")
        for council, url in councils.items():
            if not isinstance(url, str):
                raise ValueError(f"{category}.{council} url must be a string")
            sources.append(
                Source(
                    category=category,
                    council=council,
                    region=region_for(council),
                    url=url,
                )
            )
    return sources
