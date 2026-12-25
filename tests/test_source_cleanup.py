from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from free_near_by_fetcher.categories import Category
from free_near_by_fetcher.config import PUBLISHER_NAMES, load_sources
from free_near_by_fetcher.fetcher import fetch_source
from free_near_by_fetcher.images import usable_image_url
from free_near_by_fetcher.models import NormalizedFeature, Source
from free_near_by_fetcher.normalize import normalize_feature
from free_near_by_fetcher.text import clean_name, match_key, plain_text


def _normalize(
    properties: dict[str, Any],
    category: Category = Category.PARKS_AND_RESERVES,
    council: str = "test",
) -> NormalizedFeature:
    source = Source(category=category, council=council, region="Test", url="")
    raw = {"geometry": {"type": "Point", "coordinates": [174.7, -41.3]}, "properties": properties}
    feature = normalize_feature(raw, source, None)
    assert feature is not None
    return feature


def test_park_is_named_after_its_site_not_its_street() -> None:
    feature = _normalize(
        {"SITEDESCRIPTION": "Kingseat Recreation Reserve", "STREETNAME": "Mcrobbie Road"}
    )
    assert feature.name == "Kingseat Recreation Reserve"


def test_park_named_only_by_its_site_column_is_named() -> None:
    feature = _normalize({"LocationArea": "New Plymouth", "LocationSite": "Merrilands Domain"})
    assert feature.name == "Merrilands Domain"


@pytest.mark.parametrize(
    ("category", "council"),
    [
        (Category.BEACHES, "northland_regional"),
        (Category.SURF_BREAKS, "northland_other_surf"),
        (Category.PUBLIC_TOILETS, "thames_coromandel"),
        (Category.PLAYGROUNDS, "whangarei"),
        (Category.PUBLIC_TOILETS, "kaipara"),
        (Category.HERITAGE_SITES, "rangitikei"),
        (Category.DOG_OFFLEASH, "nelson"),
        (Category.HERITAGE_SITES, "bay_of_plenty"),
        (Category.PARKING, "taupo"),
        (Category.COMMUNITY_CENTRES_HALLS, "palmerston_north"),
        (Category.COMMUNITY_CENTRES_HALLS, "marlborough"),
        (Category.WALKING_TRACKS, "co_lab"),
        (Category.PUBLIC_TOILETS, "whakatane"),
        (Category.PARKING, "porirua"),
        (Category.LIBRARIES, "south_waikato"),
    ],
)
def test_denylisted_sources_are_not_loaded(category: Category, council: str) -> None:
    loaded = {(source.category, source.council) for source in load_sources(Path("fetch_urls.json"))}
    assert (category, council) not in loaded


def test_street_is_still_the_name_of_last_resort() -> None:
    assert _normalize({"STREETNAME": "Sandringham Rd"}).name == "Sandringham Rd"


def test_unset_guid_is_not_an_id() -> None:
    feature = _normalize({"GlobalID": "{00000000-0000-0000-0000-000000000000}", "OBJECTID": 8})
    assert feature.id == "test:parks_and_reserves:8"


def test_malformed_urls_are_ignored() -> None:
    feature = _normalize({"notes": "http://[broken", "link": "http://[broken", "photo": "http://x:y/a"})
    assert feature.website is None
    assert feature.image_url is None


@pytest.mark.parametrize(
    ("published", "expected"),
    [("True", "Open 24 hours"), ("ALL", "Open 24 hours"), ("False", None), ("9am - 5pm", "9am - 5pm")],
)
def test_opening_hours_flag_is_spelled_out(published: str, expected: str | None) -> None:
    assert _normalize({"is24Hours": published}).hours == expected


def test_yes_under_another_hours_key_is_not_round_the_clock() -> None:
    assert _normalize({"operating": "Yes"}).hours is None


@pytest.mark.parametrize(
    ("field", "note", "is_listed"),
    [
        ("Access_to_shore", "Foot access over private property.", False),
        ("Access_restrictions", "Anglers access only.", False),
        ("Comments", "Path to beach over private land.", False),
        ("Facilities", "Private boat ramp.", True),
        ("Access_to_bank", "Foot and vehicle access.", True),
    ],
)
def test_sites_reached_over_private_land_are_left_out(
    field: str, note: str, is_listed: bool
) -> None:
    source = Source(Category.WATER_ACCESS, "canterbury_coast", "Canterbury", "")
    raw = {"geometry": {"type": "Point", "coordinates": [172.7, -43.6]}, "properties": {field: note}}
    assert (normalize_feature(raw, source, None) is not None) is is_listed


