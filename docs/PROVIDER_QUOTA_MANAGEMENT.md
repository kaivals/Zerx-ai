# Provider Quota Management

ZERX manages quotas at three levels: global, provider, and per-user. The quota system prevents any single user from exhausting the shared free pool.

---

## Quota Levels

### 1. Provider-Level Quota

Each provider has a daily free allocation. ZERX tracks remaining capacity.

| Provider | Free Allocation | Reset |
|---|---|---|
| OpenRouter (:free) | 50 req/day (or 1000/day with $10 credits) | Daily |
| Groq (Developer plan) | 100 req/day per model (very limited) | Daily |
| Cloudflare Workers AI | 10,000 Neurons/day | 00:00 UTC daily |
| Gemini API (free tier) | Unknown — verify after account creation | Unknown |

### 2. User-Level Quota

ZERX enforces per-user limits to prevent one user exhausting provider quotas.

Default limits (configurable by admin):
```yaml
user_daily_limits:
  requests_per_day: 20
  input_tokens_per_day: 100000
  output_tokens_per_day: 50000
```

These defaults are intentionally conservative for a shared free pool.

### 3. Global Concurrency Limit

Maximum simultaneous LLM requests across all users:
```yaml
global_limits:
  max_concurrent_requests: 10
  max_requests_per_minute: 50
```

---

## Quota State Management

Quota state is stored in Redis for distributed deployments, or in-memory for single-instance:

```python
# Key pattern: quota:{provider}:{model_id}:{date}
# Example: quota:groq:openai/gpt-oss-120b:2025-01-28

class ProviderQuotaState:
    provider: str
    model_id: str
    date: str               # YYYY-MM-DD
    requests_used: int
    tokens_used: int
    last_known_remaining: int | None  # from provider response headers
    is_exhausted: bool
    exhausted_at: datetime | None
    reset_at: datetime | None
```

### Updating Quota from Response Headers

Groq returns quota headers on every response:
```
x-ratelimit-remaining-requests   → remaining requests today (RPD)
x-ratelimit-remaining-tokens     → remaining tokens this minute (TPM)
x-ratelimit-reset-requests       → time until RPD resets
x-ratelimit-reset-tokens         → time until TPM resets
```

The quota manager reads these headers and updates state after every Groq response.

For other providers, track quota by counting usage locally against the known daily limit.

---

## Fair Use Enforcement

```python
class QuotaEnforcer:

    async def check_user_allowed(self, user_id: str) -> bool:
        """Returns False if user has hit their daily limit."""
        usage = await get_user_daily_usage(user_id, today())
        limits = await get_user_limits(user_id)
        return (
            usage.requests < limits.requests_per_day
            and usage.input_tokens < limits.input_tokens_per_day
        )

    async def check_provider_has_capacity(
        self, model_id: str, estimated_tokens: int
    ) -> bool:
        """Returns False if provider quota is exhausted or throttled."""
        state = await get_quota_state(model_id, today())
        if state.is_exhausted:
            return False
        if state.last_known_remaining is not None:
            return state.last_known_remaining > estimated_tokens
        return True  # assume available if unknown

    async def record_usage(self, usage: UsageRecord) -> None:
        """Update all quota counters after a completed request."""
        await increment_user_usage(usage.user_id, usage)
        await increment_provider_usage(usage.model_id, usage)
```

---

## Admin Controls

The admin dashboard exposes:

- Current provider quota state (remaining requests, tokens, reset time)
- Per-user usage over the last 24 hours / 7 days
- Global request rate (requests per minute)
- Ability to set per-user daily limits
- Ability to set global daily caps
- Ability to disable a provider or model immediately

Admin cannot unlock paid model access through quota settings.
