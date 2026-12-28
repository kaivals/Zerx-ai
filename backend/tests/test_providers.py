"""Phase 3: adapters, discovery, health, concurrency, budgets, fallback, capability routing."""
import asyncio
import json
import os

import httpx
import pytest

from src.providers import provider_state
from src.providers.base import (
    DiscoveredModel, NormalizedResponse, ProviderError, RateLimitError, StreamChunk, NormalizedRequest,
    NormalizedMessage,
)
from src.providers.discovery import _allowed, refresh_provider
from src.providers.openai_compat import OllamaAdapter, OpenAICompatAdapter, OpenRouterAdapter, _retry_after
from src.quota.quota_manager import QuotaManager
from src.registry import model_registry as reg
from src.registry.model_registry import FreeStatus, ModelEntry, ModelStatus
from src.router import model_router as router


# ─── helpers ─────────────────────────────────────────────────────────────────

def mock_client(adapter, handler, base_url):
    adapter._client = httpx.AsyncClient(base_url=base_url, transport=httpx.MockTransport(handler))
    return adapter


def entry(id, provider="p1", weight=0.5, caps=("general",), max_out=None, ctx=100_000, status=ModelStatus.ACTIVE,
          free=FreeStatus.RECURRING_FREE_TIER, quota=None, priority=1):
    return ModelEntry(id=id, provider=provider, model_id=id.split("::")[-1], display_name=id, status=status,
                      free_status=free, capabilities=list(caps), context_window=ctx, max_output_tokens=max_out,
                      modalities=["text"], routing_weight=weight, priority=priority, quota_requests_per_day=quota)


class FakeAdapter:
    """Scripted provider: each call pops the next outcome (an exception or text)."""

    def __init__(self, name, outcomes=None):
        self.name, self.outcomes, self.calls = name, list(outcomes or []), []

    def _next(self):
        o = self.outcomes.pop(0) if self.outcomes else "ok"
        if isinstance(o, Exception):
            raise o
        return o

    async def complete(self, req):
        self.calls.append(req)
        text = self._next()
        return NormalizedResponse(content=text, model_id=req.model_id, provider=self.name, input_tokens=7,
                                  output_tokens=3, finish_reason="stop", latency_ms=1, request_id=req.request_id)

    async def stream(self, req):
        self.calls.append(req)
        text = self._next()
        for word in text.split():
            yield StreamChunk(delta=word + " ")
        yield StreamChunk(delta="", finish_reason="stop", input_tokens=11, output_tokens=5)


@pytest.fixture
def world(monkeypatch):
    """Isolated router world: fake adapters, given models, fresh quota and provider state."""
    provider_state.reset()
    qm = QuotaManager(user_max_requests=10_000, user_max_input_tokens=10**9)
    monkeypatch.setattr(router, "quota_manager", qm)

    def setup(models, fakes):
        monkeypatch.setattr(router, "get_eligible_models", lambda: [m for m in models if m.is_eligible_for_routing])
        monkeypatch.setattr(router, "adapters", lambda: fakes)
        return qm
    yield setup
    provider_state.reset()


async def route(msg="hello there", stream=False, attachments=None):
    return await router.route_and_complete([], msg, user_id=1, attachments=attachments, stream=stream)


# ─── adapter parsing ─────────────────────────────────────────────────────────

async def test_openrouter_discovery_parses_pricing_and_capabilities():
    payload = {"data": [
        {"id": "a/free:free", "name": "Free A", "context_length": 128000,
         "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools", "reasoning"],
         "architecture": {"input_modalities": ["text", "image"]}, "top_provider": {"max_completion_tokens": 8192}},
        {"id": "b/paid", "name": "Paid B", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
        {"id": "openrouter/auto", "pricing": {"prompt": "-1", "completion": "-1"}},
        {"id": "c/weird", "pricing": {}},
    ]}
    a = mock_client(OpenRouterAdapter("k"), lambda r: httpx.Response(200, json=payload), "https://x/api/v1")
    got = {d.model_id: d for d in await a.list_models()}
    assert got["a/free:free"].is_free is True
    assert set(got["a/free:free"].capabilities) == {"tool_calling", "reasoning", "vision"}
    assert got["a/free:free"].context_window == 128000 and got["a/free:free"].max_output_tokens == 8192
    assert got["b/paid"].is_free is False and got["openrouter/auto"].is_free is False
    assert got["c/weird"].is_free is None  # unknown pricing is never treated as free