@pytest.mark.parametrize(
    "properties", [{"PERIMETER": 412.7}, {"SmokeFreeLogo": "N"}, {"notes": "Near the ticket office"}]
)
@pytest.mark.parametrize("category", [Category.PLAYGROUNDS, Category.DRINKING_FOUNTAINS])
def test_free_places_are_not_mistaken_for_paid(
    properties: dict[str, Any], category: Category
) -> None:
    feature = _normalize(properties, category)
    assert (feature.paid, feature.free) == (None, None)


def test_a_perimeter_is_not_a_parking_meter() -> None:
    assert _normalize({"PERIMETER": 412.7}, Category.PARKING).paid is None


def test_free_of_charge_is_noted() -> None:
    assert _normalize({"notes": "Free of charge"}, Category.CAMPING).free is True


def test_a_metered_car_park_is_paid() -> None:
    assert _normalize({"Metered": "Yes"}, Category.PARKING).paid is True


@pytest.mark.parametrize(
    ("kind", "is_paid"),
    [
        ("Coupon Parking", True),
        ("Pay by Plate Zone 2", True),
        ("$40/week (2025/2026)", True),
        ("Promo Price $25/week.", True),
        ("Regular", False),
        ("Time Restricted", False),
    ],
)
def test_a_bay_charged_without_a_meter_is_paid(kind: str, is_paid: bool) -> None:
    feature = _normalize({"class_1": kind, "meter": "No"}, Category.PARKING)
    assert (feature.paid, feature.free) == (is_paid, not is_paid)


@pytest.mark.parametrize(
    ("grade", "is_paid"),
    [
        ("Standard", True),
        ("Serviced campsite", True),
        ("Great Walk", True),
        ("Scenic", True),
        ("Basic", None),
        ("Backcountry", None),
        ("One Night Stay", None),
    ],
)
def test_campsite_grades_with_a_nightly_fee_are_paid(grade: str, is_paid: bool | None) -> None:
    assert _normalize({"Category": grade}, Category.CAMPING).paid is is_paid


def test_a_park_named_in_a_description_column_is_named() -> None:
    assert _normalize({"PHYS_DESC": "Waihola Domain"}).name == "Waihola Domain"
    assert _normalize({"Reserves": "Kaka Point Reserve"}).name == "Kaka Point Reserve"


@pytest.mark.parametrize(
    ("properties", "category", "is_listed"),
    [
        ({"STATUS": "PROPOSED"}, Category.WALKING_TRACKS, False),
        ({"Status": "TempClosed"}, Category.WALKING_TRACKS, False),
        ({"Status": "Removed / Decommisioned from Use"}, Category.WALKING_TRACKS, False),
        ({"ConditionsOfUse": "Closed due to fire risk"}, Category.WALKING_TRACKS, False),
        ({"Status": "Open"}, Category.WALKING_TRACKS, True),
        ({"Notes": "Access closed due to earthquake damage"}, Category.WATER_ACCESS, False),
        ({"Notes": "Vehicle access is closed, enter on foot"}, Category.CAMPING, True),
        ({"name": "Launch Rd (Private)"}, Category.PARKING, False),
        ({"name": "Private J. Smith Memorial"}, Category.MONUMENTS_MEMORIALS, True),
        ({"Notes": "This campsite is permanently closed."}, Category.CAMPING, False),
        ({"Notes": "Closed until further notice"}, Category.CAMPING, False),
        ({"Notes": "Closed from May to October"}, Category.CAMPING, True),
        ({"Notes": "Closed for camping this season"}, Category.CAMPING, False),
        ({"Notes": "Reserve closed for camping in winter"}, Category.SWIMMING_SPOTS, True),
        ({"Notes": "Temporarily closed for lambing until late spring"}, Category.WALKING_TRACKS, True),
        ({"name": "Ashley Farm Homestead (Private Home)"}, Category.HERITAGE_SITES, True),
        ({"Classification": "No camping"}, Category.CAMPING, False),
        ({"Type": "Prohibited Area"}, Category.CAMPING, False),
        ({"Type": "Restricted Seasonal"}, Category.CAMPING, True),
        ({"Classification": "Two nights in certified self-contained vehicles only"}, Category.CAMPING, True),
        ({"Type": "Prohibited"}, Category.DOG_OFFLEASH, True),
        ({"class_1": "Residents"}, Category.PARKING, False),
        ({"class_1": "Loading Zone"}, Category.PARKING, False),
        ({"Type": "Leased Park"}, Category.PARKING, False),
        ({"Type": "Bus Park"}, Category.PARKING, False),
        ({"class_1": "Taxi"}, Category.PARKING, False),
        ({"class_1": "Car Share"}, Category.PARKING, False),
        ({"class_1": "Mobility"}, Category.PARKING, True),
        ({"Type": "Normal Park"}, Category.PARKING, True),
        ({"Type": "Park and ride"}, Category.PARKING, True),
        ({"Type": "Bush walk"}, Category.WALKING_TRACKS, True),
    ],
)
def test_places_nobody_can_use_are_left_out(
    properties: dict[str, Any], category: Category, is_listed: bool
) -> None:
    source = Source(category, "test", "Test", "")
    raw = {"geometry": {"type": "Point", "coordinates": [174.7, -41.3]}, "properties": properties}
    assert (normalize_feature(raw, source, None) is not None) is is_listed


