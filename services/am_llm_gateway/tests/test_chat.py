"""Chat, structured output, routing, cost and budget (docs/plan/06 §2.1-2.6; P1-NG-07)."""

import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from am_llm_gateway.providers import ProviderRejected, ProviderUnavailable
from fastapi.testclient import TestClient

SCHEMA = {
    "title": "Answer",
    "type": "object",
    "additionalProperties": False,
    "required": ["answer", "confidence"],
    "properties": {
        "answer": {"type": "string", "minLength": 1},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}
VALID = '{"answer": "yes", "confidence": 0.9}'


def chat(client: TestClient, auth: dict[str, str], profile: str = "fast", **extra: Any) -> Any:
    body: dict[str, Any] = {"profile": profile, "messages": [{"role": "user", "content": "hi"}]}
    body.update(extra)
    return client.post("/internal/v1/chat", json=body, headers=auth)


# --- structured output (06 §2.3) ----------------------------------------------


def test_valid_structured_output_first_try(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(["```json\n" + VALID + "\n```"])
    r = chat(
        client_factory({"anthropic": fake}, llm_provider_mode="real"),
        auth,
        response_schema=SCHEMA,
        messages=[
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "q"},
        ],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["parsed"] == {"answer": "yes", "confidence": 0.9}
    assert (body["model"], body["provider"]) == ("claude-haiku-5-5", "anthropic")
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["system"].startswith("You are helpful.\n\nRespond with a single JSON value")
    assert '"title": "Answer"' in call["system"]
    assert call["messages"] == [{"role": "user", "content": "q"}]
    assert call["model"] == "claude-haiku-5-5"


def test_repair_path_invalid_then_valid(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(['{"answer": ""}', VALID], tokens=(100, 10))
    r = chat(
        client_factory({"anthropic": fake}, llm_provider_mode="real"), auth, response_schema=SCHEMA
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["parsed"]["answer"] == "yes"
    assert body["usage"] == {"input_tokens": 200, "output_tokens": 20}  # both calls counted
    repair = fake.calls[1]["messages"]
    assert repair[-2] == {"role": "assistant", "content": '{"answer": ""}'}
    assert repair[-1]["role"] == "user"
    assert repair[-1]["content"].startswith("Your output was invalid: ")
    assert repair[-1]["content"].endswith("Return corrected JSON only.")
    assert "confidence" in repair[-1]["content"]


def test_invalid_twice_is_422_with_summed_usage(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(["not json", '{"answer": 3}'], tokens=(1000, 100))
    r = chat(
        client_factory({"anthropic": fake}, llm_provider_mode="real"), auth, response_schema=SCHEMA
    )
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "STRUCTURED_OUTPUT_INVALID"
    d = err["details"]
    assert d["raw"] == '{"answer": 3}'
    assert d["usage"] == {"input_tokens": 2000, "output_tokens": 200}
    # haiku prices in the test config: 1 $/Mtok in, 5 $/Mtok out
    assert d["cost_micros"] == 2000 + 1000
    assert (d["model"], d["provider"]) == ("claude-haiku-5-5", "anthropic")
    assert d["validation_errors"] and all(isinstance(e, str) for e in d["validation_errors"])
    assert len(fake.calls) == 2  # exactly one repair


def test_invalid_response_schema_is_validation_error(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    r = chat(client_factory(), auth, response_schema={"type": "nonsense"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_plain_text_without_schema(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(["hello there"])
    body = chat(client_factory({"anthropic": fake}, llm_provider_mode="real"), auth).json()
    assert (body["content"], body["parsed"]) == ("hello there", None)
    assert fake.calls[0]["system"] is None


# --- cost and budget (06 §2.2, §2.6) --------------------------------------------


def test_cost_computation(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    # sonnet: 3 $/Mtok in, 15 $/Mtok out → 1234 in, 567 out = 3702 + 8505 = 12207 micros
    fake = fake_provider(["ok"], tokens=(1234, 567))
    client = client_factory({"anthropic": fake}, llm_provider_mode="real")
    body = chat(client, auth, profile="smart").json()
    assert body["cost_micros"] == 12207
    assert body["latency_ms"] >= 0
    budget = client.get("/internal/v1/budget", headers=auth).json()
    assert budget["spent_micros"] == 12207
    assert budget["budget_micros"] == 50_000_000
    assert budget["month"] == time.strftime("%Y-%m", time.gmtime())


def test_cost_rounds_up(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(["ok"], tokens=(1, 1))  # 1 + 5 micro-micro... = 0.000006 $ → ceil = 6
    body = chat(client_factory({"anthropic": fake}, llm_provider_mode="real"), auth).json()
    assert body["cost_micros"] == 6


def test_budget_exceeded_before_calling_provider(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(["a", "b"], tokens=(1_000_000, 0))  # 1 $ per call
    client = client_factory(
        {"anthropic": fake}, llm_provider_mode="real", llm_monthly_budget_micros=1_000_000
    )
    assert chat(client, auth).status_code == 200
    r = chat(client, auth)
    assert r.status_code == 429 and r.json()["error"]["code"] == "BUDGET_EXCEEDED"
    assert len(fake.calls) == 1  # the provider was not called again
    # mock is exempt
    assert chat(client, auth, profile="mock").status_code == 200


def test_budget_file_is_atomic_json(
    client_factory: Callable[..., TestClient],
    fake_provider: Any,
    auth: dict[str, str],
    tmp_path: Path,
) -> None:
    fake = fake_provider(["a"], tokens=(1_000_000, 0))
    chat(client_factory({"anthropic": fake}, llm_provider_mode="real"), auth)
    files = list((tmp_path / "data" / "llm-gateway").glob("spend-*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text()) == {"spent_micros": 1_000_000}
    assert not list((tmp_path / "data" / "llm-gateway").glob(".*.tmp"))


# --- routing (06 §2.2) -------------------------------------------------------------


@pytest.mark.parametrize("profile", ["fast", "smart", "local", "mock"])
def test_mock_mode_routes_every_profile(
    client_factory: Callable[..., TestClient],
    fake_provider: Any,
    auth: dict[str, str],
    profile: str,
) -> None:
    fake = fake_provider([])
    r = chat(client_factory({"anthropic": fake}), auth, profile=profile)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["model"], body["provider"], body["cost_micros"], body["latency_ms"]) == (
        "mock-1",
        "mock",
        0,
        5,
    )
    assert body["content"] == "mock response"
    assert fake.calls == []


def test_mock_usage_formula(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    body = chat(client_factory(), auth, messages=[{"role": "user", "content": "abcdefghi"}]).json()
    assert body["usage"] == {"input_tokens": 3, "output_tokens": 4}  # ceil(9/4), ceil(13/4)


def test_mock_mode_structured_output_falls_back_to_minimal_instance(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    body = chat(client_factory(), auth, response_schema=SCHEMA).json()
    assert body["parsed"] == {"answer": "mock", "confidence": 0}


def test_unknown_profile_is_400(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    r = chat(client_factory(), auth, profile="turbo")
    assert r.status_code == 400 and r.json()["error"]["code"] == "UNKNOWN_PROFILE"


def test_real_mode_without_key_is_503(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    client = client_factory(llm_provider_mode="real")
    for profile in ("fast", "local"):
        r = chat(client, auth, profile=profile)
        assert r.status_code == 503 and r.json()["error"]["code"] == "MODEL_UNAVAILABLE"
    assert chat(client, auth, profile="mock").json()["provider"] == "mock"


def test_provider_errors_map_to_codes(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider([ProviderUnavailable("down"), ProviderRejected("bad")])
    client = client_factory({"anthropic": fake}, llm_provider_mode="real")
    assert chat(client, auth).json()["error"]["code"] == "MODEL_UNAVAILABLE"
    r = chat(client, auth)
    assert r.status_code == 502 and r.json()["error"]["code"] == "UPSTREAM_ERROR"


def test_profiles_endpoint(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    mock = client_factory().get("/internal/v1/profiles", headers=auth).json()
    assert mock["mode"] == "mock"
    assert {p["name"]: (p["provider"], p["model"]) for p in mock["profiles"]}["fast"] == (
        "mock",
        "mock-1",
    )
    real = (
        client_factory(llm_provider_mode="real").get("/internal/v1/profiles", headers=auth).json()
    )
    fast = next(p for p in real["profiles"] if p["name"] == "fast")
    assert fast == {
        "name": "fast",
        "provider": "anthropic",
        "model": "claude-haiku-5-5",
        "input_price_micros_per_mtok": 1000000,
        "output_price_micros_per_mtok": 5000000,
    }


# --- mock rules (06 §2.5) ------------------------------------------------------------

RULE = {"name": "per-run", "match": {"contains": ["hi"]}, "respond": {"text": "from run rules"}}


def test_global_rules_file_is_used_and_reloaded(
    client_factory: Callable[..., TestClient], auth: dict[str, str], tmp_path: Path
) -> None:
    rules = tmp_path / "mock_rules.yaml"
    rules.write_text("rules:\n  - {name: g, respond: {text: from global}}\n")
    client = client_factory()
    assert chat(client, auth).json()["content"] == "from global"
    rules.write_text("rules:\n  - {name: g2, respond: {text: changed}}\n")
    os.utime(rules, (time.time() + 5, time.time() + 5))
    assert chat(client, auth).json()["content"] == "changed"


def test_missing_global_rules_file(
    client_factory: Callable[..., TestClient], auth: dict[str, str], tmp_path: Path
) -> None:
    client = client_factory(llm_mock_rules_path=tmp_path / "nope.yaml")
    assert chat(client, auth).json()["content"] == "mock response"


def test_per_run_rules_selected_by_run_id(
    client_factory: Callable[..., TestClient], auth: dict[str, str], tmp_path: Path
) -> None:
    client = client_factory()
    run_id = str(uuid4())
    r = client.put(f"/internal/v1/mock-rules/runs/{run_id}", json={"rules": [RULE]}, headers=auth)
    assert r.status_code == 204
    assert (tmp_path / "data" / "llm-gateway" / "mock-rules" / f"{run_id}.json").exists()
    assert chat(client, auth, metadata={"run_id": run_id}).json()["content"] == "from run rules"
    assert (
        chat(client, auth, metadata={"run_id": str(uuid4())}).json()["content"] == "mock response"
    )
    assert chat(client, auth).json()["content"] == "mock response"


def test_per_run_rules_ignored_in_real_mode(
    client_factory: Callable[..., TestClient], fake_provider: Any, auth: dict[str, str]
) -> None:
    fake = fake_provider(["real answer"])
    client = client_factory({"anthropic": fake}, llm_provider_mode="real")
    run_id = str(uuid4())
    client.put(f"/internal/v1/mock-rules/runs/{run_id}", json={"rules": [RULE]}, headers=auth)
    assert chat(client, auth, metadata={"run_id": run_id}).json()["content"] == "real answer"
    # the mock profile in real mode uses only the global rules
    assert (
        chat(client, auth, profile="mock", metadata={"run_id": run_id}).json()["content"]
        == "mock response"
    )


def test_per_run_rules_expire_after_24h(
    client_factory: Callable[..., TestClient], auth: dict[str, str], tmp_path: Path
) -> None:
    client = client_factory()
    run_id = str(uuid4())
    client.put(f"/internal/v1/mock-rules/runs/{run_id}", json={"rules": [RULE]}, headers=auth)
    path = tmp_path / "data" / "llm-gateway" / "mock-rules" / f"{run_id}.json"
    old = time.time() - 25 * 3600
    os.utime(path, (old, old))
    assert chat(client, auth, metadata={"run_id": run_id}).json()["content"] == "mock response"
    assert not path.exists()


def test_per_run_rules_last_use_extends_life(
    client_factory: Callable[..., TestClient], auth: dict[str, str], tmp_path: Path
) -> None:
    client = client_factory()
    run_id = str(uuid4())
    client.put(f"/internal/v1/mock-rules/runs/{run_id}", json={"rules": [RULE]}, headers=auth)
    path = tmp_path / "data" / "llm-gateway" / "mock-rules" / f"{run_id}.json"
    old = time.time() - 23 * 3600
    os.utime(path, (old, old))
    assert chat(client, auth, metadata={"run_id": run_id}).json()["content"] == "from run rules"
    assert path.stat().st_mtime > old + 3600


def test_put_purges_expired_rule_files(
    client_factory: Callable[..., TestClient], auth: dict[str, str], tmp_path: Path
) -> None:
    client = client_factory()
    stale = str(uuid4())
    client.put(f"/internal/v1/mock-rules/runs/{stale}", json={"rules": [RULE]}, headers=auth)
    path = tmp_path / "data" / "llm-gateway" / "mock-rules" / f"{stale}.json"
    old = time.time() - 30 * 3600
    os.utime(path, (old, old))
    client.put(f"/internal/v1/mock-rules/runs/{uuid4()}", json={"rules": []}, headers=auth)
    assert not path.exists()


def test_put_rejects_invalid_rules(
    client_factory: Callable[..., TestClient], auth: dict[str, str]
) -> None:
    r = client_factory().put(
        f"/internal/v1/mock-rules/runs/{uuid4()}",
        json={"rules": [{"name": "x", "respond": {}}]},
        headers=auth,
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


# --- auth ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/internal/v1/chat"),
        ("POST", "/internal/v1/embed"),
        ("GET", "/internal/v1/profiles"),
        ("GET", "/internal/v1/budget"),
        ("PUT", f"/internal/v1/mock-rules/runs/{uuid4()}"),
    ],
)
def test_routes_require_internal_token(
    client_factory: Callable[..., TestClient], method: str, path: str
) -> None:
    r = client_factory().request(method, path, json={})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
