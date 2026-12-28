"""
In-memory quota manager.
Tracks per-provider daily usage and per-user daily usage.
Resets at midnight UTC.
"""
from __future__ import annotations
from datetime import datetime, timezone, date
from collections import defaultdict
from dataclasses import dataclass, field
import logging

logger = logging.getLogger(__name__)


@dataclass
class ProviderQuotaState:
    provider_model_id: str
    date_str: str
    requests_used: int = 0
    input_tokens_used: int = 0
    output_tokens_used: int = 0
    is_throttled: bool = False
    throttled_until: datetime | None = None

    def is_available(self) -> bool:
        if not self.is_throttled:
            return True
        now = datetime.now(timezone.utc)
        if self.throttled_until and now >= self.throttled_until:
            self.is_throttled = False
            self.throttled_until = None
            return True
        return False


@dataclass
class UserDailyUsage:
    user_id: int
    date_str: str
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class QuotaManager:
    def __init__(
        self,
        user_max_requests: int = 20,
        user_max_input_tokens: int = 100_000,
        user_max_output_tokens: int = 50_000,
    ):
        self.user_max_requests = user_max_requests
        self.user_max_input_tokens = user_max_input_tokens
        self.user_max_output_tokens = user_max_output_tokens

        # provider_model_id -> date -> state
        self._provider: dict[str, dict[str, ProviderQuotaState]] = defaultdict(dict)
        # user_id -> date -> state
        self._users: dict[int, dict[str, UserDailyUsage]] = defaultdict(dict)

    def _today(self) -> str:
        return datetime.now(timezone.utc).date().isoformat()  # provider quotas reset at 00:00 UTC

    def _get_provider_state(self, provider_model_id: str) -> ProviderQuotaState:
        today = self._today()
        if today not in self._provider[provider_model_id]:
            self._provider[provider_model_id][today] = ProviderQuotaState(
                provider_model_id=provider_model_id, date_str=today
            )
        return self._provider[provider_model_id][today]

    def _get_user_state(self, user_id: int) -> UserDailyUsage:
        today = self._today()
        if today not in self._users[user_id]:
            self._users[user_id][today] = UserDailyUsage(user_id=user_id, date_str=today)
        return self._users[user_id][today]

    def user_is_allowed(self, user_id: int) -> tuple[bool, str]:
        """Returns (allowed, reason)."""
        state = self._get_user_state(user_id)
        if state.requests >= self.user_max_requests:
            return False, f"Daily request limit reached ({self.user_max_requests}/day)"
        if state.input_tokens >= self.user_max_input_tokens:
            return False, f"Daily input token limit reached"
        return True, ""

    def model_requests_today(self, provider_model_id: str) -> int:
        return self._get_provider_state(provider_model_id).requests_used

    def provider_is_available(self, provider_model_id: str) -> bool:
        return self._get_provider_state(provider_model_id).is_available()

    def mark_throttled(self, provider_model_id: str, seconds: int = 60) -> None:
        from datetime import timedelta
        state = self._get_provider_state(provider_model_id)
        state.is_throttled = True
        state.throttled_until = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        logger.warning("Provider %s throttled for %ds", provider_model_id, seconds)

    def record_usage(
        self,
        user_id: int,
        provider_model_id: str,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        # Update user counters
        u = self._get_user_state(user_id)
        u.requests += 1
        u.input_tokens += input_tokens
        u.output_tokens += output_tokens

        # Update provider counters
        p = self._get_provider_state(provider_model_id)
        p.requests_used += 1
        p.input_tokens_used += input_tokens
        p.output_tokens_used += output_tokens

    def get_user_usage(self, user_id: int) -> dict:
        s = self._get_user_state(user_id)
        return {
            "requests": s.requests,
            "requests_limit": self.user_max_requests,
            "input_tokens": s.input_tokens,
            "input_tokens_limit": self.user_max_input_tokens,
            "output_tokens": s.output_tokens,
            "output_tokens_limit": self.user_max_output_tokens,
            "date": s.date_str,
        }

    def get_provider_summary(self) -> list[dict]:
        today = self._today()
        result = []
        for model_id, dates in self._provider.items():
            if today in dates:
                s = dates[today]
                result.append({
                    "model_id": model_id,
                    "requests_used": s.requests_used,
                    "input_tokens_used": s.input_tokens_used,
                    "output_tokens_used": s.output_tokens_used,
                    "is_throttled": s.is_throttled,
                })
        return result


# Singleton
quota_manager = QuotaManager()
