"""Internal API for the broker (docs/plan/04 §3). Service-token auth."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

from am_common.errors import ApiError
from am_contracts import control_internal as ci
from am_contracts.policy import Policy
from am_policy import PolicyStats, day_bounds
from am_policy import evaluate as evaluate_policy
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext, ctx, db
from am_control.services import knowledge as knowledge_svc
from am_control.services.catalog_tools import Tool
from am_control.services.core import (
    add_events,
    advisory_xact_lock,
    audit,
    enqueue,
    platform_event,
    utcnow,
)
from am_control.services.input_requests import create_or_reopen
from am_control.services.installations import schema_errors
from am_control.services.runs import (
    TERMINAL,
    finish_attempt,
    finish_attempt_and_maybe_retry,
    get_attempt,
    lock_run,
    transition,
)

router = APIRouter(prefix="/internal/v1", tags=["internal"])

AGENT_EVENT_TYPES = frozenset({"log", "progress", "metric", "artifact"})


async def _run_or_404(session: AsyncSession, run_id: uuid.UUID, *, lock: bool) -> m.Run:
    run = await lock_run(session, run_id) if lock else await session.get(m.Run, run_id)
    if run is None:
        raise ApiError(404, "NOT_FOUND", "Run not found")
    return run


def _check_attempt(run: m.Run, attempt: int) -> None:
    if attempt != run.current_attempt:
        raise ApiError(409, "ATTEMPT_SUPERSEDED", "This attempt is no longer current")


# ---------------------------------------------------------------- attempts (§3.1)


async def _start_response(
    session: AsyncSession, run: m.Run, attempt: int
) -> ci.AttemptStartResponse:
    inst = await session.get(m.Installation, run.installation_id)
    version = await session.get(m.AgentVersion, run.agent_version_id)
    assert inst is not None and version is not None
    agent = await session.get(m.Agent, version.agent_id)
    assert agent is not None
    res = version.manifest.get("resources") or {}
    return ci.AttemptStartResponse(
        run=ci.AttemptRunInfo(
            id=run.id,
            attempt=attempt,
            trigger=run.trigger,
            installation_id=run.installation_id,
            tenant_id=run.tenant_id,
            agent_slug=agent.slug,
            agent_version=version.version,
            created_at=run.created_at,
            parent_run_id=run.parent_run_id,
            input=run.input,
        ),
        config=inst.config,
        mode=inst.mode,
        limits=ci.AttemptLimits(
            active_timeout_s=int(res.get("active_timeout_s", 600)),
            max_input_wait_s=int(res.get("max_input_wait_s", 86400)),
            active_seconds_used=run.active_seconds_used,
        ),
    )


@router.post("/runs/{run_id}/attempts/{attempt}/start", response_model=ci.AttemptStartResponse)
async def attempt_start(
    run_id: uuid.UUID,
    attempt: int,
    body: ci.AttemptStartRequest,
    session: AsyncSession = Depends(db),
) -> ci.AttemptStartResponse:
    run = await _run_or_404(session, run_id, lock=True)
    _check_attempt(run, attempt)
    if run.state == "cancelling" or run.state in TERMINAL:
        raise ApiError(409, "RUN_CANCELLED", "The run is cancelled or finished")
    att = await get_attempt(session, run_id, attempt)
    if att is None:
        raise ApiError(404, "NOT_FOUND", "Attempt not found")
    if run.state == "preparing" and att.state == "preparing":
        now = utcnow()
        att.state = "running"
        att.started_at = now
        att.last_heartbeat_at = now
        await session.flush()
        await transition(
            session, run, "running", reason="attempt_started", actor=("agent", str(run.id)), now=now
        )
        await platform_event(
            session, run.id, "attempt_started", {"attempt": attempt}, attempt=attempt
        )
        await session.commit()
    elif att.state != "running":
        raise ApiError(409, "CONFLICT", f"Attempt is {att.state}")
    return await _start_response(session, run, attempt)


@router.post("/runs/{run_id}/attempts/{attempt}/heartbeat", response_model=ci.HeartbeatResponse)
async def heartbeat(
    run_id: uuid.UUID, attempt: int, body: ci.HeartbeatRequest, session: AsyncSession = Depends(db)
) -> ci.HeartbeatResponse:
    run = await _run_or_404(session, run_id, lock=False)
    _check_attempt(run, attempt)
    await session.execute(
        update(m.RunAttempt)
        .where(
            m.RunAttempt.run_id == run_id,
            m.RunAttempt.attempt == attempt,
            m.RunAttempt.state != "finished",
        )
        .values(last_heartbeat_at=utcnow())
    )
    inst = await session.get(m.Installation, run.installation_id)
    await session.commit()
    cancel = run.cancel_requested_at is not None or not (inst and inst.enabled)
    return ci.HeartbeatResponse(cancel_requested=cancel or run.state in TERMINAL)


@router.post("/runs/{run_id}/attempts/{attempt}/events", response_model=ci.EventsResponse)
async def events(
    run_id: uuid.UUID, attempt: int, body: ci.EventsRequest, session: AsyncSession = Depends(db)
) -> ci.EventsResponse:
    run = await _run_or_404(session, run_id, lock=False)
    _check_attempt(run, attempt)
    rejected: list[ci.RejectedEvent] = []
    ids = [e.client_event_id for e in body.events]
    seen = {
        r[0]
        for r in (
            await session.execute(
                select(m.RunEvent.client_event_id).where(
                    m.RunEvent.run_id == run_id, m.RunEvent.client_event_id.in_(ids)
                )
            )
        ).all()
    }
    batch: list[dict[str, Any]] = []
    batch_ids: set[str] = set()
    for ev in body.events:
        problem = _validate_agent_event(ev)
        if problem:
            rejected.append(
                ci.RejectedEvent(
                    client_event_id=ev.client_event_id, code=problem[0], message=problem[1]
                )
            )
            continue
        if ev.client_event_id in seen or ev.client_event_id in batch_ids:
            continue  # duplicate: accepted idempotently
        batch_ids.add(ev.client_event_id)
        batch.append(
            {
                "source": "agent",
                "type": ev.type,
                "payload": ev.payload,
                "attempt": attempt,
                "client_event_id": ev.client_event_id,
                "occurred_at": ev.occurred_at,
            }
        )
    await add_events(session, run_id, batch)
    await session.commit()
    return ci.EventsResponse(accepted=len(body.events) - len(rejected), rejected=rejected)


_EVENT_SCHEMAS: dict[str, dict[str, Any]] = {
    "log": {
        "type": "object",
        "required": ["level", "message"],
        "properties": {
            "level": {"enum": ["debug", "info", "warning", "error"]},
            "message": {"type": "string", "maxLength": 4000},
            "fields": {"type": "object"},
        },
    },
    "progress": {
        "type": "object",
        "required": ["message"],
        "properties": {
            "percent": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
            "message": {"type": "string", "maxLength": 500},
        },
    },
    "metric": {
        "type": "object",
        "required": ["name", "value"],
        "properties": {
            "name": {"type": "string", "minLength": 1, "maxLength": 120},
            "value": {"type": "number"},
            "unit": {"type": ["string", "null"], "maxLength": 32},
        },
    },
    "artifact": {
        "type": "object",
        "required": ["name", "media_type", "content"],
        "properties": {
            "name": {"type": "string", "maxLength": 200},
            "media_type": {"enum": ["text/plain", "text/markdown", "application/json", "text/csv"]},
            "content": {"type": "string", "maxLength": 65536},
        },
    },
}


def _validate_agent_event(ev: ci.AgentEventIn) -> tuple[str, str] | None:
    """Agent event payloads per docs/plan/07 §4 (run-event schema, agent types only)."""
    if ev.type not in AGENT_EVENT_TYPES:
        return "EVENT_TYPE_NOT_ALLOWED", f"agents may not send '{ev.type}' events"
    errors = schema_errors(_EVENT_SCHEMAS[ev.type], ev.payload)
    if errors:
        return "VALIDATION_ERROR", f"{errors[0]['path']}: {errors[0]['message']}"
    return None


@router.post("/runs/{run_id}/attempts/{attempt}/result", response_model=ci.ResultResponse)
async def result(
    run_id: uuid.UUID, attempt: int, body: ci.ResultRequest, session: AsyncSession = Depends(db)
) -> ci.ResultResponse:
    run = await _run_or_404(session, run_id, lock=True)
    _check_attempt(run, attempt)
    att = await get_attempt(session, run_id, attempt)
    if att is None:
        raise ApiError(404, "NOT_FOUND", "Attempt not found")
    if att.state == "finished" or run.state in TERMINAL:
        return ci.ResultResponse(recorded=False, state=run.state)
    version = await session.get(m.AgentVersion, run.agent_version_id)
    assert version is not None
    status, error = body.status, body.error
    if status == "succeeded":
        schema = version.manifest.get("result_schema")
        if schema and schema_errors(schema, body.result if body.result is not None else {}):
            status = "failed"
            error = ci.ResultError(
                code="RESULT_INVALID",
                message="Result does not match the result schema",
                retryable=False,
            )
    now = utcnow()
    if status == "succeeded" and run.state != "cancelling":
        await finish_attempt(session, run, att, "succeeded", None, now=now)
        await transition(
            session,
            run,
            "succeeded",
            reason="result",
            actor=("agent", str(run.id)),
            now=now,
            extra={"result": body.result},
        )
        if att.container_ref:
            await enqueue(
                session,
                "cleanup_container",
                {"container_ref": att.container_ref},
                run_at=now + timedelta(seconds=60),
                dedupe_key=f"cleanup:{att.container_ref}",
            )
    else:
        err = error or ci.ResultError(
            code="AGENT_ERROR", message="Agent reported failure", retryable=False
        )
        outcome = "cancelled" if run.state == "cancelling" else "failed"
        await finish_attempt_and_maybe_retry(
            session,
            run,
            att,
            outcome,
            err.code,
            err.retryable and outcome == "failed",
            error_message=err.message,
            now=now,
            cleanup_delay_s=60,
            actor=("agent", str(run.id)),
        )
    await session.commit()
    return ci.ResultResponse(recorded=True, state=run.state)


@router.get("/runs/{run_id}/status", response_model=ci.RunStatusResponse)
async def status(run_id: uuid.UUID, session: AsyncSession = Depends(db)) -> ci.RunStatusResponse:
    run = await _run_or_404(session, run_id, lock=False)
    inst = await session.get(m.Installation, run.installation_id)
    assert inst is not None
    return ci.RunStatusResponse(
        state=run.state,
        current_attempt=run.current_attempt,
        cancel_requested=run.cancel_requested_at is not None,
        installation_enabled=inst.enabled,
        installation_id=inst.id,
        tenant_id=run.tenant_id,
    )


# ---------------------------------------------------------------- input requests & actions (§3.2)


@router.post("/runs/{run_id}/input-requests", response_model=ci.InputRequestCreated)
async def create_input_request(
    run_id: uuid.UUID,
    body: ci.InputRequestCreate,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> ci.InputRequestCreated:
    req, created = await create_or_reopen(
        session, run_id, body, public_base_url=c.settings.public_base_url
    )
    await session.commit()
    return ci.InputRequestCreated(
        id=req.id,
        state=req.state,
        answer=req.answer,
        deadline_at=req.deadline_at,
        created=created,
    )


def _status(req: m.InputRequest) -> ci.InputRequestStatus:
    return ci.InputRequestStatus(
        id=req.id,
        state=req.state,
        answer=req.answer,
        deadline_at=req.deadline_at,
    )


@router.get("/runs/{run_id}/input-requests/by-key/{key}", response_model=ci.InputRequestStatus)
async def input_request_by_key(
    run_id: uuid.UUID, key: str, session: AsyncSession = Depends(db)
) -> ci.InputRequestStatus:
    req = (
        await session.execute(
            select(m.InputRequest).where(m.InputRequest.run_id == run_id, m.InputRequest.key == key)
        )
    ).scalar_one_or_none()
    if req is None:
        raise ApiError(404, "NOT_FOUND", "Input request not found")
    return _status(req)


@router.get("/runs/{run_id}/input-requests/{request_id}", response_model=ci.InputRequestStatus)
async def wait_input_request(
    run_id: uuid.UUID,
    request_id: uuid.UUID,
    wait: int = Query(0, ge=0, le=25),
    c: AppContext = Depends(ctx),
) -> ci.InputRequestStatus:
    """Long poll. Each poll uses its own short session; no connection is held while sleeping."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    while True:
        async with c.sessionmaker() as session:
            req = (
                await session.execute(
                    select(m.InputRequest).where(
                        m.InputRequest.id == request_id, m.InputRequest.run_id == run_id
                    )
                )
            ).scalar_one_or_none()
        if req is None:
            raise ApiError(404, "NOT_FOUND", "Input request not found")
        if req.state != "open" or loop.time() >= deadline:
            return _status(req)
        await asyncio.sleep(min(0.5, max(0.0, deadline - loop.time())))


