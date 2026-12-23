"""One-line summaries built only from attributes the source itself published.

Most council layers have no prose but do record useful facts ("Fully_Fenced",
"WaterBottleFiller"). These are stated as given; nothing is inferred.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from ..categories import Category
from ..models import NormalizedFeature
from ..text import clean_name

_SEPARATOR = " · "
_UNKNOWN_VALUES = frozenset(
    {"", "0", "99", "n/a", "na", "nil", "no", "none", "not applicable", "null", "other",
     "tbc", "undefined", "unknown"}
)
_YES_VALUES = frozenset({"yes", "y", "true"})
_MAX_FACT_LENGTH = 80
_WATTAGE = re.compile(r"(\d+)\s*kW")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z])(?=[A-Z])")


class Attributes:
    """Case-insensitive view of a feature's raw source attributes."""

    def __init__(self, extra: dict[str, Any]) -> None:
        self._values = {k.lower(): v for k, v in extra.items()}

    def text(self, *keys: str) -> str | None:
        for key in keys:
            value = self._values.get(key)
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                continue
            text = " ".join(str(value).split())
            if text.lower() not in _UNKNOWN_VALUES and len(text) <= _MAX_FACT_LENGTH:
                return text
        return None

    def raw(self, key: str) -> str:
        return str(self._values.get(key, ""))

    def is_yes(self, *keys: str) -> bool:
        return any(
            value is True or (isinstance(value, str) and value.strip().lower() in _YES_VALUES)
            for value in (self._values.get(k) for k in keys)
        )

    def count(self, *keys: str) -> int | None:
        for key in keys:
            text = self.text(key)
            if text is not None and re.fullmatch(r"\d+(?:\.0+)?", text):
                return int(float(text))
        return None

    def labels(self, by_key: dict[str, str]) -> list[str]:
        return [label for key, label in by_key.items() if self.is_yes(key)]


def _sentence(text: str) -> str:
    spaced = _CAMEL_BOUNDARY.sub(" ", text)
    return spaced[:1].upper() + spaced[1:].lower()


def _counted(count: int | None, singular: str, plural: str) -> list[str]:
    if count is None:
        return []
    return [f"{count} {singular if count == 1 else plural}"]


def _prefixed(prefix: str, text: str | None) -> list[str]:
    return [f"{prefix}{text}"] if text is not None else []


def _park(a: Attributes) -> list[str]:
    kind = a.text("paa_type", "reservetype", "park_type")
    if kind is None:
        # Only Christchurch's `Type` is a park type; elsewhere it is an asset code.
        kind = a.text("type") if a.text("parkid") else None
    facts = [_sentence(kind)] if kind else []
    return facts + _prefixed("Managed by ", a.text("managed_by"))


def _track(a: Attributes) -> list[str]:
    facts = _prefixed("Difficulty: ", _lower(a.text("difficulty")))
    walk_class, bike_class = a.text("walk_class"), a.text("mtb_class")
    facts += [_sentence(walk_class)] if walk_class else []
    facts += [f"{_sentence(bike_class)} mountain biking"] if bike_class else []
    duration = a.text("completiontime", "duration", "routetraveltime", "bikingtime")
    facts += _prefixed("Allow ", _lower(duration))
    facts += [t for t in (a.text("routedistance"),) if t]
    surface = a.text("surface")
    facts += [f"{_sentence(surface)} surface"] if surface else []
    facts += a.labels(
        {
            "wheelchair": "Wheelchair friendly",
            "pushcahair": "Pushchair friendly",  # sic: Porirua's published spelling
            "loop": "Loop",
            "toilets": "Toilets",
        }
    )
    dogs = a.text("dog_control", "routedogrestriction")
    return facts + ([_sentence(dogs) if "dog" in dogs.lower() else f"Dogs: {dogs.lower()}"] if dogs else [])


def _lower(text: str | None) -> str | None:
    return text.lower() if text is not None else None


def _playground(a: Attributes) -> list[str]:
    facts = []
    if a.text("playgroundsurfaceid"):
        surface = a.text("type")
        facts += [f"{_sentence(surface)} safety surface"] if surface else []
    age_group = a.text("playground_cat")
    facts += [_sentence(age_group)] if age_group else []
    return facts + a.labels(
        {
            "fully_fenced": "Fully fenced",
            "toilet_nearby": "Toilet nearby",
            "fountain_nearby": "Drinking water nearby",
        }
    )


