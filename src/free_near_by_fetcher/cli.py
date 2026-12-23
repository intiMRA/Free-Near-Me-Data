"""Command-line entry point: fetch, normalize, dedupe, write, summarize."""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import sys
from pathlib import Path
from typing import Any

import httpx

from .config import load_sources
from .dedupe import DEDUPE_METRES, dedupe, merge_parts, with_unique_ids
from .enrich import EnrichmentReport, enrich
from .fetcher import fetch_source
from .models import FetchResult, NormalizedFeature, RunSummary, Source

log = logging.getLogger("free_near_by_fetcher")

USER_AGENT = "free-near-by-fetcher/1.0 (+https://github.com/)"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m free_near_by_fetcher",
        description="Fetch & normalize NZ council amenity open-data into one JSON file.",
    )
    p.add_argument(
        "--config",
        type=Path,
        default=Path("fetch_urls.json"),
        help="Path to the category->council->url config (default: fetch_urls.json).",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=Path("amenities.json"),
        help="Output JSON file (default: amenities.json).",
    )
    p.add_argument(
        "--dedupe-metres",
        type=float,
        default=DEDUPE_METRES,
        help=f"De-dupe radius in metres (default: {DEDUPE_METRES}).",
    )
    p.add_argument(
        "--from-raw",
        type=Path,
        help="Re-enrich the amenities_raw.json of an earlier run instead of fetching every council.",
    )
    p.add_argument(
        "--no-enrich",
        action="store_true",
        help="Skip adding photos, descriptions and localities from other open sources.",
    )
    p.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(".cache/enrich"),
        help="Where enrichment lookups are cached (default: .cache/enrich).",
    )
    p.add_argument("--verbose", "-v", action="store_true", help="Verbose logging.")
    return p.parse_args(argv)


def _build_summary(
    kept: list[NormalizedFeature],
    results: list[FetchResult],
    deduped: int,
) -> RunSummary:
    summary = RunSummary(total=len(kept), deduped=deduped)
    for feat in kept:
        summary.per_category[feat.category] = summary.per_category.get(feat.category, 0) + 1
        key = f"{feat.category}/{feat.source}"
        summary.per_source[key] = summary.per_source.get(key, 0) + 1
    for res in results:
        if not res.ok:
            summary.skipped.append(
                (f"{res.source.category}/{res.source.council}", res.error or "unknown")
            )
    return summary


def _print_summary(summary: RunSummary, n_sources: int) -> None:
    line = "=" * 60
    print(f"\n{line}\nFREE NEAR BY FETCHER — RUN SUMMARY\n{line}")
    print(f"Sources configured : {n_sources}")
    print(f"Sources skipped    : {len(summary.skipped)}")
    print(f"Features (deduped)  : {summary.total}")
    print(f"Duplicates removed : {summary.deduped}")

    print("\nPer category:")
    for cat in sorted(summary.per_category):
        print(f"  {cat:20s} {summary.per_category[cat]:>7d}")

    print("\nPer source:")
    for key in sorted(summary.per_source):
        print(f"  {key:38s} {summary.per_source[key]:>7d}")

    if summary.skipped:
        print("\nSkipped sources:")
        for key, err in summary.skipped:
            print(f"  {key:38s} {err[:70]}")
    print(line)


def _to_json(features: list[NormalizedFeature]) -> bytes:
    collection: dict[str, Any] = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": [f.to_geojson() for f in features],
    }
    return json.dumps(collection, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _write_output(path: Path, features: list[NormalizedFeature]) -> Path:
    """Write the FeatureCollection as raw JSON plus a gzipped copy.

    The raw ``.json`` (160MB+) is kept for local inspection but is too large for
    GitHub (100MB/file). The ``.json.gz`` sibling (~8% of the size) is the
    compact, GitHub-hostable delivery artifact the app fetches. ``mtime=0`` makes
    the gzip byte-reproducible so unchanged data yields an identical file (no
    noisy git diffs). Returns the gzip path.
    """
    payload = _to_json(features)
    path.write_bytes(payload)
    gz_path = path.with_name(path.name + ".gz")
    gz_path.write_bytes(gzip.compress(payload, compresslevel=9, mtime=0))
    return gz_path


def run(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )

    if not args.config.exists():
        print(f"error: config not found: {args.config}", file=sys.stderr)
        return 2

    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json, application/json"}
    with httpx.Client(headers=headers) as client:
        if args.from_raw is not None:
            raw = json.loads(args.from_raw.read_text(encoding="utf-8"))
            features = [NormalizedFeature.from_geojson(f) for f in raw["features"]]
        else:
            features = _fetch_all(client, load_sources(args.config), args.dedupe_metres)
            # Kept so that a failed enrichment doesn't cost a full council re-fetch.
            raw_path = args.out.with_name(f"{args.out.stem}_raw.json")
            raw_path.write_bytes(_to_json(features))
        features = with_unique_ids(merge_parts(features))
        if not args.no_enrich:
            features, report = enrich(features, client, args.cache_dir)
            _print_enrichment(report)

    gz_path = _write_output(args.out, features)
    print(f"\nWrote {len(features)} features -> {args.out} (+ {gz_path})")
    return 0


def _fetch_all(
    client: httpx.Client, sources: list[Source], dedupe_metres: float
) -> list[NormalizedFeature]:
    log.info("loaded %d sources", len(sources))
    results: list[FetchResult] = []
    for i, source in enumerate(sources, 1):
        log.info("[%d/%d] %s/%s", i, len(sources), source.category, source.council)
        results.append(fetch_source(client, source))
    kept, removed = dedupe([f for r in results for f in r.features], dedupe_metres)
    _print_summary(_build_summary(kept, results, removed), len(sources))
    return kept


def _print_enrichment(report: EnrichmentReport) -> None:
    print("\nEnrichment:")
    print(f"  swim sites added     {report.swim_sites_added:>7d}")
    print(f"  added from OSM       {report.osm_added:>7d}")
    print(f"  completed from OSM   {report.osm_filled:>7d}")
    print(f"  landmarks added       {report.landmarks_added:>7d}")
    print(f"  dead photos removed   {report.dead_photos_removed:>7d}")
    for label, count in (
        ("photo", report.with_photo),
        ("description", report.with_description),
        ("summary", report.with_summary),
        ("locality", report.with_locality),
    ):
        print(f"  with {label:16s} {count:>7d}  ({count / report.total:.1%})")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run())
