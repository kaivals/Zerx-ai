# Model Registry

ZERX maintains a central model registry. Each model entry contains all known facts. Unknown values remain `null` and are populated as they are verified.

The registry lives in `backend/src/registry/model_registry.json` and is loaded at startup. The discovery service updates it periodically from live provider APIs.

---

## Free Status Classifications

| Classification | Meaning |
|---|---|
| `PERMANENT_FREE` | Provider has committed to permanent free access with no stated expiry |
| `RECURRING_FREE_TIER` | Verifiable recurring free tier with published rate limits |
| `LIMITED_FREE_TIER` | Free tier exists but capacity is very limited (e.g. 10K Neurons/day) |
| `FREE_TRIAL` | One-time credits at sign-up. Not recurring. Excluded from production pool |
| `OPEN_WEIGHT_SELF_HOSTED` | Weights are free to download; hosted inference is not free |
| `PAID_ONLY` | No free tier. Admin may add paid credentials separately |
| `DISABLED` | Explicitly excluded (terms violation, bad data policy, etc.) |
| `UNKNOWN` | Not yet verified |

---

## Model Capability Tags

| Tag | Meaning |
|---|---|
| `general` | General conversation and Q&A |
| `reasoning` | Complex multi-step reasoning, math |
| `coding` | Code generation and debugging |
| `tool_calling` | Structured function/tool call output |
| `web_search` | Native web search or search grounding |
| `vision` | Image input understanding |
| `multimodal` | Audio, video, or document input |
| `summarization` | Long-form summarization |
| `moderation` | Content safety classification |
| `structured_output` | Reliable JSON schema output |
| `long_context` | Context window ≥ 128K tokens |

---

## Initial Registry (Phase 1 — All Unverified Until Credentials Added)

