# Free Near By Fetcher

Compiles a nationwide list of **New Zealand council "amenity" open-data layers**,
then fetches and normalizes them into **one JSON file** that a no-backend iOS app
can load directly (e.g. via GitHub raw / jsDelivr).

It has two halves:

1. **`fetch_urls.json`** — a curated, verified config of
   `category → { council → geojson_url }` covering as many councils as publish
   each layer. Built with the discovery tooling in [`scripts/`](scripts/) against
   the national catalogue API and council ArcGIS services.
2. **The typed fetcher** (`src/free_near_by_fetcher/`) — reads that config,
   fetches every layer (with ArcGIS pagination, CRS reprojection, retries and
   per-source resilience), normalizes each feature to a WGS84 point with a common
   property schema, de-duplicates, and writes **`amenities.json`**.

> The output `amenities.json` is a GeoJSON `FeatureCollection` structure — valid
> JSON, with a `.json` extension so it's unambiguously a JSON asset for the app.

---

## Quick start

```bash
# Python 3.11+
python3 -m venv .venv && source .venv/bin/activate
pip install -e .            # or: pip install -r requirements.txt

# Fetch everything and write amenities.json at the repo root
python -m free_near_by_fetcher --verbose
```

### CLI

```
python -m free_near_by_fetcher [--config fetch_urls.json]
                               [--out amenities.json]
                               [--dedupe-metres 5.0]
                               [--verbose]
```

| Flag | Default | Meaning |
|---|---|---|
| `--config` | `fetch_urls.json` | The `category → council → url` config to read. |
| `--out` | `amenities.json` | Output file (GeoJSON `FeatureCollection`, WGS84). |
| `--dedupe-metres` | `5.0` | Merge same-category points closer than this. |
| `--verbose` / `-v` | off | Per-source progress logging. |

At the end it prints a summary: **per-category** and **per-source** feature
counts, the **total**, duplicates removed, and any **skipped** sources (with the
error) — a source being down never aborts the run.

---

## Normalized schema

Every output feature is a WGS84 `Point`:

```json
{
  "type": "Feature",
  "geometry": { "type": "Point", "coordinates": [174.7539, -41.2796] },
  "properties": {
    "id": "wellington:skate_parks:{865ACFC5-...}",
    "category": "skate_parks",
    "name": "Ian Galloway Park",
    "source": "wellington",
    "region": "Wellington",
    "accessible": null,
    "extra": { "suburb": "Wilton", "ImageURL": "https://..." }
  }
}
```

| Property | Type | Notes |
|---|---|---|
| `id` | `string` | `council:category:<source id>`; hashed from coords if the source has no id. |
| `category` | `string` | One of the 32 categories below (a `Category` enum value). |
| `name` | `string \| null` | Found heuristically (`name`/`site_name`/`location`/… — case-insensitive). |
| `source` | `string` | Council slug (also the key used in `fetch_urls.json`). |
| `region` | `string` | NZ region derived from the council. |
| `accessible` | `bool \| null` | From wheelchair/accessibility attributes when present, else `null`. |
| `extra` | `object` | Remaining source attributes (empty/geometry housekeeping fields stripped). |

