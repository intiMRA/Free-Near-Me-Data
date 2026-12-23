"""Finds photo links that are definitely dead, so the app never shows a blank card."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from ..files import write_atomically

log = logging.getLogger("free_near_by_fetcher")

_WORKERS = 8
_TIMEOUT_SECONDS = 20.0
_GONE = {401, 403, 404, 410}
# The fetcher's default Accept header asks for JSON, which some photo servers refuse.
_HEADERS = {"Accept": "image/*,*/*"}


def dead_links(client: httpx.Client, urls: Iterable[str], cache_file: Path) -> set[str]:
    """URLs that answered "gone" or served something other than an image.

    A timeout or server error proves nothing about the link, so those are kept.
    """
    alive: dict[str, bool] = (
        json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    )
    unchecked = sorted(set(urls) - alive.keys())
    with ThreadPoolExecutor(_WORKERS) as pool:
        for url, is_alive in zip(unchecked, pool.map(lambda u: _is_alive(client, u), unchecked)):
            if is_alive is not None:
                alive[url] = is_alive
    write_atomically(cache_file, json.dumps(alive))
    return {url for url in urls if alive.get(url) is False}


def _is_alive(client: httpx.Client, url: str) -> bool | None:
    try:
        # Streaming a GET reads only the headers; several council servers reject HEAD.
        with client.stream(
            "GET", url, headers=_HEADERS, timeout=_TIMEOUT_SECONDS, follow_redirects=True
        ) as resp:
            if resp.status_code in _GONE:
                return False
            if resp.is_success:
                content_type: str = resp.headers.get("content-type", "")
                return content_type.startswith("image/")
            log.warning("photo check inconclusive (HTTP %d): %s", resp.status_code, url)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        log.warning("photo check inconclusive (%s): %s", exc, url)
    return None
