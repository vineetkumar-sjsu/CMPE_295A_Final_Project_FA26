"""Runs, events, SSE stream, cancel, CSV export, input requests (docs/plan/04 §2.5, §2.6)."""

import asyncio
import csv
import io
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from am_common.errors import ApiError
from am_contracts import control_public as pub
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from am_control.db import models as m
from am_control.deps import AppContext, Principal, buyer, ctx, db
from am_control.services.core import audit, decode_cursor, encode_cursor
from am_control.services.input_requests import answer_request
from am_control.services.installations import get_owned_installation, readiness, schema_errors
from am_control.services.runs import TERMINAL, create_run, lock_run, request_cancel
from am_control.services.views import (
    event_view,
    input_request_view,
    run_costs,
    run_detail,
    run_summary,
)

router = APIRouter(prefix="/api/v1", tags=["runs"])


async def _owned_run(session: AsyncSession, run_id: uuid.UUID, tenant_id: uuid.UUID) -> m.Run:
    run = (
        await session.execute(select(m.Run).where(m.Run.id == run_id, m.Run.tenant_id == tenant_id))
    ).scalar_one_or_none()
    if run is None:
        raise ApiError(404, "NOT_FOUND", "Run not found")
    return run


async def _open_ids(session: AsyncSession, run_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await session.execute(
        select(m.InputRequest.id)
        .where(m.InputRequest.run_id == run_id, m.InputRequest.state == "open")
        .order_by(m.InputRequest.created_at)
    )
    return [r[0] for r in rows.all()]


async def _detail(session: AsyncSession, run: m.Run) -> pub.Run:
    version = await session.get(m.AgentVersion, run.agent_version_id)
    assert version is not None
    agent = await session.get(m.Agent, version.agent_id)
    assert agent is not None
    costs = await run_costs(session, [run.id])
    return run_detail(run, agent, version, costs.get(run.id, 0), await _open_ids(session, run.id))


@router.post("/installations/{installation_id}/runs", status_code=201, response_model=pub.Run)
async def start_run(
    installation_id: uuid.UUID,
    body: pub.RunCreate,
    principal: Principal = Depends(buyer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.Run:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    if not inst.enabled:
        raise ApiError(409, "INSTALLATION_DISABLED", "This installation is paused")
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert version is not None
    ready = await readiness(session, inst, version, c.catalog)
    if not ready.ready:
        raise ApiError(
            409,
            "NEEDS_CONNECTION",
            "Connect the required accounts first",
            {"missing": ready.missing},
        )
    schema = version.manifest.get("input_schema")
    if schema and body.input is not None:
        errors = schema_errors(schema, body.input)
        if errors:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Input does not match the input schema",
                {
                    "errors": [
                        {"path": "/input" + e["path"].rstrip("/"), "message": e["message"]}
                        for e in errors
                    ]
                },
            )
    run = await create_run(
        session,
        installation=inst,
        trigger="manual",
        input=body.input,
        max_attempts=c.settings.max_run_attempts,
        user_id=principal.user.id,
        actor=principal.actor(),
    )
    await session.commit()
    return await _detail(session, run)


@router.get("/runs", response_model=pub.RunSummaryPage)
async def list_runs(
    installation_id: uuid.UUID | None = None,
    state: str | None = None,
    trigger: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.RunSummaryPage:
    stmt = (
        select(m.Run, m.Agent, m.AgentVersion)
        .join(m.AgentVersion, m.AgentVersion.id == m.Run.agent_version_id)
        .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
        .where(m.Run.tenant_id == principal.tenant_id)
    )
    if installation_id:
        stmt = stmt.where(m.Run.installation_id == installation_id)
    if state:
        stmt = stmt.where(m.Run.state == state)
    if trigger:
        stmt = stmt.where(m.Run.trigger == trigger)
    if cursor:
        created, id_ = decode_cursor(cursor)
        stmt = stmt.where(
            (m.Run.created_at < created)
            | ((m.Run.created_at == created) & (m.Run.id < uuid.UUID(id_)))
        )
    rows = (
        await session.execute(
            stmt.order_by(m.Run.created_at.desc(), m.Run.id.desc()).limit(limit + 1)
        )
    ).all()
    page = rows[:limit]
    costs = await run_costs(session, [r[0].id for r in page])
    nxt = encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
    return pub.RunSummaryPage(
        items=[run_summary(r, a, v, costs.get(r.id, 0)) for r, a, v in page], next_cursor=nxt
    )


@router.get("/runs/export.csv")
async def export_csv(
    from_: date = Query(alias="from"),
    to: date = Query(),
    installation_id: uuid.UUID | None = None,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> StreamingResponse:
    start = datetime.combine(from_, time(0), tzinfo=UTC)
    end = datetime.combine(to + timedelta(days=1), time(0), tzinfo=UTC)
    stmt = (
        select(m.Run, m.Agent, m.AgentVersion)
        .join(m.AgentVersion, m.AgentVersion.id == m.Run.agent_version_id)
        .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
        .where(
            m.Run.tenant_id == principal.tenant_id,
            m.Run.created_at >= start,
            m.Run.created_at < end,
        )
    )
    if installation_id:
        stmt = stmt.where(m.Run.installation_id == installation_id)
    rows = (await session.execute(stmt.order_by(m.Run.created_at, m.Run.id))).all()
    costs = await run_costs(session, [r[0].id for r in rows])
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "run_id",
            "agent_slug",
            "version",
            "trigger",
            "state",
            "created_at",
            "started_at",
            "finished_at",
            "attempts",
            "cost_usd",
            "error_code",
        ]
    )

    def ts(d: datetime | None) -> str:
        return "" if d is None else d.astimezone(UTC).isoformat().replace("+00:00", "Z")

    for run, agent, version in rows:
        writer.writerow(
            [
                run.id,
                agent.slug,
                version.version,
                run.trigger,
                run.state,
                ts(run.created_at),
                ts(run.started_at),
                ts(run.finished_at),
                run.current_attempt,
                f"{costs.get(run.id, 0) / 1_000_000:.6f}",
                run.error_code or "",
            ]
        )
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=runs.csv"},
    )


@router.get("/runs/{run_id}", response_model=pub.Run)
async def get_run(
    run_id: uuid.UUID, principal: Principal = Depends(buyer), session: AsyncSession = Depends(db)
) -> pub.Run:
    return await _detail(session, await _owned_run(session, run_id, principal.tenant_id))


@router.get("/runs/{run_id}/events", response_model=pub.RunEventPage)
async def get_events(
    run_id: uuid.UUID,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=1000),
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.RunEventPage:
    await _owned_run(session, run_id, principal.tenant_id)
    rows = (
        (
            await session.execute(
                select(m.RunEvent)
                .where(m.RunEvent.run_id == run_id, m.RunEvent.seq > after_seq)
                .order_by(m.RunEvent.seq)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return pub.RunEventPage(items=[event_view(e) for e in rows], next_cursor=None)


@router.get("/runs/{run_id}/stream")
async def stream(
    run_id: uuid.UUID,
    request: Request,
    after_seq: int = Query(0, ge=0),
    principal: Principal = Depends(buyer),
    c: AppContext = Depends(ctx),
) -> EventSourceResponse:
    """SSE (04 §2.5). Each poll opens and closes its own short DB session."""
    maker = c.sessionmaker
    async with maker() as session:
        await _owned_run(session, run_id, principal.tenant_id)
    last_event_id = request.headers.get("last-event-id")
    cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else after_seq
    poll_s = c.settings.stream_poll_s
    close_after = c.settings.stream_close_after_terminal_s

    async def gen() -> AsyncIterator[dict[str, Any]]:
        nonlocal cursor
        last_state: tuple[Any, ...] | None = None
        terminal_since: float | None = None
        loop = asyncio.get_running_loop()
        while True:
            async with maker() as s:
                events = (
                    (
                        await s.execute(
                            select(m.RunEvent)
                            .where(m.RunEvent.run_id == run_id, m.RunEvent.seq > cursor)
                            .order_by(m.RunEvent.seq)
                            .limit(1000)
                        )
                    )
                    .scalars()
                    .all()
                )
                run = (await s.execute(select(m.Run).where(m.Run.id == run_id))).scalar_one()
                open_ids = await _open_ids(s, run_id)
            for ev in events:
                cursor = ev.seq
                yield {
                    "event": "run_event",
                    "id": str(ev.seq),
                    "data": event_view(ev).model_dump_json(),
                }
            state = (run.state, run.current_attempt, tuple(str(i) for i in open_ids))
            if state != last_state:
                last_state = state
                yield {
                    "event": "run_state",
                    "data": json.dumps(
                        {
                            "state": run.state,
                            "current_attempt": run.current_attempt,
                            "open_input_request_ids": [str(i) for i in open_ids],
                        }
                    ),
                }
            if run.state in TERMINAL:
                now = loop.time()
                terminal_since = terminal_since or now
                if now - terminal_since >= close_after:
                    return
            if await request.is_disconnected():
                return
            await asyncio.sleep(poll_s)

    return EventSourceResponse(
        gen(), ping=int(c.settings.stream_keepalive_s), ping_message_factory=None
    )


@router.post("/runs/{run_id}/cancel", status_code=202, response_model=pub.Run)
async def cancel(
    run_id: uuid.UUID, principal: Principal = Depends(buyer), session: AsyncSession = Depends(db)
) -> pub.Run:
    await _owned_run(session, run_id, principal.tenant_id)
    run = await lock_run(session, run_id)
    assert run is not None
    if run.state in TERMINAL or run.state == "cancelling":
        if run.state in TERMINAL:
            raise ApiError(409, "RUN_NOT_CANCELLABLE", "The run already finished")
    else:
        await request_cancel(session, run, actor=principal.actor())
        await audit(
            session,
            action="run.cancel",
            actor_type="user",
            actor_id=str(principal.user.id),
            target_type="run",
            target_id=str(run.id),
            tenant_id=run.tenant_id,
            run_id=run.id,
        )
    await session.commit()
    return await _detail(session, run)


# ---------------------------------------------------------------- input requests (§2.6)


async def _ir_view(session: AsyncSession, req: m.InputRequest) -> pub.InputRequest:
    inst = await session.get(m.Installation, req.installation_id)
    assert inst is not None
    agent = await session.get(m.Agent, inst.agent_id)
    assert agent is not None
    return input_request_view(req, agent)


@router.get("/input-requests", response_model=pub.InputRequestPage)
async def list_input_requests(
    state: str = "open",
    run_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.InputRequestPage:
    stmt = select(m.InputRequest).where(m.InputRequest.tenant_id == principal.tenant_id)
    if state != "all":
        stmt = stmt.where(m.InputRequest.state == state)
    if run_id:
        stmt = stmt.where(m.InputRequest.run_id == run_id)
    if cursor:
        created, id_ = decode_cursor(cursor)
        stmt = stmt.where(
            (m.InputRequest.created_at < created)
            | ((m.InputRequest.created_at == created) & (m.InputRequest.id < uuid.UUID(id_)))
        )
    rows = (
        (
            await session.execute(
                stmt.order_by(m.InputRequest.created_at.desc(), m.InputRequest.id.desc()).limit(
                    limit + 1
                )
            )
        )
        .scalars()
        .all()
    )
    page = list(rows[:limit])
    nxt = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return pub.InputRequestPage(items=[await _ir_view(session, r) for r in page], next_cursor=nxt)


async def _owned_ir(
    session: AsyncSession, rid: uuid.UUID, tenant_id: uuid.UUID, for_update: bool = False
) -> m.InputRequest:
    stmt = select(m.InputRequest).where(
        m.InputRequest.id == rid, m.InputRequest.tenant_id == tenant_id
    )
    if for_update:
        stmt = stmt.with_for_update()
    req = (await session.execute(stmt)).scalar_one_or_none()
    if req is None:
        raise ApiError(404, "NOT_FOUND", "Input request not found")
    return req


@router.get("/input-requests/{request_id}", response_model=pub.InputRequest)
async def get_input_request(
    request_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.InputRequest:
    return await _ir_view(session, await _owned_ir(session, request_id, principal.tenant_id))


@router.post("/input-requests/{request_id}/answer", response_model=pub.InputRequest)
async def answer(
    request_id: uuid.UUID,
    body: pub.AnswerRequest,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.InputRequest:
    await _owned_ir(session, request_id, principal.tenant_id)
    req = await answer_request(session, request_id, body.answer, user_id=principal.user.id)
    await session.commit()
    return await _ir_view(session, req)
