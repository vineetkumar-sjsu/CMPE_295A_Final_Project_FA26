"""P2-NG-03: fastembed backend (06 §2.7) and the OpenAI / Ollama providers (06 §2.4)."""

import importlib.util
import json
import math
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from am_llm_gateway import embeddings
from am_llm_gateway.app import default_providers
from am_llm_gateway.embeddings import FASTEMBED_MODEL, mock_embedding
from am_llm_gateway.providers import (
    OllamaProvider,
    OpenAIProvider,
    ProviderRejected,
    ProviderUnavailable,
)
from fastapi.testclient import TestClient

HAS_OPENAI = importlib.util.find_spec("openai") is not None


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def _no_sleep(_: float) -> None:
    return None


# --- fastembed ------------------------------------------------------------------


class _FakeModel:
    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed(self, texts: list[str]) -> Iterator[Any]:
        for i, _ in enumerate(texts):
            yield np.full(self.dim, float(i + 1))  # deliberately not normalised


@pytest.fixture
def fake_fastembed(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    seen: dict[str, Any] = {"factory_calls": 0, "cache_dirs": [], "model": _FakeModel()}

    def factory(cache_dir: Path | None) -> Any:
        seen["factory_calls"] += 1
        seen["cache_dirs"].append(cache_dir)
        return seen["model"]

    embeddings.reset_fastembed()
    monkeypatch.setattr(embeddings, "fastembed_factory", factory)
    yield seen
    embeddings.reset_fastembed()


def test_fastembed_backend_returns_normalised_384_vectors_and_loads_once(
    client_factory: Callable[..., TestClient],
    auth: dict[str, str],
    fake_fastembed: dict[str, Any],
) -> None:
    client = client_factory(embed_backend="fastembed")
    for _ in range(2):
        r = client.post("/internal/v1/embed", json={"texts": ["a", "b"]}, headers=auth)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["model"] == FASTEMBED_MODEL
        assert [len(v) for v in body["vectors"]] == [384, 384]
        for v in body["vectors"]:
            assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-9)
    assert fake_fastembed["factory_calls"] == 1
    cache_dir = fake_fastembed["cache_dirs"][0]
    assert cache_dir.parts[-2:] == ("llm-gateway", "models") and cache_dir.is_dir()


def test_fastembed_cache_dir_override(
    client_factory: Callable[..., TestClient],
    auth: dict[str, str],
    fake_fastembed: dict[str, Any],
    tmp_path: Path,
) -> None:
    baked = tmp_path / "baked-model"
    client = client_factory(embed_backend="fastembed", fastembed_cache_dir=baked)
    assert client.post("/internal/v1/embed", json={"texts": ["a"]}, headers=auth).status_code == 200
    assert fake_fastembed["cache_dirs"] == [baked]


def test_fastembed_wrong_dimension_is_model_unavailable(
    client_factory: Callable[..., TestClient],
    auth: dict[str, str],
    fake_fastembed: dict[str, Any],
) -> None:
    fake_fastembed["model"] = _FakeModel(dim=512)
    r = client_factory(embed_backend="fastembed").post(
        "/internal/v1/embed", json={"texts": ["a"]}, headers=auth
    )
    assert r.status_code == 503 and r.json()["error"]["code"] == "MODEL_UNAVAILABLE"


def test_fastembed_load_failure_is_model_unavailable(
    client_factory: Callable[..., TestClient],
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(cache_dir: Path | None) -> Any:
        raise OSError("download failed")

    embeddings.reset_fastembed()
    monkeypatch.setattr(embeddings, "fastembed_factory", broken)
    r = client_factory(embed_backend="fastembed").post(
        "/internal/v1/embed", json={"texts": ["a"]}, headers=auth
    )
    assert r.status_code == 503 and "download failed" in r.json()["error"]["message"]
    embeddings.reset_fastembed()


@pytest.mark.skipif(
    os.environ.get("AM_TEST_FASTEMBED") != "1",
    reason="downloads the ~130 MB model; set AM_TEST_FASTEMBED=1 (needs the 'fastembed' extra)",
)
def test_real_fastembed_model(tmp_path: Path) -> None:
    pytest.importorskip("fastembed")
    embeddings.reset_fastembed()
    try:
        vectors = embeddings.fastembed_embeddings(
            ["How do I reset my password?", "Password reset steps", "Quarterly VAT deadlines"],
            tmp_path / "models",
        )
    finally:
        embeddings.reset_fastembed()
    assert [len(v) for v in vectors] == [384, 384, 384]
    for v in vectors:
        assert math.isclose(math.sqrt(sum(x * x for x in v)), 1.0, rel_tol=1e-6)
    assert _cos(vectors[0], vectors[1]) > _cos(vectors[0], vectors[2])


def test_mock_embedding_similarity_follows_shared_words() -> None:
    """Acceptance (P2-NG-03): texts with shared words are more similar than unrelated texts."""
    query = mock_embedding("how do I reset my password")
    related = mock_embedding("password reset instructions for your account")
    unrelated = mock_embedding("quarterly sales tax filing calendar")
    assert _cos(query, related) > _cos(query, unrelated) + 0.1


# --- OpenAI -------------------------------------------------------------------------


class APIError(Exception):
    """Mirrors the openai package's class names (the provider classifies errors by name)."""


class APIStatusError(APIError):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"status {status_code}")
        self.status_code = status_code


class APIConnectionError(APIError):
    pass


class _Obj:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


