"""
Google Gemini API adapter.
Uses the generateContent REST endpoint.
NOTE: Free tier data is used to improve Google products. Disclose to users before enabling.
"""
from __future__ import annotations
import time
import json
import logging
from typing import AsyncIterator

import httpx

from src.providers.base import (
    ProviderAdapter, NormalizedRequest, NormalizedResponse, StreamChunk,
    DiscoveredModel, ProviderError,
)
from src.providers.openai_compat import raise_for_status
from src.config.settings import settings

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
TIMEOUT = 60.0


class GeminiAdapter(ProviderAdapter):

    def __init__(self, api_key: str = ""):
        self._api_key = api_key or settings.zerx_gemini_api_key

    @property
    def provider_name(self) -> str:
        return "gemini"

    def _headers(self) -> dict:
        # Header, not ?key= — keeps the key out of URLs and access logs.
        return {"x-goog-api-key": self._api_key}

    def _build_body(self, request: NormalizedRequest) -> dict:
        # Convert OpenAI-style messages to Gemini format
        contents = []
        system_text = ""

        for msg in request.messages:
            if msg.role == "system":
                system_text = msg.content
            elif msg.role == "user":
                contents.append({"role": "user", "parts": [{"text": msg.content}] + [
                    {"inline_data": {"mime_type": u[5:u.index(";")], "data": u[u.index(",") + 1:]}} for u in msg.images]})
            elif msg.role == "assistant":
                contents.append({"role": "model", "parts": [{"text": msg.content}]})

        body: dict = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": request.max_output_tokens,
                "temperature": request.temperature,
            },
        }

        if system_text:
            body["systemInstruction"] = {"parts": [{"text": system_text}]}

        return body

    async def complete(self, request: NormalizedRequest) -> NormalizedResponse:
        if not self._api_key:
            raise RuntimeError("Gemini API key not configured")

        url = f"{GEMINI_API_BASE}/{request.model_id}:generateContent"
        body = self._build_body(request)

        start = time.monotonic()
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            try:
                resp = await client.post(url, json=body, headers=self._headers())
            except httpx.HTTPError as e:
                raise ProviderError(f"gemini unreachable: {e!r}")
        latency_ms = int((time.monotonic() - start) * 1000)
        raise_for_status("gemini", resp.status_code, resp.headers, resp.text)

        data = resp.json()

        # Extract text from candidates
        try:
            content = data["candidates"][0]["content"]["parts"][0]["text"]
            finish_reason = data["candidates"][0].get("finishReason", "STOP")
        except (KeyError, IndexError) as e:
            raise ProviderError(f"Unexpected Gemini response format: {e}")

        usage = data.get("usageMetadata", {})

        return NormalizedResponse(
            content=content,
            model_id=request.model_id,
            provider="gemini",
            input_tokens=usage.get("promptTokenCount"),
            output_tokens=usage.get("candidatesTokenCount"),
            finish_reason=finish_reason,
            latency_ms=latency_ms,
            request_id=request.request_id,
            token_count_method="provider_reported",
        )

    async def stream(self, request: NormalizedRequest) -> AsyncIterator[StreamChunk]:
        if not self._api_key:
            raise RuntimeError("Gemini API key not configured")

        url = f"{GEMINI_API_BASE}/{request.model_id}:streamGenerateContent?alt=sse"
        body = self._build_body(request)

        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            async with client.stream("POST", url, json=body, headers=self._headers()) as resp:
                if resp.status_code >= 400:
                    text = (await resp.aread()).decode(errors="replace")
                    raise_for_status("gemini", resp.status_code, resp.headers, text)

                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:].strip()
                    if not payload:
                        continue
                    try:
                        chunk = json.loads(payload)
                        text_part = (
                            chunk.get("candidates", [{}])[0]
                            .get("content", {})
                            .get("parts", [{}])[0]
                            .get("text", "")
                        )
                        finish = chunk.get("candidates", [{}])[0].get("finishReason")
                        if text_part or finish:
                            yield StreamChunk(delta=text_part or "", finish_reason=finish)
                    except Exception:
                        continue

    async def list_models(self) -> list[DiscoveredModel]:
        """Availability and token limits. Gemini's API publishes no pricing."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            try:
                resp = await client.get(GEMINI_API_BASE, params={"pageSize": 1000}, headers=self._headers())
            except httpx.HTTPError as e:
                raise ProviderError(f"gemini unreachable: {e!r}")
        raise_for_status("gemini", resp.status_code, resp.headers, resp.text)
        return [
            DiscoveredModel(
                model_id=m["name"].removeprefix("models/"),
                display_name=m.get("displayName") or m["name"],
                context_window=m.get("inputTokenLimit"),
                max_output_tokens=m.get("outputTokenLimit"),
            )
            for m in resp.json().get("models", [])
            if "generateContent" in (m.get("supportedGenerationMethods") or [])
        ]
