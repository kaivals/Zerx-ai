"""Workers AI chat adapter: model discovery against a mocked Cloudflare API (no network)."""
import httpx

from src.providers.openai_compat import WorkersAIAdapter
from src.registry.model_registry import apply_discovery, get_model
from tests.test_registry_cache import fresh_registry  # noqa: F401  (fixture)


def _adapter(result):
    a = WorkersAIAdapter("acct", "tok")

    def handler(req: httpx.Request):
        assert req.url.path == "/client/v4/accounts/acct/ai/models/search"
        assert req.url.params["task"] == "Text Generation" and req.headers["authorization"] == "Bearer tok"
        return httpx.Response(200, json={"success": True, "result": result})
    a._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=a._client.headers)
    return a


async def test_discovery_activates_listed_and_retires_missing(fresh_registry):
    found = await _adapter([
        {"name": "@cf/google/gemma-4-26b-a4b-it", "properties": [{"property_id": "context_window", "value": "32000"}]},
        {"name": "@cf/qwen/qwen3.8-27b", "properties": [{"property_id": "function_calling", "value": "true"}]},
        {"id": "no-name"}, "junk",
    ]).list_models()
    assert [d.model_id for d in found] == ["@cf/google/gemma-4-26b-a4b-it", "@cf/qwen/qwen3.8-27b"]
    assert found[0].context_window == 32000 and found[1].capabilities == ["tool_calling"]
    assert found[0].capabilities == ["tool_calling", "vision"]  # Gemma reads images even when search omits it

    apply_discovery("workersai", found, auto_add=True)
    assert get_model("workersai::@cf/google/gemma-4-26b-a4b-it").is_eligible_for_routing
    assert not get_model("workersai::@cf/zai-org/glm-4.7-flash").is_eligible_for_routing  # not listed → retired


def test_only_allowed_workers_ai_models_are_routed(monkeypatch):
    from src.config.settings import settings
    from src.providers.base import DiscoveredModel
    from src.providers.discovery import _allowed
    monkeypatch.setattr(settings, "zerx_workers_ai_models", "@cf/google/gemma-4-26b-a4b-it")
    found = [DiscoveredModel("@cf/google/gemma-4-26b-a4b-it", "g"), DiscoveredModel("@cf/qwen/qwen3.8-27b", "q")]
    assert [d.model_id for d in _allowed("workersai", found)] == ["@cf/google/gemma-4-26b-a4b-it"]


async def test_neuron_ceiling_blocks_shared_use(monkeypatch):
    from src.config.settings import settings
    from src.models.db import AsyncSessionLocal, UsageRecord, User
    from src.quota import fair_use
    async with AsyncSessionLocal() as db:
        base = await fair_use.workers_ai_neurons_today(db)  # other tests' usage today
        monkeypatch.setattr(settings, "zerx_workers_ai_neurons_per_day", int(base) + 100)
        u = User(email="neurons@example.com", hashed_password="x")
        db.add(u)
        await db.flush()
        assert await fair_use.workers_ai_budget_left(db)
        # 2,000 in + 3,000 out on Gemma ≈ 18 + 82 = 100 neurons: the ceiling is reached
        db.add(UsageRecord(user_id=u.id, request_id="neurons-1", model_id="@cf/google/gemma-4-26b-a4b-it",
                           provider="workersai", input_tokens=2000, output_tokens=3000))
        await db.flush()
        assert not await fair_use.workers_ai_budget_left(db)
        monkeypatch.setattr(settings, "zerx_user_max_input_tokens_per_day", 0)
        monkeypatch.setattr(settings, "zerx_user_max_output_tokens_per_day", 0)
        try:
            await fair_use.check(db, u.id)
            raise AssertionError("expected LimitError")
        except fair_use.LimitError as e:
            assert not e.user_level and "allowance" in e.detail
        await db.rollback()


def test_thinking_off_and_images_sent():
    from src.providers.base import NormalizedMessage, NormalizedRequest
    req = NormalizedRequest(messages=[NormalizedMessage("user", "what is this?", images=["data:image/png;base64,iVBO"])],
                            model_id="@cf/google/gemma-4-26b-a4b-it", max_output_tokens=1024, temperature=0.7,
                            stream=True, request_id="r", user_id=1)
    b = WorkersAIAdapter("acct", "tok")._body(req, stream=True)
    assert b["chat_template_kwargs"] == {"enable_thinking": False}
    assert b["messages"][0]["content"][1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBO"}}


async def test_admin_skips_own_chat_limit_but_not_shared_caps(monkeypatch):
    from src.config.settings import settings
    from src.models.db import AsyncSessionLocal, User
    from src.quota import fair_use
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_day", -1)  # every user is over their own limit
    async with AsyncSessionLocal() as db:
        admin, user = User(email="limadmin@example.com", hashed_password="x", role="admin"), \
            User(email="limuser@example.com", hashed_password="x")
        db.add_all([admin, user])
        await db.flush()
        await fair_use.check(db, admin.id)  # no LimitError
        try:
            await fair_use.check(db, user.id)
            raise AssertionError("expected LimitError")
        except fair_use.LimitError as e:
            assert e.user_level
        monkeypatch.setattr(settings, "zerx_workers_ai_neurons_per_day", 1)
        if await fair_use.workers_ai_neurons_today(db) >= 1:
            try:
                await fair_use.check(db, admin.id)
                raise AssertionError("expected LimitError")
            except fair_use.LimitError as e:
                assert not e.user_level
        await db.rollback()


def test_openrouter_routes_only_gemma(fresh_registry, monkeypatch):
    """ZERX uses only Gemma (the default list): OpenRouter's other free models are dropped and stop routing."""
    from src.config.settings import Settings, settings
    monkeypatch.setattr(settings, "zerx_openrouter_models", Settings.model_fields["zerx_openrouter_models"].default)
    from src.providers.base import DiscoveredModel
    from src.providers.discovery import _allowed
    from src.registry.model_registry import apply_discovery, get_model
    found = [DiscoveredModel("google/gemma-4-26b-a4b-it:free", "Gemma 4", is_free=True),
             DiscoveredModel("z-ai/glm-5.3:free", "GLM", is_free=True)]
    apply_discovery("openrouter", found, auto_add=True)  # an older server: every free model was routed
    apply_discovery("openrouter", _allowed("openrouter", found), auto_add=True)
    assert get_model("openrouter::google/gemma-4-26b-a4b-it:free").is_eligible_for_routing
    assert not get_model("openrouter::z-ai/glm-5.3:free").is_eligible_for_routing
