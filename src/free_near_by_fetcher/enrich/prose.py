"""Descriptions from the NZ Gazetteer (place-name histories) and Wikivoyage (visitor notes)."""

from __future__ import annotations

import csv
import io
import logging
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx

from ..categories import Category
from ..files import write_atomically
from ..geo import is_in_new_zealand
from ..text import as_sentence
from .http_cache import CachedJsonClient
from .places import Place, PlaceIndex

log = logging.getLogger("free_near_by_fetcher")

_GAZETTEER_URL = "https://gazetteer.linz.govt.nz/gaz.csv"
_GAZETTEER_COLUMNS = frozenset(
    {
        "name_id", "name", "feat_type", "crd_longitude", "crd_latitude", "info_description",
        "info_origin",
    }
)
_GAZETTEER_LABEL = "NZ Gazetteer, LINZ (CC BY 4.0)"
_DOWNLOAD_TIMEOUT_SECONDS = 60.0
# Map-sheet and file references that follow, or stand in for, the actual text.
_REFERENCE = re.compile(
    r"\s*(?:Feature shown on|Shown on|LINZ file|Source|Objective folder|Refer|See)\b[^.]*:.*$",
    re.DOTALL,
)
# Record-keeping sentences that say nothing about the place.
_PAPERWORK = re.compile(
    r"\bAct\b|\bS\.? ?\d|NZGB|Gaz\b|Gazett|\bBlk\b|\bPt\b|\bLot\b|\bSec\b|survey district|"
    r"\bWas \d{4}|replaced (?:by|with)|amend|position from|new edition|name (?:supplied|adopted)|"
    r"names were|recorded name|statement:|validation|original description|Reed, A|schedule|"
    r"NZTopo|NZMS|Topographic map|\bGR \d|\bSections? \d|\bpage \d|^\W*\d[\d ,.]*$|altered to|statutory process",
    re.IGNORECASE,
)
_CLOSING_QUOTE = {"'": "'", '"': '"', "‘": "’", "“": "”"}
_OPENING_QUOTE = {closing: opening for opening, closing in _CLOSING_QUOTE.items()}
_SENTENCE_END = re.compile(r"(?<=[.;!?])\s+")

