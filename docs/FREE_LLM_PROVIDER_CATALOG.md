# Free LLM Provider Catalog

**Last verified:** 2025-01-28  
**Policy:** Only providers with a verifiable, recurring free inference tier are listed here as ENABLED. Everything else is marked PENDING_VERIFICATION, DISABLED, or PAID_ONLY.

---

## Summary Table

| Provider | Integration Method | Free Access | Multi-User Allowed | Status |
|---|---|---|---|---|
| Groq | REST API (OpenAI-compat) | Yes — Developer free plan | Terms under review | PENDING_MULTI_USER_REVIEW |
| OpenRouter | REST API (OpenAI-compat) | Yes — :free model variants (50 req/day free, 1000/day with $10 credits) | Yes — single API key shared by backend | PENDING_KEY_SETUP |
| Cloudflare Workers AI | REST API | Yes — 10,000 Neurons/day free | Yes | PENDING_KEY_SETUP |
| Google AI Studio / Gemini API | REST API | Yes — gemini-helium free tier confirmed | Terms: data used to improve products on free tier | PENDING_TERMS_REVIEW |
| DeepSeek | REST API | Requires account credits | Unknown | RESEARCH |
| NVIDIA NIM | REST API | Limited credits at sign-up only | Unknown | NOT_RECURRING_FREE |
| Hugging Face Inference | REST API | Rate-limited free tier exists | Unknown | RESEARCH |
| Z.AI (GLM) | Via OpenRouter :free | Yes — z-ai/glm-5.3:free on OpenRouter | Via OpenRouter | INCLUDED_VIA_OPENROUTER |

---

## A. Groq

**Documentation:** https://console.groq.com/docs/models  
**Rate limit page:** https://console.groq.com/docs/rate-limits

### Free Tier Access

Groq offers a "Developer plan" with per-model free-tier rate limits. Models NOT on the Enterprise tier are accessible with a standard free developer API key.

**Critical finding:** The free-tier rate limits for text models on the Developer plan are very low:

| Model ID | RPM | RPD | TPM | TPD |
|---|---|---|---|---|
| `openai/gpt-oss-120b` | 10 | 100 | 8,000 | 200,000 |
| `openai/gpt-oss-20b` | 10 | 100 | 8,000 | 200,000 |
| `openai/gpt-oss-safeguard-20b` | 3 | 100 | 2,000 | 200,000 |
| `qwen/qwen3.8-27b` | 10 | 100 | 8,000 | 200,000 |

**Pricing (Developer plan — these are NOT free):**
- `openai/gpt-oss-120b`: $0.33/M input, $0.71/M output
- `openai/gpt-oss-20b`: $0.17/M input, $0.36/M output
- `qwen/qwen3.8-27b`: $0.80/M input, $4.00/M output

> **IMPORTANT FINDING:** Groq's Developer plan is a **paid plan** with rate limits, not a genuinely free plan. The rate limits table on the docs page lists Developer plan limits, but actual pricing shows these models cost per token. Free access on Groq requires using the **free tier**, which is an even lower limit tier. The displayed rate limits (10 RPM, 100 RPD) are small enough that a multi-user shared backend would exhaust them extremely quickly. At 100 requests/day across all users, Groq is **unsuitable as the primary provider** for a public multi-user application without paying for usage.

> **ACTION REQUIRED:** Administrator must:
> 1. Create a Groq account.
> 2. Check the actual limits page at https://console.groq.com/settings/limits after login.
> 3. Verify whether a genuinely free tier exists beyond the Developer plan.
> 4. Review Groq's Terms of Service regarding building multi-user applications on a free/developer key.

**Models confirmed available:**
- `openai/gpt-oss-120b` — 131,072 context, 65,536 max output, tool calling supported
- `openai/gpt-oss-20b` — 131,072 context, 65,536 max output, tool calling supported
- `openai/gpt-oss-safeguard-20b` — 131,072 context, 65,536 max output (safety/moderation use)
- `qwen/qwen3.8-27b` — 131,072 context, 16,384 max output, tool calling supported

**Deprecated / unavailable models mentioned in original spec:**
- Enterprise-only models (`llama-3.1-8b-instant`, `llama-3.3-70b-versatile`, `meta-models/muse-spark-open`, `minimaxai/minimax-m2.7`) — these are marked "Enterprise" and not accessible on a free or developer plan.

**Web search / built-in browser tool:**  
Groq documents built-in browser search at https://console.groq.com/docs/tool-use/built-in-tools/browser-search. This must be verified against the specific models that support it. Do not assume all models support it.

**Status:** PENDING_MULTI_USER_TERMS_REVIEW — do not enable in production until terms are confirmed

---

## B. OpenRouter

**Documentation:** https://openrouter.ai/docs  
**Models API:** https://openrouter.ai/api/v1/models

### Free Tier Access

OpenRouter provides `:free` variant models at $0.00 per token. These are real, recurring free models hosted by OpenRouter at no cost to the caller.

