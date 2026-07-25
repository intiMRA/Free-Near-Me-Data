"""Enable ``python -m free_near_by_fetcher``."""

from __future__ import annotations

from .cli import run

if __name__ == "__main__":
    raise SystemExit(run())