@pytest.mark.parametrize("group", ["Northern Ward Tables", "Te Hiku BBQs", "Streetscape - Orakei", "No data at present", "Reserve Zone"])
def test_asset_groups_and_placeholders_are_not_names(group: str) -> None:
    assert _normalize({"system_name": group}).name is None


def test_staff_directions_are_not_a_description() -> None:
    properties = {"DESCRIPTION": "TABL-NE cnr of netball club building", "SITEDESCRIPTION": "Huia Domain"}
    feature = _normalize(properties, Category.PICNIC_AREAS, council="auckland_park_furniture")
    assert (feature.name, feature.description) == ("Huia Domain", None)


def test_every_publisher_is_credited_by_its_proper_name() -> None:
    councils = {source.council for source in load_sources(Path("fetch_urls.json"))}
    assert councils - PUBLISHER_NAMES.keys() == set()


def test_feedback_page_is_not_a_fee() -> None:
    assert _normalize({"Feedback": "http://canterburymaps.govt.nz/Portal/Feedback/"}).fee is None
    assert _normalize({"Feedback": "http://a.nz/b", "Fee": "$2"}).fee == "$2"


@pytest.mark.parametrize(
    "properties",
    [
        {"title_purpose": "[FSIM] Recreation Reserve", "purpose": "[CREA] Recreation Reserve"},
        {"Restrictions": "None"},
        {"Condition_Rating": "Excellent"},
        {"CONDITION": "MINOR DEFECTS"},
        {"Restrictio": "3"},
        {"title_purpose": "[DS60] None"},
        {"Access_restrictions": "Not applicable."},
    ],
)
def test_placeholders_and_legal_codes_are_not_restrictions(properties: dict[str, Any]) -> None:
    assert _normalize(properties).restriction is None


def test_charger_details_are_not_a_fee() -> None:
    charger = {"Charge_Type": "50kW DC Charger", "Charger_Provider": "Mevo"}
    assert _normalize(charger, Category.EV_CHARGING).fee is None


def test_real_restriction_is_kept() -> None:
    assert _normalize({"ConditionsOfUse": "Walkers only"}).restriction == "Walkers only"
    assert _normalize({"Restrictions": "None", "Bylaw": "P120"}).restriction == "P120"


def test_council_note_is_dropped_from_the_name() -> None:
    assert clean_name("T3: Herricks Hut") == "Herricks Hut"
    assert clean_name("T3 - Mangamuka Hut") == "Mangamuka Hut"
    assert clean_name("CHECK High Point Lookout") == "High Point Lookout"


def test_asset_status_is_not_opening_hours() -> None:
    feature = _normalize({"Asset_Operating_Status": "In Use", "Opening_Hours": "9am - 5pm"})
    assert feature.hours == "9am - 5pm"
    assert _normalize({"Asset_Operating_Status": "In Use"}).hours is None


def test_notes_are_prose_only_from_publishers_who_write_them_for_visitors() -> None:
    properties = {"name": "A", "notes": "A large play area at the back of the hall"}
    assert _normalize(properties).description is None
    assert _normalize(properties, council="marlborough").description == properties["notes"]


def test_text_written_for_the_web_beats_the_asset_description() -> None:
    feature = _normalize(
        {
            "name": "A",
            "description": "Playground asset, timber edging, bark surface",
            "web_description": "Two play areas, one for toddlers and one for older kids",
        }
    )
    assert feature.description == "Two play areas, one for toddlers and one for older kids"


def test_short_details_do_not_hide_a_full_description() -> None:
    feature = _normalize(
        {"name": "A", "details": "Swings", "description": "Two swings and a slide by the river"}
    )
    assert feature.description == "Two swings and a slide by the river"


def test_source_photo_is_credited_to_its_publisher() -> None:
    feature = _normalize({"photo": "https://x.nz/a.jpg"})
    assert feature.image_credit == "Test"


