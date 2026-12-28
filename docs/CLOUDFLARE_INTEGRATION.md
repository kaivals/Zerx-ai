# Cloudflare Integration Plan

**Goal:** Add Cloudflare services to ZERX without rewriting existing architecture.

---

## Current Architecture (Preserved)

```
PostgreSQL Database (primary)
  ├─ Users, auth, conversations
  ├─ API tokens (hashed)
  ├─ Usage records
  └─ Model registry

FastAPI Backend
  ├─ Universal Model Bridge
  ├─ Provider adapters
  ├─ Quota manager
  └─ Task classifier

React Frontend (Vite)
```

---

## Cloudflare Integration Layers

### Layer 1: DNS + CDN + Security (Priority: HIGH)

**Service:** Cloudflare DNS + Proxy  
**Purpose:** Domain management, CDN, DDoS protection, SSL/TLS  
**Free Tier:** ✅ Unlimited bandwidth  
**Setup:**
1. Add domain to Cloudflare
2. Update nameservers
3. Enable "Proxied" (orange cloud) for frontend/API
4. Auto HTTPS redirect
5. Enable WAF (free rules)

**No code changes required.**

---

### Layer 2: R2 Object Storage (Priority: HIGH)

> **Status (2026-12-28): implemented.** Router registered, startup connectivity check, ownership checks on
> every endpoint (including conversation ownership on upload), chat attachments, and frontend upload UI.
> Covered by `backend/tests/test_files.py`. Not yet run against a real R2 bucket. Not done: PDF/DOCX text
> extraction and vision for images.

**Service:** Cloudflare R2  
**Purpose:** User uploads, attachments, exports  
**Free Tier:** 10 GB storage, 1M Class A ops/month, 10M Class B ops/month  
**Monthly Cost (estimated):** $0–5 for < 100 users

**Implementation:**
- New module: `backend/src/storage/r2_storage.py`
- S3-compatible API (boto3)
- Signed URLs for uploads/downloads
- File validation before storage
- User-scoped folders: `r2://zerx-files/{user_id}/...`

**Database changes:** Add `attachments` table (file metadata only, not content):
```sql
CREATE TABLE attachments (
  id SERIAL PRIMARY KEY,
  user_id INT NOT NULL,
  conversation_id INT,
  filename VARCHAR(255),
  content_type VARCHAR(100),
  size_bytes BIGINT,
  r2_key VARCHAR(500),  -- R2 object path
  created_at TIMESTAMP,
  FOREIGN KEY (user_id) REFERENCES users(id)
);
```

---

### Layer 3: Workers AI (Already Integrated)

**Service:** Cloudflare Workers AI  
**Status:** Already have adapter in `src/providers/`  
**Free Tier:** 10,000 Neurons/day  
**Action:** Already working. Credentials already in `.env`.

---

### Layer 4: KV for Caching (Priority: MEDIUM)

> **Status (2026-12-28): implemented** in `backend/src/cache/kv.py`, using the REST API (`PUT/GET/DELETE
> .../values/{key}`, `expiration_ttl` ≥ 60). It caches the model catalog and provider status, invalidated on every
> registry change. It is tested against a mocked Cloudflare API and **not yet against a real namespace**.

**Service:** Cloudflare KV  
**Purpose:** Cache provider health, model availability, transient config  
**Free Tier:** 100K reads/day, 1K writes/day  
**Use cases:**
- Cache OpenRouter model list (refresh every 6h)
- Provider health status (60s TTL)
- Rate limit counters (complement Redis/in-memory)

**NOT for:**
- User data
- Quota accounting (needs strong consistency)
- Permanent records

**Implementation:** Optional Redis replacement for read-heavy caching only.

---

### Layer 5: Cloudflare Access (Optional, Priority: LOW)

**Service:** Cloudflare Access (Zero Trust)  
**Purpose:** Secure admin dashboard, internal tools  
**Free Tier:** 50 users  
**Use:** Protect `/admin/*` endpoints with Cloudflare identity

---

### Layer 6: Workers for API Gateway (Optional, Priority: LOW)

