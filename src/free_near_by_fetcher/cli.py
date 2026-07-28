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
from .dedupe import DEDUPE_METRES, dedupe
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


def _write_output(path: Path, features: list[NormalizedFeature]) -> Path:
    """Write the FeatureCollection as raw JSON plus a gzipped copy.

    The raw ``.json`` (160MB+) is kept for local inspection but is too large for
    GitHub (100MB/file). The ``.json.gz`` sibling (~8% of the size) is the
    compact, GitHub-hostable delivery artifact the app fetches. ``mtime=0`` makes
    the gzip byte-reproducible so unchanged data yields an identical file (no
    noisy git diffs). Returns the gzip path.
    """
    collection: dict[str, Any] = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": [f.to_geojson() for f in features],
    }
    payload = json.dumps(collection, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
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

    sources: list[Source] = load_sources(args.config)
    log.info("loaded %d sources from %s", len(sources), args.config)

    results: list[FetchResult] = []
    all_features: list[NormalizedFeature] = []
    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json, application/json"}
    with httpx.Client(headers=headers) as client:
        for i, source in enumerate(sources, 1):
            log.info("[%d/%d] %s/%s", i, len(sources), source.category, source.council)
            res = fetch_source(client, source)
            results.append(res)
            all_features.extend(res.features)

    kept, removed = dedupe(all_features, args.dedupe_metres)
    gz_path = _write_output(args.out, kept)

    summary = _build_summary(kept, results, removed)
    _print_summary(summary, len(sources))
    print(f"\nWrote {len(kept)} features -> {args.out} (+ {gz_path})")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run())
