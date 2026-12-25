from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from free_near_by_fetcher.categories import Category
from free_near_by_fetcher.dedupe import dedupe, merge_parts, with_unique_ids
from free_near_by_fetcher.enrich import enrich
from free_near_by_fetcher.enrich.areas import AreaIndex, NamedArea
from free_near_by_fetcher.enrich.facts import summarise
from free_near_by_fetcher.enrich.http_cache import CachedJsonClient
from free_near_by_fetcher.enrich.landmarks import Landmarks, find_landmarks
from free_near_by_fetcher.enrich.link_check import dead_links
from free_near_by_fetcher.enrich.pipeline import heritage_number
from free_near_by_fetcher.enrich.places import Place, PlaceIndex
from free_near_by_fetcher.enrich.nearby import Likeness
from free_near_by_fetcher.enrich.osm import (
    OSM_CREDIT,
    OsmExtract,
    download_extract,
    merge_osm,
    read_extract,
    rule_for,
    to_feature,
)
from free_near_by_fetcher.enrich.prose import (
    Prose,
    fetch_gazetteer,
    fetch_wikivoyage,
    gazetteer_prose,
    parse_wikivoyage,
)
from free_near_by_fetcher.enrich.wikimedia import (
    CommonsFile,
    CommonsIndex,
    Tile,
    fetch_geotagged_files,
)
from free_near_by_fetcher.models import NormalizedFeature

LON, LAT = 172.6, -43.5
METRE = 1 / 111_320


def _feature(
    name: str | None = "Hagley Park",
    category: Category = Category.PARKS_AND_RESERVES,
    **fields: Any,
) -> NormalizedFeature:
    defaults: dict[str, Any] = {
        "id": f"test:{category}:{name}",
        "source": "test",
        "region": "Canterbury",
        "accessible": None,
        "lon": LON,
        "lat": LAT,
    }
    return NormalizedFeature(name=name, category=category, **(defaults | fields))


def _place(name: str = "Hagley Park", metres_north: float = 0, **fields: Any) -> Place:
    defaults: dict[str, Any] = {"entity_id": name, "types": ("park",), "image_file": "Hagley.jpg"}
    return Place(name=name, lon=LON, lat=LAT + metres_north * METRE, **(defaults | fields))


class TestPlaceMatching:
    def _find(self, places: list[Place], name: str, category: Category) -> Place | None:
        return PlaceIndex(places).by_name(name, category, LON, LAT)

    def test_same_name_nearby_matches(self) -> None:
        place = _place(metres_north=1000)
        assert self._find([place], "HAGLEY PARK", Category.PARKS_AND_RESERVES) == place

    def test_small_amenity_needs_a_closer_match(self) -> None:
        place = _place(metres_north=1000)
        assert self._find([place], "Hagley Park", Category.PUBLIC_TOILETS) is None

    def test_playground_matches_the_park_it_is_in(self) -> None:
        assert self._find([_place()], "Hagley Park Playground", Category.PLAYGROUNDS) is not None

    @pytest.mark.parametrize("kind", ["locality", "suburb", "street", "primary school", "town"])
    def test_same_named_non_amenity_is_rejected(self, kind: str) -> None:
        place = _place("Leigh Bay", types=(kind,))
        assert self._find([place], "Leigh Bay", Category.BEACHES) is None

    def test_generic_name_never_matches(self) -> None:
        assert self._find([_place("Cottage")], "Cottage", Category.HERITAGE_SITES) is None

    def test_two_candidates_are_ambiguous(self) -> None:
        places = [_place(entity_id="Q1"), _place(entity_id="Q2", metres_north=2000)]
        assert self._find(places, "Hagley Park", Category.PARKS_AND_RESERVES) is None

    def test_nearest_settlement_has_a_distance_limit(self) -> None:
        near = _place("Riccarton", 3000, types=("suburb",))
        far = _place("Akaroa", 9000, types=("town",))
        assert PlaceIndex([near, far]).nearest_settlement(LON, LAT) == near
        assert PlaceIndex([far]).nearest_settlement(LON, LAT) is None


class TestCommonsPhotos:
    def _find(self, title: str, name: str, metres: float = 50) -> CommonsFile | None:
        index = CommonsIndex([CommonsFile(title, LON, LAT + metres * METRE)])
        return index.find(name, Category.PLAYGROUNDS, LON, LAT)

    def test_title_naming_the_amenity_matches(self) -> None:
        assert self._find("Avonhead Park in spring 02.jpg", "Avonhead Park") is not None

    def test_unrelated_photo_taken_beside_it_does_not(self) -> None:
        assert self._find("AON Centre, Wellington.jpg", "Avonhead Park") is None

    def test_partial_word_does_not(self) -> None:
        assert self._find("North Avon Parkway.jpg", "Avon Park") is None

    def test_far_away_does_not(self) -> None:
        assert self._find("Avonhead Park.jpg", "Avonhead Park", metres=900) is None

    def test_single_word_name_does_not(self) -> None:
        assert self._find("Leigh fish and chips.jpg", "Leigh") is None

    def test_map_does_not(self) -> None:
        assert self._find("Map of Avonhead Park.jpg", "Avonhead Park") is None

    def test_modern_photo_beats_historic(self) -> None:
        old = CommonsFile("Avonhead Park 1912.jpg", LON, LAT)
        new = CommonsFile("Avonhead Park seen from the north side.jpg", LON, LAT)
        found = CommonsIndex([old, new]).find("Avonhead Park", Category.PLAYGROUNDS, LON, LAT)
        assert found == new