def _sports_field(a: Attributes) -> list[str]:
    sport = a.text("sportcode", "sport")
    facts = [_sentence(sport.replace(";", ", ").replace("_", " "))] if sport else []
    surface = a.text("sportsurface", "surface")
    facts += [f"{_sentence(surface)} surface"] if surface else []
    facts += _prefixed("Season: ", _lower(a.text("seasons")))
    return facts + a.labels({"lights": "Floodlit", "lit": "Floodlit"})


def _fountain(a: Attributes) -> list[str]:
    return a.labels(
        {
            "waterbottlefiller": "Bottle filler",
            "dogbowl": "Dog bowl",
            "dog_bowl": "Dog bowl",
            "tap": "Tap",
            "bottle": "Bottle filler",
            "dog": "Dog bowl",
        }
    )


def _toilets(a: Attributes) -> list[str]:
    gender = a.text("gender")
    facts = [_sentence(gender)] if gender else []
    return facts + a.labels(
        {
            "baby_change_table_yn": "Baby change table",
            "changing_table": "Baby change table",
            "mobility_access": "Accessible toilet",
            "change_rm": "Changing room",
        }
    )


def _camping(a: Attributes) -> list[str]:
    category = a.text("campsitecategory")
    facts = [f"{_sentence(category)} campsite"] if category else []
    facts += _counted(a.count("numberofunpoweredsites"), "unpowered site", "unpowered sites")
    facts += _counted(a.count("numberofpoweredsites"), "powered site", "powered sites")
    facts += _prefixed("Access: ", _lower(a.text("access")))
    return facts + a.labels({"bookable": "Bookable"})


def _ev_charger(a: Attributes) -> list[str]:
    wattages = [int(w) for w in _WATTAGE.findall(a.raw("connectorslist"))]
    facts = [f"Up to {max(wattages)} kW"] if wattages else []
    facts += _counted(a.count("numberofconnectors"), "connector", "connectors")
    operator = a.text("operator")
    facts += [f"Operated by {clean_name(operator)}"] if operator else []
    return facts + a.labels({"is24hours": "Open 24 hours"})


def _bike_parking(a: Attributes) -> list[str]:
    facts = _counted(a.count("numracks", "quantity"), "rack", "racks")
    facts += _counted(a.count("capacity"), "space", "spaces")
    stand = a.text("stand_type", "bicycle_parking")
    facts += [_sentence(stand.replace("_", " "))] if stand else []
    return facts + a.labels({"covered": "Covered"})


def _parking(a: Attributes) -> list[str]:
    kind = a.text("class_1")
    limit = a.text("time_restriction_1")
    facts = [t for t in (kind, limit) if t]
    keys = ("car_park_spaces", "num_spaces", "spaces", "number_of_cars")
    spaces = facts + _counted(a.count(*keys), "space", "spaces")
    return spaces + _counted(a.count("mobility_spaces"), "mobility space", "mobility spaces")


def _public_art(a: Attributes) -> list[str]:
    facts = _prefixed("By ", a.text("artist", "artist_name"))
    kind = a.text("artwork_type")
    facts += [_sentence(kind.replace("_", " "))] if kind else []
    return facts + [t for t in (a.text("year", "start_date"),) if t]


def _waterfall(a: Attributes) -> list[str]:
    height = a.text("height")
    return [f"{height.removesuffix('m').strip()} m high"] if height else []


def _memorial(a: Attributes) -> list[str]:
    return [t for t in (a.text("inscription"),) if t]


_MAPPED_HERITAGE = {"wreck": "Shipwreck", "ruins": "Ruins", "lighthouse": "Lighthouse"}


def _heritage(a: Attributes) -> list[str]:
    kind = (
        a.text("site_type")
        or _MAPPED_HERITAGE.get(a.raw("historic"))
        or _MAPPED_HERITAGE.get(a.raw("man_made"))
    )
    facts = [_sentence(kind)] if kind else []
    return facts + [t for t in (a.text("address", "street_address", "addresslocation"),) if t]


def _dog_area(a: Attributes) -> list[str]:
    rule = a.text("on_off", "schedule")
    return [_sentence(rule)] if rule else []