```json
{
  "schema_version": "1.0",
  "last_updated": null,
  "models": [

    {
      "id": "openrouter::z-ai/glm-5.3:free",
      "provider": "openrouter",
      "model_id": "z-ai/glm-5.3:free",
      "canonical_model_id": "z-ai/glm-5.3-20260816",
      "display_name": "Z.ai GLM 5.3 (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["reasoning", "coding", "tool_calling", "structured_output", "long_context"],
      "context_window": 1048576,
      "max_input_tokens": null,
      "max_output_tokens": 943718,
      "modalities": ["text"],
      "open_weight": true,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 1,
      "routing_weight": 0.9
    },

    {
      "id": "openrouter::google/gemma-4-31b-it:free",
      "provider": "openrouter",
      "model_id": "google/gemma-4-31b-it:free",
      "canonical_model_id": "google/gemma-4-31b-it-20260402",
      "display_name": "Google Gemma 4 31B (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["general", "reasoning", "tool_calling", "vision", "multimodal", "structured_output", "long_context"],
      "context_window": 262144,
      "max_input_tokens": null,
      "max_output_tokens": 32768,
      "modalities": ["text", "image", "video"],
      "open_weight": true,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 2,
      "routing_weight": 0.85
    },

    {
      "id": "openrouter::nvidia/nemotron-3.5-super-vl:free",
      "provider": "openrouter",
      "model_id": "nvidia/nemotron-3.5-super-vl:free",
      "canonical_model_id": "nvidia/nemotron-3.5-super-vl-20261015",
      "display_name": "NVIDIA Nemotron 3.5 Super VL (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["general", "reasoning", "tool_calling", "vision", "multimodal", "long_context"],
      "context_window": 1000000,
      "max_input_tokens": null,
      "max_output_tokens": 131072,
      "modalities": ["text", "image", "video"],
      "open_weight": true,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {
        "openrouter_intelligence_index": 13
      },
      "priority": 3,
      "routing_weight": 0.8
    },

    {
      "id": "openrouter::nvidia/nemotron-3-ultra-550b-a55b:free",
      "provider": "openrouter",
      "model_id": "nvidia/nemotron-3-ultra-550b-a55b:free",
      "canonical_model_id": "nvidia/nemotron-3-ultra-550b-a55b-20260604",
      "display_name": "NVIDIA Nemotron 3 Ultra 550B (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["reasoning", "tool_calling", "long_context"],
      "context_window": 1000000,
      "max_input_tokens": null,
      "max_output_tokens": 65536,
      "modalities": ["text"],
      "open_weight": true,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 4,
      "routing_weight": 0.75
    },

    {
      "id": "openrouter::particle-ai/particle-1:free",
      "provider": "openrouter",
      "model_id": "particle-ai/particle-1:free",
      "canonical_model_id": "particle-ai/particle-1-20261027",
      "display_name": "Particle AI Particle-1 (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["coding", "tool_calling", "vision", "reasoning", "long_context", "structured_output"],
      "context_window": 1048576,
      "max_input_tokens": null,
      "max_output_tokens": 943718,
      "modalities": ["text", "image"],
      "open_weight": false,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 5,
      "routing_weight": 0.8
    },

    {
      "id": "openrouter::prime-intellect/intellect-4:free",
      "provider": "openrouter",
      "model_id": "prime-intellect/intellect-4:free",
      "canonical_model_id": "prime-intellect/intellect-4-20261218",
      "display_name": "Prime Intellect INTELLECT-4 (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["reasoning", "coding", "tool_calling", "long_context", "structured_output"],
      "context_window": 1048576,
      "max_input_tokens": null,
      "max_output_tokens": 131072,
      "modalities": ["text"],
      "open_weight": true,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 6,
      "routing_weight": 0.75
    },

    {
      "id": "openrouter::recursive/flint-v1.1:free",
      "provider": "openrouter",
      "model_id": "recursive/flint-v1.1:free",
      "canonical_model_id": "recursive/flint-v1.1-20261202",
      "display_name": "Recursive Flint 1.1 (free)",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["coding", "tool_calling", "reasoning", "structured_output"],
      "context_window": 262144,
      "max_input_tokens": null,
      "max_output_tokens": 235929,
      "modalities": ["text"],
      "open_weight": true,
      "quota": {
        "requests_per_day": 50,
        "note": "50/day without paid credits; 1000/day with $10+ OpenRouter credits"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 7,
      "routing_weight": 0.7
    },

    {
      "id": "groq::openai/gpt-oss-120b",
      "provider": "groq",
      "model_id": "openai/gpt-oss-120b",
      "display_name": "GPT-OSS 120B (Groq)",
      "status": "pending_verification",
      "free_status": "UNKNOWN",
      "capabilities": ["general", "reasoning", "coding", "tool_calling", "web_search", "structured_output", "long_context"],
      "context_window": 131072,
      "max_input_tokens": null,
      "max_output_tokens": 65536,
      "modalities": ["text"],
      "open_weight": false,
      "quota": {
        "requests_per_minute": 10,
        "requests_per_day": 100,
        "tokens_per_minute": 8000,
        "tokens_per_day": 200000,
        "note": "Developer plan limits — pricing is $0.33/$0.71 per M tokens. Free tier limits unknown."
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 10,
      "routing_weight": 0.0,
      "admin_notes": "DO NOT ENABLE until admin verifies free tier terms and multi-user usage policy"
    },

    {
      "id": "groq::openai/gpt-oss-20b",
      "provider": "groq",
      "model_id": "openai/gpt-oss-20b",
      "display_name": "GPT-OSS 20B (Groq)",
      "status": "pending_verification",
      "free_status": "UNKNOWN",
      "capabilities": ["general", "tool_calling", "web_search", "structured_output", "long_context"],
      "context_window": 131072,
      "max_input_tokens": null,
      "max_output_tokens": 65536,
      "modalities": ["text"],
      "open_weight": false,
      "quota": {
        "requests_per_minute": 10,
        "requests_per_day": 100,
        "tokens_per_minute": 8000,
        "tokens_per_day": 200000,
        "note": "Developer plan limits — pricing is $0.17/$0.36 per M tokens."
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 11,
      "routing_weight": 0.0,
      "admin_notes": "DO NOT ENABLE until admin verifies free tier terms and multi-user usage policy"
    },

    {
      "id": "groq::qwen/qwen3.8-27b",
      "provider": "groq",
      "model_id": "qwen/qwen3.8-27b",
      "display_name": "Qwen3.8 27B (Groq)",
      "status": "pending_verification",
      "free_status": "UNKNOWN",
      "capabilities": ["reasoning", "coding", "tool_calling", "structured_output", "long_context"],
      "context_window": 131072,
      "max_input_tokens": null,
      "max_output_tokens": 16384,
      "modalities": ["text"],
      "open_weight": true,
      "quota": {
        "requests_per_minute": 10,
        "requests_per_day": 100,
        "tokens_per_minute": 8000,
        "tokens_per_day": 200000,
        "note": "Pricing $0.80/$4.00 per M tokens on Developer plan."
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 12,
      "routing_weight": 0.0,
      "admin_notes": "DO NOT ENABLE until admin verifies free tier terms and multi-user usage policy"
    },

    {
      "id": "gemini::gemini-helium",
      "provider": "gemini",
      "model_id": "gemini-helium",
      "display_name": "Gemini Helium",
      "status": "pending_verification",
      "free_status": "RECURRING_FREE_TIER",
      "capabilities": ["general", "reasoning", "coding", "tool_calling", "vision", "multimodal", "structured_output", "long_context", "summarization"],
      "context_window": 1048576,
      "max_input_tokens": null,
      "max_output_tokens": 65536,
      "modalities": ["text", "image", "audio", "video"],
      "open_weight": false,
      "quota": {
        "note": "Free tier rate limits not published. Must be checked after account creation at https://aistudio.google.com/app/apikey"
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "data_used_for_training": true,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 8,
      "routing_weight": 0.0,
      "admin_notes": "Data IS used to improve Google products on free tier. MUST disclose to users. Verify multi-user API terms before enabling."
    },

    {
      "id": "cloudflare::@cf/zai-org/glm-4.7-flash",
      "provider": "cloudflare",
      "model_id": "@cf/zai-org/glm-4.7-flash",
      "display_name": "GLM 4.7 Flash (Cloudflare)",
      "status": "pending_verification",
      "free_status": "LIMITED_FREE_TIER",
      "capabilities": ["general", "tool_calling"],
      "context_window": null,
      "max_input_tokens": null,
      "max_output_tokens": null,
      "modalities": ["text"],
      "open_weight": false,
      "quota": {
        "neurons_per_day": 10000,
        "neurons_per_m_input_tokens": 5500,
        "neurons_per_m_output_tokens": 36400,
        "note": "10,000 Neurons/day free allocation. Very limited for multi-user."
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 20,
      "routing_weight": 0.0,
      "admin_notes": "Only 10K Neurons/day free — roughly 5-50 requests total per day. Enable only as last-resort fallback."
    },

    {
      "id": "cloudflare::@cf/google/gemma-4-26b-a4b-it",
      "provider": "cloudflare",
      "model_id": "@cf/google/gemma-4-26b-a4b-it",
      "display_name": "Gemma 4 26B A4B (Cloudflare)",
      "status": "pending_verification",
      "free_status": "LIMITED_FREE_TIER",
      "capabilities": ["general", "reasoning", "tool_calling", "vision"],
      "context_window": null,
      "max_input_tokens": null,
      "max_output_tokens": null,
      "modalities": ["text", "image"],
      "open_weight": true,
      "quota": {
        "neurons_per_day": 10000,
        "neurons_per_m_input_tokens": 9091,
        "neurons_per_m_output_tokens": 27273,
        "note": "10,000 Neurons/day free. High neuron cost per token."
      },
      "usage": { "input_tokens": 0, "output_tokens": 0 },
      "commercial_use_allowed": null,
      "last_verified_at": "2025-01-28",
      "benchmark_scores": {},
      "priority": 21,
      "routing_weight": 0.0,
      "admin_notes": "High neuron cost per token. Enable only as supplementary fallback."
    }

  ]
}
```

---

## Registry Update Process

The model registry is refreshed by the Discovery Service (`backend/src/registry/discovery_service.py`):

1. On application startup, load `model_registry.json`.
2. For OpenRouter: call `GET https://openrouter.ai/api/v1/models` and filter `pricing.prompt == "0" && pricing.completion == "0"`. Merge new `:free` models into the registry. Mark removed models as `DISABLED`.
3. For Groq: call `GET https://api.groq.com/openai/v1/models` and compare against the registry.
4. For Cloudflare: Cloudflare does not expose a live model listing API in the same format. Use the documented model IDs.
5. For Gemini: call `GET https://generativelanguage.googleapis.com/v1beta/models` and cross-reference known free models.
6. Write updated registry to disk with updated `last_updated` timestamp.
7. Run every 6 hours.
