"""CP2 (docs/plan/10 §2): echo end to end through the real stack and the CLI."""

import pytest
from helpers import Session, cli, require_agent, require_broker, unique_email

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def echo_install() -> tuple[Session, dict]:  # type: ignore[type-arg]
    project = require_agent("echo")
    require_broker()
    import os

    admin_email = os.environ.get("AM_BOOTSTRAP_ADMIN_EMAIL", "admin@demo.local")
    admin_password = os.environ.get("AM_BOOTSTRAP_ADMIN_PASSWORD", "admin-password-1")
    login = cli("login", "--email", admin_email, env={"AGENTMKT_PASSWORD": admin_password})
    if login.returncode != 0:
        pytest.skip(f"agentmkt CLI not usable yet: {login.stderr[-300:]}")
    pub = cli("publish", str(project))
    assert pub.returncode == 0 or "VERSION_EXISTS" in pub.stdout + pub.stderr, pub.stderr
    buyer = Session()
    buyer.signup(unique_email("cp2-buyer"), ["buyer"])
    inst = buyer.post(
        "/api/v1/installations",
        json={
            "agent_slug": "echo",
            "mode": "ready_to_use",
            "config": {},
            "approved_permissions": ["input:ask", "llm:mock", "tool:helpdesk.list_tickets"],
        },
    )
    assert inst.status_code == 201, inst.text
    return buyer, inst.json()


def _run(buyer: Session, inst: dict, input: dict) -> str:  # type: ignore[type-arg]
    r = buyer.post(f"/api/v1/installations/{inst['id']}/runs", json={"input": input})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_ok(echo_install) -> None:  # type: ignore[no-untyped-def]
    buyer, inst = echo_install
    run = buyer.wait_for_run_state(_run(buyer, inst, {"behaviour": "ok"}), "succeeded")
    assert run["result"]["attempt"] == 1


def test_ask(echo_install) -> None:  # type: ignore[no-untyped-def]
    buyer, inst = echo_install
    run_id = _run(buyer, inst, {"behaviour": "ask"})
    req = buyer.wait_open_request(run_id)
    r = buyer.post(
        f"/api/v1/input-requests/{req['id']}/answer", json={"answer": {"choice": "approve"}}
    )
    assert r.status_code == 200
    buyer.wait_for_run_state(run_id, "succeeded")


def test_crash_retries_on_attempt_2(echo_install) -> None:  # type: ignore[no-untyped-def]
    buyer, inst = echo_install
    run = buyer.wait_for_run_state(
        _run(buyer, inst, {"behaviour": "crash"}), "succeeded", timeout=180
    )
    assert run["current_attempt"] == 2
