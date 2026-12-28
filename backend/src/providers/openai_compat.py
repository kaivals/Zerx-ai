"""
Adapter for OpenAI-compatible chat APIs: OpenRouter, Groq and Ollama share
request/stream handling here and differ only in model discovery.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import AsyncIterator, Optional

import httpx

from src.providers.base import (
    DiscoveredModel, NormalizedRequest, NormalizedResponse, ProviderAdapter,
    ProviderError, RateLimitError, StreamChunk,
)

logger = logging.getLogger(__name__)


def _retry_after(headers: httpx.Headers) -> Optional[float]:
    """Seconds until retry, from Retry-After or Groq-style '1m2.5s' reset headers."""
    v = headers.get("retry-after")
    if v:
        try:
            return float(v)
        except ValueError:
            pass
    v = headers.get("x-ratelimit-reset-requests") or headers.get("x-ratelimit-reset-tokens")
    if v:
        m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", v.strip())
        if m and any(m.groups()):
            h, mi, s = (float(x) if x else 0.0 for x in m.groups())
            return h * 3600 + mi * 60 + s
    return None


def raise_for_status(name: str, status: int, headers: httpx.Headers, body: str) -> None:
    if status < 400:
        return
    if status == 429:
        raise RateLimitError(f"{name} rate limited: {body[:200]}", _retry_after(headers))
    # Account-level, so no other model on this key will work: bad key (Google says 400 API_KEY_INVALID), no credit (402).
    auth = status in (401, 402, 403) or "API_KEY_INVALID" in body
    raise ProviderError(f"{name} error {status}: {body[:300]}", auth=auth)


class OpenAICompatAdapter(ProviderAdapter):
    name = "openai"

    def __init__(self, base_url: str, api_key: str = "", headers: dict | None = None, timeout: float = 60.0):
        h = {"Content-Type": "application/json", **(headers or {})}
        if api_key:
            h["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(
            base_url=base_url, headers=h, timeout=httpx.Timeout(timeout, connect=10.0)
        )

    @property
    def provider_name(self) -> str:
        return self.name

    async def aclose(self) -> None:
        await self._client.aclose()

    def _body(self, request: NormalizedRequest, stream: bool) -> dict:
        body = {
            "model": request.model_id,
            "messages": [{"role": m.role, "content": m.content if not m.images else
                          [{"type": "text", "text": m.content}]
                          + [{"type": "image_url", "image_url": {"url": u}} for u in m.images]}
                         for m in request.messages],
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
            "stream": stream,
        }
        if stream:
            body["stream_options"] = {"include_usage": True}
        return body

    async def complete(self, request: NormalizedRequest) -> NormalizedResponse:
        start = time.monotonic()
        try:
            resp = await self._client.post("/chat/completions", json=self._body(request, False))
        except httpx.HTTPError as e:
            raise ProviderError(f"{self.name} unreachable: {e!r}")
        raise_for_status(self.name, resp.status_code, resp.headers, resp.text)

        data = resp.json()
        try:
            choice = data["choices"][0]
        except (KeyError, IndexError):
            raise ProviderError(f"{self.name} returned no choices: {str(data)[:200]}")
        usage = data.get("usage") or {}
        return NormalizedResponse(
            content=choice.get("message", {}).get("content") or "",
            model_id=data.get("model", request.model_id),
            provider=self.name,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            finish_reason=choice.get("finish_reason") or "stop",
            latency_ms=int((time.monotonic() - start) * 1000),
            request_id=request.request_id,
        )

    async def stream(self, request: NormalizedRequest) -> AsyncIterator[StreamChunk]:
        try:
            async with self._client.stream("POST", "/chat/completions", json=self._body(request, True)) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode(errors="replace")
                    raise_for_status(self.name, resp.status_code, resp.headers, body)

                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if "error" in chunk:  # OpenRouter reports mid-stream failures in-band
                        raise ProviderError(f"{self.name} stream error: {str(chunk['error'])[:200]}")
                    usage = chunk.get("usage")
                    choices = chunk.get("choices") or [{}]
                    content = (choices[0].get("delta") or {}).get("content") or ""
                    finish = choices[0].get("finish_reason")
                    if content or finish or usage:
                        yield StreamChunk(
                            delta=content, finish_reason=finish,
                            input_tokens=(usage or {}).get("prompt_tokens"),
                            output_tokens=(usage or {}).get("completion_tokens"),
                        )
        except httpx.HTTPError as e:
            raise ProviderError(f"{self.name} stream failed: {e!r}")

    async def _get_json(self, url: str, **kw) -> dict:
        try:
            resp = await self._client.request(kw.pop("method", "GET"), url, timeout=15.0, **kw)
        except httpx.HTTPError as e:
            raise ProviderError(f"{self.name} unreachable: {e!r}")
        raise_for_status(self.name, resp.status_code, resp.headers, resp.text)
        return resp.json()

    async def list_models(self) -> list[DiscoveredModel]:
        """Generic /models (Groq shape): availability and limits, no pricing."""
        data = await self._get_json("/models")
        return [
            DiscoveredModel(
                model_id=m["id"], display_name=m["id"],
                context_window=m.get("context_window"),
                max_output_tokens=m.get("max_completion_tokens"),
            )
            for m in data.get("data", []) if m.get("active", True)
        ]


class OpenRouterAdapter(OpenAICompatAdapter):
    name = "openrouter"

    def __init__(self, api_key: str):
        super().__init__(
            "https://openrouter.ai/api/v1", api_key,
            headers={"HTTP-Referer": "https://zerx.app", "X-Title": "ZERX AI Assistant"},
        )

    @staticmethod
    def _is_free(pricing: dict) -> Optional[bool]:
        try:
            prices = [float(pricing[k]) for k in ("prompt", "completion")]
            prices.append(float(pricing.get("request", "0") or 0))
        except (KeyError, TypeError, ValueError):
            return None
        return all(p == 0 for p in prices)  # "-1" (dynamic routers) counts as not free

    async def list_models(self) -> list[DiscoveredModel]:
        data = await self._get_json("/models")
        out = []
        for m in data.get("data", []):
            params = set(m.get("supported_parameters") or [])
            caps = []
            if "tools" in params:
                caps.append("tool_calling")
            if params & {"reasoning", "include_reasoning"}:
                caps.append("reasoning")
            if "image" in ((m.get("architecture") or {}).get("input_modalities") or []):
                caps.append("vision")
            out.append(DiscoveredModel(
                model_id=m["id"],
                display_name=m.get("name") or m["id"],
                context_window=m.get("context_length"),
                max_output_tokens=(m.get("top_provider") or {}).get("max_completion_tokens"),
                capabilities=caps,
                is_free=self._is_free(m.get("pricing") or {}),
            ))
        return out


class GroqAdapter(OpenAICompatAdapter):
    name = "groq"

    def __init__(self, api_key: str):
        super().__init__("https://api.groq.com/openai/v1", api_key, timeout=30.0)


class WorkersAIAdapter(OpenAICompatAdapter):
    """Cloudflare Workers AI: open models on the platform owner's free 10,000 neurons/day (shared with images)."""
    name = "workersai"
    # From each model's Cloudflare page, in case model search doesn't publish these as properties.
    KNOWN_CAPS = {"@cf/google/gemma-4-26b-a4b-it": ["tool_calling", "vision"]}

    def __init__(self, account_id: str, api_token: str):
        self._root = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai"
        super().__init__(f"{self._root}/v1", api_token, timeout=120.0)  # reading an attached image can take >60 s

    async def list_models(self) -> list[DiscoveredModel]:
        # Retired models drop out of this list, so discovery marks them unavailable.
        data = await self._get_json(f"{self._root}/models/search", params={"task": "Text Generation", "per_page": 500})
        out = []
        for m in data.get("result") or []:
            name = m.get("name") if isinstance(m, dict) else None
            if not name:
                continue
            props = {p.get("property_id"): p.get("value") for p in m.get("properties") or [] if isinstance(p, dict)}
            try:
                ctx = int(props.get("context_window") or 0) or None
            except (TypeError, ValueError):
                ctx = None
            caps = {c for c, k in (("tool_calling", "function_calling"), ("vision", "vision"))
                    if str(props.get(k)).lower() == "true"} | set(self.KNOWN_CAPS.get(name, []))
            # Free within the daily allowance; past it Cloudflare refuses (free plan), so it never bills by surprise.
            out.append(DiscoveredModel(model_id=name, display_name=name, context_window=ctx,
                                       capabilities=sorted(caps), is_free=True))
        return out

    def _body(self, request: NormalizedRequest, stream: bool) -> dict:
        # Gemma/Qwen think before answering by default: slower, and the hidden tokens use the free allowance.
        return {**super()._body(request, stream), "chat_template_kwargs": {"enable_thinking": False}}