_WIKIVOYAGE_API = "https://en.wikivoyage.org/w/api.php"
_WIKIVOYAGE_LABEL = "Wikivoyage (CC BY-SA 4.0)"
_LISTING = re.compile(r"\{\{\s*(?:see|do|listing|sleep)\s*\|(.*?)\n?\}\}", re.DOTALL | re.IGNORECASE)
_FIELD = re.compile(r"\|\s*(name|lat|long|content)\s*=(.*?)(?=\|\s*\w+\s*=|$)", re.DOTALL)
_LINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|\[https?://\S+\s*([^\]]*)\]")
_INNER_TEMPLATE = re.compile(
    r"\{\{(?!\s*(?:see|do|listing|sleep)\s*\|)([^{}]*)\}\}", re.IGNORECASE
)
_UNIT_TEMPLATES = frozenset({"cm", "m", "km", "min", "ha", "kg"})
_CONVERT_TEMPLATES = frozenset({"cvt", "convert"})
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

_MIN_LENGTH = 40
_MAX_LENGTH = 700


@dataclass(frozen=True)
class Prose:
    text: str
    source: str
    url: str


class ProseIndex:
    """Prose about named places, matched as strictly as photos are."""

    def __init__(self, notes: Iterable[tuple[Place, Prose]]) -> None:
        self._prose: dict[str, Prose] = {}
        places = []
        for place, prose in notes:
            self._prose[place.entity_id] = prose
            places.append(place)
        self._places = PlaceIndex(places)

    def find(self, name: str, category: Category, lon: float, lat: float) -> Prose | None:
        place = self._places.by_name(name, category, lon, lat)
        return self._prose[place.entity_id] if place is not None else None


def fetch_gazetteer(client: httpx.Client, cache_dir: Path) -> Iterator[tuple[Place, Prose]]:
    path = cache_dir / "gazetteer.csv"
    if not path.exists():
        resp = client.get(_GAZETTEER_URL, timeout=_DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True)
        resp.raise_for_status()
        text = resp.content.decode("utf-8-sig")
        header = next(csv.reader(io.StringIO(text)), [])
        if not _GAZETTEER_COLUMNS <= set(header):
            raise ValueError("the NZ Gazetteer download is not the expected CSV")
        write_atomically(path, text)
    yield from parse_gazetteer(path.read_text(encoding="utf-8"))


def parse_gazetteer(text: str) -> Iterator[tuple[Place, Prose]]:
    for row in csv.DictReader(io.StringIO(text)):
        prose = gazetteer_prose(row["info_description"], row["info_origin"])
        if prose is None or not row["crd_longitude"] or not row["crd_latitude"]:
            continue
        place = Place(
            entity_id=f"gaz:{row['name_id']}",
            name=row["name"],
            lon=float(row["crd_longitude"]),
            lat=float(row["crd_latitude"]),
            types=(row["feat_type"].lower(),),
        )
        url = f"https://gazetteer.linz.govt.nz/place/{row['name_id']}"
        yield place, Prose(prose, _GAZETTEER_LABEL, url)


def gazetteer_prose(description: str, origin: str) -> str | None:
    """What the place is, then how it got its name, without the archival references."""
    sentences: list[str] = []
    for raw in (description, origin):
        for sentence in _SENTENCE_END.split(_REFERENCE.sub("", raw)):
            text = as_sentence(_without_lone_quotes(sentence.strip(".;, ")).strip(".;, "))
            if text and not _PAPERWORK.search(text):
                sentences.append(f"{text}.")
    return _bounded(" ".join(dict.fromkeys(sentences)))


def _without_lone_quotes(sentence: str) -> str:
    """Splitting a quoted passage leaves a quote mark on its first and last sentence.

    A sentence quoted as a whole loses both marks.
    """
    closing = _CLOSING_QUOTE.get(sentence[:1])
    if closing is not None and sentence.find(closing, 1) == len(sentence) - 1:
        return sentence[1:-1]
    if closing is not None and closing not in sentence[1:]:
        sentence = sentence[1:]
    if sentence[-1:] in _OPENING_QUOTE and _OPENING_QUOTE[sentence[-1]] not in sentence[:-1]:
        sentence = sentence[:-1]
    return sentence


def fetch_wikivoyage(client: CachedJsonClient) -> Iterator[tuple[Place, Prose]]:
    for title in _wikivoyage_titles(client):
        data = client.get(
            _WIKIVOYAGE_API,
            {
                "action": "parse", "format": "json", "formatversion": "2",
                "page": title, "prop": "wikitext",
            },
        )
        yield from parse_wikivoyage(title, data["parse"]["wikitext"])


def _wikivoyage_titles(client: CachedJsonClient) -> Iterator[str]:
    params = {
        "action": "query", "format": "json", "formatversion": "2", "list": "search",
        "srsearch": 'insource:"IsPartOf" "New Zealand" hastemplate:See', "srlimit": "50",
    }
    while True:
        data = client.get(_WIKIVOYAGE_API, params)
        for hit in data["query"]["search"]:
            yield hit["title"]
        if "continue" not in data:
            return
        params = params | {k: str(v) for k, v in data["continue"].items()}


def parse_wikivoyage(title: str, wikitext: str) -> Iterator[tuple[Place, Prose]]:
    url = "https://en.wikivoyage.org/wiki/" + quote(title.replace(" ", "_"))
    for number, listing in enumerate(_LISTING.finditer(_without_inner_templates(wikitext))):
        fields = {k: _plain(v) for k, v in _FIELD.findall("|" + listing[1])}
        text = _bounded(as_sentence(fields.get("content", "")))
        try:
            lon, lat = float(fields.get("long", "")), float(fields.get("lat", ""))
        except ValueError:
            continue
        name = fields.get("name", "")
        if text is None or not name or not is_in_new_zealand(lon, lat):
            continue
        yield Place(f"voy:{title}:{number}", name, lon, lat), Prose(text, _WIKIVOYAGE_LABEL, url)


def _without_inner_templates(wikitext: str) -> str:
    """Expand ``{{km|3}}`` to ``3 km`` and drop the rest, innermost first."""

    def expand(match: re.Match[str]) -> str:
        name, *arguments = (part.strip() for part in match[1].split("|"))
        if name in _CONVERT_TEMPLATES:
            return " ".join(arguments[:2])
        return f"{arguments[0]} {name}" if arguments and name in _UNIT_TEMPLATES else ""

    wikitext = _COMMENT.sub("", wikitext)
    replaced = 1
    while replaced:
        wikitext, replaced = _INNER_TEMPLATE.subn(expand, wikitext)
    return wikitext


def _plain(wikitext: str) -> str:
    text = _LINK.sub(lambda m: m[1] or m[2] or "", wikitext)
    return text.replace("'''", "").replace("''", "").strip()


def _bounded(text: str) -> str | None:
    """Drop fragments; end long text at a sentence."""
    if len(text) < _MIN_LENGTH:
        return None
    if len(text) <= _MAX_LENGTH:
        return text
    cut = text.rfind(". ", 0, _MAX_LENGTH)
    return text[: cut + 1] if cut > _MIN_LENGTH else None
