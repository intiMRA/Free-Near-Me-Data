"""Resilient per-source fetching with ArcGIS pagination and retries."""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from .geo import collection_epsg
from .models import FetchResult, NormalizedFeature, Source
from .normalize import normalize_feature

log = logging.getLogger("free_near_by_fetcher")

PAGE_SIZE = 1000
MAX_PAGES = 200  # hard stop (200k features) so a broken cursor can't loop forever
RETRIES = 2  # => up to 3 attempts per request
TIMEOUT = 60.0


def _is_arcgis_query(url: str) -> bool:
    return "query?" in url or url.rstrip("/").endswith("query")


def _merge_params(url: str, extra: dict[str, Any]) -> str:
    """Merge ``extra`` query params into ``url``, preserving its existing ones.

    We build the final URL string ourselves rather than passing ``params=`` to
    httpx, because httpx does not merge a query dict with a URL that already
    carries a query string (it would drop ``where`` / ``f=geojson`` and the
    ArcGIS server would fall back to an HTML response).
    """
    if not extra:
        return url
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.extend((k, str(v)) for k, v in extra.items())
    return urlunsplit(parts._replace(query=urlencode(query)))


def _get_json(client: httpx.Client, url: str, params: dict[str, Any]) -> dict[str, Any]:
    """GET with retries; raises the last error if all attempts fail."""
    target = _merge_params(url, params)
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            resp = client.get(target, timeout=TIMEOUT, follow_redirects=True)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("response was not a JSON object")
            return data
        except (httpx.HTTPError, ValueError) as exc:  # ValueError covers bad JSON
            last = exc
            if attempt < RETRIES:
                time.sleep(0.8 * (attempt + 1))
    assert last is not None
    raise last


def _exceeded_transfer_limit(collection: dict[str, Any]) -> bool | None:
    """Read ArcGIS' exceededTransferLimit flag (top-level or in properties)."""
    if "exceededTransferLimit" in collection:
        return bool(collection["exceededTransferLimit"])
    props = collection.get("properties")
    if isinstance(props, dict) and "exceededTransferLimit" in props:
        return bool(props["exceededTransferLimit"])
    return None


def _pages(client: httpx.Client, url: str) -> list[dict[str, Any]]:
    """Yield every raw feature across all pages of an endpoint."""
    features: list[dict[str, Any]] = []
    epsg: int | None = None

    if not _is_arcgis_query(url):
        # Static / single-shot GeoJSON download.
        data = _get_json(client, url, {})
        epsg = collection_epsg(data)
        raw = data.get("features")
        if isinstance(raw, list):
            for f in raw:
                if isinstance(f, dict):
                    f.setdefault("_epsg", epsg)
            features.extend(f for f in raw if isinstance(f, dict))
        return features

    offset = 0
    for _ in range(MAX_PAGES):
        params = {"resultOffset": offset, "resultRecordCount": PAGE_SIZE}
        data = _get_json(client, url, params)
        epsg = collection_epsg(data)
        raw = data.get("features")
        page = [f for f in raw if isinstance(f, dict)] if isinstance(raw, list) else []
        for f in page:
            f["_epsg"] = epsg
        features.extend(page)

        exceeded = _exceeded_transfer_limit(data)
        if exceeded is True:
            offset += PAGE_SIZE
            continue
        if exceeded is False:
            break
        # Flag absent: fall back to page-fullness heuristic.
        if len(page) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return features


def fetch_source(client: httpx.Client, source: Source) -> FetchResult:
    """Fetch and normalize one source; never raises — errors are captured."""
    key = f"{source.category}/{source.council}"
    try:
        raw = _pages(client, source.url)
    except Exception as exc:  # noqa: BLE001 - resilience: log and skip, never abort
        log.warning("skip %s: %s", key, exc)
        return FetchResult(source=source, error=str(exc))

    normalized: list[NormalizedFeature] = []
    for feat in raw:
        epsg = feat.pop("_epsg", None)
        nf = normalize_feature(feat, source, epsg if isinstance(epsg, int) else None)
        if nf is not None:
            normalized.append(nf)

    log.info("fetched %s: %d raw -> %d points", key, len(raw), len(normalized))
    return FetchResult(source=source, features=normalized, raw_count=len(raw))
