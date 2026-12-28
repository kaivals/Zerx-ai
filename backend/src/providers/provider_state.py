"""
Per-provider runtime state: health (circuit breaker), concurrency slots and
daily request budget. In-memory and per process.

ponytail: per-process state; with several workers each one keeps its own
counters — move budget + health to Redis/Postgres (Phase 8) before scaling out.
"""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone

from src.config.settings import settings

FAILURES_TO_OPEN = 3       # consecutive failures before the provider is skipped
OPEN_SECONDS = 60          # how long a failing provider is skipped
AUTH_OPEN_SECONDS = 600    # bad credentials won't fix themselves quickly
SLOT_WAIT_SECONDS = 2.0    # wait this long for a free slot, then fall back to another provider


class NoCapacity(Exception):
    pass


def _utc_day() -> str:
    return datetime.now(timezone.utc).date().isoformat()  # OpenRouter's free cap resets at UTC midnight


@dataclass
class ProviderState:
    name: str
    max_concurrency: int
    daily_budget: int | None = None
    consecutive_failures: int = 0
    open_until: float = 0.0
    last_error: str | None = None
    last_success_at: float | None = None
    last_checked_at: float | None = None
    in_flight: int = 0
    day: str = field(default_factory=_utc_day)
    requests_today: int = 0
    _sem: asyncio.Semaphore | None = None

    def _roll_day(self) -> None:
        today = _utc_day()
        if today != self.day:
            self.day, self.requests_today = today, 0

    @property
    def healthy(self) -> bool:
        return time.monotonic() >= self.open_until

    def budget_left(self) -> int | None:
        self._roll_day()
        return None if self.daily_budget is None else max(0, self.daily_budget - self.requests_today)

    def available(self) -> bool:
        left = self.budget_left()
        return self.healthy and (left is None or left > 0)

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.open_until = 0.0
        self.last_error = None
        self.last_success_at = time.monotonic()

    def record_failure(self, error: str, auth: bool = False) -> None:
        self.consecutive_failures += 1
        self.last_error = error[:300]
        if auth:
            self.open_until = time.monotonic() + AUTH_OPEN_SECONDS
        elif self.consecutive_failures >= FAILURES_TO_OPEN:
            self.open_until = time.monotonic() + OPEN_SECONDS

    @asynccontextmanager
    async def slot(self):
        """Hold a concurrency slot and count one request against the daily budget."""
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.max_concurrency)
        try:
            await asyncio.wait_for(self._sem.acquire(), SLOT_WAIT_SECONDS)
        except asyncio.TimeoutError:
            raise NoCapacity(f"{self.name}: all {self.max_concurrency} slots busy")
        self._roll_day()
        self.requests_today += 1  # failed attempts count too (they do at OpenRouter)
        self.in_flight += 1
        try:
            yield
        finally:
            self.in_flight -= 1
            self._sem.release()

    def snapshot(self) -> dict:
        now = time.monotonic()
        ago = lambda t: None if t is None else round(now - t, 1)  # noqa: E731
        return {
            "healthy": self.healthy,
            "retry_in_seconds": max(0, round(self.open_until - now)) if not self.healthy else 0,
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
            "seconds_since_success": ago(self.last_success_at),
            "seconds_since_check": ago(self.last_checked_at),
            "in_flight": self.in_flight,
            "max_concurrency": self.max_concurrency,
            "requests_today": self.requests_today,
            "daily_budget": self.daily_budget,
            "budget_left": self.budget_left(),
        }


_states: dict[str, ProviderState] = {}


def state(provider: str) -> ProviderState:
    if provider not in _states:
        _states[provider] = ProviderState(
            name=provider,
            max_concurrency=(settings.zerx_ollama_max_concurrency if provider == "ollama"
                             else settings.zerx_provider_max_concurrency),
            daily_budget=settings.zerx_openrouter_free_requests_per_day if provider == "openrouter" else None,
        )
    return _states[provider]


def all_states() -> dict[str, ProviderState]:
    return _states


def reset() -> None:
    """For tests."""
    _states.clear()
