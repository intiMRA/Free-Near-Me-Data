"""Curate all discovery passes into the final fetch_urls.json.

Pools every verified candidate from the catalogue / enumerate / crawl passes
(plus a couple of manual extras a regex missed), then for each
(category, council) applies category-specific ACCEPT / REJECT rules and keeps
the best (highest-count) *real* layer. Regional-council water-supply layers that
falsely matched "drinking fountains", and on-street / metered parking that isn't
free / park-and-ride, are rejected here. Finally re-verifies every chosen URL.
"""

from __future__ import annotations

import json
import re

import httpx

# Manual extras: layers a name-regex missed (e.g. "PublicPlaceArt" has no space).
MANUAL: list[dict] = [
    {
        "category": "public_art",
        "council": "christchurch",
        "layer_name": "PublicPlaceArt",
        "count": 337,
        "url": "https://gis.ccc.govt.nz/server/rest/services/OpenData/Furniture/FeatureServer/0/query?where=1%3D1&outFields=*&f=geojson",
    },
]

# ACCEPT: layer must match to be eligible. REJECT: drops it even if accepted.
RULES: dict[str, dict[str, str]] = {
    "toilets": {
        "accept": r"toilet|public convenience",
        "reject": r"bus|driver|temporary|proposed|planned|analysis|scenario|walking|removed|additional|top up",
    },
    "drinking_fountains": {
        "accept": r"drinking[\s_]*fountain|water[\s_]*fountain|drinkingfountain|public drinking",
        "reject": r"supply|well|zone|consent|source|abstraction|treatment|reference|registered|protection|extraction|quality|monitor|owms|\bnes\b",
    },
    "playgrounds": {
        "accept": r"playground|play area|play space",
        "reject": r"equipment",
    },
    "bbqs": {"accept": r"bbq|barbe|picnic", "reject": r"^$"},
    "libraries": {"accept": r"librar", "reject": r"toilet"},
    "dog_offleash": {
        "accept": r"dog",
        "reject": r"equipment|view|^od_|^sde_|sample|bylaw",
    },
    "public_art": {
        "accept": r"art|sculpture|memorial|mural",
        "reject": r"gallery",
    },
    "skate_parks": {"accept": r"skate", "reject": r"fish|quota|\bqma|species|marine|distribution"},
    "sports_fields": {
        "accept": r"sports?[\s_]*field|sportsfield|sports?[\s_]*ground|playing field|winter sport",
        "reject": r"club|pavilion|building|booking|transport|parking|limit",
    },
    "community_gardens": {
        "accept": r"community garden|m[āa]ra kai",
        "reject": r"\(area",
    },
    "park_facilities": {
        "accept": r"park[\s_]*(facilit|furnitur|asset)",
        "reject": r"^$",
    },
    "parking": {
        "accept": r"park and ride|park_and_ride|park & ride|public parking",
        "reject": r"restrictio|sign|survey",
    },
    # ECan/regional free public car parks are added explicitly below.
}

# Extra parking keepers that aren't "park and ride" but are free public carparks.
PARKING_EXTRA_ACCEPT: dict[str, str] = {
    "environment_canterbury": r"^car park$",
}


# Not territorial/unitary authorities — exclude even if a layer name matches.
COUNCIL_DENY: set[str] = {
    "ministry_for_primary_industries",
    "statsnz",
    "linz",
    "manawatu_wanganui",  # Horizons (regional) only yields water-supply layers here
}

# Tidy slugs mangled by macron stripping in discovery.
COUNCIL_RENAME: dict[str, str] = {"whakat_ne": "whakatane"}


def pool() -> list[dict]:
    items: list[dict] = list(MANUAL)
    for path in ("scripts/_crawl_raw.json", "scripts/_enumerate_raw.json", "scripts/_discovery_raw.json"):
        try:
            items.extend(json.load(open(path, encoding="utf-8")))
        except FileNotFoundError:
            pass
    # Dedupe by url.
    seen: set[str] = set()
    out: list[dict] = []
    for it in items:
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
    return out


def choose(cands: list[dict]) -> dict[str, dict[str, list[dict]]]:
    """Rank eligible candidates per (category, council), best count first."""
    ranked: dict[str, dict[str, list[dict]]] = {}
    for c in cands:
        cat, council, name = c["category"], c["council"], c["layer_name"].lower()
        council = COUNCIL_RENAME.get(council, council)
        if council in COUNCIL_DENY:
            continue
        rule = RULES.get(cat)
        if rule is None:
            continue
        accept = rule["accept"]
        if cat == "parking" and council in PARKING_EXTRA_ACCEPT:
            accept = f"({accept})|({PARKING_EXTRA_ACCEPT[council]})"
        if not re.search(accept, name, re.I):
            continue
        if re.search(rule["reject"], name, re.I):
            continue
        ranked.setdefault(cat, {}).setdefault(council, []).append(c)
    for cat in ranked:
        for council in ranked[cat]:
            ranked[cat][council].sort(key=lambda c: c["count"] or 0, reverse=True)
    return ranked


def _verifies(client: httpx.Client, url: str) -> bool:
    for _ in range(2):  # one retry: guards against transient slowness
        try:
            d = client.get(url + "&resultRecordCount=1").json()
            if d.get("type") == "FeatureCollection" and isinstance(d.get("features"), list):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def main() -> None:
    ranked = choose(pool())

    # Final verification pass — fall back to the next-best candidate if the top
    # one fails to verify (handles a transiently-down endpoint).
    client = httpx.Client(headers={"User-Agent": "fnbf/1.0"}, timeout=60, follow_redirects=True)
    kept: dict[str, dict[str, str]] = {}
    dropped: list[str] = []
    for cat in RULES:
        for council in sorted(ranked.get(cat, {})):
            for cand in ranked[cat][council]:
                if _verifies(client, cand["url"]):
                    kept.setdefault(cat, {})[council] = cand["url"]
                    break
            else:
                dropped.append(f"{cat}/{council}")

    with open("fetch_urls.json", "w", encoding="utf-8") as fh:
        json.dump(kept, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    councils = sorted({s for m in kept.values() for s in m})
    layers = sum(len(m) for m in kept.values())
    print(f"Wrote fetch_urls.json: {len(kept)} categories, {len(councils)} councils, {layers} layers")
    print("Councils:", councils)
    if dropped:
        print("Dropped (failed final verify):", dropped)
    for cat in kept:
        print(f"  {cat:18s} {len(kept[cat]):>2d}  {sorted(kept[cat])}")


if __name__ == "__main__":
    main()
