"""Polite JSON client that caches every response on disk.

Enrichment makes thousands of small lookups against shared public services, so a
re-run must not repeat them. Delete the cache directory to refresh.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx

from ..files import write_atomically
from ..http_json import get_json

_ATTEMPTS = 4
_TIMEOUT_SECONDS = 100.0  # Wikidata itself gives up at 60 s
_FIRST_DELAY_SECONDS = 5.0
_MAX_DELAY_SECONDS = 120.0
_RETRYABLE = {429, 500, 502, 503, 504}


class CachedJsonClient:
    def __init__(self, client: httpx.Client, cache_dir: Path) -> None:
        self._client = client
        self._cache_dir = cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)

    def get(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        key = hashlib.sha256(json.dumps([url, params], sort_keys=True).encode()).hexdigest()
        path = self._cache_dir / f"{key}.json"
        if path.exists():
            cached: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            return cached
        data = get_json(
            self._client,
            url,
            params=params,
            timeout=_TIMEOUT_SECONDS,
            attempts=_ATTEMPTS,
            retry_delay=_retry_delay,
        )
        write_atomically(path, json.dumps(data, ensure_ascii=False))
        return data


def _retry_delay(exc: Exception, attempt: int) -> float | None:
    backoff: float = _FIRST_DELAY_SECONDS * 2 ** (attempt - 1)
    if not isinstance(exc, httpx.HTTPStatusError):
        return backoff
    if exc.response.status_code not in _RETRYABLE:
        return None
    requested = exc.response.headers.get("retry-after", "")
    return min(float(requested), _MAX_DELAY_SECONDS) if requested.isdigit() else backoff
