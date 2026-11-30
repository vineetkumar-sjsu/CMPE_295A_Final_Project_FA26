"""Phase 2 public endpoints: connections, schedules, knowledge, usage, audit, webhooks, hooks.

docs/plan/04 §2.7, §2.9-§2.12.
"""

import base64
import hashlib
import hmac
import itertools
import json
import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from am_common.errors import ApiError
from am_contracts import control_public as pub
from croniter import croniter
from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext, Principal, buyer, ctx, db
from am_control.services import knowledge as knowledge_svc
from am_control.services.clients import UpstreamError
from am_control.services.core import audit, decode_cursor, encode_cursor, utcnow
from am_control.services.installations import get_owned_installation
from am_control.services.runs import create_run

router = APIRouter(prefix="/api/v1", tags=["phase2"])
hooks_router = APIRouter(tags=["hooks"])

MIN_SCHEDULE_INTERVAL_S = 300
MAX_HOOK_BODY = 256 * 1024


# ---------------------------------------------------------------- connections (§2.7)


def _connection_view(conn: m.Connection) -> pub.Connection:
    return pub.Connection(
        id=conn.id,
        connector=conn.connector,
        label=conn.label,
        auth_kind=conn.auth_kind,
        key_hint=conn.key_hint,
        status=conn.status,
        last_verified_at=conn.last_verified_at,
        created_at=conn.created_at,
    )


def key_hint(api_key: str) -> str:
    return f"{api_key[:8]}…{api_key[-4:]}"


