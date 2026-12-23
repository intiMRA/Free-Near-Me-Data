"""Canonical amenity categories and their matching specs.

Single source of truth for the amenity taxonomy. Each :class:`Category` has one
:class:`CategorySpec` bundling the catalogue search ``terms``, the discovery
``name_match`` regex (kept precise so a full-text search for "toilets" doesn't
drag in a rubbish-bins layer), and the curation ``accept`` / ``reject`` regexes.

The discovery scripts and the shipped package both import from here so the
category strings and regexes can never drift apart. Kept stdlib-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Category(StrEnum):
    """One member per amenity category. Values are the on-disk category strings."""

    PARKS_AND_RESERVES = "parks_and_reserves"
    PLAYGROUNDS = "playgrounds"
    SPORTS_FIELDS = "sports_fields"
    SPORTS_COURTS = "sports_courts"
    SKATE_PARKS = "skate_parks"
    BBQS = "bbqs"
    PICNIC_AREAS = "picnic_areas"
    PUBLIC_TOILETS = "public_toilets"
    DRINKING_FOUNTAINS = "drinking_fountains"
    DOG_OFFLEASH = "dog_offleash"
    LIBRARIES = "libraries"
    COMMUNITY_CENTRES_HALLS = "community_centres_halls"
    SWIMMING_POOLS = "swimming_pools"
    RECREATION_CENTRES = "recreation_centres"
    COMMUNITY_GARDENS = "community_gardens"
    OUTDOOR_FITNESS = "outdoor_fitness"
    PUBLIC_ART = "public_art"
    HERITAGE_SITES = "heritage_sites"
    MONUMENTS_MEMORIALS = "monuments_memorials"
    CEMETERIES = "cemeteries"
    LOOKOUTS_VIEWPOINTS = "lookouts_viewpoints"
    WALKING_TRACKS = "walking_tracks"
    CYCLEWAYS_SHARED_PATHS = "cycleways_shared_paths"
    MOUNTAIN_BIKE_TRAILS = "mountain_bike_trails"
    BOAT_RAMPS = "boat_ramps"
    WHARVES_JETTIES = "wharves_jetties"
    BEACHES = "beaches"
    CAMPING = "camping"
    EV_CHARGING = "ev_charging"
    BIKE_PARKING = "bike_parking"
    WATERFALLS = "waterfalls"
    PARKING = "parking"
    SWIMMING_SPOTS = "swimming_spots"
    WATER_ACCESS = "water_access"
    SURF_BREAKS = "surf_breaks"
    SHOWERS = "showers"
    DUMP_STATIONS = "dump_stations"
    BOOK_EXCHANGES = "book_exchanges"
    BIKE_REPAIR_STATIONS = "bike_repair_stations"
    MUSEUMS_GALLERIES = "museums_galleries"
    HOT_POOLS = "hot_pools"
    FREE_HUTS = "free_huts"
    SHELTERS = "shelters"
    PUMP_TRACKS = "pump_tracks"
    COMMUNITY_PANTRIES = "community_pantries"
    FREE_ATTRACTIONS = "free_attractions"


ADMIN_NOISE = (
    r"proposed|planned|scenario|analysis|removed|draft|zone[\s_]*plan|"
    r"district[\s_]*plan|consent|designation|catchment|hearing"
)


@dataclass(frozen=True)
class CategorySpec:
    """Everything needed to discover and curate one category.

    ``terms`` seed the catalogue full-text search; ``name_match`` keeps only
    layers whose name matches the category during discovery; ``accept`` /
    ``reject`` are the curation filters applied to layer names.
    """

    terms: tuple[str, ...]
    name_match: re.Pattern[str]
    accept: re.Pattern[str]
    reject: re.Pattern[str]


CATEGORY_SPECS: dict[Category, CategorySpec] = {
    Category.PARKS_AND_RESERVES: CategorySpec(
        terms=(
            "parks and reserves",
            "reserves",
            "reserve",
            "parks",
            "regional park",
            "recreation reserve",
        ),
        name_match=re.compile(
            r"\breserves?\b|parks?[\s_-]*(and|&)[\s_-]*reserves?|regional[\s_-]*park|"
            r"recreation[\s_-]*reserve|\bpark(s)?\b",
            re.I,
        ),
        accept=re.compile(
            r"\breserves?\b|parks?[\s_]*(and|&)[\s_]*reserves?|regional[\s_]*park|"
            r"recreation[\s_]*reserve|\bparks?\b|open[\s_]*space",
            re.I,
        ),
        reject=re.compile(
            r"facilit|furnitur|asset|toilet|playground|bbq|track|carpark|car[\s_]*park|"
            r"boundary|zone|management|bylaw|parking|" + ADMIN_NOISE,
            re.I,
        ),
    ),
    Category.PLAYGROUNDS: CategorySpec(
        terms=("playgrounds", "playground", "play equipment"),
        name_match=re.compile(r"playground|play[\s_-]*(equipment|area|space|ground)", re.I),
        accept=re.compile(r"playground|play[\s_]*area|play[\s_]*space", re.I),
        reject=re.compile(r"equipment|" + ADMIN_NOISE, re.I),
    ),
    Category.SPORTS_FIELDS: CategorySpec(
        terms=(
            "sports fields",
            "sports field",
            "sportsfields",
            "sports grounds",
            "playing fields",
        ),
        name_match=re.compile(
            r"sports?[\s_-]*field|sportsfield|sports?[\s_-]*ground|playing[\s_-]*field|"
            r"winter[\s_-]*sport|sports?[\s_-]*park",
            re.I,
        ),
        accept=re.compile(
            r"sports?[\s_]*field|sportsfield|sports?[\s_]*ground|playing field|winter sport",
            re.I,
        ),
        reject=re.compile(
            r"club|pavilion|building|booking|transport|parking|limit|" + ADMIN_NOISE,
            re.I,
        ),
    ),
    Category.SPORTS_COURTS: CategorySpec(
        terms=(
            "sports courts",
            "tennis courts",
            "netball courts",
            "basketball court",
            "multisport court",
        ),
        name_match=re.compile(
            r"(tennis|netball|basketball|multi[\s_-]*sport|multi[\s_-]*use|hard)[\s_-]*court|"
            r"\bcourts?\b",
            re.I,
        ),
        accept=re.compile(
            r"(tennis|netball|basketball|multi[\s_]*sport|multi[\s_]*use|hard)[\s_]*court|\bcourts?\b",
            re.I,
        ),
        reject=re.compile(r"court[\s_]*house|justice|tennis[\s_]*club|" + ADMIN_NOISE, re.I),
    ),
    Category.SKATE_PARKS: CategorySpec(
        terms=("skate park", "skatepark", "skate"),
        name_match=re.compile(r"skate", re.I),
        accept=re.compile(r"skate", re.I),
        reject=re.compile(r"fish|quota|\bqma|species|marine|distribution", re.I),
    ),
    Category.BBQS: CategorySpec(
        terms=("bbq", "barbecue", "barbeque", "public bbq"),
        name_match=re.compile(r"bbq|barbe?cue|barbeque", re.I),
        accept=re.compile(r"bbq|barbe", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.PICNIC_AREAS: CategorySpec(
        terms=("picnic area", "picnic table", "picnic"),
        name_match=re.compile(r"picnic", re.I),
        accept=re.compile(r"picnic", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.PUBLIC_TOILETS: CategorySpec(
        terms=("public toilets", "toilets", "toilet", "public conveniences"),
        name_match=re.compile(r"toilet|public convenience|restroom|dunny", re.I),
        accept=re.compile(r"toilet|public convenience", re.I),
        reject=re.compile(
            r"bus|driver|temporary|walking|removed|additional|top up|" + ADMIN_NOISE,
            re.I,
        ),
    ),
    Category.DRINKING_FOUNTAINS: CategorySpec(
        terms=(
            "drinking fountains",
            "drinking fountain",
            "water fountain",
            "drinking water",
        ),
        name_match=re.compile(
            r"drinking[\s_-]*fountain|water[\s_-]*fountain|drinking[\s_-]*water|"
            r"water[\s_-]*(station|refill)|bubbler",
            re.I,
        ),
        accept=re.compile(
            r"drinking[\s_]*fountain|water[\s_]*fountain|drinkingfountain|public drinking",
            re.I,
        ),
        reject=re.compile(
            r"supply|well|zone|consent|source|abstraction|treatment|reference|registered|protection|extraction|quality|monitor|owms|\bnes\b",
            re.I,
        ),
    ),
    Category.DOG_OFFLEASH: CategorySpec(
        terms=(
            "dog off leash",
            "dog exercise",
            "dog areas",
            "off leash dog",
            "dog park",
        ),
        name_match=re.compile(
            r"dog[\s_-]*(off[\s_-]*leash|exercise|area|park|walk)|off[\s_-]*leash", re.I
        ),
        accept=re.compile(r"dog", re.I),
        reject=re.compile(r"equipment|view|^od_|^sde_|sample|bylaw|" + ADMIN_NOISE, re.I),
    ),
    Category.LIBRARIES: CategorySpec(
        terms=("libraries", "library", "public library"),
        name_match=re.compile(r"librar(y|ies)", re.I),
        accept=re.compile(r"librar", re.I),
        reject=re.compile(r"toilet", re.I),
    ),
    Category.COMMUNITY_CENTRES_HALLS: CategorySpec(
        terms=(
            "community centre",
            "community hall",
            "community centres",
            "public hall",
            "memorial hall",
        ),
        name_match=re.compile(
            r"community[\s_-]*(centre|center|hall|house|facilit)|"
            r"(public|memorial|town|village)[\s_-]*hall|\bhalls?\b",
            re.I,
        ),
        accept=re.compile(
            r"community[\s_]*(centre|center|hall|house|facilit)|"
            r"(public|memorial|town|village)[\s_]*hall|\bhalls?\b",
            re.I,
        ),
        reject=re.compile(r"booking|hire[\s_]*fee|" + ADMIN_NOISE, re.I),
    ),
    Category.SWIMMING_POOLS: CategorySpec(
        terms=("swimming pool", "public pool", "aquatic centre", "pools"),
        name_match=re.compile(
            r"swimming[\s_-]*pool|aquatic|\bpools?\b|swim[\s_-]*(centre|center|spot)", re.I
        ),
        accept=re.compile(
            r"swimming[\s_]*pool|aquatic|\bpools?\b|swim[\s_]*(centre|center)",
            re.I,
        ),
        reject=re.compile(r"private|spa[\s_]*pool|catchment|" + ADMIN_NOISE, re.I),
    ),
    Category.RECREATION_CENTRES: CategorySpec(
        terms=(
            "recreation centre",
            "leisure centre",
            "rec centre",
            "sports centre",
            "stadium",
        ),
        name_match=re.compile(
            r"(recreation|leisure|sport|rec)[\s_-]*(centre|center)|\bstadium\b|\barena\b|"
            r"velodrome",
            re.I,
        ),
        accept=re.compile(
            r"(recreation|leisure|sport|rec)[\s_]*(centre|center)|\bstadium\b|\barena\b|velodrome",
            re.I,
        ),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.COMMUNITY_GARDENS: CategorySpec(
        terms=("community gardens", "community garden"),
        name_match=re.compile(r"community[\s_-]*garden|m[āa]ra[\s_-]*kai", re.I),
        accept=re.compile(r"community garden|m[āa]ra kai", re.I),
        reject=re.compile(r"\(area", re.I),
    ),
    Category.OUTDOOR_FITNESS: CategorySpec(
        terms=(
            "outdoor fitness",
            "outdoor gym",
            "exercise equipment",
            "fitness equipment",
        ),
        name_match=re.compile(
            r"outdoor[\s_-]*(fitness|gym)|(fitness|exercise)[\s_-]*(equipment|station|trail)",
            re.I,
        ),
        accept=re.compile(
            r"outdoor[\s_]*(fitness|gym)|(fitness|exercise)[\s_]*(equipment|station)",
            re.I,
        ),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.PUBLIC_ART: CategorySpec(
        terms=("public art", "public artwork", "sculpture", "artworks", "mural"),
        name_match=re.compile(r"public[\s_-]*art|artwork|sculpture|\bmural", re.I),
        accept=re.compile(r"public[\s_]*art|artwork|sculpture|mural", re.I),
        reject=re.compile(r"gallery", re.I),
    ),
    Category.HERITAGE_SITES: CategorySpec(
        terms=("heritage site", "heritage", "historic site", "historic place"),
        name_match=re.compile(
            r"heritage[\s_-]*(site|building|feature|place|item)|historic[\s_-]*(site|place|"
            r"building|reserve)|\bheritage\b", re.I
        ),
        accept=re.compile(
            r"heritage[\s_]*(site|building|feature|place|item)|historic[\s_]*(site|place|building|reserve)|\bheritage\b",
            re.I,
        ),
        reject=re.compile(
            r"tree|zone|area|overlay|precinct|inventory|schedule|" + ADMIN_NOISE, re.I
        ),
    ),
    Category.MONUMENTS_MEMORIALS: CategorySpec(
        terms=(
            "monument",
            "memorial",
            "war memorial",
            "cenotaph",
            "plaque",
        ),
        name_match=re.compile(
            r"monument|memorial|cenotaph|\bplaque", re.I
        ),
        accept=re.compile(r"monument|memorial|cenotaph|plaque", re.I),
        reject=re.compile(r"hall|park|reserve|garden|" + ADMIN_NOISE, re.I),
    ),
    Category.CEMETERIES: CategorySpec(
        terms=("cemetery", "cemeteries", "burial", "urupa"),
        name_match=re.compile(r"cemeter(y|ies)|burial|urup[āa]|graveyard", re.I),
        accept=re.compile(r"cemeter(y|ies)|burial|urup[āa]|graveyard", re.I),
        reject=re.compile(r"plot|interment[\s_]*record|" + ADMIN_NOISE, re.I),
    ),
    Category.LOOKOUTS_VIEWPOINTS: CategorySpec(
        terms=("lookout", "viewpoint", "scenic lookout", "vista"),
        name_match=re.compile(r"lookout|view[\s_-]*point|viewpoint|\bvista\b|scenic[\s_-]*view", re.I),
        accept=re.compile(r"lookout|view[\s_]*point|viewpoint|\bvista\b", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.WALKING_TRACKS: CategorySpec(
        terms=(
            "walking track",
            "walkway",
            "walking tracks",
            "tracks",
            "trail",
            "footpath",
        ),
        name_match=re.compile(
            r"walk(ing)?[\s_-]*(track|way|trail|route)|walkway|\bfootpath|"
            r"pedestrian[\s_-]*(path|route)",
            re.I,
        ),
        accept=re.compile(
            r"walk(ing)?[\s_]*(track|way|trail|route)|walkway|\bfootpath", re.I
        ),
        reject=re.compile(
            r"cycle|proposed[\s_]*track|maintenance|centre[\s_]*line|" + ADMIN_NOISE, re.I
        ),
    ),
    Category.CYCLEWAYS_SHARED_PATHS: CategorySpec(
        terms=(
            "cycleway",
            "cycle way",
            "shared path",
            "cycle path",
            "cycle track",
        ),
        name_match=re.compile(
            r"cycle[\s_-]*(way|path|route|lane)|cycleway|shared[\s_-]*(path|use)", re.I
        ),
        accept=re.compile(
            r"cycle[\s_]*(way|path|route|lane)|cycleway|shared[\s_]*(path|use)", re.I
        ),
        reject=re.compile(r"proposed|planned|" + ADMIN_NOISE, re.I),
    ),
    Category.MOUNTAIN_BIKE_TRAILS: CategorySpec(
        terms=(
            "mountain bike",
            "mtb",
            "mountain biking",
            "bike park",
            "bike trail",
        ),
        name_match=re.compile(
            r"mountain[\s_-]*bik|\bmtb\b|bike[\s_-]*(park|trail)", re.I
        ),
        accept=re.compile(r"mountain[\s_]*bik|\bmtb\b|bike[\s_]*(park|trail)", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.BOAT_RAMPS: CategorySpec(
        terms=("boat ramp", "boat ramps", "boat launch"),
        name_match=re.compile(r"boat[\s_-]*(ramp|launch)", re.I),
        accept=re.compile(r"boat[\s_]*(ramp|launch)", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.WHARVES_JETTIES: CategorySpec(
        terms=("wharf", "jetty", "jetties", "wharves", "pier"),
        name_match=re.compile(r"\bwharf|\bwharves|\bjett(y|ies)|\bpier\b", re.I),
        accept=re.compile(r"\bwharf|\bwharves|\bjett(y|ies)|\bpier\b", re.I),
        reject=re.compile(r"consent|structure[\s_]*consent|" + ADMIN_NOISE, re.I),
    ),
    Category.BEACHES: CategorySpec(
        terms=("beach", "beaches", "swimming spot"),
        name_match=re.compile(r"\bbeach(es)?\b", re.I),
        accept=re.compile(r"\bbeach(es)?\b", re.I),
        reject=re.compile(
            r"access[\s_]*way|renourish|hazard|erosion|" + ADMIN_NOISE, re.I
        ),
    ),
    Category.CAMPING: CategorySpec(
        terms=(
            "camping",
            "campground",
            "camp ground",
            "camping ground",
            "freedom camping",
            "campsite",
        ),
        name_match=re.compile(
            r"camp(ing|ground|site)?|freedom[\s_-]*camp|holiday[\s_-]*park", re.I
        ),
        accept=re.compile(
            r"camp(ing|ground|site)?|freedom[\s_]*camp|holiday[\s_]*park", re.I
        ),
        reject=re.compile(
            r"prohibit|restricted[\s_]*area|bylaw[\s_]*area|" + ADMIN_NOISE, re.I
        ),
    ),
    Category.EV_CHARGING: CategorySpec(
        terms=("ev charging", "electric vehicle charging", "ev charger", "charging station"),
        name_match=re.compile(
            r"ev[\s_-]*(charg|station)|electric[\s_-]*vehicle[\s_-]*charg|charging[\s_-]*station",
            re.I,
        ),
        accept=re.compile(
            r"ev[\s_]*(charg|station)|electric[\s_]*vehicle[\s_]*charg|charging[\s_]*station",
            re.I,
        ),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.BIKE_PARKING: CategorySpec(
        terms=("bike parking", "bicycle parking", "bike rack", "cycle parking"),
        name_match=re.compile(
            r"(bike|bicycle|cycle)[\s_-]*(parking|rack|stand|shelter)", re.I
        ),
        accept=re.compile(r"(bike|bicycle|cycle)[\s_]*(parking|rack|stand|shelter)", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.WATERFALLS: CategorySpec(
        terms=("waterfall", "waterfalls", "falls"),
        name_match=re.compile(r"waterfall|\bfalls\b", re.I),
        accept=re.compile(r"waterfall|\bfalls\b", re.I),
        reject=re.compile(ADMIN_NOISE, re.I),
    ),
    Category.PARKING: CategorySpec(
        terms=(
            "car parking",
            "parking",
            "park and ride",
            "park-and-ride",
            "parking restrictions",
            "parking meters",
        ),
        name_match=re.compile(
            r"park[\s_-]*(and|&|n)[\s_-]*ride|car[\s_-]*park|parking[\s_-]*"
            r"(meter|restrictio|bay|zone|area|building)|on[\s_-]*street[\s_-]*parking|"
            r"\bparking\b",
            re.I,
        ),
        accept=re.compile(
            r"park and ride|park_and_ride|park & ride|public parking|car[\s_]*park|"
            r"parking[\s_]*(meter|restrictio|bay|zone|area|building)|on[\s_]*street[\s_]*parking",
            re.I,
        ),
        reject=re.compile(r"survey|occupancy[\s_]*study|" + ADMIN_NOISE, re.I),
    ),
    Category.SWIMMING_SPOTS: CategorySpec(
        terms=("swimming spots", "bathing sites", "swimming water quality"),
        name_match=re.compile(r"swim(ming)?[\s_-]*(spot|site|hole)|bathing", re.I),
        accept=re.compile(r"swim(ming)?[\s_-]*(spot|site|hole)|bathing", re.I),
        reject=re.compile(r"pool|" + ADMIN_NOISE, re.I),
    ),
    Category.WATER_ACCESS: CategorySpec(
        terms=("river access", "lake access", "coastal access"),
        name_match=re.compile(r"(river|lake|coastal?|shore)[\w\s-]*access", re.I),
        accept=re.compile(r"(river|lake|coastal?|shore)[\w\s-]*access", re.I),
        reject=re.compile(r"consent|" + ADMIN_NOISE, re.I),
    ),
    Category.SURF_BREAKS: CategorySpec(
        terms=("surf breaks",),
        name_match=re.compile(r"surf[\s_-]*break", re.I),
        accept=re.compile(r"surf[\s_-]*break", re.I),
        reject=re.compile(r"life[\s_-]*saving|" + ADMIN_NOISE, re.I),
    ),
    Category.SHOWERS: CategorySpec(
        terms=("public showers",),
        name_match=re.compile(r"\bshowers?\b", re.I),
        accept=re.compile(r"\bshowers?\b", re.I),
        reject=re.compile(r"rain|" + ADMIN_NOISE, re.I),
    ),
    Category.DUMP_STATIONS: CategorySpec(
        terms=("dump station", "campervan waste"),
        name_match=re.compile(r"dump[\s_-]*(station|point)", re.I),
        accept=re.compile(r"dump[\s_-]*(station|point)", re.I),
        reject=re.compile(r"refuse|landfill|" + ADMIN_NOISE, re.I),
    ),
    Category.BOOK_EXCHANGES: CategorySpec(
        terms=("book exchange", "little free library"),
        name_match=re.compile(r"book[\s_-]*(exchange|swap)|free[\s_-]*library", re.I),
        accept=re.compile(r"book[\s_-]*(exchange|swap)|free[\s_-]*library", re.I),
        reject=re.compile(r"mobile|" + ADMIN_NOISE, re.I),
    ),
    Category.BIKE_REPAIR_STATIONS: CategorySpec(
        terms=("bike repair station",),
        name_match=re.compile(r"(bike|bicycle|cycle)[\s_-]*(repair|fix)", re.I),
        accept=re.compile(r"(bike|bicycle|cycle)[\s_-]*(repair|fix)", re.I),
        reject=re.compile(r"shop|" + ADMIN_NOISE, re.I),
    ),
    Category.MUSEUMS_GALLERIES: CategorySpec(
        terms=("museums", "art galleries"),
        name_match=re.compile(r"museums?|galler(y|ies)", re.I),
        accept=re.compile(r"museums?|galler(y|ies)", re.I),
        reject=re.compile(r"viewshaft|overlay|" + ADMIN_NOISE, re.I),
    ),
    Category.HOT_POOLS: CategorySpec(
        terms=("hot pools", "thermal baths"),
        name_match=re.compile(r"hot[\s_-]*(pool|spring)|thermal[\s_-]*bath", re.I),
        accept=re.compile(r"hot[\s_-]*(pool|spring)|thermal[\s_-]*bath", re.I),
        reject=re.compile(r"geothermal[\s_-]*field|" + ADMIN_NOISE, re.I),
    ),
    Category.FREE_HUTS: CategorySpec(
        terms=("backcountry huts", "huts"),
        name_match=re.compile(r"\bhuts?\b|bivv", re.I),
        accept=re.compile(r"\bhuts?\b|bivv", re.I),
        reject=re.compile(r"hutt\b|" + ADMIN_NOISE, re.I),
    ),
    Category.SHELTERS: CategorySpec(
        terms=("picnic shelters",),
        name_match=re.compile(r"shelters?\b", re.I),
        accept=re.compile(r"shelters?\b", re.I),
        reject=re.compile(r"bus|animal|" + ADMIN_NOISE, re.I),
    ),
    Category.PUMP_TRACKS: CategorySpec(
        terms=("pump track", "bmx track"),
        name_match=re.compile(r"pump[\s_-]*track|bmx", re.I),
        accept=re.compile(r"pump[\s_-]*track|bmx", re.I),
        reject=re.compile(r"water|" + ADMIN_NOISE, re.I),
    ),
    Category.COMMUNITY_PANTRIES: CategorySpec(
        terms=("community pantry", "pataka kai"),
        name_match=re.compile(r"pantr(y|ies)|p[aā]taka[\s_-]*kai|community[\s_-]*fridge", re.I),
        accept=re.compile(r"pantr(y|ies)|p[aā]taka[\s_-]*kai|community[\s_-]*fridge", re.I),
        reject=re.compile(r"shop|" + ADMIN_NOISE, re.I),
    ),
    Category.FREE_ATTRACTIONS: CategorySpec(
        terms=("visitor attractions",),
        name_match=re.compile(r"attractions?\b", re.I),
        accept=re.compile(r"attractions?\b", re.I),
        reject=re.compile(r"viewshaft|" + ADMIN_NOISE, re.I),
    ),
}
