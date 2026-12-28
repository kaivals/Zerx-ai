# ZERX — Unified AI Assistant

One AI assistant powered by a pool of legitimately free AI models. Users register, log in, and chat. No API keys required from users.

---


> **Deploying:** see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for a $0/month setup (Cloudflare Pages + Render + Neon, optional R2) and phone installation.

## Quick Start

### 1. Configure the backend

```bash
cd backend

# Generate a secure secret key
python3 -c "import secrets; print('ZERX_SECRET_KEY=' + secrets.token_urlsafe(64))" > .env

# Add your provider API keys (at least one required)
# Edit .env and add:
# ZERX_OPENROUTER_API_KEY=sk-or-your-key-here
```

**Without a valid secret key, the backend will refuse to start.**

### 2. Start the backend

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### 3. Enable models in the registry

Nothing to do for OpenRouter and Ollama. On startup and every 5 minutes, ZERX checks each provider's live model
list:

- **OpenRouter:** a model in `src/registry/registry_data.json` is enabled once the provider's live pricing shows it
  is free. A model that has turned paid is removed from routing, and one that has disappeared is marked unavailable.
  New `:free` models with zero live pricing are added automatically. Set `ZERX_AUTO_ADD_FREE_MODELS=false` to turn
  this off.
- **Groq and Gemini:** their APIs publish no pricing, so their models stay as you set them in the seed file.

### 4. Start the frontend

```bash
cd frontend
npm install
npm run dev
# Opens at http://localhost:5173
```

### 5. Register your account

Visit http://localhost:5173/register. The first registered user is automatically made admin.

---

## Provider Setup

### OpenRouter (Recommended First)

1. Create account at https://openrouter.ai
2. Get API key at https://openrouter.ai/settings/keys
3. Add to `.env`: `ZERX_OPENROUTER_API_KEY=sk-or-...`

The `:free` models cost nothing per token. The cap is account-wide: 20 requests/minute, and 50 requests per UTC day,
or 1,000 once the account has bought at least 10 credits. Failed requests count too. ZERX enforces the daily cap
itself (`ZERX_OPENROUTER_FREE_REQUESTS_PER_DAY`, default 50), so it won't burn requests that will only be rejected.

### Ollama (self-hosted, free)

1. Install Ollama and pull a chat model, e.g. `ollama pull gemma4:e2b`.
2. Add to `.env`: `ZERX_OLLAMA_BASE_URL=http://localhost:11434`
3. Recommended: `ZERX_OLLAMA_MODELS=gemma4:e2b` to choose which local models serve users. Without it, every local
   chat model is used, including small task-specific ones.

Context window, tool calling, vision and reasoning are read from Ollama's `/api/show`. Concurrency defaults to 2
(`ZERX_OLLAMA_MAX_CONCURRENCY`).

### Groq

**Before enabling:** Read Groq's Terms of Service and verify that building a shared multi-user application on the developer plan is permitted. The models listed on Groq are priced per token on the Developer plan — verify any free tier separately.

### Gemini API

**Before enabling:** The free tier uses your data to improve Google products. Disclose this to your users. Verify that multi-user shared API key usage is permitted under Google's terms.

---

### Model registry (Postgres)

The registry lives in the `models` table. `src/registry/registry_data.json` only **seeds** models the table doesn't
have yet, so editing the JSON never overwrites changes made in the database. Each discovery cycle:

1. Reloads the table, picking up admin edits made on any server.
2. Applies the live discovery results.
3. Writes the results back.

Admin-owned fields (`status`, `free_status`, `routing_weight`, `priority`, `admin_notes`) are edited with
`PATCH /api/admin/models/{id}` and survive restarts. Discovery never re-enables a model an admin disabled. It does
mark a model `PAID_ONLY` whenever its live price becomes non-zero, so a paid model is never routed.

`GET /api/models` returns the routable catalog and provider status. It is served through the cache (Cloudflare KV
when `ZERX_KV_*` is set, otherwise in-process) and is invalidated after every discovery cycle and admin edit. KV
never drives routing; if KV errors, the app falls back to the in-process cache for 60 seconds.

### Shared AI access and fair use

Users only sign up. The platform owner's provider keys, set as server environment variables, serve everyone, and
users never see or enter a provider key. Each request is checked against the user's limits (daily, monthly, tokens,
concurrent replies) and a platform-wide daily cap, all counted from `usage_records` in the database. A full limit
returns HTTP 429 with a message saying when it resets; full platform capacity returns 503. Every request is logged
with model, provider, tokens, latency, fallback and error. Admins see all of it on the `/admin` page.

