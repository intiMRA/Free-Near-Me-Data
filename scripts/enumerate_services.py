"""Second-pass discovery: enumerate known rich council ArcGIS services.

Many councils publish a single multi-layer FeatureServer/MapServer that holds
lots of amenity layers (BBQs, playgrounds, drinking fountains, skate parks,
dog areas, ...). The catalogue full-text pass only surfaces some of these; here
we walk each service's full layer list and auto-assign every layer whose name
matches a category (reusing ``CATEGORY_SPECS`` name_match patterns), verifying the
GeoJSON output and total count.

Run:  .venv/bin/python scripts/enumerate_services.py
Outputs scripts/_enumerate_raw.json + a draft merge on stdout.
"""

from __future__ import annotations

import json

import httpx
from discover import Candidate, Discovery
from free_near_by_fetcher.categories import CATEGORY_SPECS

# root -> council slug. Only point/small-polygon amenity services.
SERVICE_ROOTS: dict[str, str] = {
    # Christchurch City Council open data
    "https://gis.ccc.govt.nz/server/rest/services/OpenData/Furniture/FeatureServer": "christchurch",
    "https://gis.ccc.govt.nz/server/rest/services/OpenData/Recreation/FeatureServer": "christchurch",
    "https://gis.ccc.govt.nz/server/rest/services/OpenData/WaterSupply/FeatureServer": "christchurch",
    "https://gis.ccc.govt.nz/server/rest/services/OpenData/Community/FeatureServer": "christchurch",
    # Wellington City Council
    "https://gis.wcc.govt.nz/arcgis/rest/services/Parks/Parks/MapServer": "wellington",
    "https://gis.wcc.govt.nz/arcgis/rest/services/OpenData/OpenData/MapServer": "wellington",
    # Porirua City Council
    "https://maps.poriruacity.govt.nz/server/rest/services/Parks/Parks/MapServer": "porirua",
    "https://maps.poriruacity.govt.nz/server/rest/services/PublicAssets/PublicAssets/MapServer": "porirua",
    # Upper Hutt City Council
    "https://maps.upperhutt.govt.nz/arcgis/rest/services/Parks_Information/MapServer": "upper_hutt",
    "https://maps.upperhutt.govt.nz/arcgis/rest/services/Community_Information/FeatureServer": "upper_hutt",
    # Palmerston North City Council
    "https://geosite.pncc.govt.nz/arcgis/rest/services/Public/WEB_Parks/MapServer": "palmerston_north",
    "https://geosite.pncc.govt.nz/arcgis/rest/services/Public/WEB_Open_Data/MapServer": "palmerston_north",
    # Marlborough District Council
    "https://gis.marlborough.govt.nz/server/rest/services/OpenData/OpenData2/MapServer": "marlborough",
    "https://gis.marlborough.govt.nz/server/rest/services/OpenData/OpenData3/MapServer": "marlborough",
    # Environment Canterbury / Canterbury Maps
    "https://gis.ecan.govt.nz/arcgis/rest/services/Public/Canterbury_Maps/MapServer": "environment_canterbury",
    # Greater Wellington parks
    "https://mapping.gw.govt.nz/arcgis/rest/services/GW/Parks_P/MapServer": "greater_wellington",
}


def main() -> None:
    headers = {"User-Agent": "free-near-by-fetcher-discovery/1.0"}
    found: list[Candidate] = []
    with httpx.Client(headers=headers) as client:
        disc = Discovery(client=client)
        for root, council in SERVICE_ROOTS.items():
            layers = disc.service_layers(root)
            print(f"\n== {council}: {root.split('/services/')[-1]} ({len(layers)} layers)")
            for lyr in layers:
                name = lyr["name"]
                for category, spec in CATEGORY_SPECS.items():
                    pat = spec.name_match
                    if not pat.search(name):
                        continue
                    url = disc._query_url(root, lyr["id"])
                    if url in disc.seen_urls:
                        continue
                    disc.seen_urls.add(url)
                    count = disc.verify(url)
                    if count is None:
                        continue
                    print(f"  [ok] {category:18s} n={count:<6} {name[:36]:36s}")
                    found.append(
                        Candidate(
                            category=category,
                            council=council,
                            org_title=council,
                            dataset=root.split("/services/")[-1],
                            layer_name=name,
                            url=url,
                            count=count,
                        )
                    )

    with open("scripts/_enumerate_raw.json", "w", encoding="utf-8") as fh:
        json.dump([c.__dict__ for c in found], fh, indent=2, ensure_ascii=False)
    print(f"\nWrote {len(found)} candidates -> scripts/_enumerate_raw.json")


if __name__ == "__main__":
    main()
