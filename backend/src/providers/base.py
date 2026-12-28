"""
Base provider adapter interface.
Every provider must implement this.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional


@dataclass
class NormalizedMessage:
    role: str    # "system" | "user" | "assistant"
    content: str
    images: list[str] = field(default_factory=list)  # data: URLs (base64), sent to vision models


@dataclass
class NormalizedRequest:
    messages: list[NormalizedMessage]
    model_id: str           # provider-native model ID
    max_output_tokens: int
    temperature: float = 0.7
    stream: bool = False
    request_id: str = ""
    user_id: int = 0


@dataclass
class NormalizedResponse:
    content: str
    model_id: str           # which model actually responded
    provider: str
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    finish_reason: str
    latency_ms: int
    request_id: str
    token_count_method: str = "provider_reported"  # or "estimated"


@dataclass
class StreamChunk:
    delta: str
    finish_reason: Optional[str] = None
    input_tokens: Optional[int] = None   # set on the final chunk when the provider reports usage
    output_tokens: Optional[int] = None


@dataclass
class DiscoveredModel:
    """What a provider's model-listing API says about one model, right now."""
    model_id: str                         # provider-native id
    display_name: str
    context_window: Optional[int] = None
    max_output_tokens: Optional[int] = None
    capabilities: list[str] = field(default_factory=list)  # detected: tool_calling, vision, reasoning
    is_free: Optional[bool] = None        # True/False only when the provider publishes pricing


class RateLimitError(Exception):
    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


class ProviderError(Exception):
    def __init__(self, message: str, auth: bool = False):
        super().__init__(message)
        self.auth = auth  # bad/revoked credentials: the whole provider is unusable


class ProviderAdapter(ABC):

    @abstractmethod
    async def complete(self, request: NormalizedRequest) -> NormalizedResponse:
        """Non-streaming completion."""
        ...

    @abstractmethod
    async def stream(self, request: NormalizedRequest) -> AsyncIterator[StreamChunk]:
        """Streaming completion — yields StreamChunk objects."""
        ...

    @abstractmethod
    async def list_models(self) -> list[DiscoveredModel]:
        """Live model list. Raises on failure — doubles as the health check."""
        ...

    async def health_check(self) -> bool:
        try:
            await self.list_models()
            return True
        except Exception:
            return False

    async def aclose(self) -> None:
        pass

    @property
    @abstractmethod
    def provider_name(self) -> str:
        ...
