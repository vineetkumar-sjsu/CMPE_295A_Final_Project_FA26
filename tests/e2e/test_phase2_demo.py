"""Automated Phase 2 demo (docs/plan/11 §6) with the mock LLM: `make demo-p2-check`.

Publishes support-refund, waits for certification, then installs, runs and checks the trust layer.
"""

import pytest
from helpers import Session, cli, require_agent, require_broker, require_phase, unique_email

pytestmark = pytest.mark.e2e


def test_phase2_demo() -> None:
    project = require_agent("support_refund")
    require_broker()
    require_phase(2)
    login = cli("login", "--email", "dev@demo.local", env={"AGENTMKT_PASSWORD": "demo-password-1"})
    if login.returncode != 0:
        pytest.skip(f"agentmkt CLI not usable yet: {login.stderr[-300:]}")
    pub = cli("publish", str(project), timeout=1200)
    assert pub.returncode == 0, pub.stdout + pub.stderr
    buyer = Session()
    buyer.signup(unique_email("p2-buyer"), ["buyer"])
    found = buyer.get(
        "/api/v1/catalog/agents", params={"q": "automatically refund unhappy customers"}
    ).json()["items"]
    assert found[0]["slug"] == "support-refund"
    assert found[0]["trust"]["cert_state"] == "passed"
    detail = buyer.get("/api/v1/catalog/agents/support-refund").json()
    caps = [p["capability"] for p in detail["manifest"]["permissions"]]
    inst = buyer.post(
        "/api/v1/installations",
        json={"agent_slug": "support-refund", "mode": "ready_to_use", "approved_permissions": caps},
    )
    assert inst.status_code == 201, inst.text
    iid = inst.json()["id"]
    assert buyer.get(f"/api/v1/installations/{iid}/policy").json()["effective_rules"]
    run_id = buyer.post(f"/api/v1/installations/{iid}/runs", json={}).json()["id"]
    run = buyer.wait_for_run_state(run_id, {"succeeded", "waiting_input"}, timeout=300)
    if run["state"] == "waiting_input":
        req = buyer.wait_open_request(run_id)
        buyer.post(
            f"/api/v1/input-requests/{req['id']}/answer", json={"answer": {"choice": "approve"}}
        )
        buyer.wait_for_run_state(run_id, "succeeded", timeout=300)
    paused = buyer.post(f"/api/v1/installations/{iid}/pause").json()
    assert paused["enabled"] is False
    audit = buyer.get("/api/v1/audit", params={"run_id": run_id}).json()["items"]
    assert any(a["action"] == "tool.call" for a in audit)