async def test_ollama_discovery_reads_capabilities_and_context():
    def handler(r: httpx.Request):
        if r.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "chat:1b"}, {"name": "embed:latest"}]})
        name = json.loads(r.content)["model"]
        if name == "embed:latest":
            return httpx.Response(200, json={"capabilities": ["embedding"]})
        return httpx.Response(200, json={"capabilities": ["completion", "tools", "vision", "thinking"],
                                         "model_info": {"llama.context_length": 32768}})
    a = mock_client(OllamaAdapter("http://ollama:11434"), handler, "http://ollama:11434/v1")
    [d] = await a.list_models()
    assert (d.model_id, d.context_window, d.is_free) == ("chat:1b", 32768, True)
    assert set(d.capabilities) == {"tool_calling", "vision", "reasoning"}


async def test_stream_parses_deltas_and_usage():
    sse = "\n".join([
        'data: {"choices":[{"delta":{"role":"assistant"}}]}',
        'data: {"choices":[{"delta":{"content":"Hel"}}]}',
        'data: {"choices":[{"delta":{"content":"lo"},"finish_reason":"stop"}]}',
        'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":2}}',
        "data: [DONE]", ""])
    a = mock_client(OpenAICompatAdapter("http://x"), lambda r: httpx.Response(200, text=sse), "http://x")
    req = NormalizedRequest(messages=[NormalizedMessage("user", "hi")], model_id="m", max_output_tokens=5)
    chunks = [c async for c in a.stream(req)]
    assert "".join(c.delta for c in chunks) == "Hello"
    assert chunks[-1].input_tokens == 9 and chunks[-1].output_tokens == 2


@pytest.mark.parametrize("status,headers,exc,check", [
    (429, {"retry-after": "17"}, RateLimitError, lambda e: e.retry_after == 17),
    (429, {"x-ratelimit-reset-requests": "1m2.5s"}, RateLimitError, lambda e: e.retry_after == 62.5),
    (401, {}, ProviderError, lambda e: e.auth),
    (503, {}, ProviderError, lambda e: not e.auth),
])
async def test_error_mapping(status, headers, exc, check):
    a = mock_client(OpenAICompatAdapter("http://x"), lambda r: httpx.Response(status, headers=headers, text="no"),
                    "http://x")
    req = NormalizedRequest(messages=[], model_id="m", max_output_tokens=5)
    with pytest.raises(exc) as ei:
        await a.complete(req)
    assert check(ei.value)
    with pytest.raises(exc):
        async for _ in a.stream(req):
            pass


async def test_network_failure_is_provider_error():
    def boom(r):
        raise httpx.ConnectError("refused")
    a = mock_client(OpenAICompatAdapter("http://x"), boom, "http://x")
    with pytest.raises(ProviderError):
        await a.complete(NormalizedRequest(messages=[], model_id="m", max_output_tokens=5))


def test_retry_after_parsing():
    assert _retry_after(httpx.Headers({"x-ratelimit-reset-requests": "2h"})) == 7200
    assert _retry_after(httpx.Headers({})) is None


# ─── discovery → registry ────────────────────────────────────────────────────

@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(reg, "_registry", {})
    return reg._registry


def test_apply_discovery_reconciles_registry(registry):
    for e in [entry("openrouter::a:free", "openrouter", status=ModelStatus.PENDING_VERIFICATION),
              entry("openrouter::gone:free", "openrouter"),
              entry("openrouter::now-paid", "openrouter"),
              entry("openrouter::off:free", "openrouter", status=ModelStatus.DISABLED)]:
        registry[e.id] = e
    found = [DiscoveredModel("a:free", "A", 50_000, 4096, ["tool_calling"], True),
             DiscoveredModel("now-paid", "P", is_free=False),
             DiscoveredModel("off:free", "Off", is_free=True),
             DiscoveredModel("new-coder:free", "New", capabilities=["vision"], is_free=True),
             DiscoveredModel("new-unknown:free", "U", is_free=None),
             DiscoveredModel("zero-but-not-free-variant", "Z", is_free=True)]
    stats = reg.apply_discovery("openrouter", found)

    a = registry["openrouter::a:free"]
    assert a.status == ModelStatus.ACTIVE and a.is_eligible_for_routing and "tool_calling" in a.capabilities
    assert a.context_window == 50_000 and a.max_output_tokens == 4096
    assert registry["openrouter::gone:free"].available is False
    assert not registry["openrouter::gone:free"].is_eligible_for_routing
    assert registry["openrouter::now-paid"].free_status == FreeStatus.PAID_ONLY
    assert not registry["openrouter::off:free"].is_eligible_for_routing  # admin decision kept
    new = registry["openrouter::new-coder:free"]
    assert new.discovered and new.is_eligible_for_routing and {"general", "vision", "coding"} <= set(new.capabilities)
    assert "openrouter::new-unknown:free" not in registry
    assert "openrouter::zero-but-not-free-variant" not in registry
    assert stats["added"] == 1 and stats["paid"] == 1 and stats["missing"] == 1


