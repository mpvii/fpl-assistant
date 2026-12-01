"""A small cached HTTP layer.

The FPL API is public and unauthenticated, but it is someone else's free
service, so we play nice: one shared connection, a descriptive User-Agent,
a disk cache with per-endpoint TTLs, and a stale-cache fallback when the
upstream is having a bad day. A failed lookup should degrade to older data,
never to a stack trace in the middle of a team-selection conversation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from .config import load_settings

# Keep the transport libraries quiet; on stdio, chatter must not compete with logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class FetchError(RuntimeError):
    """Raised when a resource cannot be fetched and no cache exists."""


class HttpClient:
    def __init__(self) -> None:
        self.settings = load_settings()
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            async with self._lock:
                if self._client is None:
                    self._client = httpx.AsyncClient(
                        headers={
                            "User-Agent": self.settings.user_agent,
                            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
                        },
                        timeout=httpx.Timeout(25.0),
                        follow_redirects=True,
                    )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
        return self.settings.cache_dir / f"{digest}.json"

    def _read_cache(self, url: str, ttl: int | None) -> str | None:
        path = self._cache_path(url)
        try:
            payload = json.loads(path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if ttl is not None and time.time() - payload.get("fetched", 0) > ttl:
            return None
        text = payload.get("text")
        return text if isinstance(text, str) else None

    def _write_cache(self, url: str, text: str) -> None:
        path = self._cache_path(url)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"url": url, "fetched": time.time(), "text": text}),
                encoding="utf-8",
            )
        except OSError:
            pass  # a cache we cannot write is not fatal

    async def get_text(self, url: str, *, ttl: int | None = None, force: bool = False) -> str:
        ttl = self.settings.cache_ttl if ttl is None else ttl
        if not force:
            cached = self._read_cache(url, ttl)
            if cached is not None:
                return cached

        client = await self._get_client()
        try:
            response = await client.get(url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            stale = self._read_cache(url, None)  # ignore TTL, prefer any data over none
            if stale is not None:
                return stale
            raise FetchError(f"GET {url} failed: {exc}") from exc

        text = response.text
        self._write_cache(url, text)
        return text

    async def get_json(self, url: str, *, ttl: int | None = None, force: bool = False) -> Any:
        text = await self.get_text(url, ttl=ttl, force=force)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise FetchError(f"Invalid JSON from {url}: {exc}") from exc
