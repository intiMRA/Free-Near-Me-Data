"""Monitored swimming spots and their water-quality record, from LAWA.

LAWA (Land, Air, Water Aotearoa) publishes regional councils' test results once a year, so
this says how a spot usually is, never whether it is safe today.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from pathlib import Path
from typing import Any

import httpx
from openpyxl import load_workbook

from ..categories import Category
from ..config import UNKNOWN_REGION
from ..models import NormalizedFeature
from ..text import clean_name, is_similar_name, match_key
from .nearby import NearbyIndex

log = logging.getLogger("free_near_by_fetcher")

LAWA_SOURCE = "lawa"
_RESULTS_URL = (
    "https://www.lawa.org.nz/media/0ywltdvh/"
    "lawa-recreational-water-quality-monitoring-data-2020-2026_3nov2026.xlsx"
)
_RESULTS_FILE = "lawa_swimming.xlsx"
_RESULTS_SHEET = "MonitoringData 2020-26"
_DOWNLOAD_TIMEOUT_SECONDS = 60.0

_OPEN_LICENCE = "CC BY 4.0"
_ROUTINE = "Routine"
_RECENT = timedelta(days=3 * 365)
_MIN_TESTS = 10
_SAME_SPOT_METRES = 150.0
_SAME_NAME_METRES = 500.0
_COAST = "Coast"
_WATER_KINDS = {"River": "River", "Lake": "Lake", "Coastal": _COAST}
# A place that fails most of its tests is not one to send people swimming.
_MIN_SUITABLE_PERCENT = 50
_RESULT_COLUMNS = frozenset(
    {
        "LAWASiteID", "SiteID", "CouncilSiteID", "Site Type", "Latitude", "Longitude",
        "SampleDate", "SampleType", "SwimmingIconResult", "Data Licensing",
    }
)


class SwimResult(IntEnum):
    """Worst last, so ``max`` picks the result that decides a day."""

    GREEN = 0
    AMBER = 1
    RED = 2


@dataclass(frozen=True)
class SwimSite:
    site_id: str
    name: str | None
    kind: str | None
    lon: float
    lat: float
    water_quality: str | None
    suitable_percent: int | None = None


def fetch_swim_sites(client: httpx.Client, cache_dir: Path) -> list[SwimSite]:
    path = cache_dir / _RESULTS_FILE
    if not path.exists():
        resp = client.get(_RESULTS_URL, timeout=_DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True)
        resp.raise_for_status()
        partial = path.with_suffix(".partial")
        partial.write_bytes(resp.content)
        next(_rows(partial))  # an error page or a new layout must not be cached
        partial.replace(path)
    return summarise_sites(_rows(path))


def _rows(path: Path) -> Iterator[dict[str, Any]]:
    # openpyxl judges a path by its extension, so hand it the open file.
    with path.open("rb") as file:
        workbook = load_workbook(file, read_only=True)
        if _RESULTS_SHEET not in workbook.sheetnames:
            raise ValueError(f"the LAWA workbook has no sheet {_RESULTS_SHEET!r}")
        rows = workbook[_RESULTS_SHEET].iter_rows(values_only=True)
        header = [str(cell) for cell in next(rows, ())]
        if not _RESULT_COLUMNS <= set(header):
            raise ValueError("the LAWA workbook does not have the expected columns")
        for row in rows:
            yield dict(zip(header, row))


def summarise_sites(rows: Iterable[Mapping[str, Any]]) -> list[SwimSite]:
    """One site per id, judged on routine tests from the three years to its latest."""
    first: dict[str, Mapping[str, Any]] = {}
    days: dict[str, dict[datetime, SwimResult]] = defaultdict(dict)
    for row in rows:
        if row.get("Data Licensing") != _OPEN_LICENCE or row.get("SampleType") != _ROUTINE:
            continue
        site_id, sampled = str(row["LAWASiteID"]), row["SampleDate"]
        icon = str(row["SwimmingIconResult"]).upper()
        if not isinstance(sampled, datetime) or icon not in SwimResult.__members__:
            continue
        first.setdefault(site_id, row)
        # Bacteria and toxic algae are tested separately; either can rule out a swim.
        result = SwimResult[icon]
        days[site_id][sampled] = max(result, days[site_id].get(sampled, result))
    return [_site(site_id, row, days[site_id]) for site_id, row in first.items()]


def _site(site_id: str, row: Mapping[str, Any], days: Mapping[datetime, SwimResult]) -> SwimSite:
    # Some councils swap the two columns, leaving a bare number where the name belongs.
    names = [str(row[key] or "").strip() for key in ("SiteID", "CouncilSiteID")]
    water_quality, suitable_percent = _verdict(days)
    return SwimSite(
        site_id=site_id,
        name=next((clean_name(n) for n in names if n and not n.isdigit()), None),
        kind=_WATER_KINDS.get(str(row["Site Type"])),
        lon=float(row["Longitude"]),
        lat=float(row["Latitude"]),
        water_quality=water_quality,
        suitable_percent=suitable_percent,
    )


def _verdict(days: Mapping[datetime, SwimResult]) -> tuple[str | None, int | None]:
    latest = max(days)
    recent = {day: result for day, result in days.items() if day > latest - _RECENT}
    if len(recent) < _MIN_TESTS:
        return None, None
    green = sum(result is SwimResult.GREEN for result in recent.values())
    percent = round(100 * green / len(recent))
    years = f"{min(recent).year}–{latest.year}"
    return f"Suitable for swimming in {percent}% of {len(recent)} tests, {years}", percent


def add_swim_sites(
    features: list[NormalizedFeature], sites: Iterable[SwimSite]
) -> list[NormalizedFeature]:
    """Swimming spots nobody else lists, without those that usually fail their tests."""
    index = NearbyIndex(features)
    added = []
    for site in sites:
        if site.suitable_percent is not None and site.suitable_percent < _MIN_SUITABLE_PERCENT:
            continue
        if any(_matches(index, Category.SWIMMING_SPOTS, site)):
            continue
        feature = NormalizedFeature(
            id=f"{LAWA_SOURCE}:{Category.SWIMMING_SPOTS}:{site.site_id}",
            category=Category.SWIMMING_SPOTS,
            name=site.name or _beach_name(index, site),
            source=LAWA_SOURCE,
            region=UNKNOWN_REGION,
            accessible=None,
            lon=round(site.lon, 7),
            lat=round(site.lat, 7),
            kind=site.kind,
            water_quality=site.water_quality,
        )
        index.add(feature)
        added.append(feature)
    return added


def note_water_quality(features: Iterable[NormalizedFeature], sites: Iterable[SwimSite]) -> None:
    """Give each listed beach and spot the result of its closest site, coastal ones first."""
    index = NearbyIndex(features)
    best: dict[str, tuple[bool, float, str, NormalizedFeature]] = {}
    for site in sites:
        if site.water_quality is None:
            continue
        for category in (Category.BEACHES, Category.SWIMMING_SPOTS):
            for distance, listed in _matches(index, category, site):
                is_inland = category is Category.BEACHES and site.kind != _COAST
                candidate = (is_inland, distance, site.water_quality, listed)
                if listed.id not in best or candidate[:2] < best[listed.id][:2]:
                    best[listed.id] = candidate
    for _, _, water_quality, listed in best.values():
        listed.water_quality = listed.water_quality or water_quality


def _beach_name(index: NearbyIndex, site: SwimSite) -> str | None:
    """Northland publishes only numbers for its sites."""
    beaches = [(d, f.name) for d, f in _matches(index, Category.BEACHES, site) if f.name]
    return min(beaches)[1] if beaches else None


def _matches(
    index: NearbyIndex, category: Category, site: SwimSite
) -> Iterator[tuple[float, NormalizedFeature]]:
    for distance, feature in index.near(category, site.lon, site.lat):
        is_namesake = (
            site.name is not None
            and feature.name is not None
            and is_similar_name(match_key(site.name), match_key(feature.name))
        )
        if distance <= (_SAME_NAME_METRES if is_namesake else _SAME_SPOT_METRES):
            yield distance, feature
