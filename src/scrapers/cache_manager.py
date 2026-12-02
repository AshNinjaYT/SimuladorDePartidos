"""Local disk cache manager supporting Parquet and JSON with TTL and stale fallback."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

import config

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CacheResult:
    """Result returned by cache lookups."""

    data: Any
    is_hit: bool
    is_stale: bool
    path: Path


class CacheManager:
    """Manages local disk cache in Parquet and JSON formats with configurable TTL."""

    def __init__(
        self,
        cache_dir: Path | str | None = None,
        ttl_hours: float = config.DEFAULT_CACHE_TTL_HOURS,
    ) -> None:
        self.cache_dir: Path = Path(cache_dir) if cache_dir is not None else config.CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds: float = ttl_hours * 3600.0

    def _resolve_path(self, key: str, fmt: str) -> Path:
        safe_key = "".join(c if c.isalnum() or c in ("-", "_", ".") else "_" for c in key)
        ext = "parquet" if fmt == "parquet" else "json"
        if not safe_key.endswith(f".{ext}"):
            safe_key = f"{safe_key}.{ext}"
        return self.cache_dir / safe_key

    def is_fresh(self, path: Path, ttl_hours: float | None = None) -> bool:
        """Return True if path exists and its mtime is within TTL."""
        if not path.exists():
            return False
        ttl_sec = self.ttl_seconds if ttl_hours is None else ttl_hours * 3600.0
        if ttl_sec <= 0:
            return False
        age = time.time() - path.stat().st_mtime
        return age <= ttl_sec

    def load_dataframe(
        self,
        key: str,
        ttl_hours: float | None = None,
        allow_stale: bool = False,
    ) -> CacheResult:
        """Load a DataFrame from Parquet cache."""
        path = self._resolve_path(key, "parquet")
        if not path.exists():
            return CacheResult(data=None, is_hit=False, is_stale=False, path=path)

        fresh = self.is_fresh(path, ttl_hours=ttl_hours)
        if not fresh and not allow_stale:
            return CacheResult(data=None, is_hit=False, is_stale=True, path=path)

        try:
            df = pd.read_parquet(path)
            return CacheResult(data=df, is_hit=True, is_stale=not fresh, path=path)
        except Exception as exc:
            logger.warning("Failed to read parquet cache %s: %s", path, exc)
            return CacheResult(data=None, is_hit=False, is_stale=False, path=path)

    def save_dataframe(self, key: str, df: pd.DataFrame) -> Path:
        """Save a DataFrame to Parquet cache."""
        path = self._resolve_path(key, "parquet")
        df.to_parquet(path, index=False)
        return path

    def load_json(
        self,
        key: str,
        ttl_hours: float | None = None,
        allow_stale: bool = False,
    ) -> CacheResult:
        """Load JSON data from cache."""
        path = self._resolve_path(key, "json")
        if not path.exists():
            return CacheResult(data=None, is_hit=False, is_stale=False, path=path)

        fresh = self.is_fresh(path, ttl_hours=ttl_hours)
        if not fresh and not allow_stale:
            return CacheResult(data=None, is_hit=False, is_stale=True, path=path)

        try:
            with path.open("r", encoding="utf-8") as fh:
                payload = json.load(fh)
            return CacheResult(data=payload, is_hit=True, is_stale=not fresh, path=path)
        except Exception as exc:
            logger.warning("Failed to read json cache %s: %s", path, exc)
            return CacheResult(data=None, is_hit=False, is_stale=False, path=path)

    def save_json(self, key: str, data: Any) -> Path:
        """Save JSON-serializable data to cache."""
        path = self._resolve_path(key, "json")
        with path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        return path

    def invalidate(self, key: str, fmt: str = "parquet") -> bool:
        """Delete a cached file if it exists."""
        path = self._resolve_path(key, fmt)
        if path.exists():
            path.unlink()
            return True
        return False
