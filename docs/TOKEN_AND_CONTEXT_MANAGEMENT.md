# Token and Context Management

Each model has different context limits. ZERX manages conversation history to stay within limits while preserving relevant context.

---

## Token Counting

Token counting is performed before routing (to select a model with sufficient context) and after each response (to track usage).

### Counting Methods by Provider

| Provider | Method |
|---|---|
| OpenRouter | Returns `usage.prompt_tokens` and `usage.completion_tokens` in every response. Use these. |
| Groq | Returns OpenAI-compatible `usage` object. Use `prompt_tokens` and `completion_tokens`. |
| Gemini | Returns `usageMetadata.promptTokenCount` and `usageMetadata.candidatesTokenCount`. |
| Cloudflare | Returns `usage` in response. Verify field names per model. |

For pre-request estimation (before we have a response), use `tiktoken` with `cl100k_base` encoding as a reasonable approximation for most models. Mark estimated counts clearly: `token_count_method: "estimated_tiktoken"`.

### Token Count Priority

1. Use provider-reported token counts from the response (most accurate).
2. If not available, use `tiktoken` estimation.
3. Never claim estimated counts are exact.

---

## Conversation History Management

Every conversation has a maximum context budget. ZERX must manage history to stay within it.

```python
class ContextManager:

    def prepare_messages(
        self,
        conversation_history: list[Message],
        new_message: Message,
        model: ModelEntry,
        output_budget: int
    ) -> list[Message]:
        """
        Returns the message list that fits within the model's context window.
        Preserves: system message, most recent N messages, new message.
        Prunes: oldest messages when context would be exceeded.
        """
        max_input_tokens = model.context_window - output_budget - SAFETY_MARGIN
        # SAFETY_MARGIN = 512 tokens to avoid off-by-one context errors

        estimated_tokens = estimate_tokens([system_message, new_message])
        if estimated_tokens > max_input_tokens:
            # Message itself exceeds budget — truncate or reject
            raise ContextTooLargeError(...)

        # Walk history from newest to oldest, add until budget
        selected = [new_message]
        for msg in reversed(conversation_history):
            if estimated_tokens + estimate_tokens([msg]) > max_input_tokens:
                break
            selected.insert(0, msg)
            estimated_tokens += estimate_tokens([msg])

        return [system_message] + selected
```

### Pruning Strategy

When history is too long:

1. Always keep the system message.
2. Always keep the new user message.
3. Keep the most recent N exchanges (default: last 10 turns).
4. If still too long, summarize the oldest portion:
   - Ask a fast, cheap model to summarize older context.
   - Replace oldest messages with the summary.
   - If no model available for summarization, drop oldest messages.
5. Log the pruning event for diagnostics.

---

## Context Window by Model (from Registry)

| Model | Context Window | Max Output | Notes |
|---|---|---|---|
| `z-ai/glm-5.3:free` | 1,048,576 | 943,718 | Very large context |
| `gemini-helium` | 1,048,576 | 65,536 | 1M unified window |
| `nvidia/nemotron-3.5-super-vl:free` | 1,000,000 | 131,072 | |
| `particle-ai/particle-1:free` | 1,048,576 | 943,718 | |
| `prime-intellect/intellect-4:free` | 1,048,576 | 131,072 | |
| `google/gemma-4-31b-it:free` | 262,144 | 32,768 | |
| `recursive/flint-v1.1:free` | 262,144 | 235,929 | |
| `openai/gpt-oss-120b` (Groq) | 131,072 | 65,536 | |
| `openai/gpt-oss-20b` (Groq) | 131,072 | 65,536 | |

---

## Usage Tracking

After each request:

```python
class UsageRecord:
    request_id: str
    user_id: str
    model_id: str
    provider: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    total_tokens: int
    token_count_method: Literal["provider_reported", "estimated_tiktoken"]
    latency_ms: int
    created_at: datetime
```

Records are stored in the database and aggregated for:
- Per-user daily limit enforcement
- Provider quota tracking
- Admin dashboard reporting
- Benchmark leaderboard updates
