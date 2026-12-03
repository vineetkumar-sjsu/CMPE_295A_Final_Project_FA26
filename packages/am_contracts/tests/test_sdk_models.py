"""Round-trip smoke tests for the P1-SP-00 contract models (docs/plan/05 §3, §5; 06 §3)."""

from datetime import UTC, datetime
from uuid import uuid4

from am_contracts.broker_internal import RunTokenRequest
from am_contracts.demo_saas import Customer, Ticket, WorkspaceState
from am_contracts.sdk_api import (
    ChatRequest,
    HandshakeRequest,
    HumanRequestCreate,
    Preview,
    PreviewKvBlock,
    PreviewKvItem,
)


def test_handshake_request_round_trip() -> None:
    req = HandshakeRequest(protocol="v1", sdk_version="0.1.0", agent_slug="support-triage")
    assert HandshakeRequest.model_validate_json(req.model_dump_json()) == req


def test_chat_request_rejects_unknown_fields() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ChatRequest.model_validate({"profile": "fast", "messages": [], "bogus": 1})


def test_human_request_create_uses_schema_alias() -> None:
    req = HumanRequestCreate.model_validate(
        {
            "key": "replies:abc123",
            "title": "Approve replies",
            "prompt": "Approve these replies?",
            "schema": {"type": "object"},
        }
    )
    assert req.schema_ == {"type": "object"}
    assert req.model_dump(by_alias=True)["schema"] == {"type": "object"}


def test_preview_block_discriminates_by_type() -> None:
    preview = Preview(blocks=[PreviewKvBlock(items=[PreviewKvItem(label="x", value="1")])])
    dumped = preview.model_dump()
    assert dumped["blocks"][0]["type"] == "kv"


def test_run_token_request_round_trip() -> None:
    req = RunTokenRequest(
        run_id=uuid4(),
        attempt=1,
        tenant_id=uuid4(),
        installation_id=uuid4(),
        agent_version_id=uuid4(),
        agent_slug="support-triage",
        mode="ready_to_use",
        capabilities=["llm:fast", "tool:helpdesk.list_tickets"],
    )
    assert req.ttl_s == 7200


def test_workspace_state_round_trip() -> None:
    now = datetime.now(UTC)
    state = WorkspaceState(
        workspace_id="ws_0123456789abcdef",
        dataset="default",
        created_at=now,
        customers=[Customer(id="cus_1", email="a@example.com", name="A", created_at=now)],
        tickets=[
            Ticket(
                id="t-1001",
                subject="Help",
                body="...",
                requester_email="a@example.com",
                requester_name="A",
                created_at=now,
                updated_at=now,
            )
        ],
    )
    restored = WorkspaceState.model_validate_json(state.model_dump_json())
    assert restored.customers[0].email == "a@example.com"
    assert restored.tickets[0].status == "open"
