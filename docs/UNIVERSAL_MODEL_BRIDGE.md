# Universal Model Bridge

The Universal Model Bridge (UMB) is ZERX's central abstraction layer. All AI inference passes through it. Users never interact with providers directly, and provider credentials never reach the frontend.

---

## Architecture

```
User (Browser)
     │  HTTPS
     ▼
ZERX Frontend (React)
     │  POST /api/chat  (JWT)
     ▼
ZERX Backend (FastAPI)
     │
     ├── Auth Middleware   ← validates user JWT
     │
     ├── Rate Limiter      ← per-user daily quota check
     │
     ├── Context Manager   ← loads conversation history, prunes if needed
     │
     ▼
Universal Model Bridge
     │
     ├── Task Classifier   ← determines task type from user message
     │
     ├── Capability Selector ← maps task type to required capabilities
     │
     ├── Token Estimator   ← estimates input tokens for routing
     │
     ├── Model Registry    ← live list of enabled free models with metadata
     │
     ├── Quota Manager     ← per-provider, per-model remaining quota
     │
     ├── Health Checker    ← cached provider availability
     │
     ├── Intelligent Model Router ← selects best eligible model
     │
     └── Provider Adapter Layer
              │
              ├── OpenRouterAdapter
              ├── GroqAdapter
              ├── GeminiAdapter
              └── CloudflareAdapter
                       │
                       ▼
              External Provider API
                       │
                       ▼
              Response Normalizer  ← converts to UnifiedResponse
                       │
                       ▼
              Usage Tracker        ← records tokens consumed
                       │
                       ▼
ZERX Backend → Frontend → User
```

---

## Component Responsibilities

### Provider Credential Manager

- Loads API keys from environment variables or encrypted secret store at startup.
- Never writes keys to logs or response bodies.
- Exposes a `get_credential(provider_id)` method that returns a key only within the backend process.
- Keys are never serialized into API responses.

Environment variable names:
```
ZERX_GROQ_API_KEY
ZERX_OPENROUTER_API_KEY
ZERX_GEMINI_API_KEY
ZERX_CLOUDFLARE_ACCOUNT_ID
ZERX_CLOUDFLARE_API_TOKEN
```

### Provider Adapter Interface

Every provider implements the same interface:

```python
class ProviderAdapter:
    async def complete(self, request: NormalizedRequest) -> NormalizedResponse: ...
    async def stream(self, request: NormalizedRequest) -> AsyncIterator[NormalizedChunk]: ...
    async def health_check(self) -> HealthStatus: ...
    async def count_tokens(self, messages: list[Message]) -> int: ...
```

### Normalized Request / Response Format

All internal routing uses a single format. Provider adapters translate to and from their own formats.

```python
@dataclass
class NormalizedRequest:
    messages: list[Message]
    model_id: str           # internal registry ID like "openrouter::z-ai/glm-5.3:free"
    max_output_tokens: int
    temperature: float
    tools: list[Tool] | None
    stream: bool
    task_type: TaskType
    request_id: str
    user_id: str

@dataclass
class NormalizedResponse:
    content: str
    model_id: str           # which model actually responded
    provider: str
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    finish_reason: str
    tool_calls: list[ToolCall] | None
    latency_ms: int
    request_id: str
```

### Response Normalizer

Converts provider-specific response formats to `NormalizedResponse`.

- OpenRouter/Groq: OpenAI-compatible — minimal translation needed.
- Gemini: `generativelanguage.googleapis.com` format — translate `candidates[0].content.parts`.
- Cloudflare: REST format — translate `result.response`.

Always populate `input_tokens` and `output_tokens` from the provider's usage object. If a provider does not return them, estimate using `tiktoken` or the provider's tokenizer and mark as `estimated: true`.

---

## Credential Security Requirements

1. API keys are loaded from environment variables only. Never hardcoded.
2. Keys are stored in memory only during the process lifetime.
3. If a secrets manager (e.g. AWS Secrets Manager, HashiCorp Vault) is used, integrate at the credential loader level only.
4. Health check endpoints never return key values.
5. Admin API returns only key presence status (masked), never the key value.
6. All requests to external providers use HTTPS.
7. HTTP client timeout is set on every request (default: 30 seconds).

---

## Adding a New Provider

1. Create `backend/src/providers/<name>_adapter.py` implementing `ProviderAdapter`.
2. Add credential variable to `.env.example`.
3. Add provider entry to `backend/src/config/providers.yaml`.
4. Add models to `backend/src/registry/model_registry.json` with `status: "pending_verification"`.
5. Write a health check test in `backend/tests/providers/test_<name>_adapter.py`.
6. Admin enables the provider through the admin dashboard after credentials are verified.

The core router requires no changes when adding a new provider.

---

## Failure Modes and Fallback

The UMB handles these failure conditions:

| Condition | Action |
|---|---|
| HTTP 429 (rate limit) | Mark provider temporarily throttled, try next model |
| HTTP 500/502/503/504 | Mark provider unhealthy for 60 seconds, try next model |
| Connection timeout | Mark provider unhealthy for 30 seconds, try next model |
| Context length exceeded | Try next model with larger context window |
| Tool calling not supported | Try next model with tool_calling capability |
| All providers exhausted | Return honest error to user: "All free AI providers are currently at capacity. Please try again shortly." |

Fallback never silently switches to a paid model. If `free_status != RECURRING_FREE_TIER` and `free_status != LIMITED_FREE_TIER`, the model is not eligible for fallback.