class OllamaAdapter(OpenAICompatAdapter):
    """Self-hosted: free by construction, so discovered models are routable."""
    name = "ollama"

    def __init__(self, base_url: str):
        self._root = base_url.rstrip("/")
        super().__init__(f"{self._root}/v1", timeout=180.0)  # cold model loads are slow

    async def list_models(self) -> list[DiscoveredModel]:
        tags = await self._get_json(f"{self._root}/api/tags")
        out = []
        for t in tags.get("models", []):
            name = t["name"]
            try:
                info = await self._get_json(f"{self._root}/api/show", method="POST", json={"model": name})
            except ProviderError as e:
                logger.warning("ollama: cannot inspect %s: %s", name, e)
                continue
            raw_caps = set(info.get("capabilities") or [])
            if raw_caps and "completion" not in raw_caps:
                continue  # embedding-only model
            ctx = next((v for k, v in (info.get("model_info") or {}).items()
                        if k.endswith(".context_length")), None)
            caps = [c for c, src in (("tool_calling", "tools"), ("vision", "vision"), ("reasoning", "thinking"))
                    if src in raw_caps]
            out.append(DiscoveredModel(model_id=name, display_name=name, context_window=ctx,
                                       capabilities=caps, is_free=True))
        return out


class OpenAIAdapter(OpenAICompatAdapter):
    """OpenAI's own API. Only used with a user's own key (paid per use, billed to them)."""
    name = "openai"
    SKIP = ("embedding", "tts", "whisper", "transcribe", "audio", "realtime", "image", "dall-e",
            "moderation", "search", "computer-use", "davinci", "babbage", "codex")

    def __init__(self, api_key: str):
        super().__init__("https://api.openai.com/v1", api_key, timeout=120.0)

    def _body(self, request: NormalizedRequest, stream: bool) -> dict:
        body = super()._body(request, stream)
        # Current OpenAI models take max_completion_tokens and reject non-default temperature.
        body["max_completion_tokens"] = body.pop("max_tokens")
        body.pop("temperature", None)
        return body

    async def list_models(self) -> list[DiscoveredModel]:
        """OpenAI lists every model type and no context sizes; keep the chat models."""
        data = await self._get_json("/models")
        return [DiscoveredModel(model_id=m["id"], display_name=m["id"])
                for m in data.get("data", [])
                if m["id"].startswith(("gpt-", "o1", "o3", "o4", "o5", "chatgpt"))
                and not any(k in m["id"] for k in self.SKIP)]