**Optional enrichment fields** — best-effort, emitted only when a source provides them
(so they're present on a subset of features): `type` (subtype), `hours`, `fee`, `free`,
`paid`, `time_limit`, `restriction`, `surface`, `description` (real prose ≥25 chars, not a
category echo), `image_url` (http photo), `website` (http "more info" link). Anything
unmapped stays in `extra`.

**Geometry handling**

- Non-point geometries (polygons, lines) are reduced to a **representative point**
  (mean of their vertices) so the app can drop a single pin.
- Coordinates are emitted in **WGS84 (EPSG:4326)**. Sources in **NZTM (EPSG:2193)**
  are reprojected with `pyproj` — detected from the collection's declared CRS or,
  failing that, from coordinates that look like NZTM metres.
- Same-category points within **~5 m** are de-duplicated.

---

## Coverage

Discovered and **verified** (each URL confirmed to return a GeoJSON
`FeatureCollection`) across **27 councils**, **29 categories**, **148 layers** —
yielding **~110,000 points** after de-duplication and dropping data that isn't
useful to an everyday person (see `DENYLISTED_SOURCES` / `DENYLISTED_CATEGORIES`
in `config.py`): the whole `cemeteries` category (grave/interment records), plus
mis-filed or non-public sources — private residential pools (Christchurch pool
register), play-areas mislabelled as sports courts, park furniture mislabelled as
monuments, cadastral parcels/vegetation/burials filed as parks.

| Category | Layers | Features |
|---|---:|---:|
| parks_and_reserves | 16 | 65,759 |
| walking_tracks | 10 | 11,700 |
| parking | 8 | 10,160 |
| cycleways_shared_paths | 3 | 6,561 |
| heritage_sites | 17 | 4,315 |
| playgrounds | 9 | 1,619 |
| bike_parking | 3 | 1,569 |
| sports_fields | 4 | 1,377 |
| picnic_areas | 3 | 1,139 |
| dog_offleash | 5 | 748 |
| mountain_bike_trails | 4 | 745 |
| public_toilets | 10 | 722 |
| camping | 8 | 651 |
| ev_charging | 2 | 637 |
| beaches | 4 | 577 |
| drinking_fountains | 5 | 476 |
| community_centres_halls | 8 | 420 |
| public_art | 1 | 227 |
| libraries | 5 | 141 |
| monuments_memorials | 2 | 139 |
| wharves_jetties | 3 | 123 |
| boat_ramps | 5 | 98 |
| outdoor_fitness | 1 | 97 |
| bbqs | 2 | 61 |
| community_gardens | 2 | 35 |
| skate_parks | 2 | 28 |
| recreation_centres | 2 | 27 |
| swimming_pools | 3 | 12 |
| lookouts_viewpoints | 1 | 8 |

Categories are defined once as a `Category` enum in
`src/free_near_by_fetcher/categories.py`; each carries a named `CategorySpec`
(catalogue search terms + layer-name / accept / reject regexes) reused by the
discovery scripts and curation.

For **parking**, the normalizer surfaces rule fields where the source has them —
`paid`, `free`, `time_limit`, `restriction` (e.g. `P120` = 2-hour limit) —
alongside the point.

> Coverage reflects what each council actually publishes as open data. A blank /
> low count just means that council doesn't publish that layer (or not in a
> directly queryable GeoJSON form). It's fine for a council to lack a category.

> **Note:** the run writes two files. The raw `amenities.json` (~160 MB at full
> national coverage) is **git-ignored** — it exceeds GitHub's 100 MB file limit.
> Alongside it the run also writes **`amenities.json.gz`** (~14 MB, ~8% of the
> raw size) — this *is* committed and is the GitHub-hostable delivery artifact the
> client app fetches from `raw.githubusercontent.com`. It's byte-reproducible
> (`mtime=0`), so unchanged data produces an identical file. Regenerate both with
> `python -m free_near_by_fetcher`.

---

## Adding councils / layers

`fetch_urls.json` is the single source of truth. To add a layer:

1. Find a queryable GeoJSON endpoint. For ArcGIS it's:

   ```
   <FeatureServer-or-MapServer>/<layerId>/query?where=1=1&outFields=*&f=geojson
   ```

2. Verify it returns a `FeatureCollection` (open it in a browser, or use the
   discovery verifier).
3. Add it under the right category with a **lowercase council slug**:

   ```jsonc
   {
     "toilets": {
       "wellington": "https://gis.wcc.govt.nz/.../MapServer/5/query?where=1=1&outFields=*&f=geojson",
       "your_council": "https://.../FeatureServer/0/query?where=1=1&outFields=*&f=geojson"
     }
   }
   ```

