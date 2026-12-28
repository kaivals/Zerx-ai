"""
Read cache for derived, non-authoritative data (model catalog, provider status).

Cloudflare KV when configured, otherwise an in-process TTL dict. Never used for
routing decisions, quotas or anything transactional — Postgres and live provider
state stay authoritative. Every failure degrades to "cache miss".
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx

from src.config.settings import settings

logger = logging.getLogger(__name__)

KV_MIN_TTL = 60            # Cloudflare's minimum expiration_ttl
KV_BACKOFF_SECONDS = 60    # after a KV error, skip KV this long instead of slowing every request


class MemoryBackend:
    def __init__(self):
        self._data: dict[str, tuple[float, str]] = {}

    async def get(self, key: str) -> str | None:
        hit = self._data.get(key)
        if not hit or hit[0] <= time.monotonic():
            self._data.pop(key, None)
            return None
        return hit[1]

    async def set(self, key: str, value: str, ttl: int) -> None:
        self._data[key] = (time.monotonic() + ttl, value)

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)


class KVBackend:
    def __init__(self, account_id: str, namespace_id: str, api_token: str, client: httpx.AsyncClient | None = None):
        self._base = (f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
                      f"/storage/kv/namespaces/{namespace_id}/values/")
        self._client = client or httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_token}"}, timeout=httpx.Timeout(3.0)
        )

    def _url(self, key: str) -> str:
        return self._base + quote(key, safe="")

    async def get(self, key: str) -> str | None:
        r = await self._client.get(self._url(key))
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.text

    async def set(self, key: str, value: str, ttl: int) -> None:
        r = await self._client.put(
            self._url(key), params={"expiration_ttl": max(KV_MIN_TTL, ttl)},
            content=value.encode(), headers={"Content-Type": "application/octet-stream"},
        )
        r.raise_for_status()

    async def delete(self, key: str) -> None:
        r = await self._client.delete(self._url(key))
        if r.status_code != 404:
            r.raise_for_status()


class Cache:
    def __init__(self, kv: KVBackend | None, prefix: str):
        self._kv, self._mem, self._prefix = kv, MemoryBackend(), prefix
        self._kv_down_until = 0.0

    @property
    def backend(self) -> str:
        return "cloudflare-kv" if self._kv else "memory"

    def _backend(self):
        if self._kv and time.monotonic() >= self._kv_down_until:
            return self._kv
        return self._mem

    async def _call(self, op: str, key: str, *args) -> Any:
        b = self._backend()
        try:
            return await getattr(b, op)(self._prefix + key, *args)
        except Exception as e:
            if b is self._kv:
                logger.warning("KV %s %s failed (%s) — using memory cache for %ds", op, key, e, KV_BACKOFF_SECONDS)
                self._kv_down_until = time.monotonic() + KV_BACKOFF_SECONDS
                return await getattr(self._mem, op)(self._prefix + key, *args)
            raise

    async def get_json(self, key: str) -> Any | None:
        raw = await self._call("get", key)
        try:
            return None if raw is None else json.loads(raw)
        except json.JSONDecodeError:
            return None

    async def set_json(self, key: str, value: Any, ttl: int) -> None:
        await self._call("set", key, json.dumps(value, default=str), ttl)

    async def delete(self, key: str) -> None:
        # Clear both: a write may have landed in memory while KV was backed off.
        await self._mem.delete(self._prefix + key)
        if self._kv:
            await self._call("delete", key)

    async def get_or_build(self, key: str, ttl: int, build: Callable[[], Awaitable[Any]]) -> Any:
        hit = await self.get_json(key)
        if hit is not None:
            return hit
        value = await build()
        await self.set_json(key, value, ttl)
        return value


def _make() -> Cache:
    kv = None
    if settings.kv_enabled:
        kv = KVBackend(settings.kv_account_id, settings.zerx_kv_namespace_id, settings.zerx_kv_api_token)
    return Cache(kv, prefix=f"zerx:{settings.zerx_env}:")  # dev and prod may share a namespace


cache = _make()