def test_groq_like_provider_never_auto_adds(registry):
    reg.apply_discovery("groq", [DiscoveredModel("llama", "L", is_free=True)])
    assert registry == {}


def test_ollama_models_are_permanent_free_and_allowlist(registry, monkeypatch):
    monkeypatch.setattr("src.config.settings.settings.zerx_ollama_models", "gemma4:e2b")
    found = [DiscoveredModel("gemma4:e2b", "g", is_free=True), DiscoveredModel("router-fg6:latest", "r", is_free=True)]
    reg.apply_discovery("ollama", _allowed("ollama", found))
    assert list(registry) == ["ollama::gemma4:e2b"]
    assert registry["ollama::gemma4:e2b"].free_status == FreeStatus.PERMANENT_FREE
    assert registry["ollama::gemma4:e2b"].is_eligible_for_routing


async def test_refresh_provider_tracks_health(registry):
    provider_state.reset()

    class Broken:
        async def list_models(self):
            raise ProviderError("bad key", auth=True)

    class Fine:
        async def list_models(self):
            return [DiscoveredModel("m", "m", is_free=True)]

    assert (await refresh_provider("openrouter", Broken()))["ok"] is False
    assert not provider_state.state("openrouter").healthy  # auth failure opens the circuit at once
    assert (await refresh_provider("openrouter", Fine()))["ok"] is True
    assert provider_state.state("openrouter").healthy


# ─── router ──────────────────────────────────────────────────────────────────

async def test_falls_back_on_rate_limit_and_honours_retry_after(world):
    a, b = FakeAdapter("p1", [RateLimitError("slow down", retry_after=120)]), FakeAdapter("p2")
    qm = world([entry("p1::best", "p1", weight=0.9), entry("p2::next", "p2", weight=0.5)], {"p1": a, "p2": b})
    resp = await route()
    assert resp.provider == "p2" and len(a.calls) == 1
    assert not qm.provider_is_available("p1::best")
    await route()
    assert len(a.calls) == 1  # still throttled: skipped without a call


async def test_stream_falls_back_before_first_chunk(world):
    a, b = FakeAdapter("p1", [ProviderError("boom")]), FakeAdapter("p2", ["hi there"])
    qm = world([entry("p1::a", "p1", weight=0.9), entry("p2::b", "p2")], {"p1": a, "p2": b})
    s = await route(stream=True)
    assert s.model.id == "p2::b"
    assert "".join([c.delta async for c in s]) == "hi there "
    assert qm.get_user_usage(1)["input_tokens"] == 11  # provider-reported usage recorded
    assert provider_state.state("p2").in_flight == 0  # slot released after the stream


async def test_auth_error_takes_provider_out(world):
    a, b = FakeAdapter("p1", [ProviderError("401", auth=True)]), FakeAdapter("p2")
    world([entry("p1::a", "p1", weight=0.9), entry("p1::a2", "p1", weight=0.8), entry("p2::b", "p2")],
          {"p1": a, "p2": b})
    await route()
    assert len(a.calls) == 1  # p1::a2 skipped: whole provider is out
    assert not provider_state.state("p1").healthy


async def test_three_failures_open_circuit(world):
    a = FakeAdapter("p1", [ProviderError("5xx")] * 3)
    b = FakeAdapter("p2")
    models = [entry(f"p1::m{i}", "p1", weight=0.9) for i in range(3)] + [entry("p2::b", "p2")]
    world(models, {"p1": a, "p2": b})
    await route()
    assert len(a.calls) == 3 and not provider_state.state("p1").healthy


