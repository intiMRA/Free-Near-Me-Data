"""NZ places from Wikidata, and the rules for matching an amenity to one."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import batched
from urllib.parse import unquote

from ..categories import Category
from ..geo import haversine_m, is_in_new_zealand
from ..text import match_key
from .http_cache import CachedJsonClient

_SPARQL_URL = "https://query.wikidata.org/sparql"
_ENTITY_API = "https://www.wikidata.org/w/api.php"
_LABEL_BATCH = 50
# Separate small queries because a combined one exceeds the service's 60 s limit.
_PLACES_QUERY = """
SELECT ?item ?itemLabel ?coord ?image ?article ?heritage WHERE {
  ?item wdt:P17 wd:Q664; wdt:P625 ?coord.
  OPTIONAL { ?item wdt:P18 ?image }
  OPTIONAL { ?article schema:about ?item; schema:isPartOf <https://en.wikipedia.org/> }
  OPTIONAL { ?item wdt:P3728 ?heritage }
  FILTER(BOUND(?image) || BOUND(?article))
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mi". }
}
"""
_TYPES_QUERY = """
SELECT DISTINCT ?item ?type WHERE { ?item wdt:P17 wd:Q664; wdt:P625 ?coord; wdt:P31 ?type. }
"""
_DISSOLVED_QUERY = """
SELECT ?item WHERE { ?item wdt:P17 wd:Q664; wdt:P625 ?coord; wdt:P576 ?dissolved. }
"""

_POINT = re.compile(r"Point\(([-\d.]+) ([-\d.]+)\)")
_COMMONS_FILE_PATH = "/Special:FilePath/"

_SETTLEMENT_TYPES = frozenset({"suburb", "locality", "town", "city", "human settlement", "village"})

# A same-named entity of one of these types is a different thing from the amenity:
# "Leigh" the beach is not Leigh the township.
_NOT_AN_AMENITY = re.compile(
    r"suburb|locality|\btown\b|\bcity\b|settlement|village|district|county|authority|"
    r"\bstreet\b|\broad\b|highway|school|college|university|company|organi[sz]ation|"
    r"shopping|retail|office|airport|aerodrome|radio|railway line|power station|"
    r"earthquake|ship|river\b|stream|mountain range|electorate|hospital|destroyed"
)

_ORGANISATION = re.compile(
    r"council|authority|diocese|company|organi[sz]ation|enterprise|business|government|"
    r"charity|association(?! football)|brand|agency|district|chain"
)

_GENERIC_NAMES = frozenset(
    match_key(n)
    for n in (
        "Beach", "Building", "Church", "Cottage", "Domain", "Dwelling", "Field", "Hall", "House",
        "Library", "Lookout", "Memorial", "Memorial Hall", "Memorial Park", "Park", "Playground",
        "Public Hall", "Public Library", "Recreation Ground", "Recreation Reserve", "Reserve",
        "Scenic Reserve", "School", "Shop", "Shops", "Station", "Toilets", "Track", "Villa",
        "War Memorial", "Walkway", "Railway Station", "Post Office", "Community Centre",
    )
)

# "Avonhead Park Playground" -> "Avonhead Park": the facility sits in the named place.
_FACILITY_SUFFIX = re.compile(
    r"\s+(?:playground|play area|(?:public |restroom and )?toilets?|toilet block|"
    r"skate ?park|picnic area|bbqs?|dog park|dog exercise area|sports ?fields?|"
    r"boat ramp|jetty|wharf|car ?park|tennis courts?)$"
)

# Map pins for large places sit at a centroid, so two sources can disagree by a lot.
_LARGE_PLACE_CATEGORIES = frozenset(
    {
        Category.PARKS_AND_RESERVES,
        Category.WALKING_TRACKS,
        Category.CYCLEWAYS_SHARED_PATHS,
        Category.MOUNTAIN_BIKE_TRAILS,
        Category.BEACHES,
        Category.DOG_OFFLEASH,
        Category.SPORTS_FIELDS,
    }
)
# Councils and mappers often name these after the park they stand in.
NAMED_AFTER_PARK = frozenset(
    {
        Category.BBQS,
        Category.BOAT_RAMPS,
        Category.DRINKING_FOUNTAINS,
        Category.OUTDOOR_FITNESS,
        Category.PICNIC_AREAS,
        Category.PLAYGROUNDS,
        Category.PUBLIC_TOILETS,
        Category.PUMP_TRACKS,
        Category.SHELTERS,
        Category.SHOWERS,
        Category.SKATE_PARKS,
        Category.SPORTS_COURTS,
        Category.SPORTS_FIELDS,
        Category.WHARVES_JETTIES,
        Category.BIKE_REPAIR_STATIONS,
        Category.BOOK_EXCHANGES,
    }
)
_LARGE_PLACE_METRES = 1500.0
_SMALL_PLACE_METRES = 500.0
_AMBIGUOUS_WITHIN_METRES = 5000.0
_LOCALITY_WITHIN_METRES = 5000.0
_CELL_DEGREES = 0.1


@dataclass(frozen=True)
class Place:
    entity_id: str
    name: str
    lon: float
    lat: float
    types: tuple[str, ...] = ()
    image_file: str | None = None  # Commons file name, without the "File:" prefix
    article_title: str | None = None
    heritage_number: str | None = None

    @property
    def is_settlement(self) -> bool:
        return not _SETTLEMENT_TYPES.isdisjoint(self.types)

    @property
    def is_organisation(self) -> bool:
        return any(_ORGANISATION.search(t) for t in self.types)

    @property
    def can_be_amenity(self) -> bool:
        return not any(_NOT_AN_AMENITY.search(t) for t in self.types)


def match_radius_m(category: Category) -> float:
    if category in _LARGE_PLACE_CATEGORIES:
        return _LARGE_PLACE_METRES
    return _SMALL_PLACE_METRES


def place_keys(name: str) -> list[str]:
    """Match keys for an amenity name, most specific first; empty if too generic."""
    full = match_key(name)
    keys = [full, _FACILITY_SUFFIX.sub("", full)]
    return [k for k in dict.fromkeys(keys) if k and k not in _GENERIC_NAMES and not k.isdigit()]


class PlaceIndex:
    def __init__(self, places: Iterable[Place]) -> None:
        self._by_name: dict[str, list[Place]] = defaultdict(list)
        self._by_entity_id: dict[str, Place] = {}
        self._by_heritage_number: dict[str, Place] = {}
        self._settlements: dict[tuple[int, int], list[Place]] = defaultdict(list)
        for place in places:
            self._by_entity_id[place.entity_id] = place
            if place.is_settlement:
                self._settlements[_cell(place.lon, place.lat)].append(place)
            if place.can_be_amenity:
                self._by_name[match_key(place.name)].append(place)
            if place.heritage_number is not None:
                self._by_heritage_number.setdefault(place.heritage_number, place)

    def by_entity_id(self, entity_id: str) -> Place | None:
        return self._by_entity_id.get(entity_id)

    def by_heritage_number(self, number: str) -> Place | None:
        return self._by_heritage_number.get(number)

    def by_name(self, name: str, category: Category, lon: float, lat: float) -> Place | None:
        """The one same-named place nearby, or None when absent or ambiguous."""
        for key in place_keys(name):
            nearby = [
                (haversine_m((lon, lat), (p.lon, p.lat)), p) for p in self._by_name.get(key, ())
            ]
            nearby = [(d, p) for d, p in nearby if d <= _AMBIGUOUS_WITHIN_METRES]
            if len({p.entity_id for _, p in nearby}) != 1:
                continue
            distance, place = nearby[0]
            if distance <= match_radius_m(category):
                return place
        return None

    def nearest_settlement(self, lon: float, lat: float) -> Place | None:
        cx, cy = _cell(lon, lat)
        candidates = [
            (haversine_m((lon, lat), (p.lon, p.lat)), p.entity_id, p)
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for p in self._settlements.get((cx + dx, cy + dy), ())
        ]
        if not candidates:
            return None
        distance, _, place = min(candidates, key=lambda c: c[:2])
        return place if distance <= _LOCALITY_WITHIN_METRES else None


def _cell(lon: float, lat: float) -> tuple[int, int]:
    return math.floor(lon / _CELL_DEGREES), math.floor(lat / _CELL_DEGREES)


def fetch_places(client: CachedJsonClient) -> list[Place]:
    dissolved = {row["item"] for row in _select(client, _DISSOLVED_QUERY)}
    rows = [r for r in _select(client, _PLACES_QUERY) if r["item"] not in dissolved]

    wanted = {row["item"] for row in rows}
    types: dict[str, list[str]] = defaultdict(list)
    for row in _select(client, _TYPES_QUERY):
        if row["item"] in wanted:
            types[row["item"]].append(_entity_id(row["type"]))
    labels = _fetch_labels(client, {t for ids in types.values() for t in ids})

    places: dict[str, Place] = {}
    for row in rows:
        place = _parse_row(row, [labels[t] for t in types[row["item"]] if t in labels])
        if place is not None and is_in_new_zealand(place.lon, place.lat):
            places.setdefault(place.entity_id, place)
    return list(places.values())


def _fetch_labels(client: CachedJsonClient, entity_ids: Iterable[str]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for batch in batched(sorted(entity_ids), _LABEL_BATCH):
        data = client.get(
            _ENTITY_API,
            {
                "action": "wbgetentities",
                "format": "json",
                "props": "labels",
                "languages": "en",
                "ids": "|".join(batch),
            },
        )
        for entity_id, entity in data["entities"].items():
            label = entity.get("labels", {}).get("en")
            if label is not None:
                labels[entity_id] = label["value"]
    return labels


def _entity_id(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def _select(client: CachedJsonClient, query: str) -> list[dict[str, str]]:
    data = client.get(_SPARQL_URL, {"query": query, "format": "json"})
    return [{k: v["value"] for k, v in row.items()} for row in data["results"]["bindings"]]


def _parse_row(row: dict[str, str], types: Iterable[str]) -> Place | None:
    point = _POINT.match(row["coord"])
    entity_id = _entity_id(row["item"])
    name = row.get("itemLabel", "")
    # Wikidata labels an unnamed entity with its own id.
    if point is None or not name or name == entity_id:
        return None
    image = row.get("image", "")
    article = row.get("article", "")
    return Place(
        entity_id=entity_id,
        name=name,
        lon=float(point[1]),
        lat=float(point[2]),
        types=tuple(sorted(types)),
        image_file=unquote(image.split(_COMMONS_FILE_PATH, 1)[1]) if image else None,
        article_title=(
            unquote(article.split("/wiki/", 1)[1]).replace("_", " ") if article else None
        ),
        heritage_number=row.get("heritage"),
    )
