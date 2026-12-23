"""Wikipedia extracts and Wikimedia Commons photos, with the credit each requires."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import batched
from typing import Any
from urllib.parse import quote

from ..categories import Category
from ..geo import haversine_m
from ..text import match_key, plain_text
from .http_cache import CachedJsonClient
from .places import match_radius_m, place_keys

log = logging.getLogger("free_near_by_fetcher")

_COMMONS_API = "https://commons.wikimedia.org/w/api.php"
_WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
_IMAGE_WIDTH = 960
_METADATA_BATCH = 50
_EXTRACT_BATCH = 20
_EXTRACT_SENTENCES = "3"
_MIN_EXTRACT_LENGTH = 60

_TILE_DEGREES = 0.1
_MIN_TILE_DEGREES = 0.0125
_TILE_RESULT_LIMIT = 500

_PHOTO_FILE = re.compile(r"\.jpe?g$", re.IGNORECASE)
_NOT_A_PHOTO_OF_THE_PLACE = re.compile(
    r"\b(?:map|plan|logo|poster|diagram|chart|newspaper|portrait|certificate|sign|plaque|"
    r"aerial survey|satellite|landsat|specimen|insect|moth|beetle|spider)s?\b"
)
_HISTORIC_YEAR = re.compile(r"\b1[89]\d\d\b")
_MIN_TITLE_WORDS = 2


@dataclass(frozen=True)
class Photo:
    url: str
    credit: str
    license: str
    source_url: str


@dataclass(frozen=True)
class CommonsFile:
    name: str
    lon: float
    lat: float


@dataclass(frozen=True)
class Tile:
    west: float
    south: float
    size: float

    def quarters(self) -> list[Tile]:
        half = self.size / 2
        return [
            Tile(self.west + dx * half, self.south + dy * half, half)
            for dx in (0, 1)
            for dy in (0, 1)
        ]


def fetch_extracts(client: CachedJsonClient, titles: Iterable[str]) -> dict[str, str]:
    """Opening sentences of each English Wikipedia article, keyed by requested title."""
    extracts: dict[str, str] = {}
    for batch in batched(sorted(set(titles)), _EXTRACT_BATCH):
        data = client.get(
            _WIKIPEDIA_API,
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "extracts",
                "exintro": "1",
                "explaintext": "1",
                "exsentences": _EXTRACT_SENTENCES,
                "exlimit": str(_EXTRACT_BATCH),
                "titles": "|".join(batch),
            },
        )
        for page in data.get("query", {}).get("pages", []):
            text = plain_text(page.get("extract", ""))
            if len(text) >= _MIN_EXTRACT_LENGTH:
                extracts[page["title"]] = text
    return extracts


def article_url(title: str) -> str:
    return "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))


def fetch_photos(client: CachedJsonClient, file_names: Iterable[str]) -> dict[str, Photo]:
    """Display URL, author and licence of each Commons file, keyed by file name."""
    photos: dict[str, Photo] = {}
    for batch in batched(sorted(set(file_names)), _METADATA_BATCH):
        data = client.get(
            _COMMONS_API,
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "iiextmetadatafilter": "Artist|LicenseShortName",
                "titles": "|".join(f"File:{name}" for name in batch),
            },
        )
        query = data.get("query", {})
        requested = {n["to"]: n["from"] for n in query.get("normalized", [])}
        for page in query.get("pages", []):
            photo = _parse_photo(page)
            if photo is not None:
                title = requested.get(page["title"], page["title"])
                photos[title.removeprefix("File:")] = photo
    return photos


def _parse_photo(page: dict[str, Any]) -> Photo | None:
    infos = page.get("imageinfo")
    if not infos:
        return None
    metadata = infos[0].get("extmetadata", {})
    license_name = plain_text(str(metadata.get("LicenseShortName", {}).get("value", "")))
    if not license_name:
        return None
    credit = plain_text(str(metadata.get("Artist", {}).get("value", "")))
    name = page["title"].removeprefix("File:")
    return Photo(
        url=(
            "https://commons.wikimedia.org/wiki/Special:FilePath/"
            f"{quote(name.replace(' ', '_'))}?width={_IMAGE_WIDTH}"
        ),
        credit=credit or "Wikimedia Commons",
        license=license_name,
        source_url=infos[0]["descriptionurl"],
    )


def tile_for(lon: float, lat: float) -> Tile:
    return Tile(
        round(math.floor(lon / _TILE_DEGREES) * _TILE_DEGREES, 4),
        round(math.floor(lat / _TILE_DEGREES) * _TILE_DEGREES, 4),
        _TILE_DEGREES,
    )


def fetch_geotagged_files(
    client: CachedJsonClient, tiles: Iterable[Tile]
) -> Iterator[CommonsFile]:
    """Photos located in the tiles, splitting any tile that hits the result limit."""
    pending = sorted(set(tiles), key=lambda t: (t.west, t.south))
    total = len(pending)
    done = 0
    while pending:
        tile = pending.pop()
        done += 1
        if done % 200 == 0:
            log.info("searched %d Commons tiles (%d queued, %d initially)", done, len(pending), total)
        north, east = tile.south + tile.size, tile.west + tile.size
        data = client.get(
            _COMMONS_API,
            {
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "list": "geosearch",
                "gsnamespace": "6",
                "gslimit": str(_TILE_RESULT_LIMIT),
                "gsbbox": f"{north:.5f}|{tile.west:.5f}|{tile.south:.5f}|{east:.5f}",
            },
        )
        hits = data["query"]["geosearch"]
        if len(hits) >= _TILE_RESULT_LIMIT and tile.size > _MIN_TILE_DEGREES:
            pending.extend(tile.quarters())
            continue
        for hit in hits:
            name = hit["title"].removeprefix("File:")
            if _PHOTO_FILE.search(name):
                yield CommonsFile(name, hit["lon"], hit["lat"])


def is_specific(key: str) -> bool:
    """One-word names ("Reserve", "Leigh") turn up in the titles of unrelated photos."""
    return len(key.split()) >= _MIN_TITLE_WORDS


class CommonsIndex:
    """Finds a photo whose title names the amenity and that was taken beside it."""

    def __init__(self, files: Iterable[CommonsFile]) -> None:
        self._cells: dict[tuple[float, float], list[tuple[str, CommonsFile]]] = {}
        for file in files:
            title = match_key(_PHOTO_FILE.sub("", file.name))
            if _NOT_A_PHOTO_OF_THE_PLACE.search(title):
                continue
            tile = tile_for(file.lon, file.lat)
            self._cells.setdefault((tile.west, tile.south), []).append((title, file))

    def find(self, name: str, category: Category, lon: float, lat: float) -> CommonsFile | None:
        for key in place_keys(name):
            if not is_specific(key):
                continue
            matches = [
                (_HISTORIC_YEAR.search(title) is not None, len(title), file.name, file)
                for title, file in self._near(lon, lat)
                if f" {key} " in f" {title} "
                and haversine_m((lon, lat), (file.lon, file.lat)) <= match_radius_m(category)
            ]
            if matches:
                return min(matches, key=lambda m: m[:3])[3]
        return None

    def _near(self, lon: float, lat: float) -> Iterator[tuple[str, CommonsFile]]:
        home = tile_for(lon, lat)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                key = (
                    round(home.west + dx * _TILE_DEGREES, 4),
                    round(home.south + dy * _TILE_DEGREES, 4),
                )
                yield from self._cells.get(key, ())