async def test_attempts_are_capped(world):
    fakes = {f"p{i}": FakeAdapter(f"p{i}", [ProviderError("x")]) for i in range(6)}
    world([entry(f"p{i}::m", f"p{i}") for i in range(6)], fakes)
    with pytest.raises(router.AllProvidersCapacityError):
        await route()
    assert sum(len(f.calls) for f in fakes.values()) == router.MAX_ATTEMPTS


async def test_busy_provider_falls_back(world, monkeypatch):
    monkeypatch.setattr(provider_state, "SLOT_WAIT_SECONDS", 0.05)
    a, b = FakeAdapter("p1"), FakeAdapter("p2")
    world([entry("p1::a", "p1", weight=0.9), entry("p2::b", "p2")], {"p1": a, "p2": b})
    st = provider_state.state("p1")
    st.max_concurrency = 1
    async with st.slot():
        resp = await route()
    assert resp.provider == "p2" and a.calls == []


async def test_daily_budget_exhaustion_skips_provider(world):
    a, b = FakeAdapter("p1"), FakeAdapter("p2")
    world([entry("p1::a", "p1", weight=0.9), entry("p2::b", "p2")], {"p1": a, "p2": b})
    provider_state.state("p1").daily_budget = 1
    assert (await route()).provider == "p1"
    assert (await route()).provider == "p2"


async def test_model_daily_quota_enforced(world):
    a, b = FakeAdapter("p1"), FakeAdapter("p2")
    world([entry("p1::a", "p1", weight=0.9, quota=1), entry("p2::b", "p2")], {"p1": a, "p2": b})
    await route()
    assert (await route()).provider == "p2"


async def test_soft_capability_reranks_but_does_not_exclude(world):
    gen, coder = FakeAdapter("p1"), FakeAdapter("p2")
    world([entry("p1::general", "p1", weight=0.6), entry("p2::coder", "p2", weight=0.5, caps=("coding",))],
          {"p1": gen, "p2": coder})
    assert (await route("def f(): return 1")).provider == "p2"   # coding task → coder wins
    assert (await route("hi")).provider == "p1"                  # chat → higher weight wins

    world([entry("p1::general", "p1")], {"p1": gen})
    assert (await route("def f(): return 1")).provider == "p1"   # no coder: general model still serves


async def test_hard_capability_excludes(world):
    world([entry("p1::text", "p1")], {"p1": FakeAdapter("p1")})
    with pytest.raises(router.NoEligibleModelError):
        await route("what is this?", attachments=[{"type": "image"}])


async def test_output_clamped_and_context_respected(world):
    a = FakeAdapter("p1")
    world([entry("p1::small", "p1", max_out=100), entry("p1::tiny-ctx", "p1", weight=0.9, ctx=500)], {"p1": a})
    await route("def f(): return 1")  # coding budget 4096 > 100; tiny-ctx can't fit it
    assert [c.model_id for c in a.calls] == ["small"] and a.calls[0].max_output_tokens == 100


async def test_unconfigured_provider_and_unavailable_models_skipped(world):
    gone = entry("p1::gone", "p1", weight=0.9)
    gone.available = False
    world([gone, entry("p9::nokey", "p9", weight=0.8), entry("p1::ok", "p1")], {"p1": FakeAdapter("p1")})
    resp = await route()
    assert resp.model_id == "ok"


# ─── live Ollama (opt-in) ────────────────────────────────────────────────────

@pytest.mark.skipif(not os.environ.get("ZERX_TEST_OLLAMA_MODEL"), reason="set ZERX_TEST_OLLAMA_MODEL to run")
async def test_live_ollama():
    a = OllamaAdapter(os.environ.get("ZERX_TEST_OLLAMA_URL", "http://localhost:11434"))
    model = os.environ["ZERX_TEST_OLLAMA_MODEL"]
    found = {d.model_id: d for d in await a.list_models()}
    assert model in found and found[model].context_window
    req = NormalizedRequest(messages=[NormalizedMessage("user", "Reply with the single word: pong")],
                            model_id=model, max_output_tokens=20, temperature=0)
    text = "".join([c.delta async for c in a.stream(req)])
    assert text.strip(), "empty reply"
    await a.aclose()