class TestSummaries:
    def test_playground_states_only_published_facts(self) -> None:
        extra = {"Fully_Fenced": "No", "Toilet_Nearby": "Yes", "Fountain_Nearby": "Yes"}
        feature = _feature(category=Category.PLAYGROUNDS, extra=extra)
        assert summarise(feature) == "Toilet nearby · Drinking water nearby"

    def test_unknown_values_are_omitted(self) -> None:
        extra = {"paa_type": "Esplanade Reserve", "managed_by": "Unknown"}
        assert summarise(_feature(extra=extra)) == "Esplanade reserve"

    def test_no_facts_gives_no_summary(self) -> None:
        assert summarise(_feature(extra={"OBJECTID": 1})) is None

    def test_ev_charger_reports_fastest_connector(self) -> None:
        extra = {
            "connectorsList": "{AC, 22 kW, Type 2, Status: Operative},{DC, 150 kW, CCS}",
            "numberOfConnectors": 2,
            "is24Hours": True,
        }
        feature = _feature(category=Category.EV_CHARGING, extra=extra)
        assert summarise(feature) == "Up to 150 kW · 2 connectors · Open 24 hours"


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"HNZPT_Ref": "Historic Place Category 2, 1426"}, "1426"),
        ({"HNZPTReference": 1473}, "1473"),
        ({"SIGNIFICANCE": "NZHPT Register No. 4099 Cat. II"}, "4099"),
        ({"SIGNIFICANCE": "Built 1908"}, None),
        ({"HNZPT_Ref": "4 - Proposed"}, None),
        ({"HNZPT_Ref": "Historic Place Category 2"}, None),
        ({}, None),
    ],
)
def test_heritage_number(extra: dict[str, Any], expected: str | None) -> None:
    assert heritage_number(_feature(category=Category.HERITAGE_SITES, extra=extra)) == expected


def test_region_polygon_respects_holes() -> None:
    outer = [[0.0, 0.0], [4.0, 0.0], [4.0, 4.0], [0.0, 4.0], [0.0, 0.0]]
    hole = [[1.0, 1.0], [2.0, 1.0], [2.0, 2.0], [1.0, 2.0], [1.0, 1.0]]
    region = NamedArea("Test", [outer, hole])
    assert region.contains(3, 3)
    assert not region.contains(1.5, 1.5)
    assert not region.contains(5, 1)


@pytest.fixture(autouse=True)
def _no_osm_download(monkeypatch: pytest.MonkeyPatch) -> None:
    square = [[LON - 0.01, LAT - 0.01], [LON + 0.01, LAT - 0.01], [LON + 0.01, LAT + 0.01],
              [LON - 0.01, LAT + 0.01], [LON - 0.01, LAT - 0.01]]
    extract = OsmExtract(amenities=[], parks=[NamedArea("Hagley Park", [square])])
    pipeline = "free_near_by_fetcher.enrich.pipeline."
    monkeypatch.setattr(pipeline + "download_extract", lambda *_: Path("unused"))
    monkeypatch.setattr(pipeline + "read_extract", lambda _: extract)
    monkeypatch.setattr(pipeline + "fetch_gazetteer", lambda *_: [])
    monkeypatch.setattr(pipeline + "fetch_swim_sites", lambda *_: [])
    monkeypatch.setattr(pipeline + "fetch_wikivoyage", lambda _: [])


def test_nameless_facility_takes_the_name_and_photo_of_its_park(tmp_path: Path) -> None:
    playground = _feature(None, Category.PLAYGROUNDS)
    with httpx.Client(transport=httpx.MockTransport(_fake_web)) as client:
        enrich([playground], client, tmp_path)
    assert playground.name == "Hagley Park"
    assert playground.image_caption == "Hagley Park"
    assert playground.data_credit == OSM_CREDIT


def test_smallest_containing_area_wins() -> None:
    def square(size: float) -> list[list[float]]:
        return [[0, 0], [size, 0], [size, size], [0, size], [0, 0]]

    index = AreaIndex([NamedArea("Regional Park", [square(1)]), NamedArea("Garden", [square(0.1)])])
    inner, outer = index.smallest_containing(0.05, 0.05), index.smallest_containing(0.5, 0.5)
    assert inner is not None and inner.name == "Garden"
    assert outer is not None and outer.name == "Regional Park"
    assert index.smallest_containing(2, 2) is None