def test_placeholder_does_not_hide_a_real_photo() -> None:
    feature = _normalize(
        {"introductionThumbnail": "https://x.nz/no-photo.jpg", "photo": "https://x.nz/a.jpg"}
    )
    assert feature.image_url == "https://x.nz/a.jpg"


def test_not_applicable_is_not_a_name() -> None:
    feature = _normalize({"Wetland_name": "Not applicable.", "Location": "Trevors Road, Ashburton."})
    assert feature.name == "Trevors Road, Ashburton"


def test_generic_track_name_falls_back_to_its_area() -> None:
    feature = _normalize(
        {"area_name": "Te Kopahou", "name_1": "Track", "comments": "narrow track along the ridge"},
        Category.WALKING_TRACKS,
    )
    assert feature.name == "Te Kopahou"
    assert feature.description == "Narrow track along the ridge"


def test_restriction_ignores_a_count_of_restrictions() -> None:
    feature = _normalize({"number_of_restrictions": 1, "class_1": "Coupon"}, Category.PARKING)
    assert feature.restriction is None


def test_arcgis_error_behind_a_200_is_a_failed_source() -> None:
    source = Source(Category.PARKING, "test", "Test", "https://x.nz/query?where=1")
    body = {"error": {"code": 499, "message": "Token Required"}}
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=body))
    with httpx.Client(transport=transport) as client:
        result = fetch_source(client, source)
    assert result.error is not None and "Token Required" in result.error


def test_mural_uses_title_and_prose_rather_than_location() -> None:
    feature = _normalize(
        {
            "Location": "Bus Shelter 9 Aro St",
            "Title": "Bus Stop Boutique",
            "About": "Hall has reimagined the bus shelter as a vibrant window display.",
            "Photo_URL": "https://example.org/mural.jpg",
        },
        Category.PUBLIC_ART,
    )
    assert feature.name == "Bus Stop Boutique"
    assert feature.description is not None and feature.description.startswith("Hall has")
    assert feature.image_url == "https://example.org/mural.jpg"


def test_bare_council_homepage_is_not_a_website() -> None:
    assert _normalize({"LINK": "http://www.waitaki.govt.nz/"}).website is None
    assert _normalize({"LINK": "http://www.waitaki.govt.nz/parks"}).website is not None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("PRK_3537 - Cass Bay Playground", "Cass Bay Playground"),
        ("HARDINGS PARK", "Hardings Park"),
        ("BMX TRACK AT THE DOMAIN", "BMX Track at the Domain"),
        ("Te Mārua Hill  Reserve", "Te Mārua Hill Reserve"),
        ("ST. JOHN'S HALL", "St. John's Hall"),
        ("Okains Bay.", "Okains Bay"),
        ("A1", "A1"),
    ],
)
def test_clean_name(raw: str, expected: str) -> None:
    assert clean_name(raw) == expected


def test_plain_text_strips_markup() -> None:
    assert plain_text("8am - 5pm<br>Monday &amp; Friday") == "8am - 5pm, Monday & Friday"


def test_match_key_ignores_macrons_case_and_punctuation() -> None:
    assert match_key("Ngā  Tūpuna’s Res.") == match_key("nga tupunas res")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://www.doc.govt.nz/images/no-photo/no-photo-220x140.jpg", None),
        ("https://gis.ccc.govt.nz/Image/ManMade/ParkAsset/20190801/No/No", None),
        ("https://gismap.ccc.govt.nz/Image/a.jpg", "https://gis.ccc.govt.nz/Image/a.jpg"),
        ("http://example.org/Rose Manor.JPEG", "https://example.org/Rose%20Manor.JPEG"),
        ("https://example.org/a%20b.jpg?w=1", "https://example.org/a%20b.jpg?w=1"),
    ],
)
def test_usable_image_url(raw: str, expected: str | None) -> None:
    assert usable_image_url(raw) == expected


def test_a_surf_break_is_named_after_its_break_area_not_its_description() -> None:
    feature = _normalize({"SBA": "Raglan Points", "DESCRIPTION": "Long, Walled up"}, Category.SURF_BREAKS)

    assert feature.name == "Raglan Points"


def test_a_misspelt_description_column_still_names_the_place() -> None:
    assert _normalize({"Discription": "Muri Reserve ", "Status": "Existing Area"}, Category.DOG_OFFLEASH).name == "Muri Reserve"


def test_a_sports_ground_is_named_from_its_ground_column() -> None:
    assert _normalize({"ground": "Ascot Park", "Asset_Number": 146030}, Category.SPORTS_FIELDS).name == "Ascot Park"