class _FakeOpenAI:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[dict[str, Any]] = []
        self.chat = _Obj(completions=_Obj(create=self._create))

    async def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return _Obj(
            choices=[_Obj(message=_Obj(content=out))],
            usage=_Obj(prompt_tokens=12, completion_tokens=3),
        )


def _openai(outcomes: list[Any]) -> tuple[OpenAIProvider, _FakeOpenAI, list[float]]:
    client = _FakeOpenAI(outcomes)
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    return OpenAIProvider("sk-x", client=client, sleep=sleep), client, sleeps


async def _complete(provider: Any, *, json_mode: bool = False) -> Any:
    return await provider.complete(
        model="m",
        system="be brief",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=50,
        temperature=0.2,
        json_mode=json_mode,
    )


async def test_openai_success_with_json_mode() -> None:
    provider, client, _ = _openai(['{"a": 1}'])
    result = await _complete(provider, json_mode=True)
    assert (result.content, result.input_tokens, result.output_tokens) == ('{"a": 1}', 12, 3)
    call = client.calls[0]
    assert call["messages"][0] == {"role": "system", "content": "be brief"}
    assert call["response_format"] == {"type": "json_object"}
    assert call["temperature"] == 0.2 and call["max_tokens"] == 50


async def test_openai_without_json_mode_sends_no_response_format() -> None:
    provider, client, _ = _openai(["hello"])
    await _complete(provider)
    assert "response_format" not in client.calls[0]


@pytest.mark.parametrize(
    "make_error",
    [lambda: APIStatusError(429), lambda: APIStatusError(503), lambda: APIConnectionError("x")],
)
async def test_openai_retries_then_succeeds(make_error: Callable[[], Exception]) -> None:
    provider, client, sleeps = _openai([make_error(), make_error(), "ok"])
    assert (await _complete(provider)).content == "ok"
    assert sleeps == [1.0, 4.0] and len(client.calls) == 3


async def test_openai_gives_up_with_provider_unavailable() -> None:
    provider, _, sleeps = _openai([APIStatusError(500) for _ in range(3)])
    with pytest.raises(ProviderUnavailable):
        await _complete(provider)
    assert sleeps == [1.0, 4.0]


async def test_openai_client_error_is_rejected_without_retry() -> None:
    provider, client, _ = _openai([APIStatusError(400)])
    with pytest.raises(ProviderRejected):
        await _complete(provider)
    assert len(client.calls) == 1


async def test_openai_unexpected_exceptions_propagate() -> None:
    provider, _, _ = _openai([ValueError("bug")])
    with pytest.raises(ValueError):
        await _complete(provider)


@pytest.mark.skipif(HAS_OPENAI, reason="the openai extra is installed")
def test_openai_without_the_extra() -> None:
    with pytest.raises(ProviderUnavailable):
        OpenAIProvider("sk-x")


# --- Ollama -------------------------------------------------------------------------


def _ollama(handler: Callable[[httpx.Request], httpx.Response]) -> OllamaProvider:
    return OllamaProvider(
        "http://ollama:11434/", transport=httpx.MockTransport(handler), sleep=_no_sleep
    )


async def test_ollama_success_and_json_format() -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/chat"
        seen.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "message": {"role": "assistant", "content": '{"x": 1}'},
                "prompt_eval_count": 20,
                "eval_count": 4,
            },
        )

    result = await _complete(_ollama(handler), json_mode=True)
    assert (result.content, result.input_tokens, result.output_tokens) == ('{"x": 1}', 20, 4)
    body = seen[0]
    assert body["format"] == "json" and body["stream"] is False
    assert body["options"] == {"temperature": 0.2, "num_predict": 50}
    assert body["messages"][0] == {"role": "system", "content": "be brief"}
    await _complete(_ollama(handler))
    assert "format" not in seen[1]


async def test_ollama_retries_5xx_then_succeeds() -> None:
    replies = iter([httpx.Response(503), httpx.Response(200, json={"message": {"content": "ok"}})])
    assert (await _complete(_ollama(lambda r: next(replies)))).content == "ok"


async def test_ollama_unreachable_is_provider_unavailable() -> None:
    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=req)

    with pytest.raises(ProviderUnavailable):
        await _complete(_ollama(down))


async def test_ollama_client_error_is_rejected() -> None:
    with pytest.raises(ProviderRejected):
        await _complete(_ollama(lambda r: httpx.Response(404, text="model not found")))


def test_chat_through_the_local_profile_uses_ollama_json_mode(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={"message": {"content": '{"answer": "yes"}'}})

    client = client_factory(providers={"ollama": _ollama(handler)}, llm_provider_mode="real")
    schema = {
        "type": "object",
        "required": ["answer"],
        "properties": {"answer": {"type": "string"}},
    }
    r = client.post(
        "/internal/v1/chat",
        json={
            "profile": "local",
            "messages": [{"role": "user", "content": "ok?"}],
            "response_schema": schema,
        },
        headers=auth,
    )
    assert r.status_code == 200, r.text
    assert r.json()["parsed"] == {"answer": "yes"} and r.json()["provider"] == "ollama"
    assert bodies[0]["format"] == "json"


def test_default_providers(settings_factory: Callable[..., Any]) -> None:
    providers = default_providers(settings_factory(ollama_url="http://ollama:11434"))
    assert isinstance(providers["ollama"], OllamaProvider)
    assert "anthropic" not in providers and "openai" not in providers
    providers = default_providers(settings_factory(openai_api_key="sk-x"))
    if HAS_OPENAI:  # pragma: no cover - the extra is not installed by default
        assert isinstance(providers["openai"], OpenAIProvider)
    else:
        assert "openai" not in providers  # extra missing → not configured → 503 on use
