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
| `category` | `string` | One of the 12 categories below. |
| `name` | `string \| null` | Found heuristically (`name`/`site_name`/`location`/… — case-insensitive). |
| `source` | `string` | Council slug (also the key used in `fetch_urls.json`). |
| `region` | `string` | NZ region derived from the council. |
| `accessible` | `bool \| null` | From wheelchair/accessibility attributes when present, else `null`. |
| `extra` | `object` | Remaining source attributes (empty/geometry housekeeping fields stripped). |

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
`FeatureCollection`) across **15 councils**, **12 categories**, **56 layers**.

| Council | Toi | Drink | Play | BBQ | Lib | Dog | Art | Skate | Sport | Grdn | ParkF | Prk |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| auckland |  |  |  |  |  |  |  |  |  |  | ✅ | ✅ |
| christchurch |  | ✅ | ✅ | ✅ |  | ✅ | ✅ |  | ✅ |  |  |  |
| environment_canterbury | ✅ |  |  |  | ✅ |  |  |  |  |  |  | ✅ |
| gisborne | ✅ |  |  |  |  | ✅ |  |  |  |  |  |  |
| greater_wellington |  |  |  |  |  |  |  |  |  |  |  | ✅ |
| hastings |  |  |  |  |  |  |  |  | ✅ |  |  |  |
| marlborough | ✅ | ✅ | ✅ |  |  |  |  |  |  |  |  |  |
| nelson |  | ✅ |  |  |  | ✅ |  |  |  |  |  |  |
| palmerston_north | ✅ | ✅ | ✅ |  | ✅ | ✅ |  |  |  |  |  |  |
| porirua | ✅ |  | ✅ |  | ✅ |  |  | ✅ | ✅ |  | ✅ |  |
| south_waikato | ✅ |  | ✅ |  | ✅ |  |  |  |  |  |  |  |
| taupo | ✅ | ✅ | ✅ |  |  |  |  |  |  |  |  | ✅ |
| upper_hutt | ✅ |  |  | ✅ |  |  |  |  | ✅ | ✅ | ✅ |  |
| wellington | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |  |  |
| whakatane | ✅ |  | ✅ |  |  |  |  | ✅ |  |  |  |  |

Legend: **Toi** toilets · **Drink** drinking_fountains · **Play** playgrounds ·
**BBQ** bbqs · **Lib** libraries · **Dog** dog_offleash · **Art** public_art ·
**Skate** skate_parks · **Sport** sports_fields · **Grdn** community_gardens ·
**ParkF** park_facilities · **Prk** parking (free / park-and-ride).

Regions represented: Auckland, Waikato, Bay of Plenty, Gisborne, Hawke's Bay,
Manawatū-Whanganui, Wellington, Marlborough, Nelson, Canterbury.

> Coverage reflects what each council actually publishes as open data. A blank
> cell just means that council doesn't publish that layer (or not in a directly
> queryable GeoJSON form). It's fine for a council to lack a category. Auckland
> looks sparse here because its per-amenity layers (toilets, fountains, …) are
> spread across separate portals; its `Park_Asset_Location` layer alone still
> contributes ~1,900 points.

A typical run yields **~9,700 points** after de-duplication.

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