@router.get("/connections", response_model=pub.ConnectionList)
async def list_connections(
    principal: Principal = Depends(buyer), session: AsyncSession = Depends(db)
) -> pub.ConnectionList:
    rows = (
        (
            await session.execute(
                select(m.Connection)
                .where(m.Connection.tenant_id == principal.tenant_id)
                .order_by(m.Connection.created_at.desc(), m.Connection.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return pub.ConnectionList(items=[_connection_view(c) for c in rows])


@router.post("/connections", status_code=201, response_model=pub.Connection)
async def create_connection(
    body: pub.ConnectionCreate,
    principal: Principal = Depends(buyer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.Connection:
    try:
        out = await c.clients.broker.encrypt_secret(
            {
                "tenant_id": str(principal.tenant_id),
                "connector": body.connector,
                "auth_kind": "api_key",
                "plaintext": {"api_key": body.api_key},
                "verify": True,
            }
        )
    except UpstreamError as exc:
        if exc.code in ("LIVE_KEY_NOT_ALLOWED", "VALIDATION_ERROR", "CREDENTIAL_INVALID"):
            raise ApiError(422, exc.code, exc.message) from exc
        raise ApiError(
            502, "UPSTREAM_ERROR", "Could not verify the credential", {"service": "broker"}
        ) from exc
    if not out.get("verified"):
        raise ApiError(
            422, out.get("error_code") or "CREDENTIAL_INVALID", "The provider rejected this key"
        )
    now = utcnow()
    await session.execute(
        update(m.Connection)
        .where(
            m.Connection.tenant_id == principal.tenant_id,
            m.Connection.connector == body.connector,
            m.Connection.status != "revoked",
        )
        .values(status="revoked", revoked_at=now)
    )
    secret = m.Secret(
        id=uuid.uuid4(),
        tenant_id=principal.tenant_id,
        connector=body.connector,
        ciphertext=base64.b64decode(out["ciphertext_b64"]),
        key_version=int(out["key_version"]),
    )
    session.add(secret)
    await session.flush()
    conn = m.Connection(
        id=uuid.uuid4(),
        tenant_id=principal.tenant_id,
        connector=body.connector,
        label=body.label,
        auth_kind="api_key",
        secret_id=secret.id,
        key_hint=key_hint(body.api_key),
        status="active",
        last_verified_at=now,
    )
    session.add(conn)
    await session.flush()
    await audit(
        session,
        action="connection.create",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="connection",
        target_id=str(conn.id),
        tenant_id=principal.tenant_id,
        details={"connector": body.connector},
    )
    await session.commit()
    await session.refresh(conn)
    return _connection_view(conn)


@router.delete("/connections/{connection_id}", status_code=204)
async def delete_connection(
    connection_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> Response:
    res = await session.execute(
        update(m.Connection)
        .where(
            m.Connection.id == connection_id,
            m.Connection.tenant_id == principal.tenant_id,
            m.Connection.status != "revoked",
        )
        .values(status="revoked", revoked_at=utcnow())
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        raise ApiError(404, "NOT_FOUND", "Connection not found")
    await audit(
        session,
        action="connection.delete",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="connection",
        target_id=str(connection_id),
        tenant_id=principal.tenant_id,
    )
    await session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- schedules (§2.9)


def _verr(path: str, message: str) -> ApiError:
    return ApiError(
        422, "VALIDATION_ERROR", message, {"errors": [{"path": path, "message": message}]}
    )


def validate_cron(cron: str, timezone: str, *, now: datetime | None = None) -> None:
    try:
        tz = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise _verr("/timezone", f"unknown IANA timezone: {timezone}") from exc
    if len(cron.split()) != 5 or not croniter.is_valid(cron):
        raise _verr("/cron", "cron must be a valid 5-field expression")
    start = (now or utcnow()).astimezone(tz)
    it = croniter(cron, start)
    times = [it.get_next(datetime) for _ in range(50)]
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(times)]
    if gaps and min(gaps) < MIN_SCHEDULE_INTERVAL_S:
        raise _verr("/cron", "schedules must be at least 5 minutes apart")


def next_fire(cron: str, timezone: str, after: datetime) -> datetime:
    local = after.astimezone(ZoneInfo(timezone))
    nxt: datetime = croniter(cron, local).get_next(datetime)
    return nxt.astimezone(UTC)


def _schedule_view(s: m.Schedule) -> pub.Schedule:
    return pub.Schedule(
        id=s.id,
        installation_id=s.installation_id,
        cron=s.cron,
        timezone=s.timezone,
        input=s.input,
        enabled=s.enabled,
        next_run_at=s.next_run_at,
        last_run_at=s.last_run_at,
        last_run_id=s.last_run_id,
    )


async def _manifest_triggers(session: AsyncSession, inst: m.Installation) -> list[str]:
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert version is not None
    return list(version.manifest.get("triggers") or ["manual"])


@router.get("/installations/{installation_id}/schedules", response_model=pub.ScheduleList)
async def list_schedules(
    installation_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.ScheduleList:
    await get_owned_installation(session, installation_id, principal.tenant_id)
    rows = (
        (
            await session.execute(
                select(m.Schedule)
                .where(m.Schedule.installation_id == installation_id)
                .order_by(m.Schedule.created_at)
            )
        )
        .scalars()
        .all()
    )
    return pub.ScheduleList(items=[_schedule_view(s) for s in rows])


@router.post(
    "/installations/{installation_id}/schedules", status_code=201, response_model=pub.Schedule
)
async def create_schedule(
    installation_id: uuid.UUID,
    body: pub.ScheduleCreate,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.Schedule:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    if "schedule" not in await _manifest_triggers(session, inst):
        raise _verr("/cron", "this agent does not support schedule triggers")
    validate_cron(body.cron, body.timezone)
    s = m.Schedule(
        id=uuid.uuid4(),
        installation_id=inst.id,
        cron=body.cron,
        timezone=body.timezone,
        input=body.input,
        enabled=body.enabled,
        next_run_at=next_fire(body.cron, body.timezone, utcnow()),
    )
    session.add(s)
    await session.flush()
    await audit(
        session,
        action="schedule.create",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="schedule",
        target_id=str(s.id),
        tenant_id=principal.tenant_id,
        details={"installation_id": str(inst.id)},
    )
    await session.commit()
    await session.refresh(s)
    return _schedule_view(s)


async def _owned_schedule(
    session: AsyncSession, schedule_id: uuid.UUID, tenant_id: uuid.UUID
) -> m.Schedule:
    row = (
        await session.execute(
            select(m.Schedule)
            .join(m.Installation, m.Installation.id == m.Schedule.installation_id)
            .where(
                m.Schedule.id == schedule_id,
                m.Installation.tenant_id == tenant_id,
                m.Installation.deleted_at.is_(None),
            )
            .with_for_update(of=m.Schedule)
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Schedule not found")
    return row


@router.patch("/schedules/{schedule_id}", response_model=pub.Schedule)
async def patch_schedule(
    schedule_id: uuid.UUID,
    body: pub.SchedulePatch,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.Schedule:
    s = await _owned_schedule(session, schedule_id, principal.tenant_id)
    cron = body.cron or s.cron
    tz = body.timezone or s.timezone
    changed = [k for k, v in body.model_dump(exclude_unset=True).items() if v is not None]
    if body.cron is not None or body.timezone is not None:
        validate_cron(cron, tz)
        s.cron, s.timezone = cron, tz
        s.next_run_at = next_fire(cron, tz, utcnow())
    if "input" in body.model_fields_set:
        s.input = body.input
    if body.enabled is not None:
        if body.enabled and not s.enabled:
            s.next_run_at = next_fire(s.cron, s.timezone, utcnow())
        s.enabled = body.enabled
    s.updated_at = utcnow()
    await audit(
        session,
        action="schedule.update",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="schedule",
        target_id=str(s.id),
        tenant_id=principal.tenant_id,
        details={"changed": changed},
    )
    await session.commit()
    await session.refresh(s)
    return _schedule_view(s)


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(
    schedule_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> Response:
    s = await _owned_schedule(session, schedule_id, principal.tenant_id)
    await session.delete(s)
    await audit(
        session,
        action="schedule.delete",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="schedule",
        target_id=str(schedule_id),
        tenant_id=principal.tenant_id,
    )
    await session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- knowledge (§2.10)


def _doc_view(d: m.KnowledgeDocument) -> pub.KnowledgeDocument:
    return pub.KnowledgeDocument(
        id=d.id,
        filename=d.filename,
        media_type=d.media_type,
        size_bytes=d.size_bytes,
        state=d.state,
        error=d.error,
        chunk_count=d.chunk_count,
        created_at=d.created_at,
    )


@router.get(
    "/installations/{installation_id}/knowledge/documents", response_model=pub.KnowledgeDocumentList
)
async def list_documents(
    installation_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.KnowledgeDocumentList:
    await get_owned_installation(session, installation_id, principal.tenant_id)
    rows = (
        (
            await session.execute(
                select(m.KnowledgeDocument)
                .where(m.KnowledgeDocument.installation_id == installation_id)
                .order_by(m.KnowledgeDocument.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return pub.KnowledgeDocumentList(items=[_doc_view(d) for d in rows])


@router.post(
    "/installations/{installation_id}/knowledge/documents",
    status_code=202,
    response_model=pub.KnowledgeDocument,
)
async def upload_document(
    installation_id: uuid.UUID,
    file: UploadFile = File(...),
    principal: Principal = Depends(buyer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.KnowledgeDocument:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert version is not None
    if not (version.manifest.get("permissions") or {}).get("knowledge"):
        raise ApiError(403, "FORBIDDEN", "This agent does not use a knowledge base")
    filename = (file.filename or "").rsplit("/", 1)[-1]
    media = knowledge_svc.media_type_for(filename)
    if media is None:
        raise _verr("/file", "only .md and .txt files are accepted")
    content = await file.read(1024 * 1024 + 1)
    if len(content) > 1024 * 1024:
        raise _verr("/file", "file exceeds 1 MB")
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _verr("/file", "file must be UTF-8 text") from exc
    doc = await knowledge_svc.add_document(
        session, c, inst, filename, media, content, actor=("user", str(principal.user.id))
    )
    await session.commit()
    await session.refresh(doc)
    return _doc_view(doc)


@router.delete("/knowledge/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> Response:
    doc = (
        await session.execute(
            select(m.KnowledgeDocument).where(
                m.KnowledgeDocument.id == document_id,
                m.KnowledgeDocument.tenant_id == principal.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise ApiError(404, "NOT_FOUND", "Document not found")
    await session.delete(doc)
    await audit(
        session,
        action="knowledge.delete",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="knowledge_document",
        target_id=str(document_id),
        tenant_id=principal.tenant_id,
    )
    await session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- usage & audit (§2.11)


@router.get("/usage/summary", response_model=pub.UsageSummary, response_model_by_alias=True)
async def usage_summary(
    from_: date = Query(alias="from"),
    to: date = Query(),
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.UsageSummary:
    start = datetime.combine(from_, time(0), tzinfo=UTC)
    end = datetime.combine(to + timedelta(days=1), time(0), tzinfo=UTC)
    tenant = principal.tenant_id
    run_filter = (m.Run.tenant_id == tenant, m.Run.created_at >= start, m.Run.created_at < end)
    runs, ok, bad = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(m.Run.state == "succeeded"),
                func.count().filter(m.Run.state == "failed"),
            ).where(*run_filter)
        )
    ).one()
    usage_filter = (
        m.LlmUsage.tenant_id == tenant,
        m.LlmUsage.created_at >= start,
        m.LlmUsage.created_at < end,
    )
    cost = (
        await session.execute(
            select(func.coalesce(func.sum(m.LlmUsage.cost_micros), 0)).where(*usage_filter)
        )
    ).scalar_one()
    by_inst_runs = dict(
        (
            await session.execute(
                select(m.Run.installation_id, func.count())
                .where(*run_filter)
                .group_by(m.Run.installation_id)
            )
        ).all()
    )
    by_inst_cost = dict(
        (
            await session.execute(
                select(m.LlmUsage.installation_id, func.sum(m.LlmUsage.cost_micros))
                .where(*usage_filter)
                .group_by(m.LlmUsage.installation_id)
            )
        ).all()
    )
    inst_ids = set(by_inst_runs) | set(by_inst_cost)
    slugs = (
        dict(
            (
                await session.execute(
                    select(m.Installation.id, m.Agent.slug)
                    .join(m.Agent, m.Agent.id == m.Installation.agent_id)
                    .where(m.Installation.id.in_(inst_ids))
                )
            ).all()
        )
        if inst_ids
        else {}
    )
    day_runs: dict[Any, Any] = dict(
        (
            await session.execute(
                select(func.date(m.Run.created_at), func.count())
                .where(*run_filter)
                .group_by(func.date(m.Run.created_at))
            )
        ).all()
    )
    day_cost: dict[Any, Any] = dict(
        (
            await session.execute(
                select(func.date(m.LlmUsage.created_at), func.sum(m.LlmUsage.cost_micros))
                .where(*usage_filter)
                .group_by(func.date(m.LlmUsage.created_at))
            )
        ).all()
    )
    days = []
    d = from_
    while d <= to:
        days.append(
            pub.UsageDaily(
                date=d, runs=int(day_runs.get(d, 0)), llm_cost_micros=int(day_cost.get(d, 0) or 0)
            )
        )
        d += timedelta(days=1)
    return pub.UsageSummary(
        **{"from": from_},
        to=to,
        runs=int(runs),
        succeeded=int(ok),
        failed=int(bad),
        llm_cost_micros=int(cost),
        by_installation=[
            pub.UsageByInstallation(
                installation_id=i,
                agent_slug=slugs.get(i, ""),
                runs=int(by_inst_runs.get(i, 0)),
                llm_cost_micros=int(by_inst_cost.get(i, 0) or 0),
            )
            for i in sorted(inst_ids, key=str)
        ],
        daily=days,
    )


@router.get("/audit", response_model=pub.AuditPage)
async def list_audit(
    run_id: uuid.UUID | None = None,
    action: str | None = None,
    from_: date | None = Query(None, alias="from"),
    to: date | None = None,
    tenant_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> pub.AuditPage:
    stmt = select(m.AuditEvent)
    if principal.is_admin:
        if tenant_id:
            stmt = stmt.where(m.AuditEvent.tenant_id == tenant_id)
    else:
        stmt = stmt.where(m.AuditEvent.tenant_id == principal.tenant_id)
    if run_id:
        stmt = stmt.where(m.AuditEvent.run_id == run_id)
    if action:
        stmt = stmt.where(m.AuditEvent.action == action)
    if from_:
        stmt = stmt.where(m.AuditEvent.created_at >= datetime.combine(from_, time(0), tzinfo=UTC))
    if to:
        stmt = stmt.where(
            m.AuditEvent.created_at < datetime.combine(to + timedelta(days=1), time(0), tzinfo=UTC)
        )
    if cursor:
        created, id_ = decode_cursor(cursor)
        stmt = stmt.where(
            (m.AuditEvent.created_at < created)
            | ((m.AuditEvent.created_at == created) & (m.AuditEvent.id < int(id_)))
        )
    rows = (
        (
            await session.execute(
                stmt.order_by(m.AuditEvent.created_at.desc(), m.AuditEvent.id.desc()).limit(
                    limit + 1
                )
            )
        )
        .scalars()
        .all()
    )
    page = list(rows[:limit])
    nxt = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return pub.AuditPage(
        items=[
            pub.AuditEvent(
                id=a.id,
                actor_type=a.actor_type,
                actor_id=a.actor_id,
                action=a.action,
                target_type=a.target_type,
                target_id=a.target_id,
                run_id=a.run_id,
                outcome=a.outcome,
                details=a.details,
                created_at=a.created_at,
            )
            for a in page
        ],
        next_cursor=nxt,
    )


# ---------------------------------------------------------------- webhooks (§2.12)


def _hook_url(c: AppContext, endpoint_id: uuid.UUID) -> str:
    return f"{c.settings.public_base_url.rstrip('/')}/hooks/{endpoint_id}"


@router.get("/installations/{installation_id}/webhooks", response_model=pub.WebhookEndpointList)
async def list_webhooks(
    installation_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.WebhookEndpointList:
    await get_owned_installation(session, installation_id, principal.tenant_id)
    rows = (
        (
            await session.execute(
                select(m.WebhookEndpoint)
                .where(m.WebhookEndpoint.installation_id == installation_id)
                .order_by(m.WebhookEndpoint.created_at)
            )
        )
        .scalars()
        .all()
    )
    return pub.WebhookEndpointList(
        items=[
            pub.WebhookEndpoint(
                id=w.id,
                url=_hook_url(c, w.id),
                enabled=w.enabled,
                created_at=w.created_at,
                last_received_at=w.last_received_at,
            )
            for w in rows
        ]
    )


@router.post(
    "/installations/{installation_id}/webhooks", status_code=201, response_model=pub.WebhookCreated
)
async def create_webhook(
    installation_id: uuid.UUID,
    body: pub.WebhookCreate,
    principal: Principal = Depends(buyer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.WebhookCreated:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    if "webhook" not in await _manifest_triggers(session, inst):
        raise _verr("/connect_sandbox", "this agent does not support webhook triggers")
    endpoint = m.WebhookEndpoint(
        id=uuid.uuid4(), installation_id=inst.id, secret=secrets.token_hex(32), enabled=True
    )
    session.add(endpoint)
    await session.flush()
    if body.connect_sandbox:
        try:
            await c.clients.demo_saas.set_webhook(
                inst.sandbox_workspace_id,
                f"http://control-api:8000/hooks/{endpoint.id}",
                endpoint.secret,
            )
        except UpstreamError as exc:
            raise ApiError(
                502,
                "UPSTREAM_ERROR",
                "Could not register the webhook on the sandbox",
                {"service": "demo-saas"},
            ) from exc
    await audit(
        session,
        action="webhook.create",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="webhook_endpoint",
        target_id=str(endpoint.id),
        tenant_id=principal.tenant_id,
        details={"installation_id": str(inst.id)},
    )
    await session.commit()
    await session.refresh(endpoint)
    return pub.WebhookCreated(
        id=endpoint.id,
        url=_hook_url(c, endpoint.id),
        secret=endpoint.secret,
        enabled=True,
        created_at=endpoint.created_at,
    )


@router.delete("/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(
    webhook_id: uuid.UUID,
    principal: Principal = Depends(buyer),
    session: AsyncSession = Depends(db),
) -> Response:
    row = (
        await session.execute(
            select(m.WebhookEndpoint)
            .join(m.Installation, m.Installation.id == m.WebhookEndpoint.installation_id)
            .where(
                m.WebhookEndpoint.id == webhook_id, m.Installation.tenant_id == principal.tenant_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Webhook not found")
    await session.delete(row)
    await session.commit()
    return Response(status_code=204)


def signature_for(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@hooks_router.post("/hooks/{endpoint_id}", status_code=202, response_model=pub.HookAccepted)
async def receive_hook(
    endpoint_id: uuid.UUID,
    request: Request,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.HookAccepted:
    raw = await request.body()
    if len(raw) > MAX_HOOK_BODY:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "Webhook body exceeds 256 KB")
    endpoint = await session.get(m.WebhookEndpoint, endpoint_id)
    if endpoint is None or not endpoint.enabled:
        raise ApiError(404, "NOT_FOUND", "Webhook endpoint not found")
    sent = request.headers.get("X-AM-Signature", "")
    if not hmac.compare_digest(sent, signature_for(endpoint.secret, raw)):
        raise ApiError(401, "SIGNATURE_INVALID", "Signature does not match")
    inst = await session.get(m.Installation, endpoint.installation_id)
    if inst is None or inst.deleted_at is not None:
        raise ApiError(404, "NOT_FOUND", "Webhook endpoint not found")
    if not inst.enabled:
        raise ApiError(409, "INSTALLATION_DISABLED", "The installation is paused")
    try:
        event: Any = json.loads(raw or b"{}")
    except ValueError as exc:
        raise _verr("/", "body must be JSON") from exc
    endpoint.last_received_at = utcnow()
    run = await create_run(
        session,
        installation=inst,
        trigger="webhook",
        input={"event": event},
        max_attempts=c.settings.max_run_attempts,
        trigger_ref=str(endpoint.id),
        actor=("system", "webhook"),
    )
    await audit(
        session,
        action="webhook.received",
        actor_type="system",
        actor_id="webhook",
        target_type="webhook_endpoint",
        target_id=str(endpoint.id),
        tenant_id=inst.tenant_id,
        run_id=run.id,
    )
    await session.commit()
    return pub.HookAccepted(run_id=run.id)
