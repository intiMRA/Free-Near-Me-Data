"""Rules for which source photo URLs an app can actually load."""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit, urlunsplit

# Hosts that no longer resolve, mapped to where the same paths are served now.
_MOVED_HOSTS = {"gismap.ccc.govt.nz": "gis.ccc.govt.nz"}

# Christchurch only serves these paths when the file extension is present.
_EXTENSION_REQUIRED_HOSTS = {"gis.ccc.govt.nz"}
_IMAGE_EXTENSION = re.compile(r"\.(?:jpe?g|png|webp|gif)$", re.IGNORECASE)

_PLACEHOLDER = re.compile(r"no-photo|no-image|placeholder", re.IGNORECASE)


def usable_image_url(url: str) -> str | None:
    """Repaired https URL for a real photo, or None for placeholders and dead links."""
    if _PLACEHOLDER.search(url):
        return None
    try:
        parts = urlsplit(url)
        _ = parts.port  # parsed lazily; raises when malformed
    except ValueError:
        return None
    host = _MOVED_HOSTS.get(parts.netloc, parts.netloc)
    if host in _EXTENSION_REQUIRED_HOSTS and not _IMAGE_EXTENSION.search(parts.path):
        return None
    # iOS App Transport Security blocks plain http.
    return urlunsplit(("https", host, quote(parts.path, safe="/%~:@"), parts.query, ""))
