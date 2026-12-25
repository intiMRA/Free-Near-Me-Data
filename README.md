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
# Python 3.12+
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
                               [--no-enrich] [--from-raw raw.json]
                               [--cache-dir .cache/enrich]
                               [--verbose]
```

| Flag | Default | Meaning |
|---|---|---|
| `--config` | `fetch_urls.json` | The `category → council → url` config to read. |
| `--out` | `amenities.json` | Output file (GeoJSON `FeatureCollection`, WGS84). |
| `--dedupe-metres` | `5.0` | Merge same-category points closer than this. |
| `--no-enrich` | off | Skip the enrichment stage (below). |
| `--from-raw` | — | Re-enrich the `amenities_raw.json` an earlier run saved instead of fetching every council. |
| `--cache-dir` | `.cache/enrich` | Cached enrichment lookups; delete it to refresh them. |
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

**Fields added by enrichment** — `summary` (published facts on one line), `locality`
(nearest suburb or town), `image_caption` (set when the photo shows the surrounding place
rather than the amenity), `image_credit` / `image_license` / `image_source_url`, and
`description_source` / `description_url`, `publisher` and `data_credit`. **A client must display
the credit, licence and source** with any photo or description that has them, `publisher` with
the feature's details, and `data_credit` wherever a feature that has it is shown, maps and lists
included.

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
`FeatureCollection`) across **27 councils**, **29 categories**, **149 layers** —
yielding **~110,500 points** after de-duplication and dropping data that isn't
useful to an everyday person (see `DENYLISTED_SOURCES` / `DENYLISTED_CATEGORIES`
in `config.py`): the whole `cemeteries` category (grave/interment records), plus
mis-filed or non-public sources — private residential pools (Christchurch pool
register), play-areas mislabelled as sports courts, park furniture mislabelled as
monuments, cadastral parcels/vegetation/burials filed as parks.

| Category | Layers | Features |
|---|---:|---:|
| parks_and_reserves | 17 | 66,169 |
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

## Enrichment

Council layers say where things are but rarely what they are like. After fetching, the
[`enrich/`](src/free_near_by_fetcher/enrich/) stage cross-references each amenity with
other open sources. The council's own photo and prose always win; the rest only fill gaps.

| Source | Adds | Licence |
|---|---|---|
| Source attributes already in `extra` | `summary` | as the source layer |
| [OpenStreetMap](https://www.openstreetmap.org) | places councils don't list; hours, access and names for ones they do | ODbL |
| [LAWA](https://www.lawa.org.nz) | monitored `swimming_spots`; `water_quality` on them and on beaches | CC BY 4.0 |
| [Wikidata](https://www.wikidata.org) | place matches, `locality`, landmarks councils don't list | CC0 |
| [Wikimedia Commons](https://commons.wikimedia.org) | photos | per photo, in `image_license` |
| [Wikipedia](https://en.wikipedia.org) | `description` | CC BY-SA 4.0 |
| [Wikivoyage](https://en.wikivoyage.org) | visitor notes as `description` | CC BY-SA 4.0 |
| [NZ Gazetteer](https://gazetteer.linz.govt.nz) | what a place is and how it was named, as `description` | CC BY 4.0 |
| [Stats NZ regional boundaries](https://datafinder.stats.govt.nz) | `region` for national sources | CC BY 4.0 |

A wrong photo is worse than none, so matching is strict:

- **Heritage List number** — a key shared by council heritage layers and Wikidata, accepted
  only within 1 km because councils sometimes record other numbers in that field.
- **Name + distance** — same name (ignoring case, macrons and punctuation) within 500 m, or
  1.5 km for large places such as parks. Rejected when the name is generic ("Reserve"), when
  two places nearby share it, or when the namesake is a suburb, street, school or business.
- **Commons title + location** — the photo's title contains the amenity's full name and it
  was geotagged within the same distance.

OpenStreetMap places are added only when public and not marked as charging a fee; campsites must
be marked free. One beside a listed amenity of the same kind (within 50 m for toilets, 60 m for
playgrounds) fills that record's blanks instead of adding a second pin. A nameless playground,
toilet or picnic table takes the name of the park it stands in. Records of the same park share a
photo and description, and its facilities borrow the photo with a caption.

`water_quality` summarises three years of routine tests, published yearly. It says how a spot
usually is, so **a client must not present it as today's conditions**, and must credit and link
to LAWA (CC BY 4.0). LAWA sites that fail most of their tests are not added as swimming spots;
a spot a council lists itself stays, with its result.

Left out because people would travel for nothing or into danger: Canterbury access points that
cross private land; OpenStreetMap places marked contaminated, closed or private in their notes,
or with a charge; anything inside school grounds except heritage sites, memorials and museums;
courts, fields and gazebos that are neither tagged as open nor inside a park; and natural hot
springs, many of which are scalding. `hot_pools` holds only springs mapped as free public baths,
plus Kerosene Creek, each with the standing health advice in its `summary`.

Exercise stations and stretches of path that share a name, and don't have different
descriptions, are merged into one pin per 300 m.

Photo links are then checked, and those that are dead or blocked are dropped.

A first run takes about an hour, nearly all of it Commons lookups made one at a time.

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
  http_json.py      # GET-a-JSON-object with retries, shared by fetching and enrichment
  files.py          # atomic writes
  text.py           # name / prose clean-up and matching keys
  images.py         # repair or reject source photo URLs
  enrich/           # photos, descriptions and localities from other open sources
  models.py         # @dataclass models (Source, NormalizedFeature, …)
snapshots/          # last good copy of layers their publisher has withdrawn
scripts/            # discovery tooling (how fetch_urls.json was compiled)
  discover.py            # pass 1: national catalogue full-text search
  enumerate_services.py  # pass 2: known rich multi-layer services
  crawl_arcgis.py        # pass 3: crawl every council's ArcGIS REST directory
  curate.py              # merge + ACCEPT/REJECT filter + verify -> fetch_urls.json
```

## Development

```bash
pip install -e ".[dev]"
mypy src scripts tests   # strict, clean
pytest
```

## Data attribution

The places come from New Zealand councils and government agencies, found through their open-data
portals and [data.govt.nz](https://catalogue.data.govt.nz). Each record names its supplier in
`publisher`, and **a client must show it**. Most of this data is licensed under
[Creative Commons Attribution 4.0](https://creativecommons.org/licenses/by/4.0/); check the
publisher's own terms before redistributing it.

The data has been changed: areas and lines became points, names and hours were tidied, duplicates
and pieces were merged, unsuitable records were left out, and details from other sources were
added. No publisher endorses the result. Those additions carry their own attribution fields; see
[Enrichment](#enrichment).

`amenities.json.gz` contains information from [OpenStreetMap](https://www.openstreetmap.org/copyright)
and is made available under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
The full text is in [`LICENSE-DATA.md`](LICENSE-DATA.md).
Anyone may reuse it, including commercially, if they credit "© OpenStreetMap contributors" and
the sources above, and share any adapted database under the same licence. Individual photos and
descriptions keep the licences stated on them.

The fetcher's code is licensed separately, under the
[PolyForm Noncommercial License 1.0.0](LICENSE): free to use, change and share, but not to make money.