**Rate limits on free models:**
- Without any purchased credits: **50 requests per day** across all free models combined
- With at least $10 in purchased credits on the account: **1,000 requests per day** across all free models combined

> **IMPORTANT FOR MULTI-USER USE:** The 50 req/day limit is a single account limit shared across the entire ZERX backend. For a public application, $10 in credits should be purchased to unlock 1,000 req/day. This is a one-time minimal cost, not recurring billing. Verify this interpretation with OpenRouter support before launch.

### Confirmed Free Models (from live API — `max_price=0`)

As of 2025-01-28, the following text generation free models were confirmed from the live API response:

| Model ID | Context | Max Output | Modalities | Tool Calling | Notes |
|---|---|---|---|---|---|
| `z-ai/glm-5.3:free` | 1,048,576 | 943,718 | text | Yes | Open weight, reasoning model |
| `~z-ai/glm-latest:free` | 1,048,576 | 943,718 | text | Yes | Alias to latest Z.ai GLM |
| `google/gemma-4-31b-it:free` | 262,144 | 32,768 | text+image+video | Yes | Open weight, multimodal |
| `google/gemma-4-26b-a4b-it:free` | 262,144 | 32,768 | text+image+video | Yes | Open weight, MoE |
| `nvidia/nemotron-3.5-super-vl:free` | 1,000,000 | 131,072 | text+image+video | Yes | Open weight, multimodal |
| `nvidia/nemotron-3.5-lightning:free` | 1,000,000 | 65,536 | text | Yes | Open weight, agentic |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 1,000,000 | 65,536 | text | Yes | Open weight, reasoning |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 256,000 | 65,536 | text+image+audio+video | Yes | Open weight, multimodal |
| `particle-ai/particle-1:free` | 1,048,576 | 943,718 | text+image | Yes | Coding-focused |
| `liquid/lfm-3-1.7b:free` | 262,144 | 8,192 | text | Yes | Compact, tool calling |
| `prime-intellect/intellect-4:free` | 1,048,576 | 131,072 | text | Yes | Reasoning, MoE |
| `recursive/flint-v1.1:free` | 262,144 | 235,929 | text | Yes | Coding agent |
| `~recursive/flint-latest:free` | 262,144 | 235,929 | text | Yes | Alias to latest Flint |
| `perplexity/pplx-decider-v1.3:free` | 262,144 | — | text+image → decisions | No | Decision/classification only |
| `scaledown/toolcall:free` | 1,000,000 | 900,000 | text | Tool-only | Tool call constrained decoding |

> **Note:** The `:free` model list changes frequently as OpenRouter adds and removes models. ZERX must call `GET /api/v1/models` and filter for `pricing.prompt == "0" && pricing.completion == "0"` on startup and periodically to maintain a live registry.

> **Data policy:** OpenRouter does not log prompts/completions by default. Free model data may be retained by the underlying model provider per their own policy. This must be communicated to ZERX users.

**Status:** PENDING_KEY_SETUP — high-value provider, enable first

---

## C. Cloudflare Workers AI

**Documentation:** https://developers.cloudflare.com/workers-ai/  
**Pricing:** https://developers.cloudflare.com/workers-ai/platform/pricing/

### Free Tier Access

Cloudflare provides **10,000 Neurons per day** at no charge under both the Free and Paid Workers plans. This is a genuine recurring free allocation.

**What 10,000 Neurons buys for LLM inference (approximate):**

Using Cloudflare's published neuron rates:
- `@cf/zai-org/glm-4.7-flash`: 5,500 neurons/M input tokens, 36,400 neurons/M output. At 10K neurons: ~1.8M input tokens or ~275K output tokens per day.
- `@cf/google/gemma-4-26b-a4b-it`: 9,091 neurons/M input, 27,273 neurons/M output. At 10K neurons: ~1.1M input or ~366K output per day.
- `@cf/meta/llama-3.2-1b-instruct`: 2,457 neurons/M input, 18,252 neurons/M output. At 10K: ~4M input or ~548K output per day.

**10,000 Neurons is very limited for a multi-user application.** A single complex conversation could consume 500–2,000+ neurons. This is estimated to support roughly 5–50 average user requests per day depending on model and prompt size.

### Models Confirmed Available on Free Tier (10,000 Neurons/day)

The following models are accessible within the 10,000 Neuron daily free allocation (no paid billing method required):

| CF Model ID | Type | Context | Notes |
|---|---|---|---|
| `@cf/zai-org/glm-4.7-flash` | Text generation | Unknown | Low neuron cost |
| `@cf/google/gemma-4-26b-a4b-it` | Text generation | Unknown | MoE, multimodal |
| `@cf/meta/llama-3.2-1b-instruct` | Text generation | Unknown | Very cheap, low quality |
| `@cf/meta/llama-3.2-3b-instruct` | Text generation | Unknown | Low cost |
| `@cf/meta/llama-3.1-8b-instruct-fp8-fast` | Text generation | Unknown | Fast |
| `@cf/meta/llama-3.2-11b-vision-instruct` | Text+image | Unknown | Vision capable |
| `@cf/qwen/qwen3-30b-a3b-fp8` | Text generation | Unknown | Low neuron cost |
| `@cf/ibm-granite/granite-4.0-h-micro` | Text generation | Unknown | Very cheap |

