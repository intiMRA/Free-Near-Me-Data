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
from typing import Any

import httpx
from free_near_by_fetcher.categories import ADMIN_NOISE, CATEGORY_SPECS, Category

# Manual extras: layers a name-regex missed (e.g. "PublicPlaceArt" has no space).
MANUAL: list[dict[str, Any]] = [
    {
        "category": Category.PUBLIC_ART,
        "council": "christchurch",
        "layer_name": "PublicPlaceArt",
        "count": 337,
        "url": "https://gis.ccc.govt.nz/server/rest/services/OpenData/Furniture/FeatureServer/0/query?where=1%3D1&outFields=*&f=geojson",
    },
]

# Extra parking keepers not caught by CATEGORY_SPECS[Category.PARKING].accept.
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


def pool() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = list(MANUAL)
    for path in ("scripts/_crawl_raw.json", "scripts/_enumerate_raw.json", "scripts/_discovery_raw.json"):
        try:
            items.extend(json.load(open(path, encoding="utf-8")))
        except FileNotFoundError:
            pass
    # Dedupe by url.
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for it in items:
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
    return out


def choose(cands: list[dict[str, Any]]) -> dict[Category, dict[str, list[dict[str, Any]]]]:
    """Rank eligible candidates per (category, council), best count first."""
    ranked: dict[Category, dict[str, list[dict[str, Any]]]] = {}
    for c in cands:
        try:
            cat = Category(c["category"])
        except ValueError:
            continue
        council, name = c["council"], c["layer_name"].lower()
        council = COUNCIL_RENAME.get(council, council)
        if council in COUNCIL_DENY:
            continue
        spec = CATEGORY_SPECS[cat]
        if cat == Category.PARKING and council in PARKING_EXTRA_ACCEPT:
            accept: re.Pattern[str] = re.compile(
                f"({spec.accept.pattern})|({PARKING_EXTRA_ACCEPT[council]})", re.I
            )
        else:
            accept = spec.accept
        if not accept.search(name):
            continue
        if spec.reject.search(name):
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
    kept: dict[Category, dict[str, str]] = {}
    dropped: list[str] = []
    for cat in CATEGORY_SPECS:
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
