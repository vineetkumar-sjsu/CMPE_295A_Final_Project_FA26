"""Automated Phase 1 demo (docs/plan/10 §6) with the mock LLM: `make demo-p1-check`."""

import pytest
from helpers import Session, cli, require_agent, require_broker, require_phase, unique_email

pytestmark = pytest.mark.e2e


def test_phase1_demo() -> None:
    project = require_agent("support_triage")
    require_broker()
    require_phase(1)
    login = cli("login", "--email", "dev@demo.local", env={"AGENTMKT_PASSWORD": "demo-password-1"})
    if login.returncode != 0:
        pytest.skip(f"agentmkt CLI not usable yet: {login.stderr[-300:]}")
    pub = cli("publish", str(project))
    assert pub.returncode == 0 or "VERSION_EXISTS" in pub.stdout + pub.stderr, pub.stderr
    buyer = Session()
    buyer.signup(unique_email("p1-buyer"), ["buyer"])
    agents = buyer.get("/api/v1/catalog/agents", params={"q": "support"}).json()["items"]
    assert agents and agents[0]["slug"] == "support-triage"
    detail = buyer.get("/api/v1/catalog/agents/support-triage").json()
    caps = [p["capability"] for p in detail["manifest"]["permissions"]]
    inst = buyer.post(
        "/api/v1/installations",
        json={"agent_slug": "support-triage", "mode": "ready_to_use", "approved_permissions": caps},
    )
    assert inst.status_code == 201, inst.text
    run_id = buyer.post(f"/api/v1/installations/{inst.json()['id']}/runs", json={}).json()["id"]
    req = buyer.wait_open_request(run_id, timeout=120)
    assert req["preview"]["blocks"]
    buyer.post(f"/api/v1/input-requests/{req['id']}/answer", json={"answer": {"choice": "approve"}})
    run = buyer.wait_for_run_state(run_id, "succeeded", timeout=180)
    assert run["result"]["replied"] + run["result"]["escalated"] >= 1
    events = buyer.get(f"/api/v1/runs/{run_id}/events").json()["items"]
    assert any(e["type"] == "llm_call" for e in events)
    assert any(e["type"] == "tool_call" for e in events)
