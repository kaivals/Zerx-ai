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

    apply_discovery("workersai", found, auto_add=True)
    assert get_model("workersai::@cf/google/gemma-4-26b-a4b-it").is_eligible_for_routing
    assert not get_model("workersai::@cf/zai-org/glm-4.7-flash").is_eligible_for_routing  # not listed → retired
