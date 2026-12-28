"""
Claude via the official Anthropic SDK. Only used with a user's own key (paid per use, billed to them).
"""
from __future__ import annotations

import time
from typing import AsyncIterator

import anthropic

from src.providers.base import (
    DiscoveredModel, NormalizedRequest, NormalizedResponse, ProviderAdapter, ProviderError, RateLimitError,
    StreamChunk,
)


def _translate(e: Exception) -> Exception:
    """SDK errors → the router's: rate limit, account-level (bad key / no credit), or other."""
    if isinstance(e, anthropic.RateLimitError):
        try:
            retry = float(e.response.headers.get("retry-after", ""))
        except (TypeError, ValueError):
            retry = None
        return RateLimitError(f"anthropic rate limited: {e.message}"[:300], retry)
    if isinstance(e, anthropic.APIStatusError):
        # 401 bad key, 403 no permission, 402 billing: nothing else on this account will work either.
        return ProviderError(f"anthropic error {e.status_code}: {e.message}"[:300], auth=e.status_code in (401, 402, 403))
    return ProviderError(f"anthropic unreachable: {type(e).__name__}")


class AnthropicAdapter(ProviderAdapter):
    def __init__(self, api_key: str):
        # max_retries=0: the router falls back to the next model instead of waiting here.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=0, timeout=120.0)

    @property
    def provider_name(self) -> str:
        return "anthropic"

    async def aclose(self) -> None:
        await self._client.close()

    @staticmethod
    def _params(request: NormalizedRequest) -> dict:
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        messages = [{"role": m.role, "content": m.content if not m.images else [
            {"type": "image", "source": {"type": "base64", "media_type": u[5:u.index(";")], "data": u[u.index(",") + 1:]}}
            for u in m.images] + [{"type": "text", "text": m.content}]}
            for m in request.messages if m.role in ("user", "assistant")]
        while messages and messages[0]["role"] != "user":  # trimmed history may start with a reply
            messages.pop(0)
        # No temperature: current Claude models reject sampling parameters.
        return {"model": request.model_id, "max_tokens": request.max_output_tokens, "system": system,
                "messages": messages}

    async def complete(self, request: NormalizedRequest) -> NormalizedResponse:
        start = time.monotonic()
        try:
            msg = await self._client.messages.create(**self._params(request))
        except anthropic.AnthropicError as e:
            raise _translate(e)
        return NormalizedResponse(
            content="".join(b.text for b in msg.content if b.type == "text"),
            model_id=msg.model, provider="anthropic",
            input_tokens=msg.usage.input_tokens, output_tokens=msg.usage.output_tokens,
            finish_reason=msg.stop_reason or "stop", latency_ms=int((time.monotonic() - start) * 1000),
            request_id=request.request_id,
        )

    async def stream(self, request: NormalizedRequest) -> AsyncIterator[StreamChunk]:
        try:
            async with self._client.messages.stream(**self._params(request)) as s:
                async for text in s.text_stream:
                    yield StreamChunk(delta=text)
                final = await s.get_final_message()
        except anthropic.AnthropicError as e:
            raise _translate(e)
        yield StreamChunk(delta="", finish_reason=final.stop_reason or "stop",
                          input_tokens=final.usage.input_tokens, output_tokens=final.usage.output_tokens)

    async def list_models(self) -> list[DiscoveredModel]:
        try:
            return [DiscoveredModel(model_id=m.id, display_name=m.display_name or m.id,
                                    context_window=getattr(m, "max_input_tokens", None),
                                    max_output_tokens=getattr(m, "max_tokens", None))
                    async for m in self._client.models.list()]
        except anthropic.AnthropicError as e:
            raise _translate(e)
