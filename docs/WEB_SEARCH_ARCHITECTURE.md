# Web Search Architecture

ZERX treats web search as an independent capability layer, separate from the LLM. Not every model has native web access. ZERX bridges this gap.

---

## Search Strategy (Priority Order)

```
1. Groq built-in browser search (if Groq model selected AND tool is confirmed supported)
2. Google Search grounding on Gemini (paid tier only — not available on free tier)
3. SerpAPI / external search API (if admin configures a free-tier key)
4. DuckDuckGo unofficial search (rate-limited, no API key required, last resort)
5. No search: return response from model knowledge only, disclose the limitation
```

---

## Groq Built-In Browser Search

Groq documents a built-in `browser_search` tool for specific models. Before using it:

1. Verify the exact tool name and schema from https://console.groq.com/docs/tool-use/built-in-tools/browser-search
2. Verify which model IDs support it (do not assume all Groq models do)
3. Use the standard Groq tools format:

```json
{
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "browser_search",
        "description": "Search the web for current information"
      }
    }
  ]
}
```

This is verified at request time. If the model's response includes a `tool_call` for `browser_search`, the Groq adapter handles it natively — the search result comes back in the second completion call.

---

## Tool-Based Web Search (Other Models)

For models that do not have native search, ZERX injects search results manually:

```
1. Detect web_research intent (from task classifier)
2. Extract search query from user message
3. Execute search via configured search provider
4. Format results as tool_response messages:
   {
     "role": "tool",
     "content": "<search_results>...</search_results>",
     "tool_call_id": "search_1"
   }
5. Send the conversation (with injected results) to the selected LLM
6. The LLM synthesizes an answer from the search results
7. Response includes source citations
```

---

## Search Result Format

```python
@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    retrieved_at: str  # ISO timestamp

@dataclass
class SearchResponse:
    query: str
    results: list[SearchResult]
    provider: str
    retrieved_at: str
```

---

## Disclosure Requirements

ZERX must clearly distinguish between:
- **Model knowledge**: answer from the model's training data
- **Web search**: answer synthesized from live search results

Response metadata includes `search_used: bool` and `search_sources: list[url]`.

The assistant must NOT claim it searched the web if it did not.

---

## Free Search Providers

| Provider | Free Tier | API Key Required | Notes |
|---|---|---|---|
| Groq built-in | Yes (within Groq quota) | Same Groq key | Only for supported models |
| DuckDuckGo HTML | No formal free tier / unofficial | No | Fragile, may break |
| Brave Search API | 2,000 queries/month free | Yes | Good quality, verify terms |
| SerpAPI | 100 searches/month free | Yes | Good quality |
| Bing Search API | 1,000 queries/month free (Azure trial) | Yes | Requires Azure account |

**Recommendation for Phase 4:** Configure Brave Search API (free tier 2,000/month) or SerpAPI (100/month) for non-Groq models. Admin must add `ZERX_SEARCH_API_KEY` and `ZERX_SEARCH_PROVIDER` to the deployment config.
