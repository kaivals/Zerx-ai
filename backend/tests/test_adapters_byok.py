"""Claude and OpenAI adapters: request shape and error mapping (no network)."""
import anthropic
import httpx
import pytest

from src.providers.anthropic_adapter import AnthropicAdapter, _translate
from src.providers.base import NormalizedMessage, NormalizedRequest, ProviderError, RateLimitError
from src.providers.openai_compat import OpenAIAdapter

REQ = NormalizedRequest(messages=[NormalizedMessage("system", "be ZERX"), NormalizedMessage("assistant", "old reply"),
                                  NormalizedMessage("user", "hi")],
                        model_id="m", max_output_tokens=9000, temperature=0.7, stream=False, request_id="r", user_id=1)


def test_claude_params():
    p = AnthropicAdapter._params(REQ)
    assert p["system"] == "be ZERX" and p["messages"] == [{"role": "user", "content": "hi"}]  # must start with user
    assert p["max_tokens"] == 9000 and "temperature" not in p


def _err(cls, status, headers=None):
    resp = httpx.Response(status, headers=headers or {}, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return cls("boom", response=resp, body=None)


@pytest.mark.parametrize("cls,status,auth", [(anthropic.AuthenticationError, 401, True),
                                             (anthropic.PermissionDeniedError, 403, True),
                                             (anthropic.InternalServerError, 500, False)])
def test_claude_errors(cls, status, auth):
    try:
        e = _translate(_err(cls, status))
    except TypeError:
        pytest.skip("SDK error constructor changed")
    assert isinstance(e, ProviderError) and e.auth is auth


def test_claude_rate_limit_keeps_retry_after():
    try:
        e = _translate(_err(anthropic.RateLimitError, 429, {"retry-after": "12"}))
    except TypeError:
        pytest.skip("SDK error constructor changed")
    assert isinstance(e, RateLimitError) and e.retry_after == 12


def test_openai_body():
    b = OpenAIAdapter("k")._body(REQ, stream=False)
    assert b["max_completion_tokens"] == 9000 and "max_tokens" not in b and "temperature" not in b


@pytest.mark.parametrize("status,body,auth", [(400, '{"reason": "API_KEY_INVALID"}', True), (402, "no credit", True),
                                              (400, "bad request", False)])
def test_account_level_errors(status, body, auth):
    from src.providers.openai_compat import raise_for_status
    with pytest.raises(ProviderError) as e:
        raise_for_status("x", status, httpx.Headers(), body)
    assert e.value.auth is auth


IMG = "data:image/png;base64,iVBORw0KGgo="


def test_images_reach_each_provider_format():
    req = NormalizedRequest(messages=[NormalizedMessage("user", "what is this?", images=[IMG])], model_id="m",
                            max_output_tokens=100, temperature=0.7, stream=False, request_id="r", user_id=1)
    oa = OpenAIAdapter("k")._body(req, stream=False)["messages"][0]["content"]
    assert oa[0] == {"type": "text", "text": "what is this?"} and oa[1]["image_url"]["url"] == IMG
    cl = AnthropicAdapter._params(req)["messages"][0]["content"]
    assert cl[0]["source"] == {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}
    from src.providers.gemini_adapter import GeminiAdapter
    ge = GeminiAdapter("k")._build_body(req)["contents"][0]["parts"]
    assert ge[1] == {"inline_data": {"mime_type": "image/png", "data": "iVBORw0KGgo="}}


def test_image_routes_to_vision_model():
    from src.router.task_classifier import classify
    assert "vision" in classify([{"role": "user", "content": "x"}], [{"type": "image"}]).required_capabilities
    assert "vision" in classify([{"role": "user", "content": "x"}], [{"type": "image"}, {"type": "file"}]).required_capabilities
