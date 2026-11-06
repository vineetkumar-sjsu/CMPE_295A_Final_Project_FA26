"""05 §9 test 8: 20 concurrent refunds against a cap that allows 3 → exactly 3 execute.

control-api is real here (VK's app on PostgreSQL via testcontainers, the same image as its own
tests), so the reservation really happens under the per-installation advisory lock.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from am_broker.testing import TOKEN, BrokerHarness
from sqlalchemy import create_engine, text

PG_IMAGE = (
    "pgvector/pgvector:0.8.7-pg16-trixie@sha256:"
    "c28c0b700f3f1b5eec14082b31ad6e7c8a566d14386323609c615315e7c0ffc8"
)


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    url = os.environ.get("AM_TEST_DATABASE_URL")
    if url:
        yield url
        return
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        PG_IMAGE, username="am", password="am", dbname="am", driver="psycopg"
    ) as pg:
        yield pg.get_connection_url()


def _seed(url: str, workspace_id: str, policy: dict[str, Any]) -> dict[str, str]:
    ids = {k: str(uuid.uuid4()) for k in ("tenant", "user", "agent", "version", "inst", "run")}
    manifest = {"slug": "race-agent", "resources": {"max_input_wait_s": 3600}}
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(text("INSERT INTO tenants (id, name) VALUES (:tenant, 't')"), ids)
        c.execute(
            text(
                "INSERT INTO users (id, tenant_id, email, display_name, roles, password_hash) "
                "VALUES (:user, :tenant, :email, 'u', ARRAY['buyer'], 'x')"
            ),
            {**ids, "email": f"{ids['user']}@example.com"},
        )
        c.execute(
            text(
                "INSERT INTO agents (id, slug, publisher_tenant_id, publisher_user_id, name, "
                "summary, description, category) VALUES (:agent, :slug, :tenant, :user, 'A', "
                "'s', 'd', 'support')"
            ),
            {**ids, "slug": f"race-{ids['agent'][:8]}"},
        )
        c.execute(
            text(
                "INSERT INTO agent_versions (id, agent_id, version, manifest, capabilities, "
                "modes, bundle_path, bundle_sha256, bundle_size_bytes) VALUES (:version, :agent, "
                "'1.0.0', CAST(:manifest AS jsonb), ARRAY['tool:stripe.create_refund'], "
                "ARRAY['ready_to_use'], 'x', 'x', 1)"
            ),
            {**ids, "manifest": json.dumps(manifest)},
        )
        c.execute(
            text(
                "INSERT INTO installations (id, tenant_id, agent_id, agent_version_id, mode, "
                "config, approved_permissions, sandbox_workspace_id, created_by_user_id, policy) "
                "VALUES (:inst, :tenant, :agent, :version, 'ready_to_use', '{}'::jsonb, "
                "ARRAY['tool:stripe.create_refund'], :ws, :user, CAST(:policy AS jsonb))"
            ),
            {**ids, "ws": workspace_id, "policy": json.dumps(policy)},
        )
        c.execute(
            text(
                "INSERT INTO runs (id, tenant_id, installation_id, agent_version_id, trigger, "
                "state, current_attempt) VALUES (:run, :tenant, :inst, :version, 'manual', "
                "'running', 1)"
            ),
            ids,
        )
        c.execute(
            text("INSERT INTO run_attempts (run_id, attempt, state) VALUES (:run, 1, 'running')"),
            ids,
        )
    engine.dispose()
    return ids


def test_twenty_concurrent_refunds_against_a_cap_of_three(database_url: str) -> None:
    from am_control.app import create_app as create_control
    from am_control.migrate import upgrade_head
    from am_control.settings import Settings as ControlSettings

    upgrade_head(database_url)
    control = create_control(
        ControlSettings(
            env="test",
            database_url=database_url,
            internal_token=TOKEN,
            platform_phase=2,
            db_pool_size=10,
            db_max_overflow=30,
        )
    )
    h = BrokerHarness(apps={"control": control})
    try:
        ws = h.create_workspace()
        charge = next(c for c in h.workspace_state(ws)["charges"] if c["amount_cents"] >= 3000)
        ids = _seed(database_url, ws, {"spend_cap_cents_per_day": 3000})
        token = _mint(h, ids)

        async def fire() -> list[httpx.Response]:
            async with httpx.AsyncClient(
                base_url=h.server.url, headers={"Authorization": f"Bearer {token}"}, timeout=60
            ) as c:
                return list(
                    await asyncio.gather(
                        *(
                            c.post(
                                "/sdk/v1/tools/stripe.create_refund",
                                json={
                                    "args": {
                                        "charge_id": charge["id"],
                                        "amount_cents": 1000,
                                        "reason": "requested_by_customer",
                                    },
                                    "idempotency_key": f"refund-{i}",
                                },
                            )
                            for i in range(20)
                        )
                    )
                )

        responses = asyncio.run(fire())
        codes = [r.status_code for r in responses]
        assert codes.count(200) == 3, [r.text for r in responses if r.status_code != 403]
        denied = [r.json()["error"] for r in responses if r.status_code == 403]
        assert len(denied) == 17
        assert {e["code"] for e in denied} == {"POLICY_DENIED"}
        assert {e["details"]["reason_code"] for e in denied} == {"SPEND_CAP_EXCEEDED"}

        state = h.workspace_state(ws)
        assert len(state["refunds"]) == 3
        refunded = next(c for c in state["charges"] if c["id"] == charge["id"])
        assert refunded["refunded_cents"] == 3000

        engine = create_engine(database_url)
        with engine.connect() as c:
            rows = c.execute(
                text("SELECT decision, status FROM tool_calls WHERE run_id = :run"), ids
            ).all()
        engine.dispose()
        assert sorted(map(tuple, rows)) == sorted(
            [("allow", "ok")] * 3 + [("deny", "not_executed")] * 17
        )
    finally:
        h.close()


def _mint(h: BrokerHarness, ids: dict[str, str]) -> str:
    r = h.internal.post(
        "/internal/v1/run-tokens",
        json={
            "run_id": ids["run"],
            "attempt": 1,
            "tenant_id": ids["tenant"],
            "installation_id": ids["inst"],
            "agent_version_id": ids["version"],
            "agent_slug": "race-agent",
            "mode": "ready_to_use",
            "capabilities": ["tool:stripe.create_refund"],
        },
    )
    r.raise_for_status()
    token: str = r.json()["token"]
    return token
