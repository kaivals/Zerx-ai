# Intelligent Model Router

The router selects the best eligible free model for every user request. It runs inside the Universal Model Bridge on every request.

---

## Routing Algorithm

```
receive(request)
  │
  ├─ 1. classify_task(request.messages)
  │       → TaskType + confidence score
  │
  ├─ 2. determine_capabilities(task_type)
  │       → required: list[Capability]
  │       → preferred: list[Capability]
  │
  ├─ 3. estimate_input_tokens(request.messages)
  │       → estimated_input_tokens: int
  │
  ├─ 4. reserve_output_tokens(task_type)
  │       → output_budget: int (conservative estimate by task type)
  │
  ├─ 5. filter_eligible_models(
  │         required_capabilities,
  │         min_context = estimated_input_tokens + output_budget,
  │         free_status in [RECURRING_FREE_TIER, LIMITED_FREE_TIER]
  │       ) → candidate_models: list[ModelEntry]
  │
  ├─ 6. for each candidate in candidates:
  │       check_quota_available(candidate)
  │       check_provider_health(candidate)
  │       → eligible_models: list[ModelEntry]
  │
  ├─ 7. rank_models(eligible_models,
  │         benchmark_scores,
  │         routing_weight,
  │         preferred_capabilities,
  │         recent_latency
  │       ) → ranked_models: list[ModelEntry]
  │
  ├─ 8. selected = ranked_models[0]
  │
  └─ 9. execute(selected, request)
            → on 429/5xx: fallback to ranked_models[1], then [2], etc.
            → if list exhausted: return capacity_error to user
```

---

## Task Classification

The classifier runs a lightweight heuristic over the last 1–3 user messages. It does NOT call an LLM for classification — that would waste quota.

### Task Types and Required Capabilities

| Task Type | Required Capabilities | Preferred Capabilities | Output Budget |
|---|---|---|---|
| `GENERAL_CONVERSATION` | `general` | — | 1,024 tokens |
| `COMPLEX_REASONING` | `reasoning` | `long_context` | 4,096 tokens |
| `CODING` | `coding` | `tool_calling`, `structured_output` | 4,096 tokens |
| `DEBUGGING` | `coding` | `tool_calling` | 2,048 tokens |
| `WEB_RESEARCH` | `general` or `web_search` | `tool_calling` | 2,048 tokens |
| `MATHEMATICS` | `reasoning` | — | 2,048 tokens |
| `SUMMARIZATION` | `summarization` or `general` | `long_context` | 1,024 tokens |
| `DOCUMENT_ANALYSIS` | `multimodal` or `long_context` | `general` | 2,048 tokens |
| `VISION` | `vision` | — | 1,024 tokens |
| `TOOL_CALLING` | `tool_calling` | `structured_output` | 2,048 tokens |
| `MULTIMODAL` | `multimodal` | — | 2,048 tokens |

### Heuristic Classifier Rules

```python
def classify_task(messages: list[Message]) -> TaskType:
    last_user_message = get_last_user_message(messages)
    text = last_user_message.lower()

    # Vision: image attachments present
    if has_image_attachment(messages):
        return TaskType.VISION

    # Document analysis: file attachments
    if has_file_attachment(messages):
        return TaskType.DOCUMENT_ANALYSIS

    # Code: code blocks, keywords
    code_signals = ["```", "def ", "function ", "class ", "import ", "syntax error",
                    "debug", "traceback", "TypeError", "NullPointerException"]
    if any(s in last_user_message for s in code_signals):
        if any(w in text for w in ["error", "bug", "fix", "debug", "wrong", "not working"]):
            return TaskType.DEBUGGING
        return TaskType.CODING

    # Math
    math_signals = ["solve", "calculate", "integral", "derivative", "proof", "equation",
                    "probability", "matrix", "vector", "∫", "∑", "√"]
    if any(s in text for s in math_signals):
        return TaskType.MATHEMATICS

    # Web research: current events, "latest", "today", URLs
    web_signals = ["latest", "current", "today", "news", "recent", "2024", "2025",
                   "search", "find out", "look up", "what is happening"]
    if any(s in text for s in web_signals):
        return TaskType.WEB_RESEARCH

    # Summarization
    if any(w in text for w in ["summarize", "summary", "tldr", "briefly", "condense"]):
        return TaskType.SUMMARIZATION

    # Long/complex reasoning
    reasoning_signals = ["explain why", "reasoning", "analyze", "compare", "evaluate",
                         "step by step", "think through", "pros and cons", "philosophy"]
    if any(s in text for s in reasoning_signals):
        return TaskType.COMPLEX_REASONING

    return TaskType.GENERAL_CONVERSATION
```

---

## Model Ranking

After filtering for eligibility, models are ranked by a composite score:

```
score = (benchmark_weight * normalized_benchmark_score)
      + (quota_weight    * quota_availability_ratio)
      + (latency_weight  * inverse_normalized_latency)
      + (capability_weight * preferred_capability_match_ratio)

weights: benchmark=0.40, quota=0.30, latency=0.20, capability=0.10
```

Where:
- `normalized_benchmark_score`: the model's benchmark score from the registry, normalized 0–1 within the eligible set
- `quota_availability_ratio`: remaining quota / daily quota limit (0–1)
- `inverse_normalized_latency`: 1 - (latency_ms / max_acceptable_latency_ms) for recent measured latency
- `preferred_capability_match_ratio`: preferred capabilities matched / total preferred

If no benchmark scores are available, ranking falls back to `routing_weight` from the registry (set manually by admin).

---

## Quota Tracking

The router checks two quota levels before selecting a model:

1. **Provider-level quota**: aggregate tokens/requests remaining for the provider account
2. **Model-level quota**: per-model remaining requests (e.g. for Groq's per-model limits)

Quota state is kept in Redis (or in-memory for single-instance deployments). It is updated after every response using the `x-ratelimit-remaining-*` headers from Groq, or the usage object from other providers.

```python
class QuotaState:
    provider: str
    model_id: str
    remaining_requests_today: int | None
    remaining_tokens_today: int | None
    reset_at: datetime | None
    is_throttled: bool
    throttled_until: datetime | None
```

---

## Safety Guarantees

1. The router reads `free_status` before selection. Any model without `RECURRING_FREE_TIER` or `LIMITED_FREE_TIER` is excluded.
2. If a paid model somehow enters the registry, its `routing_weight` defaults to `0.0` and `status` is `disabled`.
3. Admin cannot override free-only filtering via the routing algorithm. Only the registry `free_status` field controls eligibility.
4. All routing decisions are logged with: `request_id`, `selected_model`, `reason`, `fallback_chain`.
