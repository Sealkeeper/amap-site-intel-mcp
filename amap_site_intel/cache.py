"""SHA-256 idempotent TTL cache for Amap API responses and spatial computations."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, Optional


class IdempotentCache:
    """Deterministic SHA-256 keyed TTL cache with optional JSON persistence."""

    def __init__(
        self,
        ttl_seconds: float = 300.0,
        max_entries: int = 512,
        cache_dir: Optional[str] = None,
    ) -> None:
        self.ttl_seconds = max(1.0, float(ttl_seconds))
        self.max_entries = max(16, int(max_entries))
        self._store: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._cache_dir = Path(cache_dir) if cache_dir else None
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def build_key(namespace: str, payload: Dict[str, Any]) -> str:
        """Build a canonical SHA-256 hex digest from namespace and request parameters."""
        canonical = json.dumps(
            {"ns": namespace, "params": payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get(self, key: str, now: Optional[float] = None) -> Optional[Any]:
        """Return cached value if present and unexpired, else None."""
        ts = time.time() if now is None else now
        record = self._store.get(key)
        if record is not None:
            if ts <= record["expires_at"]:
                self._store.move_to_end(key)
                self._hits += 1
                return record["value"]
            del self._store[key]

        if self._cache_dir is not None:
            disk_path = self._cache_dir / f"{key}.json"
            if disk_path.is_file():
                try:
                    data = json.loads(disk_path.read_text(encoding="utf-8"))
                    if ts <= float(data.get("expires_at", 0.0)):
                        self._put_memory(key, data["value"], float(data["expires_at"]))
                        self._hits += 1
                        return data["value"]
                    disk_path.unlink(missing_ok=True)
                except (OSError, ValueError, KeyError):
                    pass

        self._misses += 1
        return None

    def set(self, key: str, value: Any, ttl_seconds: Optional[float] = None, now: Optional[float] = None) -> None:
        """Store a JSON-serializable value under its SHA-256 key."""
        ts = time.time() if now is None else now
        ttl = self.ttl_seconds if ttl_seconds is None else max(1.0, float(ttl_seconds))
        expires_at = ts + ttl
        self._put_memory(key, value, expires_at)

        if self._cache_dir is not None:
            disk_path = self._cache_dir / f"{key}.json"
            tmp_path = self._cache_dir / f"{key}.{os.getpid()}.tmp"
            try:
                tmp_path.write_text(
                    json.dumps({"expires_at": expires_at, "value": value}, ensure_ascii=False),
                    encoding="utf-8",
                )
                tmp_path.replace(disk_path)
            except OSError:
                tmp_path.unlink(missing_ok=True)

    def _put_memory(self, key: str, value: Any, expires_at: float) -> None:
        self._store[key] = {"expires_at": expires_at, "value": value}
        self._store.move_to_end(key)
        while len(self._store) > self.max_entries:
            self._store.popitem(last=False)

    def stats(self) -> Dict[str, int]:
        return {
            "hits": self._hits,
            "misses": self._misses,
            "entries": len(self._store),
        }

    def clear(self) -> None:
        self._store.clear()
        self._hits = 0
        self._misses = 0