4. If the council is new, add it to `COUNCIL_REGIONS` in
   [`src/free_near_by_fetcher/config.py`](src/free_near_by_fetcher/config.py) so
   its features get the right `region` (otherwise it defaults to `"Unknown"`).
5. Re-run `python -m free_near_by_fetcher`.

### Rediscovering layers automatically

The tooling in [`scripts/`](scripts/) is how `fetch_urls.json` was built, as a
pipeline of three discovery passes feeding one curation step:

- **`scripts/discover.py`** — queries
  `https://catalogue.data.govt.nz/api/3/action/package_search?q=<term>&rows=100`
  for every category, extracts ArcGIS FeatureServer/MapServer resources, converts
  them to GeoJSON query endpoints, and **verifies each** returns a
  `FeatureCollection`. It only keeps a candidate when the *layer name* matches the
  category (so a "toilets" search doesn't drag in a rubbish-bins layer).
- **`scripts/enumerate_services.py`** — walks the full layer list of a hand-picked
  set of rich council services and auto-assigns matching layers.
- **`scripts/crawl_arcgis.py`** — the exhaustive pass. Lists every council
  organization in the catalogue, derives each one's ArcGIS **REST host roots**
  from its dataset resources, then crawls each host's whole services directory
  (root + folders), matching every layer name to a category and verifying it.
  This is what lifted coverage from a handful of councils to nationwide (56 host
  roots crawled).
- **`scripts/curate.py`** — merges the raw candidates from all three passes,
  applies per-category **ACCEPT/REJECT** rules (e.g. drop regional water-supply
  layers that falsely match "drinking fountains"; keep only free / park-and-ride
  for parking), picks the best real layer per `(category, council)`, re-verifies,
  and writes the final `fetch_urls.json`.

```bash
python scripts/discover.py            # pass 1: catalogue full-text
python scripts/enumerate_services.py  # pass 2: known multi-layer services
python scripts/crawl_arcgis.py        # pass 3: crawl every council's REST directory
python scripts/curate.py              # merge + filter + verify -> fetch_urls.json
```

These emit `scripts/_*.json` / `scripts/_*.txt` (git-ignored). To add a council
by hand instead, just edit `fetch_urls.json` directly (see above).

---

## Resilience

- **Pagination** — ArcGIS `resultOffset` paging until `exceededTransferLimit` is
  false (falling back to a page-fullness heuristic when the flag is absent), with
  a hard page cap as a safety net.
- **Retries** — each request retries twice with backoff before the source is
  skipped.
- **Isolation** — any source that times out, errors, or returns non-GeoJSON is
  logged and skipped; the run always completes and writes whatever succeeded.

---

## Project layout

```
fetch_urls.json                 # curated category -> council -> url config
amenities.json                  # generated artifact for the app (committed)
src/free_near_by_fetcher/
  cli.py            # argparse + orchestration + summary
  config.py         # load config, council -> region map
  fetcher.py        # httpx, ArcGIS pagination, retries
  geo.py            # CRS reprojection + geometry -> representative point
  normalize.py      # name/id/accessible heuristics -> NormalizedFeature
  dedupe.py         # ~5 m spatial de-duplication
  models.py         # @dataclass models (Source, NormalizedFeature, …)
scripts/            # discovery tooling (how fetch_urls.json was compiled)
  discover.py            # pass 1: national catalogue full-text search
  enumerate_services.py  # pass 2: known rich multi-layer services
  crawl_arcgis.py        # pass 3: crawl every council's ArcGIS REST directory
  curate.py              # merge + ACCEPT/REJECT filter + verify -> fetch_urls.json
```

## Development

```bash
pip install -e ".[dev]"
mypy            # strict, clean
```

## Data attribution

All amenity data is sourced from the respective New Zealand councils' open-data
portals (mostly CC BY 4.0) via the national catalogue and council ArcGIS
services. Check each council's licence before redistribution.
