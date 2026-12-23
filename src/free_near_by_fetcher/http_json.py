"""One GET-a-JSON-object helper shared by council fetching and enrichment."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

log = logging.getLogger("free_near_by_fetcher")

# Seconds to wait before retrying after this failure and attempt, or None to give up.
RetryPolicy = Callable[[Exception, int], float | None]


def get_json(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, str] | None = None,
    timeout: float,
    attempts: int,
    retry_delay: RetryPolicy,
) -> dict[str, Any]:
    """GET a JSON object, raising the last failure once the policy or attempts run out."""
    for attempt in range(1, attempts + 1):
        try:
            resp = client.get(url, params=params, timeout=timeout, follow_redirects=True)
            resp.raise_for_status()
            # An overloaded Wikidata truncates the body mid-JSON behind a 200.
            data = json.loads(resp.content)
        except (httpx.HTTPError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            delay = retry_delay(exc, attempt) if attempt < attempts else None
            if delay is None:
                raise
            log.info("retrying %s in %.1fs: %s", url.split("?")[0], delay, type(exc).__name__)
            time.sleep(delay)
            continue
        if not isinstance(data, dict):
            raise ValueError("response was not a JSON object")
        # ArcGIS and MediaWiki report failures such as "Token Required" behind a 200.
        if "error" in data:
            raise ValueError(f"server returned an error: {data['error']}")
        return data
    raise ValueError("attempts must be at least 1")