### How routing works

1. **Classify the request.** Vision and tool calling are hard requirements. Coding and reasoning only raise the
   rank of models that have them.
2. **Filter candidates.** A model must be active, verified free, and still offered by its provider. It must also
   fit the context, be under its daily quota, and belong to a healthy provider with budget left.
3. **Try in order.** Up to 4 provider calls per request. A 429 throttles that model for `Retry-After` seconds.
   Three consecutive failures take the provider out for 60s; bad credentials take it out for 10 minutes. A busy
   provider (all concurrency slots in use) is skipped. Streaming falls back too: the router waits for the first
   chunk before committing to a model.
4. **Clamp output.** Output length is capped at the model's maximum.

Admin endpoints:

- `GET /api/admin/providers/status`: health, in-flight requests, budget left, and routable model count per provider.
- `POST /api/admin/providers/refresh`: re-check now instead of waiting for the next cycle.

## File Uploads (Cloudflare R2)

Optional. Without these vars the app runs normally and uploads return 503.

1. Cloudflare dashboard → R2 → create a bucket (e.g. `zerx-files`).
2. R2 → **Manage R2 API Tokens** → create a token with *Object Read & Write* on that bucket.
3. Add to `backend/.env`:
   ```
   ZERX_R2_ACCOUNT_ID=<account id>
   ZERX_R2_ACCESS_KEY_ID=<token access key id>
   ZERX_R2_SECRET_ACCESS_KEY=<token secret>
   ZERX_R2_BUCKET_NAME=zerx-files
   ```
4. Restart the backend. The log shows `R2 storage connected` or why it couldn't connect.

Files are stored at `{user_id}/{uuid}_{name}` in R2. Metadata lives in the `attachments` table. Text files
(txt, md, csv, json, py) attached to a chat are passed to the model as data. PDF, DOCX and image content is
not read by the model yet.

API: `POST /api/files/upload`, `GET /api/files/list`, `GET /api/files/download/{id}`,
`GET /api/files/{id}/url` (1h presigned link), `DELETE /api/files/{id}`, and `attachment_ids` on chat send/stream.

## API Tokens (programmatic access)

Each user gets a `Default` token at registration. Manage tokens from the key icon in the sidebar, or
`/settings/tokens`. A token's value is shown once, when it is created or regenerated; only its SHA-256 hash is
stored.

```bash
curl -X POST http://localhost:8000/api/chat/send \
  -H "Authorization: Bearer zerx_live_..." -H "Content-Type: application/json" \
  -d '{"message": "Hello"}'
```

- **Scopes:** `chat` (`/api/chat/*`), `files` (`/api/files/*`), `usage` (`/api/usage/*`). Any valid token can
  call `/api/auth/me`.
- **Session-only routes:** admin, token management (`/api/tokens`) and logout require a signed-in session. API
  tokens get 403 there, so a leaked token can't mint new ones.
- **Expiry:** 1–365 days (default 90).
- **Rate limit:** per-token requests per minute (default 60, returns 429 with `Retry-After`). Currently counted
  per process.
- **Revoke / regenerate:** both take effect immediately.

## Database Migrations

The schema is managed by Alembic (`backend/migrations/`). The backend runs `upgrade head` on startup. A
database created before migrations existed is stamped at the `0001` baseline first, so existing data is kept.
For a manual run:

```bash
cd backend && venv/bin/alembic upgrade head
```

After changing `src/models/db.py`, add a migration (`venv/bin/alembic revision --autogenerate -m "..."`) and
review it. `test_migrations_match_models` fails if you forget.

## Tests

```bash
cd backend
venv/bin/pip install -r requirements.txt pytest pytest-asyncio "moto[server]"
venv/bin/python -m pytest
```

The tests run the real S3 client against a local moto S3 server and use a temporary SQLite DB. They need no
Cloudflare account.

## Architecture

```
User → ZERX Frontend (React)
     → ZERX Backend (FastAPI)
     → Universal Model Bridge
     → Intelligent Model Router
     → Provider Adapters (OpenRouter / Groq / Gemini / Cloudflare)
     → Free LLM
     → Response → User
```

Provider API keys are stored server-side only. They never reach the browser.

---

## Admin Dashboard

Log in with the admin account and visit `/api/admin/providers` and `/api/admin/models` to check provider status and manage the model registry.

A full admin UI is planned for Phase 5.
