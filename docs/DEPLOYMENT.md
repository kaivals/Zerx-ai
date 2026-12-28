# Deploying ZERX for $0/month

This guide covers free hosting on Cloudflare Pages, Render, Neon and (optionally) Cloudflare R2.

```
 Phone / browser ──HTTPS──▶ Cloudflare Pages  (https://<project>.pages.dev)
                             ├─ static app + PWA shell (free, unlimited)
                             └─ /api/*  → Pages Function proxy ──HTTPS──▶ Render Free (FastAPI)
                                                                            ├─ Neon Free (Postgres)
                                                                            └─ R2 (optional, files)
```

**Why the proxy.** If the browser talked to `onrender.com` directly, the login cookie would be a third-party
cookie. Safari blocks those, and so do increasingly many Chrome setups, so iPhone users would be logged out
on every reload. Routing `/api` through the Pages origin keeps the cookie first-party
(`Secure; HttpOnly; SameSite=Strict`) and removes the need for CORS. Chat streams straight through the proxy:
Workers have no duration limit while the client stays connected, and time spent waiting on the backend is not
counted as CPU time.

---

## 1. What it costs, and how each free tier fails

Hosting costs **$0** as long as you **never add a payment method** to Render or Neon. With no card on file, each
service **suspends** at its limit instead of billing you.

| Service | Free allowance (checked Dec 2026) | What happens at the limit | Card needed? |
|---|---|---|---|
| **Cloudflare Pages** (static) | Unlimited static requests and bandwidth | n/a | No |
| **Pages Functions** (the `/api` proxy) | 100,000 requests/day, shared with Workers Free; resets 00:00 UTC | `/api` returns Error 1027 until reset; the app shell still loads | No |
| **Render Free web service** | 512 MB RAM / 0.1 CPU; 750 instance-hours per workspace per month | Free services are suspended for the rest of the month. Bandwidth over the included amount is billed, or the service is suspended if you have no card | Do **not** add one |
| **Neon Free** | 100 CU-hours/month per project; 0.5–1 GB storage (check the console); 5 GB egress; scales to zero after 5 min idle | Compute suspended until next month; never billed on Free | No |
| **Cloudflare R2** (optional) | 10 GB-month storage, 1M Class A + 10M Class B ops/month, free egress | **Billed above the allowance.** There is no hard cap. ZERX's storage caps (below) keep usage under it | Needs an R2 subscription |

**Render sleeps.** After 15 minutes without inbound traffic the backend spins down, and waking it takes about a
minute. The app shows "Waking up the server…" and retries for up to 90 seconds. **The first request after an idle
period is not instant.** Do not set up keep-alive pingers: an always-awake backend also keeps Neon awake and burns
its CU-hours.

**Neon compute budget.** At a fixed 0.25 CU, 100 CU-hours buys about 400 awake hours a month. The backend
touches the database every discovery cycle, set to 15 minutes in `render.yaml`, which lets Neon sleep between
cycles. Set Neon's autoscaling **max to 0.25 CU** (step 3).

**R2 without surprise bills.** Uploads are refused at **200 MB per user** (`ZERX_STORAGE_MAX_USER_BYTES`) and at
**8 GB total** (`ZERX_STORAGE_MAX_TOTAL_BYTES`), below the 10 GB free allowance. Class B operations (downloads)
are not capped by the app. A determined abuser could exceed 10M/month, so set the Cloudflare billing alert
(step 6). If you want a guaranteed $0, skip R2: the app runs fine, and uploads just say storage isn't configured.

**AI usage is separate from hosting.** Free hosting does not mean free inference. ZERX only routes to models
whose live price is zero, and it enforces each provider's quota (for example OpenRouter: 50 free requests/day
without credits). When every free quota is spent, chat returns "no model available" until the quotas reset.
Ollama is **not** used in production: a 512 MB instance cannot run local models. Leave `ZERX_OLLAMA_*` unset
on Render.