@router.post("/runs/{run_id}/actions/claim", response_model=ci.ActionClaimResponse)
async def action_claim(
    run_id: uuid.UUID, body: ci.ActionClaimRequest, session: AsyncSession = Depends(db)
) -> ci.ActionClaimResponse:
    run = await _run_or_404(session, run_id, lock=False)
    _check_attempt(run, body.attempt)
    await session.execute(
        insert(m.IdempotencyAction)
        .values(
            id=uuid.uuid4(),
            run_id=run_id,
            key=body.key,
            state="claimed",
            claim_token=body.claim_token,
            claimed_attempt=body.attempt,
        )
        .on_conflict_do_nothing(index_elements=["run_id", "key"])
    )
    row = (
        await session.execute(
            select(m.IdempotencyAction).where(
                m.IdempotencyAction.run_id == run_id, m.IdempotencyAction.key == body.key
            )
        )
    ).scalar_one()
    await session.commit()
    if row.state == "completed":
        return ci.ActionClaimResponse(status="completed", result=row.result)
    if row.claim_token == body.claim_token:
        return ci.ActionClaimResponse(status="claimed", result=None)
    return ci.ActionClaimResponse(status="in_doubt", result=None)


@router.post("/runs/{run_id}/actions/complete", response_model=ci.ActionCompleteResponse)
async def action_complete(
    run_id: uuid.UUID, body: ci.ActionCompleteRequest, session: AsyncSession = Depends(db)
) -> ci.ActionCompleteResponse:
    run = await _run_or_404(session, run_id, lock=False)
    _check_attempt(run, body.attempt)
    row = (
        await session.execute(
            select(m.IdempotencyAction)
            .where(m.IdempotencyAction.run_id == run_id, m.IdempotencyAction.key == body.key)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Action was never claimed")
    if row.state == "completed":
        return ci.ActionCompleteResponse(status="completed")
    if row.claim_token != body.claim_token and not body.force:
        raise ApiError(409, "CONFLICT", "Claim token does not match; pass force to resume")
    row.state = "completed"
    row.result = body.result
    row.completed_at = utcnow()
    await session.commit()
    return ci.ActionCompleteResponse(status="completed")


# ---------------------------------------------------------------- usage, tool calls (§3.3)


@router.post("/usage/llm", status_code=204)
async def usage_llm(body: ci.LlmUsageIn, session: AsyncSession = Depends(db)) -> Response:
    run = await _run_or_404(session, body.run_id, lock=False)
    session.add(
        m.LlmUsage(
            run_id=run.id,
            tenant_id=run.tenant_id,
            installation_id=run.installation_id,
            profile=body.profile,
            provider=body.provider,
            model=body.model,
            input_tokens=body.input_tokens,
            output_tokens=body.output_tokens,
            cost_micros=body.cost_micros,
            latency_ms=body.latency_ms,
        )
    )
    await platform_event(
        session,
        run.id,
        "llm_call",
        {
            "profile": body.profile,
            "provider": body.provider,
            "model": body.model,
            "input_tokens": body.input_tokens,
            "output_tokens": body.output_tokens,
            "cost_micros": body.cost_micros,
            "latency_ms": body.latency_ms,
        },
        attempt=body.attempt,
    )
    await session.commit()
    return Response(status_code=204)


def _audit_outcome(decision: str, status: str) -> str:
    if decision in ("deny", "rejected"):
        return "denied"
    return "error" if status in ("error", "in_doubt") else "ok"


async def _emit_tool_call(
    session: AsyncSession, tc: m.ToolCall, *, reason: str | None = None
) -> None:
    await platform_event(
        session,
        tc.run_id,
        "tool_call",
        {
            "tool": tc.tool,
            "decision": tc.decision,
            "status": tc.status,
            "error_code": tc.error_code,
            "args_redacted": tc.args_redacted,
            "backend": tc.backend,
        },
        attempt=tc.attempt,
    )
    details: dict[str, Any] = {
        "tool": tc.tool,
        "tool_call_id": str(tc.id),
        "decision": tc.decision,
        "status": tc.status,
    }
    if tc.error_code or reason:
        details["error_code"] = tc.error_code or reason
    await audit(
        session,
        action="tool.call",
        actor_type="agent",
        actor_id=str(tc.run_id),
        target_type="tool",
        target_id=tc.tool,
        tenant_id=tc.tenant_id,
        run_id=tc.run_id,
        outcome=_audit_outcome(tc.decision, tc.status),
        details=details,
    )


@router.post("/tool-calls", status_code=201, response_model=ci.ToolCallCreated)
async def record_tool_call(
    body: ci.ToolCallIn, session: AsyncSession = Depends(db)
) -> ci.ToolCallCreated:
    run = await _run_or_404(session, body.run_id, lock=False)
    tc = m.ToolCall(
        id=uuid.uuid4(),
        run_id=run.id,
        attempt=body.attempt,
        tenant_id=run.tenant_id,
        installation_id=run.installation_id,
        tool=body.tool,
        side_effect=body.side_effect,
        backend=body.backend,
        args_hash=body.args_hash,
        args_redacted=body.args_redacted,
        facts=body.facts,
        decision=body.decision,
        status=body.status,
        error_code=body.error_code,
        amount_cents=body.amount_cents,
        idempotency_key=body.idempotency_key,
        latency_ms=body.latency_ms,
        finished_at=utcnow() if body.status in ("ok", "error") else None,
    )
    session.add(tc)
    await session.flush()
    await _emit_tool_call(session, tc)
    await session.commit()
    return ci.ToolCallCreated(tool_call_id=tc.id)


@router.post("/tool-calls/{tool_call_id}/finish", status_code=204)
async def finish_tool_call(
    tool_call_id: uuid.UUID, body: ci.ToolCallFinish, session: AsyncSession = Depends(db)
) -> Response:
    tc = (
        await session.execute(
            select(m.ToolCall).where(m.ToolCall.id == tool_call_id).with_for_update()
        )
    ).scalar_one_or_none()
    if tc is None:
        raise ApiError(404, "NOT_FOUND", "Tool call not found")
    if tc.status == body.status:
        return Response(status_code=204)  # idempotent repeat
    if tc.status not in ("reserved", "in_doubt"):
        raise ApiError(409, "CONFLICT", f"Tool call is {tc.status}")
    tc.status = body.status
    tc.error_code = body.error_code
    tc.latency_ms = body.latency_ms
    tc.finished_at = utcnow()
    await session.flush()
    await _emit_tool_call(session, tc)
    await session.commit()
    return Response(status_code=204)


@router.get(
    "/installations/{installation_id}/backends/{connector}", response_model=ci.BackendResponse
)
async def backends(
    installation_id: uuid.UUID,
    connector: str,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> ci.BackendResponse:
    inst = await session.get(m.Installation, installation_id)
    if inst is None or inst.deleted_at is not None:
        raise ApiError(404, "NOT_FOUND", "Installation not found")
    if not inst.enabled:
        raise ApiError(409, "INSTALLATION_DISABLED", "The installation is paused")
    known = c.catalog.connectors.get(connector)
    if connector == "tax" or (known is not None and known.local):
        return ci.BackendResponse(backend="local", workspace_id=None, secret=None)
    live = connector == "stripe" or (known is not None and known.live_backend)
    if live and inst.mode == "configurable":
        row = (
            await session.execute(
                select(m.Connection, m.Secret)
                .join(m.Secret, m.Secret.id == m.Connection.secret_id)
                .where(
                    m.Connection.tenant_id == inst.tenant_id,
                    m.Connection.connector == connector,
                    m.Connection.status == "active",
                )
            )
        ).first()
        if row is None:
            raise ApiError(
                409, "NEEDS_CONNECTION", f"Connect {connector} first", {"connector": connector}
            )
        _conn, secret = row
        import base64

        return ci.BackendResponse(
            backend="live",
            workspace_id=None,
            secret=ci.SecretRef(
                ciphertext_b64=base64.b64encode(secret.ciphertext).decode(),
                key_version=secret.key_version,
                tenant_id=secret.tenant_id,
                connector=connector,
            ),
        )
    return ci.BackendResponse(
        backend="sandbox", workspace_id=inst.sandbox_workspace_id, secret=None
    )


async def _today_stats(session: AsyncSession, inst: m.Installation, policy: Policy) -> PolicyStats:
    start, end = day_bounds(policy, utcnow())
    count, spent = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(m.ToolCall.amount_cents), 0)).where(
                m.ToolCall.installation_id == inst.id,
                m.ToolCall.side_effect.is_(True),
                m.ToolCall.status.in_(["ok", "reserved", "in_doubt"]),
                m.ToolCall.created_at >= start,
                m.ToolCall.created_at < end,
            )
        )
    ).one()
    return PolicyStats(side_effects_today=int(count or 0), spent_cents_today=int(spent or 0))


