from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from am_llm_gateway.app import create_app
from am_llm_gateway.providers import ProviderResult, ProviderUnavailable
from am_llm_gateway.settings import Settings
from fastapi.testclient import TestClient

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MODELS_YAML = """
profiles:
  fast:  {provider: anthropic, model: claude-haiku-5-5}
  smart: {provider: anthropic, model: claude-sonnet-5-5}
  local: {provider: ollama,    model: "llama3.1:8b"}
  mock:  {provider: mock,      model: mock-1}
prices:
  claude-haiku-5-5:  {input: 1000000, output: 5000000}
  claude-sonnet-5-5: {input: 3000000, output: 15000000}
  "llama3.1:8b":     {input: 0, output: 0}
  mock-1:            {input: 0, output: 0}
"""


class FakeProvider:
    """Returns queued outputs and records every call."""

    def __init__(self, outputs: Sequence[str | Exception], tokens: tuple[int, int] = (100, 10)):
        self.outputs = list(outputs)
        self.tokens = tokens
        self.calls: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> ProviderResult:
        self.calls.append(kwargs)
        out = self.outputs.pop(0) if self.outputs else ProviderUnavailable("no more outputs")
        if isinstance(out, Exception):
            raise out
        return ProviderResult(out, *self.tokens)


@pytest.fixture
def settings_factory(tmp_path: Path) -> Callable[..., Settings]:
    models = tmp_path / "models.yaml"
    models.write_text(MODELS_YAML)
    rules = tmp_path / "mock_rules.yaml"
    rules.write_text("rules: []\n")

    def make(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "internal_token": TOKEN,
            "data_dir": tmp_path / "data",
            "llm_models_path": models,
            "llm_mock_rules_path": rules,
        }
        values.update(overrides)
        return Settings(**values)

    return make


@pytest.fixture
def client_factory(
    settings_factory: Callable[..., Settings],
) -> Callable[..., TestClient]:
    def make(providers: dict[str, Any] | None = None, **overrides: Any) -> TestClient:
        return TestClient(create_app(settings_factory(**overrides), providers=providers or {}))

    return make


@pytest.fixture
def fake_provider() -> type[FakeProvider]:
    return FakeProvider


@pytest.fixture
def auth() -> dict[str, str]:
    return AUTH
