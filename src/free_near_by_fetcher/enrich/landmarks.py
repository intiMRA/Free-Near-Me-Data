"""Photographed Wikidata landmarks, matched to a listed amenity or added as a new one."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from ..categories import Category
from ..config import UNKNOWN_REGION
from ..dedupe import DEDUPE_METRES
from ..models import NormalizedFeature
from ..text import is_similar_name, match_key
from .nearby import SIMILAR_NAME_METRES, Likeness, NearbyIndex
from .places import Place, match_radius_m

WIKIDATA_SOURCE = "wikidata"

_UNNAMED_METRES = 30.0

_CATEGORY_BY_TYPE: dict[str, Category] = {
    "sculpture": Category.PUBLIC_ART,
    "statue": Category.PUBLIC_ART,
    "mural": Category.PUBLIC_ART,
    "public art": Category.PUBLIC_ART,
    "war memorial": Category.MONUMENTS_MEMORIALS,
    "memorial": Category.MONUMENTS_MEMORIALS,
    "monument": Category.MONUMENTS_MEMORIALS,
    "waterfall": Category.WATERFALLS,
    "scenic viewpoint": Category.LOOKOUTS_VIEWPOINTS,
    "observation tower": Category.LOOKOUTS_VIEWPOINTS,
    "hiking trail": Category.WALKING_TRACKS,
    "beach": Category.BEACHES,
    "public library": Category.LIBRARIES,
    "park": Category.PARKS_AND_RESERVES,
    "urban park": Category.PARKS_AND_RESERVES,
    "regional park": Category.PARKS_AND_RESERVES,
    "scenic reserve": Category.PARKS_AND_RESERVES,
    "nature reserve": Category.PARKS_AND_RESERVES,
    "botanical garden": Category.PARKS_AND_RESERVES,
}


@dataclass(frozen=True)
class ListedLandmark:
    place: Place
    likeness: Likeness


@dataclass
class Landmarks:
    added: list[tuple[NormalizedFeature, Place]] = field(default_factory=list)
    already_listed: dict[str, ListedLandmark] = field(default_factory=dict)  # by feature id


def find_landmarks(
    places: Iterable[Place], existing: Iterable[NormalizedFeature]
) -> Landmarks:
    index = NearbyIndex(existing)
    result = Landmarks()
    for place in places:
        category = _category(place)
        if category is None or place.image_file is None or not place.can_be_amenity:
            continue
        same = [
            (likeness, distance, f.id)
            for distance, f in index.near(category, place.lon, place.lat)
            if (likeness := _likeness(place, f, distance)) is not None
        ]
        if same:
            likeness, _, feature_id = min(same)
            result.already_listed.setdefault(feature_id, ListedLandmark(place, likeness))
            continue
        feature = _new_feature(place, category)
        index.add(feature)
        result.added.append((feature, place))
    return result


def _likeness(place: Place, feature: NormalizedFeature, distance: float) -> Likeness | None:
    if not feature.name:
        return Likeness.UNNAMED if distance <= _UNNAMED_METRES else None
    ours, theirs = match_key(place.name), match_key(feature.name)
    if ours == theirs and distance <= match_radius_m(feature.category):
        return Likeness.SAME_NAME
    if distance <= SIMILAR_NAME_METRES and is_similar_name(ours, theirs):
        return Likeness.SIMILAR_NAME
    return Likeness.SAME_SPOT_ONLY if distance <= DEDUPE_METRES else None


def _new_feature(place: Place, category: Category) -> NormalizedFeature:
    return NormalizedFeature(
        id=f"{WIKIDATA_SOURCE}:{category}:{place.entity_id}",
        category=category,
        name=place.name,
        source=WIKIDATA_SOURCE,
        region=UNKNOWN_REGION,
        accessible=None,
        lon=round(place.lon, 7),
        lat=round(place.lat, 7),
    )


def _category(place: Place) -> Category | None:
    return next((_CATEGORY_BY_TYPE[t] for t in place.types if t in _CATEGORY_BY_TYPE), None)