@router.post("/policy/evaluate", response_model=ci.PolicyEvaluateResponse)
async def policy_evaluate(
    body: ci.PolicyEvaluateRequest,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> ci.PolicyEvaluateResponse:
    run = await _run_or_404(session, body.run_id, lock=False)
    inst = await session.get(m.Installation, run.installation_id)
    assert inst is not None
    await advisory_xact_lock(session, str(inst.id))
    # 0. idempotency per (run, tool, idempotency_key)
    existing = (
        await session.execute(
            select(m.ToolCall).where(
                m.ToolCall.run_id == run.id,
                m.ToolCall.tool == body.tool,
                m.ToolCall.idempotency_key == body.idempotency_key,
                m.ToolCall.status.in_(["reserved", "ok", "in_doubt"]),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        await session.commit()
        return ci.PolicyEvaluateResponse(
            decision="allow",
            tool_call_id=existing.id,
            reason_code=None,
            rule_index=None,
            rule_text=None,
        )
    approved_decision = "allow"
    if body.approved_input_request_id is not None:
        req = await session.get(m.InputRequest, body.approved_input_request_id)
        expected_key = f"policy:{body.tool}:{body.effect_hash[:16]}"
        if (
            req is None
            or req.run_id != run.id
            or req.state != "answered"
            or (req.answer or {}).get("choice") != "approve"
            or req.key != expected_key
        ):
            raise ApiError(
                409, "CONFLICT", "approved_input_request_id is not an approval of this effect"
            )
        approved_decision = "approved"
    policy = Policy.model_validate(inst.policy or {})
    tool = c.catalog.get(body.tool) or Tool(
        name=body.tool,
        title=body.tool,
        description="",
        risk="medium",
        side_effect=True,
        monetary_fact=body.monetary_fact,
    )
    if body.monetary_fact and not tool.monetary_fact:
        tool = Tool(**{**tool.__dict__, "monetary_fact": body.monetary_fact})
    stats = await _today_stats(session, inst, policy)
    decision = evaluate_policy(
        policy, tool, body.facts, stats, utcnow(), approved=approved_decision == "approved"
    )
    amount = None
    if tool.monetary_fact and isinstance(body.facts.get(tool.monetary_fact), int):
        amount = int(body.facts[tool.monetary_fact])
    tool_call_id = None
    if decision.decision in ("allow", "deny"):
        tc = m.ToolCall(
            id=uuid.uuid4(),
            run_id=run.id,
            attempt=body.attempt,
            tenant_id=run.tenant_id,
            installation_id=inst.id,
            tool=body.tool,
            side_effect=True,
            backend=body.backend,
            args_hash=body.args_hash,
            effect_hash=body.effect_hash,
            args_redacted=body.args_redacted,
            facts=body.facts,
            decision=approved_decision if decision.decision == "allow" else "deny",
            status="reserved" if decision.decision == "allow" else "not_executed",
            error_code=decision.reason_code,
            amount_cents=amount,
            idempotency_key=body.idempotency_key,
        )
        session.add(tc)
        await session.flush()
        tool_call_id = tc.id
        if decision.decision == "deny":
            await _emit_tool_call(session, tc)
    await session.commit()
    return ci.PolicyEvaluateResponse(
        decision=decision.decision,
        tool_call_id=tool_call_id,
        reason_code=decision.reason_code,
        rule_index=decision.rule_index,
        rule_text=decision.rule_text,
    )


@router.post("/knowledge/search", response_model=ci.KnowledgeSearchResponse)
async def knowledge_search(
    body: ci.KnowledgeSearchRequest,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> ci.KnowledgeSearchResponse:
    passages = await knowledge_svc.search(session, c, body.installation_id, body.query, body.top_k)
    return ci.KnowledgeSearchResponse(passages=passages)