**Models that REQUIRE paid billing on Cloudflare (explicitly documented):**
- `@cf/moonshotai/kimi-k2.6`
- `@cf/moonshotai/kimi-k2.7-code`
- `@cf/zai-org/glm-5.2`
- `@cf/zai-org/glm-5.3`
- `@cf/zai-org/glm-5.3-flash`
- `@cf/deepseek-ai/deepseek-v4-flash-0731`
- `@cf/deepseek-ai/deepseek-v4.1-flash-1017`
- `@cf/deepseek-ai/deepseek-v4.1-flash-1214`
- `@cf/deepseek-ai/deepseek-v4-pro-0813`
- `@cf/thinkingmachines/inkling-2-small`

> **IMPORTANT:** Models listed in the original spec (`@cf/nvidia/nemotron-3-120b-a12b`) are on the pricing page and consume neurons. At 45,455 neurons/M input tokens, the entire 10K daily free allocation is consumed by just ~220K input tokens — roughly 1–2 average requests. Nemotron-3-120B is **not suitable** as a free multi-user model on Cloudflare.

**Status:** PENDING_KEY_SETUP — limited free tier, use as supplementary pool only

---

## D. Google AI Studio / Gemini API

**Documentation:** https://aistudio.google.com/docs/models

### Free Tier Access — CONFIRMED

The Gemini API offers a genuine free tier. Verified as of 2025-01-28:

**`gemini-helium`** — Free tier confirmed:
- Input: Free of charge
- Output (including thinking tokens): Free of charge
- Context caching: Free of charge
- Context window: 1,048,576 tokens
- Max output: 65,536 tokens (default), up to 1,048,576 (unified window)
- Capabilities: Function calling, structured outputs, thinking (5 levels), code execution, URL context, file search, computer use, grounding with Google Search (not available on free tier), multimodal (text, image, video, audio, documents)

> **CRITICAL TERMS NOTE:** On the free tier, data IS used to improve Google products. This must be disclosed to users. If this is unacceptable, only the paid tier applies, and Gemini cannot be used in the free pool.

> **MULTI-USER POLICY:** The free tier is per API key. Building a backend service where many users share one API key and hit the free tier is likely restricted. The free tier is explicitly for development/testing. Verify Google's terms at https://ai.google.dev/gemini-api/terms before enabling for multi-user production use.

**Other free Gemini models to investigate:**
- `gemini-3.5-flash-lite` — previous-generation, free tier likely available
- `gemini-3.6-flash` — verify free tier status
- `gemini-4-hydrogen` — verify free tier status

**Status:** PENDING_TERMS_REVIEW — data policy and multi-user terms must be verified

---

## E. Other Providers

### DeepSeek

**Website:** https://platform.deepseek.com  
DeepSeek provides API access but requires account credits. The model weights are open-weight, but hosted inference is not free. DeepSeek V3 and R1 are available via OpenRouter `:free` variants (see OpenRouter section).  
**Status:** NOT_DIRECTLY_FREE — available via OpenRouter

### NVIDIA NIM

**Website:** https://build.nvidia.com  
NVIDIA NIM offers sign-up credits (typically 1,000 free API credits at registration). These are one-time trial credits, not a recurring free tier.  
**Status:** NOT_RECURRING_FREE — excluded per policy

### Hugging Face Inference API

**Website:** https://huggingface.co/inference-api  
HuggingFace provides a free serverless inference tier with rate limits. Available for many open-weight models. Rate limits are restrictive. Multi-user shared key usage may be restricted by their terms.  
**Status:** RESEARCH — needs terms verification and rate limit investigation

### Z.AI

Z.AI models (`glm-5.3`, etc.) are available as `:free` variants on OpenRouter. Direct Z.AI API access would require a separate account.  
**Status:** INCLUDED_VIA_OPENROUTER — no direct integration needed initially

### Mistral

Mistral's free-mode (La Plateforme) is restricted to development use and prohibits building multi-user products on the free tier. Per the original spec requirement, Mistral free mode is excluded.  
**Status:** DISABLED — terms prohibit multi-user application use on free tier

---

## Provider Priority for Phase 2

| Priority | Provider | Reason |
|---|---|---|
| 1 | OpenRouter (:free models) | Largest pool, OpenAI-compatible, recurring free, clean terms |
| 2 | Groq | Speed, familiar models — but rate limits and terms need admin review |
| 3 | Gemini API (gemini-helium) | High capability — data policy terms must be disclosed to users |
| 4 | Cloudflare Workers AI | Very limited free neurons — supplementary only |