class TestOpenStreetMap:
    @pytest.mark.parametrize(
        ("tags", "expected"),
        [
            ({"amenity": "toilets"}, Category.PUBLIC_TOILETS),
            ({"amenity": "toilets", "access": "customers"}, None),
            ({"amenity": "toilets", "fee": "yes"}, None),
            ({"leisure": "pitch", "sport": "skateboard"}, Category.SKATE_PARKS),
            ({"leisure": "pitch", "sport": "bowls"}, None),
            ({"leisure": "pitch", "sport": "netball;tennis"}, Category.SPORTS_COURTS),
            ({"tourism": "museum", "name": "M"}, None),
            ({"tourism": "museum", "name": "M", "fee": "no"}, Category.MUSEUMS_GALLERIES),
            ({"natural": "hot_spring", "name": "H"}, None),
            ({"amenity": "public_bath", "name": "H", "fee": "no"}, Category.HOT_POOLS),
            ({"amenity": "public_bath", "name": "H"}, None),
            ({"tourism": "wilderness_hut", "name": "H", "fee": "no"}, Category.FREE_HUTS),
            ({"tourism": "wilderness_hut", "name": "H"}, None),
            ({"tourism": "attraction", "name": "Kerosene Creek", "fee": "no"}, Category.HOT_POOLS),
            ({"man_made": "lighthouse", "name": "Owenga. Front"}, None),
            ({"man_made": "lighthouse", "name": "L", "wikidata": "Q1"}, Category.HERITAGE_SITES),
            ({"historic": "wreck", "name": "Sunk"}, None),
            ({"amenity": "parking", "fee": "no", "charge": "2 NZD/hour"}, None),
            ({"amenity": "toilets", "fee": "$2"}, None),
            ({"amenity": "toilets", "contamination": "asbestos"}, None),
            ({"amenity": "toilets", "description": "Private hut"}, None),
            ({"amenity": "toilets", "description": "DOC only; no public access"}, None),
            ({"amenity": "toilets", "note": "Closed until further notice"}, None),
            ({"amenity": "toilets", "description": "Closed due to slip"}, None),
            ({"amenity": "toilets", "description": "closed at night"}, Category.PUBLIC_TOILETS),
            ({"amenity": "toilets", "description": "Closed 1 June to 31 August"}, Category.PUBLIC_TOILETS),
            ({"tourism": "artwork", "name": "[DEMOLISHED] 312 Graffiti"}, None),
            ({"tourism": "wilderness_hut", "fee": "no", "name": "Site of the former Hut (removed 2021)"}, None),
            ({"leisure": "park", "name": "Waiterere Private Reserve"}, None),
            ({"amenity": "parking"}, None),
            ({"amenity": "parking", "fee": "no"}, Category.PARKING),
            ({"amenity": "shelter", "shelter_type": "public_transport"}, None),
            ({"amenity": "shelter", "shelter_type": "gazebo"}, Category.SHELTERS),
            ({"leisure": "park"}, None),
            ({"historic": "memorial", "memorial": "bench", "name": "Pat"}, None),
            ({"leisure": "park", "name": "Hagley Park"}, Category.PARKS_AND_RESERVES),
            ({"tourism": "camp_site", "name": "Holiday Park"}, None),
            ({"tourism": "camp_site", "name": "Bay", "fee": "no"}, Category.CAMPING),
        ],
    )
    def test_only_public_uncharged_amenities_are_taken(
        self, tags: dict[str, str], expected: Category | None
    ) -> None:
        rule = rule_for(tags)
        assert (rule.category if rule else None) == expected

    def _merge(
        self, listed: NormalizedFeature, metres: float, **tags: str
    ) -> list[NormalizedFeature]:
        mapped = to_feature("n1", tags, LON, LAT + metres * METRE)
        assert mapped is not None
        return merge_osm([listed], [mapped]).added

    def test_listed_toilet_gains_details_instead_of_a_second_pin(self) -> None:
        toilet = _feature("Domain", Category.PUBLIC_TOILETS, hours="9-5")
        added = self._merge(
            toilet, 40, amenity="toilets", wheelchair="yes", opening_hours="24/7", changing_table="yes"
        )
        assert added == []
        assert toilet.accessible is True
        assert toilet.hours == "9-5"
        assert toilet.data_credit == OSM_CREDIT
        assert summarise(toilet) == "Baby change table"

    def test_hut_facts_come_from_docs_numbered_attributes(self) -> None:
        hut = _feature(
            category=Category.FREE_HUTS,
            extra={
                "CharValue3": "Heating, Toilets - non-flush, Water from tap - not treated",
                "CharValue4": "6 each",
            },
        )
        assert summarise(hut) == (
            "6 bunks · Heating, non-flush toilets, water from tap (not treated)"
        )

    def test_hot_pools_carry_the_health_advice(self) -> None:
        pool = _feature(category=Category.HOT_POOLS)
        assert "Keep your head above the water" in (summarise(pool) or "")

    def test_mapped_heritage_says_what_it_is(self) -> None:
        wreck = _feature(category=Category.HERITAGE_SITES, extra={"historic": "wreck"})
        assert summarise(wreck) == "Shipwreck"

    def test_pantry_says_when_it_is_open(self) -> None:
        extra = {"Type": "Open Street Pantry", "Opening_Times": "24/7"}
        pantry = _feature(category=Category.COMMUNITY_PANTRIES, extra=extra)
        assert summarise(pantry) == "Open Street Pantry · Open 24/7"

    def test_distant_toilet_is_added_with_credit(self) -> None:
        toilet = _feature("Domain", Category.PUBLIC_TOILETS)
        (added,) = self._merge(toilet, 100, amenity="toilets")
        assert added.data_credit == OSM_CREDIT
        assert toilet.data_credit is None

    def test_neighbouring_park_with_another_name_is_separate(self) -> None:
        assert self._merge(_feature("Riccarton Bush"), 20, leisure="park", name="Mona Vale")

    def test_two_mapped_places_with_different_names_both_stay(self) -> None:
        falls = [
            to_feature(f"n{i}", {"waterway": "waterfall", "name": name}, LON, LAT + i * 20 * METRE)
            for i, name in enumerate(["Second Tanekaha Waterfall", "Third Tanekaha Waterfall"])
        ]
        assert len(merge_osm([], [f for f in falls if f is not None]).added) == 2

    def test_differently_named_listing_gains_hours_but_not_identity(self) -> None:
        toilet = _feature("Albert Domain", Category.PUBLIC_TOILETS)
        added = self._merge(
            toilet, 20, amenity="toilets", name="High Street", opening_hours="24/7",
            website="https://x.nz/high-street", wikidata="Q1",
            description="A block of toilets on High Street.",
        )
        assert added == []
        assert toilet.hours == "Open 24 hours"
        assert (toilet.website, toilet.description) == (None, None)
        assert "wikidata" not in toilet.extra

    def test_touching_park_under_another_spelling_is_not_added_again(self) -> None:
        park = _feature("Mathews Park")
        added = self._merge(park, 3, leisure="park", name="Matthews Park", inscription="1908")
        assert added == []
        assert "inscription" not in park.extra

    def test_statues_side_by_side_both_stay(self) -> None:
        statue = _feature("Edward Gibbon Wakefield", Category.PUBLIC_ART)
        assert self._merge(statue, 3, tourism="artwork", name="Duke of Wellington")

    def test_nameless_parcel_takes_the_name_of_the_park(self) -> None:
        parcel = _feature(None)
        assert self._merge(parcel, 20, leisure="park", name="Mona Vale") == []
        assert parcel.name == "Mona Vale"