**Service:** Cloudflare Workers  
**Purpose:** Edge request routing, pre-auth checks, geo-routing  
**Free Tier:** 100K requests/day  

**Evaluation needed:**
- FastAPI backend is already async and efficient
- Workers add latency for database queries (no direct DB access)
- Best use: static file serving, edge caching, regional routing
- **Decision:** Keep FastAPI as main API. Use Workers only for static/CDN if needed.

---

## Implementation Order

### Phase 1: DNS + CDN + Security (Week 1)
1. Create Cloudflare account
2. Add domain
3. Configure DNS records
4. Enable SSL/TLS (Full Strict mode)
5. Configure WAF rules
6. Set up rate limiting (10 req/s per IP for auth endpoints)

**Risk:** None. Cloudflare sits in front. Can disable proxy instantly.

### Phase 2: R2 Storage (Week 1-2)
1. Create R2 bucket: `zerx-files`
2. Install `aioboto3` in backend
3. Add `ZERX_R2_*` env vars
4. Create `src/storage/r2_storage.py`
5. Add `/api/files/upload` and `/api/files/download/{id}` endpoints
6. Add `attachments` table migration
7. Update chat API to handle file uploads
8. Test uploads, signed URLs, access control

**Risk:** Low. New feature, doesn't touch existing functionality.

### Phase 3: KV Caching (Week 2-3)
1. Create KV namespace: `zerx-cache`
2. Install `cloudflare` Python SDK
3. Create `src/cache/kv_cache.py`
4. Add optional KV caching to model registry refresh
5. Add KV caching to provider health checks
6. Keep fallback to in-memory when KV unavailable

**Risk:** Very low. Optional layer. App works without it.

### Phase 4: Secrets Management (Week 3)
1. Store provider keys in Cloudflare Secrets (or use current env vars)
2. Evaluate if secrets manager adds value vs current `.env` + secure deployment
3. Keep `.env` for local dev regardless

**Risk:** Low if done carefully. Must not break existing credential loading.

---

## Cost Estimates

| Service | Free Tier | Estimated Monthly Cost (100 users) |
|---|---|---|
| DNS + CDN | Unlimited bandwidth | $0 |
| WAF | Basic rules | $0 |
| R2 Storage | 10 GB, 1M Class A, 10M Class B | $0–$3 |
| Workers AI | 10K Neurons/day | $0 (supplementary only) |
| KV | 100K reads, 1K writes/day | $0 |
| **Total** | | **$0–$3/month** |

For 1,000+ users:
- R2: ~$5–15/month
- KV: may need paid plan (~$5/month)
- **Total: $10–20/month**

---

## Required Cloudflare Credentials

Add to `.env`:
```bash
# Cloudflare R2 (S3-compatible)
ZERX_R2_ACCOUNT_ID=your-account-id
ZERX_R2_ACCESS_KEY_ID=your-access-key
ZERX_R2_SECRET_ACCESS_KEY=your-secret
ZERX_R2_BUCKET_NAME=zerx-files
ZERX_R2_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com

# Cloudflare KV (optional)
ZERX_KV_NAMESPACE_ID=your-namespace-id
ZERX_KV_API_TOKEN=your-api-token

# Cloudflare API (for KV, secrets)
ZERX_CLOUDFLARE_API_TOKEN=your-api-token
ZERX_CLOUDFLARE_ACCOUNT_ID=your-account-id
```

---

## Testing Strategy

1. **Phase 1 (DNS):** Point test subdomain → verify CDN headers, SSL, WAF
2. **Phase 2 (R2):** Upload test file → verify storage → download via signed URL → delete
3. **Phase 3 (KV):** Write test key → read → verify TTL → verify fallback when KV unavailable
4. **Phase 4:** Full integration test with real user flow

---

## Rollback Plan

| Component | Rollback Action |
|---|---|
| DNS/CDN | Disable Cloudflare proxy (gray cloud) → direct to origin |
| R2 | Disable file upload API → use local temp storage |
| KV | Remove KV calls → app falls back to in-memory/PostgreSQL |
| Workers AI | Already part of model pool → disable in registry |

**All integrations are additive. Removing them does not break core functionality.**