Sources: [Render free](https://render.com/docs/free), [Render blueprint spec](https://render.com/docs/blueprint-spec),
[Render Python version](https://render.com/docs/python-version), [Neon free plan FAQ](https://neon.com/faqs/free-plan-limits-and-quotas),
[Neon plans](https://neon.com/docs/introduction/plans), [Pages Functions pricing](https://developers.cloudflare.com/pages/functions/pricing/),
[Workers limits](https://developers.cloudflare.com/workers/platform/limits/), [R2 pricing](https://developers.cloudflare.com/r2/pricing/).

---

## 2. Push the code to GitHub

Render and Pages deploy from a GitHub repository. Check that nothing secret is tracked: `.gitignore` already
excludes `.env*`, `*.db`, `backups/` and `*.dump`.

```bash
git init && git add . && git status   # review the list before committing
git commit -m "ZERX"
git branch -M main
git remote add origin https://github.com/<you>/zerx.git
git push -u origin main
```

## 3. Neon (database)

1. Sign up at neon.com, on the Free plan with no card.
2. Create a project:
   - Region: **AWS Asia Pacific (Singapore)**, next to Render's Singapore region.
   - Postgres version: the default.
3. In **Branches → main → Compute → Edit**, set autoscaling **min 0.25 / max 0.25 CU**. Leave scale-to-zero on.
4. In **Connect**, turn **off** "Connection pooling" and copy the direct connection string. It looks like
   `postgresql://…@ep-…ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require`.
   ZERX converts this format automatically.
   - The `-pooler` host also works, because ZERX disables asyncpg's statement cache for it. A single small
     instance doesn't need it.

**What happens to the database on first deploy.** On startup the backend runs `alembic upgrade head`, which
applies these migrations to the empty database:

| Migration | Changes |
|---|---|
| `0001` | Creates `users`, `refresh_tokens`, `conversations`, `messages`, `usage_records` |
| `0002` | Creates `attachments` and `api_tokens` |
| `0003` | Creates `models`, the registry, seeded once from `registry_data.json` |
| `0004` | Creates `provider_connections` (users' own AI keys, encrypted) |
| `0005` | Adds `users.google_sub` (Sign in with Google) |
| `0006` | Adds `provider_connections.model_id` (the model a user picked for their key) |
| `0007` | Creates `user_memories` |
| `0008` | Creates `scheduled_tasks` |

Nothing is dropped or rewritten. On later deploys only new migrations run. Each migration runs in a transaction
on Postgres, so a failed one rolls back.

## 4. Render (backend)

1. Sign up at render.com. **Do not add a payment method.**
2. **New → Blueprint**, then pick the repo. Render reads `render.yaml`, which creates `zerx-backend`:
   - Plan: `free`. Region: `singapore`.
   - Python `3.12.16`, the version the test suite was run on.
   - `ZERX_SECRET_KEY` is generated by Render.
3. When prompted, fill in:
   - `ZERX_DATABASE_URL`: the Neon string from step 3.
   - `ZERX_CORS_ORIGINS`: `https://<project>.pages.dev`. Not strictly needed behind the proxy, but correct.
   - Provider keys you have (`ZERX_OPENROUTER_API_KEY`, `ZERX_GROQ_API_KEY`, `ZERX_GEMINI_API_KEY`). Leave
     unused ones empty.
   - R2 variables only if you do step 7; otherwise leave them empty.
4. Wait for the deploy to finish, then check `https://zerx-backend.onrender.com/api/health` (your service name
   may differ). It should return `{"status":"ok",…}`.
5. Optional: the first account registered becomes admin, so register yourself right after deploying.

## 5. Cloudflare Pages (frontend + proxy)

1. In the Cloudflare dashboard, go to **Workers & Pages → Create → Pages → Connect to Git** and pick the repo.
2. Build settings:
   - Framework preset: None
   - **Root directory: `frontend`**
   - Build command: `npm run build`
   - Output directory: `dist`
3. **Environment variables** (Production *and* Preview):
   - `BACKEND_ORIGIN = https://zerx-backend.onrender.com` (your Render URL, without a trailing slash)
4. Deploy. Pages picks up `frontend/functions/api/[[path]].js` automatically as the `/api/*` proxy.
5. In **Settings → Functions**, if offered, set the daily-limit behaviour to **fail closed**, so an exhausted
   quota returns an error rather than bypassing the proxy.

## 5b. Optional: image creation (Cloudflare Workers AI)

1. Cloudflare dashboard → copy your **Account ID** (right side of the account home, or Workers & Pages → Overview).
2. **My Profile → API Tokens → Create Token → "Workers AI" template** → limit it to your account → Create.
3. Render → `zerx-backend` → Environment: set `ZERX_CLOUDFLARE_ACCOUNT_ID` and `ZERX_CLOUDFLARE_API_TOKEN`.
   Images are stored in R2, so step 7 is needed too.

The Workers Free plan allows 10,000 neurons a day (reset 00:00 UTC); past that, requests fail instead of
billing. ZERX caps images at `ZERX_USER_MAX_IMAGES_PER_DAY` (5) per user and
`ZERX_PLATFORM_MAX_IMAGES_PER_DAY` (100) in total, about 60 neurons each.

## 5c. Optional: wake the server for scheduled tasks

A free Render instance sleeps after 15 minutes without requests, and sleeping instances run no tasks. Point a
free external cron at `POST https://<backend>/api/tasks/tick` with header `X-Cron-Secret: <ZERX_CRON_SECRET>`
(Render generates it; copy it from the Environment tab) every 15–30 minutes. Tasks then run up to that late.
More often keeps Neon's compute awake longer and spends its 100 CU-hours/month faster.

## 6. Billing safety nets

- **Cloudflare:** go to Notifications → Add → **Usage Based Billing** and alert at R2 thresholds well below
  the allowance (for example 5 GB stored and 5M Class B operations). The Workers Free plan has no billing.
- **Render and Neon:** keep **no payment method** on the account. That is the hard cap.

## 7. Optional: Cloudflare R2 (file uploads)

1. Go to **R2 → Purchase R2 / Subscribe**. Cloudflare requires an R2 subscription even for free usage.
   Anything above the free allowance is billed monthly.
2. Create bucket `zerx-files`, location Automatic, storage class **Standard** (the free tier covers only
   Standard). No public access and no CORS rules are needed: uploads go through the backend, and downloads use
   1-hour presigned links.
3. Go to **R2 → Manage API tokens → Create**, with permission **Object Read & Write** scoped to that bucket only.
4. On Render, set `ZERX_R2_ACCOUNT_ID`, `ZERX_R2_ACCESS_KEY_ID` and `ZERX_R2_SECRET_ACCESS_KEY`
   (`ZERX_R2_BUCKET_NAME` defaults to `zerx-files`). Redeploy. `/api/health` should then show
   `"file_storage": true`, and the startup log should say the R2 connection is OK.

## 7b. Optional: Sign in with Google

Free, no billing account needed. Asks only for name and email; it gives ZERX no access to the user's
Google data or AI quota.

1. Open https://console.cloud.google.com → create a project (e.g. "ZERX").
2. **APIs & Services → OAuth consent screen** (Google Auth Platform): app name "ZERX", your support
   email, audience **External**. Scopes: only `openid`, `email`, `profile` (no verification needed for these).
   Publish the app ("In production"), or while testing add your testers' emails under **Test users**.
3. **Clients → Create client → Web application.**
   - Authorized JavaScript origins: `https://<your-project>.pages.dev` (and `http://localhost:5173` for local testing)
   - Authorized redirect URIs: `https://<your-project>.pages.dev/api/auth/google/callback`
     (and `http://localhost:5173/api/auth/google/callback` for local testing)
4. Copy the client ID and secret into Render → Environment:
   `ZERX_GOOGLE_CLIENT_ID`, `ZERX_GOOGLE_CLIENT_SECRET`. The redirect URI is built from `ZERX_PUBLIC_URL`
   (default: the first `ZERX_CORS_ORIGINS` entry), so it must match step 3 exactly.
5. Redeploy. "Continue with Google" appears on the sign-in and sign-up pages.

If someone already has a password account with the same email, signing in with Google joins that account.
Because ZERX never verified the email of password sign-ups, that password, its sessions and its API tokens are
then retired; the owner signs in with Google from then on.

## 8. Verify the live deployment

1. Open `https://<project>.pages.dev` and register. You should land in the chat.
2. Reload: you should stay logged in (refresh cookie).
3. Send a message: the reply should stream in, and the model name should be stored.
4. Open the conversation from the sidebar after a reload: the history should be there.
5. Log out, then log back in.
6. If R2 is set up: attach a file, then open it from the conversation's file strip.
7. Leave the app for over 15 minutes, then reopen it. You should see "Waking up the server…" for up to about a
   minute, then the app.
8. On a phone, install it (below) and launch it from the home screen. It should open full-screen.

## 9. Installing the app on a phone

**Android (Chrome, Edge, Samsung Internet):** open the site. Then either tap **Install** on the "Install ZERX"
banner, or use the browser menu ⋮ → **Install app** / **Add to Home screen**. ZERX then opens full-screen from
its icon.

**iPhone / iPad (Safari):** open the site in **Safari**. Other browsers on iOS 16.3 and earlier can't install it.
Tap the **Share** button (square with an up arrow), then **Add to Home Screen** → **Add**. The in-app banner
shows the same steps.

The installed app caches only the public app shell: HTML, scripts, styles and icons. Conversations, login
responses and tokens are never cached. Offline, the app opens and says it's offline.

## 10. Backups

Neon Free keeps a short point-in-time restore window. For an export you control:

```bash
DATABASE_URL='<neon connection string>' PG_MAJOR=17 scripts/backup_db.sh
```

This needs a local `pg_dump` of the same or newer major version as Neon, or Docker. Store the `.dump` file
privately: it contains emails and password hashes. To restore, use an **empty** database:
`pg_restore --no-owner --dbname "$TARGET_URL" backups/<file>.dump`.

## 11. Environment variables

**Render (backend):**

| Variable | Required | Notes |
|---|---|---|
| `ZERX_ENV` | yes | `production`. Turns on Secure cookies and hides `/docs`. Refuses SQLite |
| `ZERX_SECRET_KEY` | yes | Generated by Render; at least 32 characters |
| `ZERX_DATABASE_URL` | yes | Neon connection string |
| `ZERX_CORS_ORIGINS` | recommended | `https://<project>.pages.dev` |
| `ZERX_ALLOW_REGISTRATION` | no | `true` (default) |
| `ZERX_PROVIDER_REFRESH_SECONDS` | no | `900` in production |
| `ZERX_OPENROUTER_API_KEY`, `ZERX_GROQ_API_KEY`, `ZERX_GEMINI_API_KEY` | no | Backend only; never put them in the frontend |
| `ZERX_R2_ACCOUNT_ID`, `ZERX_R2_ACCESS_KEY_ID`, `ZERX_R2_SECRET_ACCESS_KEY`, `ZERX_R2_BUCKET_NAME` | no | File uploads |
| `ZERX_STORAGE_MAX_USER_BYTES`, `ZERX_STORAGE_MAX_TOTAL_BYTES` | no | Defaults: 200 MB and 8 GB |
| `ZERX_USER_MAX_REQUESTS_PER_DAY` / `_PER_MONTH` | no | Fair use per user. Defaults: 30 / 500. See `.env.example` for all limits |
| `ZERX_PLATFORM_MAX_REQUESTS_PER_DAY` | no | All users together. Default 1000 |
| `ZERX_USER_CONNECTIONS`, `ZERX_ENCRYPTION_KEY` | no | Users may connect their own OpenRouter account (default on). Encryption key defaults to one derived from `ZERX_SECRET_KEY` |
| `ZERX_GOOGLE_CLIENT_ID`, `ZERX_GOOGLE_CLIENT_SECRET` | no | Sign in with Google (section 7b). Off when empty |
| `ZERX_PUBLIC_URL` | no | The app's public address, for the Google redirect. Defaults to the first CORS origin |
| `ZERX_KV_NAMESPACE_ID`, `ZERX_KV_API_TOKEN` | no | Optional catalog cache; uses an in-memory cache otherwise |

**Cloudflare Pages (frontend):**

| Variable | Required | Notes |
|---|---|---|
| `BACKEND_ORIGIN` | yes | Render URL. Read only by the server-side proxy, never shipped to browsers |

## 12. Known limitations

- **Cold starts:** about a minute after 15 idle minutes. That is inherent to Render Free.
- **In-process limits:** the login throttle and API-token rate limits live in memory. They reset when Render
  restarts the instance, and they would not be shared across instances. That's fine on one free instance.
- **No uptime guarantee:** Render may restart free services at any time, and all four providers can change their
  free tiers. Re-check the limits above before relying on them.