@pytest.mark.parametrize(
    ("kind", "metres", "is_matched"),
    [("park", 1000, True), ("association football venue", 0, True), ("natural region", 0, True),
     ("territorial authority council", 0, False), ("park", 50_000, False)],
)
def test_wikidata_tag_must_be_the_place_itself(
    tmp_path: Path, kind: str, metres: float, is_matched: bool
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return _fake_web(request, metres_north=metres, kind=kind)

    hall = _feature("Flying Fox", Category.COMMUNITY_CENTRES_HALLS, extra={"wikidata": "Q1"})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        enrich([hall], client, tmp_path)
    assert (hall.description is not None) == is_matched


_OSM_XML = """<osm version="0.6">
<node id="1" lat="-43.0" lon="172.0"><tag k="amenity" v="toilets"/></node>
<node id="2" lat="-43.00" lon="172.00"/><node id="3" lat="-43.00" lon="172.04"/>
<node id="4" lat="-43.04" lon="172.04"/><node id="5" lat="-43.04" lon="172.00"/>
<node id="6" lat="-43.01" lon="172.01"/><node id="7" lat="-43.01" lon="172.03"/>
<node id="8" lat="-43.03" lon="172.03"/><node id="9" lat="-43.03" lon="172.01"/>
<way id="10"><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="5"/><nd ref="2"/></way>
<way id="11"><nd ref="6"/><nd ref="7"/><nd ref="8"/><nd ref="9"/><nd ref="6"/></way>
<way id="12"><nd ref="2"/><nd ref="3"/><tag k="leisure" v="slipway"/></way>
<way id="13"><nd ref="6"/><nd ref="7"/><nd ref="8"/><nd ref="9"/><nd ref="6"/>
<tag k="leisure" v="playground"/></way>
<relation id="14"><member type="way" ref="10" role="outer"/><member type="way" ref="11" role="inner"/>
<tag k="type" v="multipolygon"/><tag k="leisure" v="park"/><tag k="name" v="Ring Park"/></relation>
</osm>"""


def test_read_extract_places_each_kind_of_object_once(tmp_path: Path) -> None:
    path = tmp_path / "sample.osm"
    path.write_text(_OSM_XML, encoding="utf-8")
    extract = read_extract(path)
    found = {f.id.rsplit(":", 1)[1]: f for f, _ in extract.amenities}
    assert sorted(f.id for f, _ in extract.amenities) == [
        "openstreetmap:boat_ramps:w12",
        "openstreetmap:parks_and_reserves:r14",
        "openstreetmap:playgrounds:w13",
        "openstreetmap:public_toilets:n1",
    ]
    assert (found["w12"].lon, found["w12"].lat) == (172.02, -43.0)
    (park,) = extract.parks
    assert park.contains(found["r14"].lon, found["r14"].lat)
    assert not park.contains(found["w13"].lon, found["w13"].lat)


@pytest.mark.parametrize(
    ("description", "origin", "expected"),
    [
        (
            "Flat reserve near the river. Feature shown on: NZTopo50-BN23 GR 590 835",
            "Named after an early farmer",
            "Flat reserve near the river. Named after an early farmer.",
        ),
        ("Feature shown on: NZMS260 N29", "Section 71 and Schedule 4 of the Act", None),
        ("", "Named by Cook", None),
    ],
)
def test_gazetteer_prose_drops_references(
    description: str, origin: str, expected: str | None
) -> None:
    assert gazetteer_prose(description, origin) == expected


@pytest.mark.parametrize(
    "paperwork",
    ["105, page 2524)", "NZTopo50-CI02 871541 to CI02 893572.", "Being Sections 3 (72.1ha) and 4"],
)
def test_gazetteer_prose_drops_archive_leftovers(paperwork: str) -> None:
    prose = gazetteer_prose(paperwork, "'Wellington, a hill that stands behind the city.'")
    assert prose == "Wellington, a hill that stands behind the city."


def test_gazetteer_prose_keeps_paired_quotes() -> None:
    origin = "'Ben' is the Gaelic term for a mountain. It was named by 'the surveyors'"
    expected = "'Ben' is the Gaelic term for a mountain. It was named by 'the surveyors'."
    assert gazetteer_prose("", origin) == expected


def test_wikivoyage_nested_template_does_not_cut_the_listing() -> None:
    wikitext = (
        "{{see| name=Blue Pools | lat=-44.1 | long=169.2 "
        "| content=The walk is {{km|3}} long<!-- check --> at {{cvt|477|m|ft}} and crosses a swing bridge {{rint|park}} twice.}}"
    )
    ((_, prose),) = parse_wikivoyage("Haast", wikitext)
    assert prose.text == "The walk is 3 km long at 477 m and crosses a swing bridge twice."


def test_wikivoyage_follows_every_search_page(tmp_path: Path) -> None:
    listing = "{{see|name=Falls|lat=-44|long=169|content=A tall waterfall right beside the main road.}}"

    def respond(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params["action"] == "parse":
            return httpx.Response(200, json={"parse": {"wikitext": listing}})
        if "sroffset" in params:
            return httpx.Response(200, json={"query": {"search": [{"title": "Two"}]}})
        first = {"query": {"search": [{"title": "One"}]}, "continue": {"sroffset": 1}}
        return httpx.Response(200, json=first)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        notes = list(fetch_wikivoyage(CachedJsonClient(http, tmp_path)))
    assert [p.url.rsplit("/", 1)[1] for _, p in notes] == ["One", "Two"]


_GAZ_HEADER = "name_id,name,feat_type,crd_latitude,crd_longitude,info_description,info_origin"


def test_gazetteer_is_downloaded_once_and_parsed(tmp_path: Path) -> None:
    row = f'7,Hagley Park,Recreation Reserve,{LAT},{LON},"A park beside the central city hospital",'
    calls = [httpx.Response(200, text=f"{_GAZ_HEADER}\n{row}\n")]
    with httpx.Client(transport=httpx.MockTransport(lambda _: calls.pop())) as http:
        ((place, prose),) = fetch_gazetteer(http, tmp_path)
        assert list(fetch_gazetteer(http, tmp_path)) == [(place, prose)]
    assert (place.name, place.types) == ("Hagley Park", ("recreation reserve",))
    assert prose.text == "A park beside the central city hospital."


def test_gazetteer_error_page_is_not_cached(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text="<html>Sorry</html>"))
    with httpx.Client(transport=transport) as http, pytest.raises(ValueError, match="Gazetteer"):
        list(fetch_gazetteer(http, tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_prose_fills_only_blank_descriptions_of_the_place_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def notes(source: str, *names: str) -> list[tuple[Place, Prose]]:
        return [(_place(n, entity_id=f"{source}{n}"), Prose(source, source, "u")) for n in names]

    pipeline = "free_near_by_fetcher.enrich.pipeline."
    monkeypatch.setattr(pipeline + "fetch_wikivoyage", lambda _: notes("voyage", "Sumner Bay"))
    monkeypatch.setattr(
        pipeline + "fetch_gazetteer", lambda *_: notes("gazetteer", "Sumner Bay", "Taylors Bay")
    )
    both = _feature("Sumner Bay", Category.BEACHES, id="both")
    one = _feature("Taylors Bay", Category.BEACHES, id="one")
    told = _feature("Taylors Bay", Category.BEACHES, id="told", description="Council prose.")
    toilet = _feature("Taylors Bay", Category.PUBLIC_TOILETS, id="toilet")
    with httpx.Client(transport=httpx.MockTransport(_fake_web)) as client:
        enrich([both, one, told, toilet], client, tmp_path)
    assert [f.description for f in (both, one, told, toilet)] == [
        "voyage", "gazetteer", "Council prose.", None,
    ]


def test_borrowed_photo_keeps_what_it_really_shows(tmp_path: Path) -> None:
    park = _feature(
        "Ashgrove Park", id="park", image_url="https://c.nz/a.jpg", image_caption="Kahui Whetu"
    )
    toilets = _feature("Ashgrove Park", Category.PUBLIC_TOILETS, id="wc")
    with httpx.Client(transport=httpx.MockTransport(_fake_web)) as client:
        enrich([park, toilets], client, tmp_path)
    assert toilets.image_caption == "Kahui Whetu"


def test_wikivoyage_listing_is_parsed() -> None:
    wikitext = """{{see
| name=[[Tunnel Beach]] | url=https://x.nz | lat=-45.92 | long=170.46 | phone=
| content=A '''short''' walk to a [https://x.nz hand-carved] tunnel and a beach below cliffs.
}}{{see | name=No position | lat= | long= | content=Long enough text but nowhere to put it at all.}}"""
    ((place, prose),) = parse_wikivoyage("Dunedin", wikitext)
    assert (place.name, place.lat, place.lon) == ("Tunnel Beach", -45.92, 170.46)
    assert prose.text == "A short walk to a hand-carved tunnel and a beach below cliffs."


def test_park_records_share_content_and_facilities_borrow_the_photo(tmp_path: Path) -> None:
    council = _feature(
        "Ashgrove Park", id="council", description="Bought in 1950.", image_url="https://c.nz/a.jpg"
    )
    parcel = _feature("Ashgrove Park", id="parcel", lat=LAT + 300 * METRE)
    toilets = _feature("Ashgrove Park Toilets", Category.PUBLIC_TOILETS, id="wc")
    far = _feature("Ashgrove Park", id="far", lat=LAT + 5000 * METRE)
    with httpx.Client(transport=httpx.MockTransport(_fake_web)) as client:
        enrich([council, parcel, toilets, far], client, tmp_path)
    assert (parcel.description, parcel.image_url) == ("Bought in 1950.", "https://c.nz/a.jpg")
    assert parcel.image_caption is None
    assert (toilets.image_url, toilets.image_caption) == ("https://c.nz/a.jpg", "Ashgrove Park")
    assert toilets.description is None
    assert far.image_url is None


def test_school_grounds_and_club_courts_are_left_out(tmp_path: Path) -> None:
    def square(first_id: int, lon: float) -> str:
        corners = [(0.0, 0.0), (0.0, 0.01), (0.01, 0.01), (0.01, 0.0)]
        return "".join(
            f'<node id="{first_id + i}" lat="{-43 + dy}" lon="{lon + dx}"/>'
            for i, (dy, dx) in enumerate(corners)
        )

    def area(way_id: int, first_id: int, tags: str) -> str:
        refs = [first_id, first_id + 1, first_id + 2, first_id + 3, first_id]
        nodes = "".join(f'<nd ref="{r}"/>' for r in refs)
        return f'<way id="{way_id}">{nodes}{tags}</way>'

    def court(node_id: int, lon: float, extra: str = "") -> str:
        tags = '<tag k="leisure" v="pitch"/><tag k="sport" v="tennis"/>' + extra
        return f'<node id="{node_id}" lat="-42.995" lon="{lon}">{tags}</node>'

    school, park = '<tag k="amenity" v="school"/>', '<tag k="leisure" v="park"/><tag k="name" v="P"/>'
    path = tmp_path / "sample.osm"
    path.write_text(
        '<osm version="0.6">' + square(1, 172.0) + square(11, 172.1)
        + court(21, 172.005, '<tag k="access" v="yes"/>') + court(22, 172.105) + court(23, 172.3)
        + court(24, 172.4, '<tag k="access" v="yes"/>')
        + '<node id="25" lat="-42.995" lon="172.005"><tag k="tourism" v="museum"/>'
        + '<tag k="fee" v="no"/><tag k="name" v="M"/></node>'
        + area(31, 1, school) + area(32, 11, park) + "</osm>",
        encoding="utf-8",
    )
    assert sorted(feature.id for feature, _ in read_extract(path).amenities) == [
        "openstreetmap:museums_galleries:n25",
        "openstreetmap:parks_and_reserves:w32",
        "openstreetmap:sports_courts:n22",
        "openstreetmap:sports_courts:n24",
    ]


def test_failed_download_leaves_no_extract(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    with httpx.Client(transport=transport) as client, pytest.raises(httpx.HTTPStatusError):
        download_extract(client, tmp_path)
    assert list(tmp_path.iterdir()) == []


class TestLandmarks:
    def _find(self, name: str | None, metres: float) -> Landmarks:
        return find_landmarks([_place("Narrow Neck Park", metres)], [_feature(name)])

    @pytest.mark.parametrize(
        ("name", "metres"),
        [
            ("Narrow Neck Park", 800),
            ("Narrowneck Park", 150),
            ("Tahurangi / Narrow Neck Park", 150),
            ("Narrow Neck Reserve", 150),
            (None, 20),
            ("Something Else", 3),
        ],
    )
    def test_listed_amenity_is_enriched_not_duplicated(self, name: str | None, metres: float) -> None:
        found = self._find(name, metres)
        assert found.added == []
        assert list(found.already_listed) == [_feature(name).id]

    def test_same_name_beats_a_closer_unnamed_amenity(self) -> None:
        named = _feature("Narrow Neck Park", id="named", lat=LAT + 28 * METRE)
        found = find_landmarks([_place("Narrow Neck Park")], [_feature(None, id="bare"), named])
        assert list(found.already_listed) == ["named"]

    def test_match_on_position_alone_is_marked_as_such(self) -> None:
        listed = self._find("Something Else", 3).already_listed.values()
        assert [m.likeness for m in listed] == [Likeness.SAME_SPOT_ONLY]

    @pytest.mark.parametrize(
        ("name", "metres"), [("Something Else", 50), (None, 100), ("Narrow Reserve Creek", 150)]
    )
    def test_different_place_is_added(self, name: str | None, metres: float) -> None:
        found = self._find(name, metres)
        assert [f.name for f, _ in found.added] == ["Narrow Neck Park"]


@pytest.mark.parametrize(("metres", "is_linked"), [(300, True), (5000, False)])
def test_heritage_number_must_be_confirmed_by_location(
    tmp_path: Path, metres: float, is_linked: bool
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return _fake_web(request, heritage="4", metres_north=metres)

    hall = _feature("Hall", Category.HERITAGE_SITES, extra={"HNZPT_Ref": "4"})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        enrich([hall], client, tmp_path)
    assert (hall.website is not None) == is_linked
    assert (hall.image_url is not None) == is_linked


class TestCachedClient:
    @pytest.fixture(autouse=True)
    def _delays(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.delays: list[float] = []
        monkeypatch.setattr("free_near_by_fetcher.http_json.time.sleep", self.delays.append)

    def _client(self, tmp_path: Path, *responses: httpx.Response) -> CachedJsonClient:
        self.queue = list(responses)
        transport = httpx.MockTransport(lambda _: self.queue.pop(0))
        return CachedJsonClient(httpx.Client(transport=transport), tmp_path)

    def test_second_get_is_served_from_disk(self, tmp_path: Path) -> None:
        client = self._client(tmp_path, httpx.Response(200, json={"a": 1}))
        assert client.get("https://x.nz", {"q": "1"}) == {"a": 1}
        assert client.get("https://x.nz", {"q": "1"}) == {"a": 1}

    def test_retries_when_busy_or_truncated(self, tmp_path: Path) -> None:
        client = self._client(
            tmp_path,
            httpx.Response(429, headers={"retry-after": "7"}),
            httpx.Response(503),
            httpx.Response(200, text='{"a": '),
            httpx.Response(200, json={"a": 1}),
        )
        assert client.get("https://x.nz", {}) == {"a": 1}
        assert self.delays == [7.0, 10.0, 20.0]

    def test_byte_order_mark_is_accepted(self, tmp_path: Path) -> None:
        client = self._client(tmp_path, httpx.Response(200, content=b'\xef\xbb\xbf{"a": 1}'))
        assert client.get("https://x.nz", {}) == {"a": 1}

    def test_not_found_fails_at_once(self, tmp_path: Path) -> None:
        client = self._client(tmp_path, httpx.Response(404))
        with pytest.raises(httpx.HTTPStatusError):
            client.get("https://x.nz", {})
        assert self.delays == []

    def test_error_body_is_raised_and_not_cached(self, tmp_path: Path) -> None:
        client = self._client(tmp_path, httpx.Response(200, json={"error": "too big"}))
        with pytest.raises(ValueError, match="too big"):
            client.get("https://x.nz", {})
        assert list(tmp_path.iterdir()) == []


def test_full_tile_is_split_until_every_photo_is_seen(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        north, west, south, _ = (float(v) for v in request.url.params["gsbbox"].split("|"))
        is_whole = north - south > 0.09
        hits = [{"title": f"File:{west}-{south}-{i}.jpg", "lon": west, "lat": south}
                for i in range(500 if is_whole else 1)]
        return httpx.Response(200, json={"query": {"geosearch": hits}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        files = list(fetch_geotagged_files(CachedJsonClient(http, tmp_path), [Tile(172, -44, 0.1)]))
    assert len(files) == 4


def test_duplicate_keeps_the_details_of_both() -> None:
    parcel = _feature(None, id="parcel", extra={"paa_type": "Recreation Reserve"})
    park = _feature("Hagley Park", id="park", hours="9-5", extra={"ParkID": 1})
    kept, removed = dedupe([parcel, park])
    assert (kept, removed) == ([parcel], 1)
    assert (parcel.name, parcel.hours) == ("Hagley Park", "9-5")
    assert parcel.extra == {"paa_type": "Recreation Reserve", "ParkID": 1}


def test_duplicate_with_another_name_shares_facts_but_not_identity() -> None:
    bank = _feature("Old Bank", id="bank")
    tower = _feature(
        "Clock Tower", id="tower", accessible=True, description="A tower.", website="https://t.nz",
        image_url="https://t.nz/a.jpg", image_credit="T", extra={"HNZPT_Ref": "4"},
    )
    dedupe([bank, tower])
    assert bank.accessible is True
    assert (bank.description, bank.website, bank.image_url, bank.extra) == (None, None, None, {})


def test_absorbed_photo_keeps_its_own_credit() -> None:
    track = _feature("Skyline Track", id="a")
    doc = _feature(
        "Skyline Track", id="b", image_url="https://doc.nz/a.jpg",
        image_credit="Department of Conservation",
    )
    dedupe([track, doc])
    assert track.image_credit == "Department of Conservation"


def test_repeated_ids_are_made_unique() -> None:
    features = with_unique_ids([_feature(), _feature(lat=LAT + 1), _feature(lat=LAT + 1)])
    assert len({f.id for f in features}) == 3
    assert features[0].id == _feature().id


def test_dead_links_keeps_inconclusive_failures(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["accept"].startswith("image/")
        match request.url.path:
            case "/ok.jpg":
                return httpx.Response(200, headers={"content-type": "image/jpeg"})
            case "/page.jpg":
                return httpx.Response(200, headers={"content-type": "text/html"})
            case "/blocked.jpg":
                return httpx.Response(403)
            case "/busy.jpg":
                return httpx.Response(503)
        raise httpx.ConnectTimeout("slow")

    urls = {f"https://x.nz/{n}.jpg" for n in ("ok", "page", "blocked", "busy", "slow")}
    urls.add("https://x.nz:bad/a.jpg")
    headers = {"Accept": "application/json"}
    with httpx.Client(transport=httpx.MockTransport(respond), headers=headers) as client:
        dead = dead_links(client, urls, tmp_path / "links.json")
    assert dead == {"https://x.nz/page.jpg", "https://x.nz/blocked.jpg"}


def _fake_web(
    request: httpx.Request, heritage: str = "", metres_north: float = 0, kind: str = "park"
) -> httpx.Response:
    params = request.url.params
    if request.url.host == "query.wikidata.org":
        if "?dissolved" in params["query"]:
            return httpx.Response(200, json={"results": {"bindings": []}})
        binding = {
            "item": "http://www.wikidata.org/entity/Q1",
            "itemLabel": "Hagley Park",
            "coord": f"Point({LON} {LAT + metres_north * METRE})",
            "image": "http://commons.wikimedia.org/wiki/Special:FilePath/Hagley%20Park.jpg",
            "article": "https://en.wikipedia.org/wiki/Hagley_Park",
            "type": "http://www.wikidata.org/entity/Q22698",
            "heritage": heritage,
        }
        rows = [{k: {"value": v} for k, v in binding.items()}]
        return httpx.Response(200, json={"results": {"bindings": rows}})
    if params.get("action") == "wbgetentities":
        entity = {"labels": {"en": {"value": kind}}}
        return httpx.Response(200, json={"entities": {"Q22698": entity}})
    if request.url.host == "services2.arcgis.com":
        return httpx.Response(200, json={"features": []})
    if params.get("prop") == "extracts":
        text = "Hagley Park is the largest urban open space in Christchurch, New Zealand."
        page = {"title": "Hagley Park", "extract": text}
        return httpx.Response(200, json={"query": {"pages": [page]}})
    if params.get("list") == "geosearch":
        return httpx.Response(200, json={"query": {"geosearch": []}})
    if params.get("prop") == "imageinfo":
        info = {
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Hagley_Park.jpg",
            "extmetadata": {
                "Artist": {"value": '<a href="//x">Jane</a>'},
                "LicenseShortName": {"value": "CC BY-SA 4.0"},
            },
        }
        page_info = {"title": "File:Hagley Park.jpg", "imageinfo": [info]}
        return httpx.Response(200, json={"query": {"pages": [page_info]}})
    return httpx.Response(200, headers={"content-type": "image/jpeg"})


def test_enrich_fills_gaps_with_attribution_and_keeps_source_content(tmp_path: Path) -> None:
    bare = _feature(id="bare")
    toilets = _feature(id="toilets", category=Category.PUBLIC_TOILETS)
    complete = _feature(
        id="complete", description="Council prose.", image_url="https://council.nz/a.jpg"
    )
    with httpx.Client(transport=httpx.MockTransport(_fake_web)) as client:
        features, report = enrich([bare, toilets, complete], client, tmp_path)

    assert features == [bare, toilets, complete]
    assert report.with_photo == 3
    assert bare.image_credit == "Jane"
    assert bare.image_license == "CC BY-SA 4.0"
    assert bare.image_caption is None
    assert bare.description is not None and bare.description_url is not None
    assert toilets.image_caption == "Hagley Park"
    assert toilets.description is None
    assert complete.description == "Council prose."
    assert complete.publisher == "Test"
    assert complete.image_url == "https://council.nz/a.jpg"


def test_geojson_round_trip() -> None:
    feature = _feature(summary="Loop", image_credit="Jane", extra={"a": 1})
    assert NormalizedFeature.from_geojson(json.loads(json.dumps(feature.to_geojson()))) == feature


def test_stations_of_one_fitness_trail_become_one_pin() -> None:
    def station(metres: float, name: str = "Craigavon Park", **fields: Any) -> NormalizedFeature:
        return _feature(
            name, Category.OUTDOOR_FITNESS, id=str(metres) + name, lat=LAT + metres * METRE, **fields
        )

    kept = merge_parts(
        [station(0), station(120, surface="Bark"), station(900), station(20, "Murphy Park")]
    )
    assert [f.id for f in kept] == ["0Craigavon Park", "900Craigavon Park", "20Murphy Park"]
    assert kept[0].surface == "Bark"


def test_picnic_tables_of_one_park_become_one_pin() -> None:
    tables = [
        _feature("Groynes", Category.PICNIC_AREAS, id=str(m), lat=LAT + m * METRE) for m in (0, 40, 250, 900)
    ]
    assert [f.id for f in merge_parts(tables)] == ["0", "900"]


def test_separate_toilets_in_one_park_stay_separate() -> None:
    toilets = [
        _feature("Hagley Park", Category.PUBLIC_TOILETS, id=str(m), lat=LAT + m * METRE)
        for m in (0, 100)
    ]
    assert len(merge_parts(toilets)) == 2


def test_tracks_described_differently_are_not_merged() -> None:
    def track(metres: float, description: str | None) -> NormalizedFeature:
        return _feature(
            "Mount Victoria", Category.WALKING_TRACKS, id=str(metres), lat=LAT + metres * METRE,
            description=description,
        )

    kept = merge_parts([track(0, "Observatory link"), track(50, "Steep pine track"), track(60, None)])
    assert [f.id for f in kept] == ["0", "50"]


def test_merged_record_credits_both_suppliers_once() -> None:
    first, second, again = (
        _feature("Hagley Park", id=str(i), publisher=name)
        for i, name in enumerate(["Co-Lab", "Taupō District Council", "Co-Lab"])
    )
    (kept,), _ = dedupe([first, second, again])
    assert kept.publisher == "Co-Lab · Taupō District Council"
