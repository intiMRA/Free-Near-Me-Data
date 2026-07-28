"""Discovery helper for Free Near By Fetcher.

Queries the national open-data catalogue (catalogue.data.govt.nz) for each
amenity category, extracts ArcGIS FeatureServer/MapServer (GeoServices REST)
endpoints from every matching dataset's resources, converts them into
queryable GeoJSON endpoints, then *verifies* each candidate actually returns a
GeoJSON ``FeatureCollection`` before keeping it.

Precision matters: a full-text catalogue search for "toilets" returns whole
datasets that merely *mention* toilets, whose resources include unrelated
layers (rubbish bins, tracks, ...). So we only keep a candidate when the
resource/layer *name* matches the category (see ``CATEGORY_SPECS`` name_match). For
multi-layer ArcGIS services we inspect the service metadata (``?f=json``) and
pick the layer whose name matches, rather than blindly trying layer 0.

Output:
  - scripts/_discovery_raw.json : every verified candidate with metadata
  - stdout                      : a category -> council -> url draft to curate

This is a *tooling* script, not part of the shipped package. The curated,
hand-checked result lives in fetch_urls.json which the fetcher consumes.

Run:  .venv/bin/python scripts/discover.py
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any

import httpx
from free_near_by_fetcher.categories import Category, CATEGORY_SPECS

CATALOGUE = "https://catalogue.data.govt.nz/api/3/action/package_search"

ORG_SLUGS: dict[str, str] = {
    "auckland council": "auckland",
    "wellington city council": "wellington",
    "porirua city council": "porirua",
    "hutt city council": "lower_hutt",
    "lower hutt city council": "lower_hutt",
    "upper hutt city council": "upper_hutt",
    "kapiti coast district council": "kapiti_coast",
    "greater wellington regional council": "greater_wellington",
    "christchurch city council": "christchurch",
    "environment canterbury": "environment_canterbury",
    "dunedin city council": "dunedin",
    "hamilton city council": "hamilton",
    "tauranga city council": "tauranga",
    "bay of plenty regional council": "bay_of_plenty",
    "palmerston north city council": "palmerston_north",
    "new plymouth district council": "new_plymouth",
    "nelson city council": "nelson",
    "tasman district council": "tasman",
    "marlborough district council": "marlborough",
    "gisborne district council": "gisborne",
    "napier city council": "napier",
    "hastings district council": "hastings",
    "whangarei district council": "whangarei",
    "far north district council": "far_north",
    "invercargill city council": "invercargill",
    "queenstown lakes district council": "queenstown_lakes",
    "waikato district council": "waikato",
    "waikato regional council": "waikato_regional",
    "horowhenua district council": "horowhenua",
    "whanganui district council": "whanganui",
    "rotorua lakes council": "rotorua",
    "selwyn district council": "selwyn",
    "waimakariri district council": "waimakariri",
    "matamata-piako district council": "matamata_piako",
    "thames-coromandel district council": "thames_coromandel",
    "western bay of plenty district council": "western_bay_of_plenty",
    "manawatu district council": "manawatu",
    "south taranaki district council": "south_taranaki",
    "central otago district council": "central_otago",
    "timaru district council": "timaru",
    "ashburton district council": "ashburton",
    "masterton district council": "masterton",
    "carterton district council": "carterton",
    "south wairarapa district council": "south_wairarapa",
    "kaipara district council": "kaipara",
    "hauraki district council": "hauraki",
    "otorohanga district council": "otorohanga",
    "waitomo district council": "waitomo",
    "kawerau district council": "kawerau",
    "opotiki district council": "opotiki",
    "wairoa district council": "wairoa",
    "central hawke's bay district council": "central_hawkes_bay",
    "central hawkes bay district council": "central_hawkes_bay",
    "hawke's bay regional council": "hawkes_bay_regional",
    "stratford district council": "stratford",
    "taranaki regional council": "taranaki_regional",
    "rangitikei district council": "rangitikei",
    "ruapehu district council": "ruapehu",
    "tararua district council": "tararua",
    "horizons regional council": "manawatu_whanganui",
    "clutha district council": "clutha",
    "waitaki district council": "waitaki",
    "otago regional council": "otago_regional",
    "gore district council": "gore",
    "southland district council": "southland",
    "environment southland": "southland_regional",
    "kaikoura district council": "kaikoura",
    "mackenzie district council": "mackenzie",
    "waimate district council": "waimate",
    "hurunui district council": "hurunui",
    "buller district council": "buller",
    "grey district council": "grey",
    "westland district council": "westland",
    "west coast regional council": "west_coast_regional",
    "northland regional council": "northland_regional",
    "chatham islands council": "chatham_islands",
    "stats nz": "statsnz",
    "land information new zealand": "linz",
}


def slugify_org(title: str) -> str:
    key = title.strip().lower()
    if key in ORG_SLUGS:
        return ORG_SLUGS[key]
    cleaned = re.sub(r"\b(city|district|regional|council|te|kaunihera|o)\b", " ", key)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned or "unknown"


@dataclass
class Candidate:
    category: Category
    council: str
    org_title: str
    dataset: str
    layer_name: str
    url: str
    count: int | None = None


@dataclass
class Discovery:
    client: httpx.Client
    seen_urls: set[str] = field(default_factory=set)
    meta_cache: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    # -- catalogue ---------------------------------------------------------
    def search(self, term: str, rows: int = 100) -> list[dict[str, Any]]:
        try:
            r = self.client.get(CATALOGUE, params={"q": term, "rows": rows}, timeout=40)
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            print(f"    ! search failed for {term!r}: {exc}", file=sys.stderr)
            return []
        if not data.get("success"):
            return []
        return list(data["result"]["results"])

    # -- ArcGIS helpers ----------------------------------------------------
    @staticmethod
    def _rest_root(url: str) -> str | None:
        m = re.search(r"^(.*?/(?:FeatureServer|MapServer))(?:/\d+)?", url, re.I)
        return m.group(1) if m else None

    @staticmethod
    def _explicit_layer(url: str) -> str | None:
        m = re.search(r"/(?:FeatureServer|MapServer)/(\d+)", url, re.I)
        return m.group(1) if m else None

    def service_layers(self, root: str) -> list[dict[str, Any]]:
        """Return [{id, name}] for a FeatureServer/MapServer root (cached)."""
        if root in self.meta_cache:
            return self.meta_cache[root]
        layers: list[dict[str, Any]] = []
        try:
            r = self.client.get(
                root, params={"f": "json"}, timeout=40, follow_redirects=True
            )
            data = r.json()
            for lyr in (data.get("layers") or []) + (data.get("tables") or []):
                if "id" in lyr and lyr.get("name"):
                    layers.append({"id": str(lyr["id"]), "name": str(lyr["name"])})
        except (httpx.HTTPError, json.JSONDecodeError, ValueError):
            pass
        self.meta_cache[root] = layers
        return layers

    def layer_name(self, root: str, layer_id: str) -> str:
        for lyr in self.service_layers(root):
            if lyr["id"] == layer_id:
                return str(lyr["name"])
        return ""

    @staticmethod
    def _query_url(root: str, layer_id: str) -> str:
        return f"{root}/{layer_id}/query?where=1%3D1&outFields=*&f=geojson"

    def candidate_urls(
        self, resource: dict[str, Any], category: Category, dataset_title: str
    ) -> list[tuple[str, str]]:
        """Return [(query_url, layer_name)] for resources matching *category*."""
        url = (resource.get("url") or "").strip()
        fmt = (resource.get("format") or "").strip().lower()
        res_name = (resource.get("name") or "").strip()
        pat = CATEGORY_SPECS[category].name_match
        if not url:
            return []

        # Direct GeoJSON downloads (Hub / static exports).
        if fmt in {"geojson", "json"} and (
            url.lower().endswith(".geojson") or "f=geojson" in url.lower()
        ):
            name = res_name or dataset_title
            return [(url, name)] if pat.search(name) else []

        root = self._rest_root(url)
        if root:
            layer_id = self._explicit_layer(url)
            out: list[tuple[str, str]] = []
            if layer_id is not None:
                lname = self.layer_name(root, layer_id) or res_name or dataset_title
                if pat.search(lname) or pat.search(res_name) or pat.search(url):
                    out.append((self._query_url(root, layer_id), lname))
            else:
                for lyr in self.service_layers(root):
                    if pat.search(lyr["name"]):
                        out.append((self._query_url(root, lyr["id"]), lyr["name"]))
            return out

        return []

    # -- verification ------------------------------------------------------
    def verify(self, url: str) -> int | None:
        probe = url
        if "f=geojson" in url and "query?" in url:
            probe = f"{probe}&resultRecordCount=1"
        try:
            r = self.client.get(probe, timeout=45, follow_redirects=True)
            if r.status_code != 200:
                return None
            data = r.json()
        except (httpx.HTTPError, json.JSONDecodeError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
            return None
        if not isinstance(data.get("features"), list):
            return None
        return self._count(url) if "query?" in url else len(data["features"])

    def _count(self, url: str) -> int:
        base = url.split("query?")[0] + "query"
        try:
            r = self.client.get(
                base,
                params={"where": "1=1", "returnCountOnly": "true", "f": "json"},
                timeout=45,
                follow_redirects=True,
            )
            return int(r.json().get("count", 0))
        except (httpx.HTTPError, json.JSONDecodeError, ValueError, TypeError):
            return 0

    # -- driver ------------------------------------------------------------
    def run(self) -> list[Candidate]:
        found: list[Candidate] = []
        for category, spec in CATEGORY_SPECS.items():
            print(f"\n== {category} ==")
            datasets: dict[str, dict[str, Any]] = {}
            for term in spec.terms:
                for ds in self.search(term):
                    datasets[ds.get("id") or ds.get("name") or repr(ds)] = ds
            for ds in datasets.values():
                org = (ds.get("organization") or {}).get("title") or ""
                if not org:
                    continue
                council = slugify_org(org)
                title = ds.get("title") or ds.get("name") or ""
                for res in ds.get("resources") or []:
                    for cand_url, lname in self.candidate_urls(res, category, title):
                        if cand_url in self.seen_urls:
                            continue
                        self.seen_urls.add(cand_url)
                        count = self.verify(cand_url)
                        if count is None:
                            continue
                        print(
                            f"  [ok] {council:22s} n={count:<6} {lname[:32]:32s} "
                            f"{cand_url[:60]}"
                        )
                        found.append(
                            Candidate(
                                category=category,
                                council=council,
                                org_title=org,
                                dataset=title,
                                layer_name=lname,
                                url=cand_url,
                                count=count,
                            )
                        )
        return found


def main() -> None:
    headers = {"User-Agent": "free-near-by-fetcher-discovery/1.0"}
    with httpx.Client(headers=headers) as client:
        disc = Discovery(client=client)
        cands = disc.run()

    raw = [c.__dict__ for c in cands]
    with open("scripts/_discovery_raw.json", "w", encoding="utf-8") as fh:
        json.dump(raw, fh, indent=2, ensure_ascii=False)
    print(f"\nWrote {len(cands)} verified candidates -> scripts/_discovery_raw.json")

    # Draft: best (highest count) layer per (category, council). Prefer the
    # canonical REST endpoint over hub mirrors when counts tie.
    best: dict[str, dict[str, Candidate]] = {}
    for c in cands:
        bucket = best.setdefault(c.category, {})
        cur = bucket.get(c.council)
        if cur is None or (c.count or 0) > (cur.count or 0):
            bucket[c.council] = c

    draft: dict[str, dict[str, str]] = {}
    for cat, councils in best.items():
        draft[cat] = {slug: c.url for slug, c in sorted(councils.items())}

    print("\n===== DRAFT fetch_urls.json =====")
    print(json.dumps(draft, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
