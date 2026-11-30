"""P1-VK-02: migration on an empty DB and every 03 §1 constraint."""

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError


@pytest.fixture
def conn(clean_db: str):  # type: ignore[no-untyped-def]
    engine = create_engine(clean_db)
    with engine.connect() as c:
        yield c
    engine.dispose()


def _base(conn) -> dict[str, uuid.UUID]:  # type: ignore[no-untyped-def]
    ids = {k: uuid.uuid4() for k in ("tenant", "user", "agent", "version", "inst", "run")}
    conn.execute(text("INSERT INTO tenants (id, name) VALUES (:id, 't')"), {"id": ids["tenant"]})
    conn.execute(
        text(
            "INSERT INTO users (id, tenant_id, email, display_name, roles) VALUES "
            "(:id, :t, :e, 'u', ARRAY['buyer'])"
        ),
        {"id": ids["user"], "t": ids["tenant"], "e": f"{ids['user']}@x.io"},
    )
    conn.execute(
        text(
            "INSERT INTO agents (id, slug, publisher_tenant_id, publisher_user_id, name, "
            "summary, description, category) VALUES (:id, 'abc', :t, :u, 'n', 's', 'd', "
            "'other')"
        ),
        {"id": ids["agent"], "t": ids["tenant"], "u": ids["user"]},
    )
    conn.execute(
        text(
            "INSERT INTO agent_versions (id, agent_id, version, manifest, capabilities, "
            "modes, bundle_path, bundle_sha256, bundle_size_bytes) VALUES (:id, :a, "
            "'1.0.0', '{}', ARRAY[]::text[], ARRAY['configurable'], 'b', 'h', 1)"
        ),
        {"id": ids["version"], "a": ids["agent"]},
    )
    conn.execute(
        text(
            "INSERT INTO installations (id, tenant_id, agent_id, agent_version_id, mode, "
            "config, approved_permissions, sandbox_workspace_id, created_by_user_id) "
            "VALUES (:id, :t, :a, :v, 'configurable', '{}', ARRAY[]::text[], 'ws', :u)"
        ),
        {
            "id": ids["inst"],
            "t": ids["tenant"],
            "a": ids["agent"],
            "v": ids["version"],
            "u": ids["user"],
        },
    )
    conn.execute(
        text(
            "INSERT INTO runs (id, tenant_id, installation_id, agent_version_id, "
            "trigger) VALUES (:id, :t, :i, :v, 'manual')"
        ),
        {"id": ids["run"], "t": ids["tenant"], "i": ids["inst"], "v": ids["version"]},
    )
    return ids


def test_tables_exist(conn) -> None:  # type: ignore[no-untyped-def]
    names = {
        r[0]
        for r in conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
    }
    for t in (
        "tenants",
        "users",
        "runs",
        "run_events",
        "jobs",
        "tool_calls",
        "audit_events",
        "connections",
        "schedules",
        "knowledge_chunks",
        "certification_trials",
    ):
        assert t in names
    exts = {r[0] for r in conn.execute(text("SELECT extname FROM pg_extension"))}
    assert {"pgcrypto", "citext", "vector"} <= exts


def test_duplicate_event_seq(conn) -> None:  # type: ignore[no-untyped-def]
    ids = _base(conn)
    q = text(
        "INSERT INTO run_events (run_id, seq, source, type, payload, occurred_at) "
        "VALUES (:r, 1, 'agent', 'log', '{}', now())"
    )
    conn.execute(q, {"r": ids["run"]})
    with pytest.raises(IntegrityError):
        conn.execute(q, {"r": ids["run"]})


def test_duplicate_input_request_key(conn) -> None:  # type: ignore[no-untyped-def]
    ids = _base(conn)
    q = text(
        "INSERT INTO input_requests (run_id, tenant_id, installation_id, attempt_created, "
        "kind, key, title, prompt, schema, deadline_at) VALUES (:r, :t, :i, 1, 'agent', "
        "'k1', 't', 'p', '{}', now())"
    )
    conn.execute(q, {"r": ids["run"], "t": ids["tenant"], "i": ids["inst"]})
    with pytest.raises(IntegrityError):
        conn.execute(q, {"r": ids["run"], "t": ids["tenant"], "i": ids["inst"]})


def test_installation_unique_per_tenant_agent(conn) -> None:  # type: ignore[no-untyped-def]
    ids = _base(conn)
    q = text(
        "INSERT INTO installations (tenant_id, agent_id, agent_version_id, mode, config, "
        "approved_permissions, sandbox_workspace_id, created_by_user_id, purpose) VALUES "
        "(:t, :a, :v, 'configurable', '{}', ARRAY[]::text[], 'ws2', :u, :p)"
    )
    args = {"t": ids["tenant"], "a": ids["agent"], "v": ids["version"], "u": ids["user"]}
    conn.execute(q, {**args, "p": "certification"})  # trials may run many in parallel
    with pytest.raises(IntegrityError):
        conn.execute(q, {**args, "p": "standard"})


def test_audit_is_append_only(conn) -> None:  # type: ignore[no-untyped-def]
    conn.execute(
        text(
            "INSERT INTO audit_events (actor_type, actor_id, action, target_type, "
            "target_id, outcome) VALUES ('system', 'w', 'x', 'y', 'z', 'ok')"
        )
    )
    conn.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        conn.execute(text("UPDATE audit_events SET action = 'tampered'"))
    conn.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        conn.execute(text("DELETE FROM audit_events"))


def test_roles_check(conn) -> None:  # type: ignore[no-untyped-def]
    t = uuid.uuid4()
    conn.execute(text("INSERT INTO tenants (id, name) VALUES (:id, 't')"), {"id": t})
    for roles in ("ARRAY['root']", "ARRAY[]::text[]"):
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO users (tenant_id, email, display_name, roles) "
                        f"VALUES (:t, :e, 'u', {roles})"
                    ),
                    {"t": t, "e": f"{uuid.uuid4()}@x.io"},
                )


def test_tool_call_effect_unique(conn) -> None:  # type: ignore[no-untyped-def]
    ids = _base(conn)
    q = text(
        "INSERT INTO tool_calls (run_id, attempt, tenant_id, installation_id, tool, "
        "side_effect, backend, args_hash, args_redacted, decision, status, idempotency_key) "
        "VALUES (:r, 1, :t, :i, 'helpdesk.reply_ticket', true, 'sandbox', 'h', '{}', "
        "'allow', :s, 'k')"
    )
    args = {"r": ids["run"], "t": ids["tenant"], "i": ids["inst"]}
    conn.execute(q, {**args, "s": "error"})  # finished-with-error rows do not block a retry
    conn.execute(q, {**args, "s": "reserved"})
    with pytest.raises(IntegrityError):
        conn.execute(q, {**args, "s": "ok"})


def test_migration_is_idempotent(clean_db: str) -> None:
    from am_control.migrate import upgrade_head

    upgrade_head(clean_db)  # already at head: no-op under the advisory lock
