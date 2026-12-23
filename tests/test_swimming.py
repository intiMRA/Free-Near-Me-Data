from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import httpx
import pytest
from openpyxl import Workbook

from free_near_by_fetcher.categories import Category
from free_near_by_fetcher.enrich.swimming import (
    SwimSite,
    add_swim_sites,
    fetch_swim_sites,
    note_water_quality,
    summarise_sites,
)
from free_near_by_fetcher.models import NormalizedFeature

LON, LAT = 172.0, -43.0
METRE = 1 / 111_320


def _row(day: int, icon: str, **fields: Any) -> dict[str, Any]:
    row = {
        "LAWASiteID": "X-1", "SiteID": "HUTT RIVER AT BIRCHVILLE", "CouncilSiteID": "RS20", "Site Type": "River",
        "Latitude": str(LAT), "Longitude": str(LON), "SampleType": "Routine",
        "Data Licensing": "CC BY 4.0", "SwimmingIconResult": icon,
        "SampleDate": datetime(2026, 1, 1) - timedelta(days=day),
    }
    return row | fields


def _beach(metres_north: float, name: str = "Snell Beach") -> NormalizedFeature:
    return NormalizedFeature(
        id="b", category=Category.BEACHES, name=name, source="t", region="T", accessible=None,
        lon=LON, lat=LAT + metres_north * METRE,
    )


def _site(name: str = "Snell Beach at Rd") -> SwimSite:
    return SwimSite("X-1", name, "Coast", LON, LAT, "Suitable")


def test_worst_result_of_a_day_decides_it() -> None:
    rows = [_row(d, "green") for d in range(10)] + [_row(0, "red")]
    (site,) = summarise_sites(rows)
    assert site.water_quality == "Suitable for swimming in 90% of 10 tests, 2025–2026"
    assert (site.name, site.kind) == ("Hutt River at Birchville", "River")


def test_old_unlicensed_and_non_routine_tests_do_not_count() -> None:
    rows = [_row(d, "green") for d in range(10)]
    rows += [_row(d + 1200, "red") for d in range(10)]
    rows += [_row(d + 20, "red", **{"Data Licensing": "Unstated"}) for d in range(10)]
    rows += [_row(d + 40, "red", SampleType="Non-routine") for d in range(10)]
    (site,) = summarise_sites(rows)
    assert site.water_quality is not None and "100% of 10 tests" in site.water_quality


def test_name_is_found_when_a_council_swaps_the_columns() -> None:
    rows = [_row(d, "green", SiteID=3573, CouncilSiteID="Pandora Pond") for d in range(3)]
    assert summarise_sites(rows)[0].name == "Pandora Pond"


def test_too_few_tests_give_no_verdict() -> None:
    (site,) = summarise_sites([_row(d, "green") for d in range(9)])
    assert site.water_quality is None


def test_nameless_spot_takes_the_beach_name() -> None:
    (added,) = add_swim_sites([_beach(100)], [SwimSite("X-1", None, "Coast", LON, LAT, None)])
    assert (added.category, added.name) == (Category.SWIMMING_SPOTS, "Snell Beach")


def test_spot_that_usually_fails_is_not_listed() -> None:
    rows = [_row(d, "red") for d in range(6)] + [_row(d + 6, "green") for d in range(5)]
    assert add_swim_sites([], summarise_sites(rows)) == []


def test_quality_is_noted_on_the_beach() -> None:
    beach = _beach(400)
    note_water_quality([beach], [_site()])
    assert beach.water_quality == "Suitable"


def test_coastal_then_nearest_site_decides_a_beach() -> None:
    beach = _beach(0)
    sites = [
        SwimSite("river", None, "River", LON, LAT, "River result"),
        SwimSite("far", None, "Coast", LON, LAT + 140 * METRE, "Far result"),
        SwimSite("near", None, "Coast", LON, LAT + 90 * METRE, "Near result"),
    ]
    note_water_quality([beach], sites)
    assert beach.water_quality == "Near result"


def test_another_beach_nearby_is_not_given_the_result() -> None:
    beach = _beach(400, "Ohope")
    note_water_quality([beach], [_site()])
    assert beach.water_quality is None


def test_listed_spot_is_not_added_twice() -> None:
    spot = _beach(100)
    spot.category = Category.SWIMMING_SPOTS
    assert add_swim_sites([spot], [_site()]) == []
    note_water_quality([spot], [_site()])
    assert spot.water_quality == "Suitable"


def _client(content: bytes) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, content=content)))


def _workbook(sheet: str) -> bytes:
    workbook = Workbook()
    active = workbook.active
    assert active is not None
    active.title = sheet
    rows = [_row(d, "green") for d in range(10)]
    active.append(list(rows[0]))
    for row in rows:
        active.append(list(row.values()))
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def test_results_are_read_from_the_workbook(tmp_path: Path) -> None:
    (site,) = fetch_swim_sites(_client(_workbook("MonitoringData 2020-26")), tmp_path)
    assert (site.name, site.suitable_percent) == ("Hutt River at Birchville", 100)


@pytest.mark.parametrize("content", [b"<html>Sorry</html>", _workbook("Moved")])
def test_unexpected_download_is_not_cached(tmp_path: Path, content: bytes) -> None:
    with pytest.raises((ValueError, BadZipFile)):
        fetch_swim_sites(_client(content), tmp_path)
    assert not list(tmp_path.glob("*.xlsx"))
