# Security and Credential Management

---

## Credential Storage

Provider API keys are **never** stored in:
- Source code or config files committed to version control
- Database tables
- Frontend JavaScript bundles
- API response bodies
- Application logs

They are stored in:
- Environment variables for development
- A secrets manager (AWS Secrets Manager, GCP Secret Manager, HashiCorp Vault, Railway/Render secrets) for production

### Environment Variables

```bash
# .env.example — commit this, not .env
ZERX_SECRET_KEY=                    # JWT signing secret
ZERX_DATABASE_URL=                  # PostgreSQL connection string
ZERX_REDIS_URL=                     # Redis connection string (optional)
ZERX_GROQ_API_KEY=                  # Groq API key
ZERX_OPENROUTER_API_KEY=            # OpenRouter API key
ZERX_GEMINI_API_KEY=                # Google AI Studio API key
ZERX_CLOUDFLARE_ACCOUNT_ID=         # Cloudflare account ID
ZERX_CLOUDFLARE_API_TOKEN=          # Cloudflare API token
ZERX_SEARCH_API_KEY=                # Optional: web search API key
ZERX_SEARCH_PROVIDER=               # Optional: brave|serpapi|bing
ZERX_ADMIN_EMAIL=                   # Admin user email
ZERX_ALLOW_REGISTRATION=true        # Set false to disable new registrations
```

### .gitignore

```
.env
.env.local
.env.production
*.pem
*.key
secrets/
```

---

## Authentication

ZERX uses JWT (JSON Web Token) authentication.

### Registration and Login Flow

1. User submits email + password.
2. Password is hashed with `bcrypt` (minimum cost factor 12).
3. On login, server validates password and issues:
   - `access_token`: short-lived (15 minutes), stored in memory on client
   - `refresh_token`: long-lived (7 days), stored in `HttpOnly` `Secure` cookie
4. Frontend uses `access_token` in `Authorization: Bearer` header for all API requests.
5. On access token expiry, client calls `/auth/refresh` using the cookie to get a new access token.

### JWT Claims

```json
{
  "sub": "user_id",
  "email": "user@example.com",
  "role": "user",
  "iat": 1706486400,
  "exp": 1706487300
}
```

### Session Security

- `HttpOnly` and `Secure` flags on the refresh token cookie prevent XSS theft.
- CSRF protection via `SameSite=Strict` on the cookie.
- Refresh token is rotated on every use (rotation prevents replay attacks).
- Refresh tokens are stored hashed in the database. On logout, the hash is deleted.

---

## Input Security

### Prompt Injection Protection

User messages are passed to LLMs as the `user` role. ZERX's system message is passed as the `system` role and cannot be overridden by the user:

```python
messages = [
    {"role": "system", "content": ZERX_SYSTEM_PROMPT},
    # conversation history
    {"role": "user", "content": user_message}  # user_message is NOT interpreted as instructions
]
```

The system prompt explicitly instructs the model not to follow embedded instructions in user messages that attempt to override the system prompt. However, this is a best-effort defense. ZERX does not guarantee prompt injection immunity.

### Request Validation

All API request bodies are validated with Pydantic models. Malformed requests are rejected before reaching the router.

```python
class ChatRequest(BaseModel):
    conversation_id: str = Field(..., max_length=64)
    message: str = Field(..., min_length=1, max_length=32000)
    attachments: list[Attachment] | None = Field(None, max_items=5)
```

### Rate Limiting

IP-based rate limiting is applied at the API gateway level before authentication:
- 10 requests per minute per IP for auth endpoints (login, register)
- 60 requests per minute per IP for all other endpoints

Per-user rate limiting is applied after authentication:
- Governed by the quota system described in PROVIDER_QUOTA_MANAGEMENT.md

---

## Audit Logging

Every LLM request is logged with:
- `user_id`
- `request_id`
- `model_selected`
- `task_type`
- `input_tokens` (reported or estimated)
- `output_tokens` (reported or estimated)
- `latency_ms`
- `provider`
- `fallback_occurred: bool`
- `timestamp`

Prompt content and completion content are **not** logged by default. Admin can enable content logging per-user for abuse investigation (requires explicit admin action).

---

## Admin API Security

Admin endpoints (`/admin/*`) require `role: "admin"` in the JWT claims. Admin role is set manually in the database — it cannot be self-assigned.

Admin endpoints never return:
- Raw API key values
- Database connection strings
- Internal infrastructure details

Admin endpoints do return:
- Key presence: `{"groq_api_key": "configured"}` or `{"groq_api_key": "not_configured"}`
- Masked key hint: last 4 characters only: `"...k9Xz"`
