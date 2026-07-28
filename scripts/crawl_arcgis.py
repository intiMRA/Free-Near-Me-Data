"""Third-pass discovery: crawl whole ArcGIS REST directories, exhaustively.

The catalogue full-text pass and the hand-picked service enumeration both
under-cover big publishers. This pass is systematic:

  1. List every organization in catalogue.data.govt.nz and keep the councils.
  2. For each council, read its datasets' resource URLs and derive the ArcGIS
     REST *host roots* it uses (self-hosted `.../rest/services` and hosted
     `services*.arcgis.com/<org>/arcgis/rest/services`).
  3. Crawl each host root recursively (root + folders), and for every
     FeatureServer/MapServer whose *service name* looks amenity-ish, list its
     layers and keep any layer whose name matches a category (CATEGORY_SPECS).
  4. Verify each candidate returns a GeoJSON FeatureCollection + get its count.

Writes scripts/_crawl_raw.json. Curate the winners into fetch_urls.json.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

import httpx
from discover import ORG_SLUGS, Candidate, Discovery, slugify_org
from free_near_by_fetcher.categories import CATEGORY_SPECS

ORG_LIST = "https://catalogue.data.govt.nz/api/3/action/organization_list"
PKG_SEARCH = "https://catalogue.data.govt.nz/api/3/action/package_search"

# Only crawl service whose name hints amenities live inside — keeps it tractable
# while preserving recall (amenity layers cluster in these services).
SERVICE_NAME_HINT = re.compile(
    r"park|recreat|open.?data|amenit|communit|facilit|asset|furnitur|water|"
    r"toilet|reserve|leisure|environ|public|sport|dog|play|art|cultur|"
    r"transport|parking|open_data|opendata",
    re.I,
)

COUNCIL_ORG = re.compile(r"council|district|city|regional|kaunihera|environment|horizons", re.I)

REST_ROOT = re.compile(
    r"^(https?://[^/]+/(?:arcgis|server|gis)/rest/services)", re.I
)
HOSTED_ROOT = re.compile(
    r"^(https?://services\d*\.arcgis\.com/[A-Za-z0-9]+/arcgis/rest/services)", re.I
)

# Seed hosts we already know are live (in case the catalogue misses them).
SEED_HOSTS: dict[str, str] = {
    "https://gis.ccc.govt.nz/server/rest/services": "christchurch",
    "https://gis.wcc.govt.nz/arcgis/rest/services": "wellington",
    "https://maps.poriruacity.govt.nz/server/rest/services": "porirua",
    "https://maps.upperhutt.govt.nz/arcgis/rest/services": "upper_hutt",
    "https://geosite.pncc.govt.nz/arcgis/rest/services": "palmerston_north",
    "https://gis.marlborough.govt.nz/server/rest/services": "marlborough",
    "https://gis.ecan.govt.nz/arcgis/rest/services": "environment_canterbury",
    "https://mapping.gw.govt.nz/arcgis/rest/services": "greater_wellington",
    "https://maps.taupodc.govt.nz/server/rest/services": "taupo",
    "https://services1.arcgis.com/n4yPwebTjJCmXB6W/arcgis/rest/services": "auckland",
    "https://services2.arcgis.com/JkPEgZJGxhSjYOo0/arcgis/rest/services": "auckland",
    "https://services7.arcgis.com/8G10QCd84QpdcTJ9/arcgis/rest/services": "gisborne",
    "https://services2.arcgis.com/JthOmqz8HxPqljUO/arcgis/rest/services": "new_plymouth",
    "https://services9.arcgis.com/pQ2VGNXWHZ4WkdmW/arcgis/rest/services": "south_waikato",
    "https://services7.arcgis.com/S7DHOirgbYgdtrbR/arcgis/rest/services": "taupo",
}

MAX_SERVICES_PER_HOST = 600


@dataclass
class Crawler:
    client: httpx.Client
    disc: Discovery
    hosts: dict[str, str] = field(default_factory=dict)  # root -> council slug

    # -- host discovery ----------------------------------------------------
    def council_orgs(self) -> list[str]:
        try:
            names = self.client.get(ORG_LIST, timeout=40).json()["result"]
        except (httpx.HTTPError, json.JSONDecodeError, KeyError) as exc:
            print(f"! org_list failed: {exc}", file=sys.stderr)
            return []
        return [n for n in names if isinstance(n, str)]

    def derive_hosts(self, org: str) -> None:
        try:
            data = self.client.get(
                PKG_SEARCH, params={"fq": f"organization:{org}", "rows": 200}, timeout=50
            ).json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            print(f"  ! {org}: {exc}", file=sys.stderr)
            return
        results = data.get("result", {}).get("results", [])
        for ds in results:
            org_title = (ds.get("organization") or {}).get("title") or org
            council = slugify_org(org_title)
            for res in ds.get("resources") or []:
                url = (res.get("url") or "").strip()
                m = HOSTED_ROOT.match(url) or REST_ROOT.match(url)
                if m:
                    self.hosts.setdefault(m.group(1), council)

    # -- directory crawl ---------------------------------------------------
    def _get(self, url: str) -> dict[str, Any]:
        try:
            r = self.client.get(url, params={"f": "json"}, timeout=40, follow_redirects=True)
            d = r.json()
            return d if isinstance(d, dict) else {}
        except (httpx.HTTPError, json.JSONDecodeError, ValueError):
            return {}

    def services_under(self, root: str) -> list[tuple[str, str]]:
        """Return [(service_url, service_type)] across root + one folder level."""
        found: list[tuple[str, str]] = []
        top = self._get(root)
        for svc in top.get("services") or []:
            found.append((f"{root}/{svc['name'].split('/')[-1]}/{svc['type']}", svc["type"]))
        for folder in top.get("folders") or []:
            sub = self._get(f"{root}/{folder}")
            for svc in sub.get("services") or []:
                name = svc["name"].split("/")[-1]
                found.append((f"{root}/{folder}/{name}/{svc['type']}", svc["type"]))
        return found

    def crawl_host(self, root: str, council: str) -> list[Candidate]:
        out: list[Candidate] = []
        services = self.services_under(root)
        print(f"\n== {council}  {root}  ({len(services)} services)")
        checked = 0
        for svc_url, svc_type in services:
            if svc_type not in ("FeatureServer", "MapServer"):
                continue
            svc_name = svc_url.rsplit("/", 2)[-2]
            if not SERVICE_NAME_HINT.search(svc_name):
                continue
            if checked >= MAX_SERVICES_PER_HOST:
                print(f"  … cap hit ({MAX_SERVICES_PER_HOST} services) for {council}")
                break
            checked += 1
            for lyr in self.disc.service_layers(svc_url):
                for category, spec in CATEGORY_SPECS.items():
                    pat = spec.name_match
                    if not pat.search(lyr["name"]):
                        continue
                    url = self.disc._query_url(svc_url, lyr["id"])
                    if url in self.disc.seen_urls:
                        continue
                    self.disc.seen_urls.add(url)
                    count = self.disc.verify(url)
                    if count is None or count == 0:
                        continue
                    print(f"  [ok] {council:20s} {category:16s} n={count:<6} {lyr['name'][:30]}")
                    out.append(
                        Candidate(
                            category=category,
                            council=council,
                            org_title=council,
                            dataset=svc_name,
                            layer_name=lyr["name"],
                            url=url,
                            count=count,
                        )
                    )
        return out


def main() -> None:
    headers = {"User-Agent": "free-near-by-fetcher-discovery/1.0"}
    with httpx.Client(headers=headers) as client:
        disc = Discovery(client=client)
        crawler = Crawler(client=client, disc=disc, hosts=dict(SEED_HOSTS))

        print("Discovering council ArcGIS hosts from catalogue …")
        for org in crawler.council_orgs():
            if COUNCIL_ORG.search(org):
                crawler.derive_hosts(org)
        print(f"Total host roots to crawl: {len(crawler.hosts)}")
        for root in sorted(crawler.hosts):
            print("  ", crawler.hosts[root], root)

        all_c: list[Candidate] = []
        for root, council in crawler.hosts.items():
            try:
                all_c.extend(crawler.crawl_host(root, council))
            except Exception as exc:  # noqa: BLE001
                print(f"  ! crawl failed {root}: {exc}", file=sys.stderr)

    with open("scripts/_crawl_raw.json", "w", encoding="utf-8") as fh:
        json.dump([c.__dict__ for c in all_c], fh, indent=2, ensure_ascii=False)
    print(f"\nWrote {len(all_c)} crawl candidates -> scripts/_crawl_raw.json")

    # Coverage preview
    by_cat: dict[str, set[str]] = {}
    for c in all_c:
        by_cat.setdefault(c.category, set()).add(c.council)
    print("\nCouncils per category (crawl only):")
    for cat in sorted(by_cat):
        print(f"  {cat:18s} {len(by_cat[cat]):>2d}  {sorted(by_cat[cat])}")


if __name__ == "__main__":
    main()
