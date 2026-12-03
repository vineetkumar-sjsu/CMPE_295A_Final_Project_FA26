"""Embeddings (06 §2.7), the Anthropic adapter's retry policy (06 §2.4) and a live smoke test."""

import math
import os
from collections.abc import Callable
from typing import Any

import anthropic
import httpx
import pytest
from am_llm_gateway.embeddings import mock_embedding
from am_llm_gateway.providers import AnthropicProvider, ProviderRejected, ProviderUnavailable
from fastapi.testclient import TestClient


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


# --- embeddings ------------------------------------------------------------------


def test_embed_shape_normalised_and_deterministic(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    client = client_factory()
    r = client.post(
        "/internal/v1/embed", json={"texts": ["refund policy", "refund policy", "x"]}, headers=auth
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "mock-embed-384"
    vecs = body["vectors"]
    assert len(vecs) == 3 and all(len(v) == 384 for v in vecs)
    assert all(math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-9) for v in vecs)
    assert vecs[0] == vecs[1]
    again = client.post(
        "/internal/v1/embed", json={"texts": ["refund policy"]}, headers=auth
    ).json()
    assert again["vectors"][0] == vecs[0]


def test_mock_embeddings_reflect_shared_words() -> None:
    q = mock_embedding("How do I get a refund?")
    related = mock_embedding("Refund policy: you can get a refund within 30 days.")
    unrelated = mock_embedding("Shipping times to Canada are five business days.")
    assert _cos(q, related) > _cos(q, unrelated)


def test_embed_validation(client_factory: Callable[..., TestClient], auth: dict[str, str]) -> None:
    client = client_factory()
    for texts in ([], ["a"] * 65, ["x" * 8001]):
        r = client.post("/internal/v1/embed", json={"texts": texts}, headers=auth)
        assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_fastembed_without_the_extra_is_model_unavailable(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    import importlib.util

    from am_llm_gateway import embeddings

    if importlib.util.find_spec("fastembed") is not None:
        pytest.skip("fastembed is installed")
    embeddings.reset_fastembed()
    r = client_factory(embed_backend="fastembed").post(
        "/internal/v1/embed", json={"texts": ["a"]}, headers=auth
    )
    assert r.status_code == 503 and r.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    assert "extra 'fastembed'" in r.json()["error"]["message"]


# --- Anthropic adapter -------------------------------------------------------------

_REQ = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _status_error(status: int) -> anthropic.APIStatusError:
    response = httpx.Response(status, request=_REQ, json={"error": {"message": "x"}})
    cls = {429: anthropic.RateLimitError, 529: anthropic.OverloadedError}.get(
        status, anthropic.InternalServerError if status >= 500 else anthropic.BadRequestError
    )
    return cls("boom", response=response, body=None)


class _Block:
    def __init__(self, text: str, type_: str = "text") -> None:
        self.text, self.type = text, type_


class _Resp:
    def __init__(self) -> None:
        self.content = [_Block("Hello "), _Block("ignored", "thinking"), _Block("world")]
        self.usage = type("U", (), {"input_tokens": 12, "output_tokens": 3})()


class _Messages:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _provider(outcomes: list[Any]) -> tuple[AnthropicProvider, _Messages, list[float]]:
    messages = _Messages(outcomes)
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    client = type("C", (), {"messages": messages})()
    return AnthropicProvider("key", client=client, sleep=sleep), messages, sleeps


async def _complete(provider: AnthropicProvider) -> Any:
    return await provider.complete(
        model="claude-haiku-5-5",
        system="sys",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=50,
        temperature=0.2,
    )


async def test_anthropic_success_concatenates_text_blocks() -> None:
    provider, messages, sleeps = _provider([_Resp()])
    result = await _complete(provider)
    assert (result.content, result.input_tokens, result.output_tokens) == ("Hello world", 12, 3)
    assert messages.calls[0] == {
        "model": "claude-haiku-5-5",
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 50,
        "system": "sys",
    }
    assert sleeps == []


@pytest.mark.parametrize("status", [429, 500, 503, 529])
async def test_anthropic_retries_twice_then_succeeds(status: int) -> None:
    provider, messages, sleeps = _provider([_status_error(status), _status_error(status), _Resp()])
    assert (await _complete(provider)).content == "Hello world"
    assert sleeps == [1.0, 4.0] and len(messages.calls) == 3


async def test_anthropic_gives_up_after_two_retries() -> None:
    provider, messages, sleeps = _provider([_status_error(503)] * 3)
    with pytest.raises(ProviderUnavailable):
        await _complete(provider)
    assert sleeps == [1.0, 4.0] and len(messages.calls) == 3


async def test_anthropic_connection_errors_are_retried() -> None:
    provider, _, sleeps = _provider(
        [
            anthropic.APITimeoutError(request=_REQ),
            anthropic.APIConnectionError(request=_REQ),
            _Resp(),
        ]
    )
    assert (await _complete(provider)).content == "Hello world"
    assert sleeps == [1.0, 4.0]


async def test_anthropic_client_error_is_not_retried() -> None:
    provider, messages, sleeps = _provider([_status_error(400)])
    with pytest.raises(ProviderRejected):
        await _complete(provider)
    assert sleeps == [] and len(messages.calls) == 1


def test_anthropic_client_is_built_without_sdk_retries() -> None:
    provider = AnthropicProvider("sk-ant-test")
    client = provider._client
    assert client.max_retries == 0
    assert client.timeout == 120.0


# --- live smoke test ------------------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("AM_ANTHROPIC_API_KEY"), reason="AM_ANTHROPIC_API_KEY not set"
)
def test_live_fast_profile_with_schema(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    from am_llm_gateway.app import default_providers
    from am_llm_gateway.settings import Settings

    key = os.environ["AM_ANTHROPIC_API_KEY"]
    providers = default_providers(Settings(anthropic_api_key=key))
    client = client_factory(providers, llm_provider_mode="real", anthropic_api_key=key)
    schema = {
        "title": "Capital",
        "type": "object",
        "additionalProperties": False,
        "required": ["city"],
        "properties": {"city": {"type": "string"}},
    }
    r = client.post(
        "/internal/v1/chat",
        json={
            "profile": "fast",
            "messages": [{"role": "user", "content": "What is the capital of France?"}],
            "response_schema": schema,
            "max_tokens": 100,
        },
        headers=auth,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "anthropic" and "paris" in body["parsed"]["city"].lower()
    assert body["usage"]["input_tokens"] > 0