def _picnic(a: Attributes) -> list[str]:
    material = a.text("topconstruction")
    facts = [f"{_sentence(material)} picnic table"] if material else []
    return facts + a.labels({"covered": "Covered"})


def _water_access(a: Attributes) -> list[str]:
    facts = [
        t.rstrip(". ") for t in (a.text("accessibility"), a.text("facilities")) if t is not None
    ]
    facts = [t for t in facts if t.lower() not in _UNKNOWN_VALUES]
    return facts + a.labels({"fishing": "Fishing", "boat_ramp": "Boat ramp"})


def _shower(a: Attributes) -> list[str]:
    return a.labels({"hot_water": "Hot water"})


def _shelter(a: Attributes) -> list[str]:
    kind = a.text("shelter_type")
    return [_sentence(kind.replace("_", " "))] if kind else []


def _hut(a: Attributes) -> list[str]:
    # The Department of Conservation publishes attributes as numbered pairs:
    # 3 holds the facilities ("Heating, Toilets - non-flush"), 4 the bunks ("6 each").
    doc_bunks = re.fullmatch(r"(\d+) each", a.raw("charvalue4"))
    bunks = int(doc_bunks.group(1)) if doc_bunks else a.count("capacity", "bunks")
    # "Toilets - non-flush" reads as "non-flush toilets".
    facilities = ", ".join(
        " ".join(reversed(item.split(" - "))) if item.startswith("Toilets - ") else item
        for item in a.raw("charvalue3").replace(" - not treated", " (not treated)").split(", ")
        if item
    )
    return _counted(bunks or None, "bunk", "bunks") + (
        [_sentence(facilities)] if facilities else []
    )


def _pantry(a: Attributes) -> list[str]:
    facts = [t for t in (a.text("type"), a.text("location_description")) if t]
    return facts + _prefixed("Open ", a.text("opening_times"))


def _hot_pool(a: Attributes) -> list[str]:
    # Standing New Zealand health advice for every geothermal pool (amoebic meningitis).
    return ["Keep your head above the water", "Check the temperature before getting in"]


def _surf_break(a: Attributes) -> list[str]:
    kind = a.text("type")
    return [_sentence(kind)] if kind else []


def _jetty(a: Attributes) -> list[str]:
    material, kind = a.text("construction"), a.text("type")
    return [_sentence(f"{material} {kind}")] if material and kind else []


_FACTS: dict[Category, Callable[[Attributes], list[str]]] = {
    Category.PARKS_AND_RESERVES: _park,
    Category.WALKING_TRACKS: _track,
    Category.CYCLEWAYS_SHARED_PATHS: _track,
    Category.MOUNTAIN_BIKE_TRAILS: _track,
    Category.PLAYGROUNDS: _playground,
    Category.SPORTS_FIELDS: _sports_field,
    Category.DRINKING_FOUNTAINS: _fountain,
    Category.PUBLIC_TOILETS: _toilets,
    Category.CAMPING: _camping,
    Category.EV_CHARGING: _ev_charger,
    Category.BIKE_PARKING: _bike_parking,
    Category.PARKING: _parking,
    Category.PUBLIC_ART: _public_art,
    Category.HERITAGE_SITES: _heritage,
    Category.MONUMENTS_MEMORIALS: _memorial,
    Category.WATERFALLS: _waterfall,
    Category.DOG_OFFLEASH: _dog_area,
    Category.PICNIC_AREAS: _picnic,
    Category.WHARVES_JETTIES: _jetty,
    Category.SPORTS_COURTS: _sports_field,
    Category.SWIMMING_SPOTS: _water_access,
    Category.WATER_ACCESS: _water_access,
    Category.SHOWERS: _shower,
    Category.BIKE_REPAIR_STATIONS: _picnic,
    Category.SURF_BREAKS: _surf_break,
    Category.SHELTERS: _shelter,
    Category.FREE_HUTS: _hut,
    Category.HOT_POOLS: _hot_pool,
    Category.COMMUNITY_PANTRIES: _pantry,
}


def summarise(feature: NormalizedFeature) -> str | None:
    builder = _FACTS.get(feature.category)
    if builder is None:
        return None
    facts = list(dict.fromkeys(builder(Attributes(feature.extra))))
    return _SEPARATOR.join(facts) if facts else None
