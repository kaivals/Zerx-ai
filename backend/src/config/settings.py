from pydantic_settings import BaseSettings
from pydantic import field_validator
from typing import List
import os


class Settings(BaseSettings):
    # App
    zerx_env: str = "development"
    zerx_secret_key: str  # Required — no default
    zerx_allow_registration: bool = True

    # Database
    zerx_database_url: str = "sqlite+aiosqlite:///./zerx.db"

    # CORS
    zerx_cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Provider credentials — empty string means provider is disabled
    zerx_openrouter_api_key: str = ""
    zerx_groq_api_key: str = ""
    zerx_gemini_api_key: str = ""
    zerx_cloudflare_account_id: str = ""
    zerx_cloudflare_api_token: str = ""

    # Self-hosted Ollama (e.g. http://localhost:11434) — empty disables it
    zerx_ollama_base_url: str = ""
    zerx_ollama_models: str = ""  # comma-separated allowlist; empty = every chat-capable local model
    # Workers AI chat models ZERX may route to (comma-separated); others Cloudflare lists are ignored
    zerx_workers_ai_models: str = "@cf/google/gemma-4-26b-a4b-it"
    zerx_openrouter_models: str = "google/gemma-4-26b-a4b-it:free,google/gemma-4-31b-it:free"  # allowlist; empty = every free model
    # Hard ceiling on ZERX's Workers AI use per UTC day (chat + images). The account's free plan has 10,000,
    # shared with every other project on it: the rest is left for them.
    zerx_workers_ai_neurons_per_day: int = 6000

    # Provider infrastructure
    zerx_provider_refresh_seconds: int = 300          # discovery + health check interval
    zerx_google_client_id: str = ""                   # Sign in with Google (off when empty)
    zerx_google_client_secret: str = ""
    zerx_tavily_api_key: str = ""                     # web search for live data (off when empty)
    zerx_tavily_on: int = 1                           # admin switch: 0 turns Tavily off without removing the key
    zerx_search_user_per_day: int = 10                # Tavily free plan: 1,000 searches a month in all
    zerx_search_platform_per_day: int = 30            # 30 a day ≈ 900 a month: stays inside the free plan
    zerx_own_search: bool = True                      # Owl, ZERX's own search (src/api/owl.py), when Tavily is off or used up
    zerx_owl_crawl_minutes: int = 15                  # how often Owl crawls its sources; 0 = never
    zerx_owl_keep_days: int = 14                      # crawled pages older than this are deleted
    zerx_agent_max_tool_calls: int = 3                # agent: searches/mail reads before it must answer
    zerx_public_url: str = ""                         # the app's public origin; defaults to the first CORS origin
    zerx_user_max_images_per_day: int = 3          # Cloudflare Workers AI free allowance is shared by everyone
    zerx_admin_max_images_per_day: int = 20        # admins test image creation; the platform caps still apply
    zerx_platform_max_images_per_day: int = 30     # ~40 neurons (FLUX schnell) or ~110 (FLUX.2 klein, from a picture)
    zerx_image_storage_mb: int = 150               # images live in Postgres; Neon Free has 0.5 GB in all
    zerx_image_keep_hours: int = 24                # created images are temporary: deleted after this
    zerx_task_check_seconds: int = 900  # longest the task loop sleeps; it also wakes when a task is due
    zerx_cron_secret: str = ""  # lets an external cron call POST /api/tasks/tick; empty = endpoint off
    zerx_user_connections: bool = True                # users may connect their own OpenRouter account
    zerx_encryption_key: str = ""                     # encrypts users' provider keys; defaults to one derived from ZERX_SECRET_KEY
    zerx_auto_add_free_models: bool = True            # route newly discovered, verified-free models
    # OpenRouter's free-model cap is account-wide per UTC day: 50, or 1000 once you have bought ≥10 credits.
    zerx_openrouter_free_requests_per_day: int = 50
    zerx_provider_max_concurrency: int = 8            # in-flight requests per hosted provider
    zerx_ollama_max_concurrency: int = 2              # local hardware is the bottleneck

    # Admin
    zerx_admin_email: str = "admin@example.com"

    # Per-user daily limits
    # Fair-use limits (every user gets these automatically; 0 disables a limit).
    # Counted from usage_records in the database, so restarts and extra sessions can't reset them.
    zerx_user_max_requests_per_day: int = 20
    zerx_user_max_requests_per_month: int = 400
    zerx_user_max_input_tokens_per_day: int = 60000
    zerx_user_max_output_tokens_per_day: int = 15000
    zerx_user_max_input_tokens_per_request: int = 4000    # each user's context window: older history is trimmed to fit
    zerx_user_max_output_tokens_per_request: int = 1024
    zerx_user_max_concurrent_requests: int = 2
    zerx_platform_max_requests_per_day: int = 300          # all users together, across providers

    # Cloudflare R2 Storage (optional — if not set, file uploads disabled)
    zerx_r2_account_id: str = ""
    zerx_r2_access_key_id: str = ""
    zerx_r2_secret_access_key: str = ""
    zerx_r2_bucket_name: str = "zerx-files"
    # Storage caps keep R2 inside its 10 GB free allowance (R2 bills anything above it).
    zerx_storage_max_total_bytes: int = 8 * 1024**3
    zerx_storage_max_user_bytes: int = 200 * 1024**2
    zerx_r2_endpoint: str = ""  # optional override; default derived from account id

    # Cloudflare KV (optional — if not set, falls back to in-memory cache)
    zerx_kv_namespace_id: str = ""
    zerx_kv_api_token: str = ""

    @property
    def r2_endpoint(self) -> str:
        if self.zerx_r2_endpoint:
            return self.zerx_r2_endpoint
        return f"https://{self.zerx_r2_account_id}.r2.cloudflarestorage.com" if self.zerx_r2_account_id else ""

    @property
    def r2_enabled(self) -> bool:
        return bool(self.r2_endpoint and self.zerx_r2_access_key_id and self.zerx_r2_secret_access_key)

    @property
    def kv_account_id(self) -> str:
        return self.zerx_cloudflare_account_id or self.zerx_r2_account_id

    @property
    def kv_enabled(self) -> bool:
        return bool(self.kv_account_id and self.zerx_kv_namespace_id and self.zerx_kv_api_token)

    @property
    def public_url(self) -> str:
        return (self.zerx_public_url or self.cors_origins[0]).rstrip("/")

    @property
    def cors_origins(self) -> List[str]:
        return [o.strip() for o in self.zerx_cors_origins.split(",") if o.strip()]

    @field_validator("zerx_database_url")
    @classmethod
    def normalize_database_url(cls, v: str) -> str:
        """Accept the plain postgres:// URLs Neon/Render hand out and adapt them for asyncpg."""
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        if v.startswith(("postgres://", "postgresql://")):
            v = "postgresql+asyncpg://" + v.split("://", 1)[1]
        if not v.startswith("postgresql+asyncpg://"):
            return v
        parts = urlsplit(v)
        query = dict(parse_qsl(parts.query))
        # asyncpg rejects libpq-only parameters; map sslmode onto asyncpg's ssl argument.
        sslmode = query.pop("sslmode", None)
        query.pop("channel_binding", None)
        if sslmode and "ssl" not in query:
            query["ssl"] = sslmode
        return urlunsplit(parts._replace(query=urlencode(query)))

    @property
    def is_production(self) -> bool:
        return self.zerx_env == "production"

    class Config:
        env_file = ".env"
        case_sensitive = False
        extra = "ignore"


# Instantiate and validate
try:
    settings = Settings()
except Exception as e:
    import sys
    print("\n❌ Configuration Error:", str(e))
    print("\nZERX requires a secret key in your .env file:")
    print("  ZERX_SECRET_KEY=your-long-random-secret-string")
    print("\nGenerate one with: python3 -c 'import secrets; print(secrets.token_urlsafe(64))'")
    sys.exit(1)

# Validate secret key strength
if settings.is_production and settings.zerx_database_url.startswith("sqlite"):
    import sys
    # Free hosts (Render) have an ephemeral disk: SQLite there silently loses every account on redeploy.
    print("\n❌ ZERX_ENV=production requires a PostgreSQL ZERX_DATABASE_URL (SQLite would lose data on redeploy)")
    sys.exit(1)

if len(settings.zerx_secret_key) < 32:
    import sys
    print("\n❌ ZERX_SECRET_KEY is too weak (must be at least 32 characters)")
    print("Generate a strong one: python3 -c 'import secrets; print(secrets.token_urlsafe(64))'")
    sys.exit(1)
