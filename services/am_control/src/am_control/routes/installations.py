"""Installations, pause/resume, policy (docs/plan/04 §2.4, §2.8)."""

import uuid

from am_common.errors import ApiError
from am_contracts import control_public as pub
from am_contracts.policy import Policy
from am_policy import day_bounds, rule_texts
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext, Principal, buyer, ctx, db
from am_control.services import knowledge as knowledge_svc
from am_control.services.clients import UpstreamError
from am_control.services.core import audit, decode_cursor, encode_cursor, utcnow
from am_control.services.installations import (
    check_permissions,
    get_owned_installation,
    installation_view,
    resolve_config,
    resolve_policy,
)
from am_control.services.listing import installable
from am_control.services.runs import ACTIVE, request_cancel

router = APIRouter(prefix="/api/v1", tags=["installations"])


async def _view(session: AsyncSession, c: AppContext, inst: m.Installation) -> pub.Installation:
    return await installation_view(session, inst, c.catalog, c.settings.public_base_url,
                                   c.settings.platform_phase)


async def _version_for(session: AsyncSession, agent: m.Agent, version_id: uuid.UUID | None,
                       phase: int) -> m.AgentVersion:
    vid = version_id or agent.latest_version_id
    version = await session.get(m.AgentVersion, vid) if vid else None
    if version is None or version.agent_id != agent.id:
        raise ApiError(404, "NOT_FOUND", "Agent version not found")
    if not installable(version, phase):
        raise ApiError(409, "VERSION_NOT_AVAILABLE", "This version is not available to install")
    return version


@router.post("/installations", status_code=201, response_model=pub.Installation)
async def create_installation(body: pub.InstallationCreate, principal: Principal = Depends(buyer),
                              c: AppContext = Depends(ctx),
                              session: AsyncSession = Depends(db)) -> pub.Installation:
    agent = (await session.execute(
        select(m.Agent).where(m.Agent.slug == body.agent_slug))).scalar_one_or_none()
    if agent is None:
        raise ApiError(404, "NOT_FOUND", "Agent not found")
    version = await _version_for(session, agent, body.version_id, c.settings.platform_phase)
    if not version.internal and not agent.listed and not principal.is_admin:
        raise ApiError(404, "NOT_FOUND", "Agent not found")
    existing = (await session.execute(
        select(m.Installation.id).where(m.Installation.tenant_id == principal.tenant_id,
                                        m.Installation.agent_id == agent.id,
                                        m.Installation.deleted_at.is_(None),
                                        m.Installation.purpose == "standard"))).first()
    if existing:
        raise ApiError(409, "ALREADY_INSTALLED", "This agent is already installed")
    if body.mode.value not in version.modes:
        raise ApiError(422, "MODE_NOT_SUPPORTED", f"Mode {body.mode.value} is not offered")
    config = resolve_config(version, body.mode.value, body.config)
    check_permissions(version, body.approved_permissions)
    policy = resolve_policy(version, body.policy, c.catalog)
    dataset = version.manifest.get("sandbox_dataset") or "default"
    try:
        workspace_id = await c.clients.demo_saas.create_workspace(dataset)
    except UpstreamError as exc:
        raise ApiError(502, "UPSTREAM_ERROR", "Could not create the sandbox workspace",
                       {"service": "demo-saas"}) from exc
    inst = m.Installation(
        id=uuid.uuid4(), tenant_id=principal.tenant_id, agent_id=agent.id,
        agent_version_id=version.id, mode=body.mode.value, config=config,
        approved_permissions=sorted(set(body.approved_permissions)), policy=policy,
        sandbox_workspace_id=workspace_id, purpose="standard", enabled=True,
        created_by_user_id=principal.user.id,
    )
    session.add(inst)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        await c.clients.demo_saas.delete_workspace(workspace_id)
        raise ApiError(409, "ALREADY_INSTALLED", "This agent is already installed") from exc
    await audit(session, action="installation.create", actor_type="user",
                actor_id=str(principal.user.id), target_type="installation",
                target_id=str(inst.id), tenant_id=principal.tenant_id,
                details={"agent_id": str(agent.id), "version_id": str(version.id),
                         "mode": inst.mode})
    if (c.settings.platform_phase >= 2 and (version.manifest.get("permissions") or {}).get(
            "knowledge") and inst.mode == "ready_to_use"):
        await knowledge_svc.ingest_dataset_documents(session, c, inst, dataset)
    await session.commit()
    await session.refresh(inst)
    return await _view(session, c, inst)


@router.get("/installations", response_model=pub.InstallationPage)
async def list_installations(limit: int = Query(50, ge=1, le=200), cursor: str | None = None,
                             principal: Principal = Depends(buyer), c: AppContext = Depends(ctx),
                             session: AsyncSession = Depends(db)) -> pub.InstallationPage:
    stmt = select(m.Installation).where(m.Installation.tenant_id == principal.tenant_id,
                                        m.Installation.deleted_at.is_(None),
                                        m.Installation.purpose == "standard")
    if cursor:
        created, id_ = decode_cursor(cursor)
        stmt = stmt.where((m.Installation.created_at < created)
                          | ((m.Installation.created_at == created)
                             & (m.Installation.id < uuid.UUID(id_))))
    rows = (await session.execute(
        stmt.order_by(m.Installation.created_at.desc(), m.Installation.id.desc()).limit(limit + 1)
    )).scalars().all()
    page = list(rows[:limit])
    nxt = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
    return pub.InstallationPage(items=[await _view(session, c, i) for i in page], next_cursor=nxt)


@router.get("/installations/{installation_id}", response_model=pub.Installation)
async def get_installation(installation_id: uuid.UUID, principal: Principal = Depends(buyer),
                           c: AppContext = Depends(ctx),
                           session: AsyncSession = Depends(db)) -> pub.Installation:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    return await _view(session, c, inst)


@router.patch("/installations/{installation_id}", response_model=pub.Installation)
async def patch_installation(installation_id: uuid.UUID, body: pub.InstallationPatch,
                             principal: Principal = Depends(buyer), c: AppContext = Depends(ctx),
                             session: AsyncSession = Depends(db)) -> pub.Installation:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id,
                                        for_update=True)
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert version is not None
    changed: list[str] = []
    if body.version_id is not None and body.version_id != inst.agent_version_id:
        agent = await session.get(m.Agent, inst.agent_id)
        assert agent is not None
        new_version = await _version_for(session, agent, body.version_id,
                                         c.settings.platform_phase)
        if inst.mode not in new_version.modes:
            raise ApiError(422, "MODE_NOT_SUPPORTED", f"Mode {inst.mode} is not offered")
        if set(new_version.capabilities) != set(inst.approved_permissions):
            if body.approved_permissions is None:
                required = set(new_version.capabilities)
                given = set(inst.approved_permissions)
                raise ApiError(422, "PERMISSIONS_NOT_APPROVED",
                               "The new version needs different permissions; re-approve them",
                               {"missing": sorted(required - given),
                                "extra": sorted(given - required)})
            check_permissions(new_version, body.approved_permissions)
        elif body.approved_permissions is not None:
            check_permissions(new_version, body.approved_permissions)
        config_in = body.config if body.config is not None else (
            {} if inst.mode == "ready_to_use" else inst.config)
        inst.config = resolve_config(new_version, inst.mode, config_in)
        inst.agent_version_id = new_version.id
        inst.approved_permissions = sorted(new_version.capabilities)
        version = new_version
        changed += ["version_id", "config", "approved_permissions"]
    elif body.config is not None:
        inst.config = resolve_config(version, inst.mode, body.config)
        changed.append("config")
    if body.policy is not None:
        inst.policy = resolve_policy(version, body.policy, c.catalog)
        changed.append("policy")
    inst.updated_at = utcnow()
    await audit(session, action="installation.update", actor_type="user",
                actor_id=str(principal.user.id), target_type="installation",
                target_id=str(inst.id), tenant_id=principal.tenant_id,
                details={"changed": changed})
    if "policy" in changed:
        await audit(session, action="policy.update", actor_type="user",
                    actor_id=str(principal.user.id), target_type="installation",
                    target_id=str(inst.id), tenant_id=principal.tenant_id)
    await session.commit()
    await session.refresh(inst)
    return await _view(session, c, inst)


async def _cancel_active_runs(session: AsyncSession, inst: m.Installation,
                              principal: Principal, reason: str) -> None:
    runs = (await session.execute(
        select(m.Run).where(m.Run.installation_id == inst.id,
                            m.Run.state.in_(["queued", *ACTIVE]))
        .with_for_update()
    )).scalars().all()
    for run in runs:
        await request_cancel(session, run, actor=principal.actor(), reason=reason)


@router.post("/installations/{installation_id}/pause", response_model=pub.Installation)
async def pause(installation_id: uuid.UUID, principal: Principal = Depends(buyer),
                c: AppContext = Depends(ctx),
                session: AsyncSession = Depends(db)) -> pub.Installation:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id,
                                        for_update=True)
    inst.enabled = False
    inst.updated_at = utcnow()
    await _cancel_active_runs(session, inst, principal, "installation_paused")
    await audit(session, action="installation.pause", actor_type="user",
                actor_id=str(principal.user.id), target_type="installation",
                target_id=str(inst.id), tenant_id=principal.tenant_id)
    await session.commit()
    await session.refresh(inst)
    return await _view(session, c, inst)


@router.post("/installations/{installation_id}/resume", response_model=pub.Installation)
async def resume(installation_id: uuid.UUID, principal: Principal = Depends(buyer),
                 c: AppContext = Depends(ctx),
                 session: AsyncSession = Depends(db)) -> pub.Installation:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id,
                                        for_update=True)
    inst.enabled = True
    inst.updated_at = utcnow()
    await audit(session, action="installation.resume", actor_type="user",
                actor_id=str(principal.user.id), target_type="installation",
                target_id=str(inst.id), tenant_id=principal.tenant_id)
    await session.commit()
    await session.refresh(inst)
    return await _view(session, c, inst)


@router.delete("/installations/{installation_id}", status_code=204)
async def delete_installation(installation_id: uuid.UUID, principal: Principal = Depends(buyer),
                              c: AppContext = Depends(ctx),
                              session: AsyncSession = Depends(db)) -> Response:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id,
                                        for_update=True)
    await _cancel_active_runs(session, inst, principal, "installation_deleted")
    inst.deleted_at = utcnow()
    inst.enabled = False
    await session.execute(m.Schedule.__table__.delete().where(
        m.Schedule.installation_id == inst.id))
    await session.execute(update(m.WebhookEndpoint).where(
        m.WebhookEndpoint.installation_id == inst.id).values(enabled=False))
    await audit(session, action="installation.delete", actor_type="user",
                actor_id=str(principal.user.id), target_type="installation",
                target_id=str(inst.id), tenant_id=principal.tenant_id)
    await session.commit()
    try:
        await c.clients.demo_saas.delete_workspace(inst.sandbox_workspace_id)
    except UpstreamError:
        pass  # the workspace is orphaned but harmless; the install is gone
    return Response(status_code=204)


# ---------------------------------------------------------------- policy (P2, §2.8)


async def _policy_response(session: AsyncSession, c: AppContext,
                           inst: m.Installation) -> pub.PolicyResponse:
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert version is not None
    tools = [cap[5:] for cap in version.capabilities if cap.startswith("tool:")]
    policy = Policy.model_validate(inst.policy or {})
    return pub.PolicyResponse(policy=policy, effective_rules=rule_texts(
        policy, list(c.catalog.tools.values()), tools_in_scope=tools))


@router.get("/installations/{installation_id}/policy", response_model=pub.PolicyResponse)
async def get_policy(installation_id: uuid.UUID, principal: Principal = Depends(buyer),
                     c: AppContext = Depends(ctx),
                     session: AsyncSession = Depends(db)) -> pub.PolicyResponse:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    return await _policy_response(session, c, inst)


@router.put("/installations/{installation_id}/policy", response_model=pub.PolicyResponse)
async def put_policy(installation_id: uuid.UUID, body: pub.PolicyPut,
                     principal: Principal = Depends(buyer), c: AppContext = Depends(ctx),
                     session: AsyncSession = Depends(db)) -> pub.PolicyResponse:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id,
                                        for_update=True)
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert version is not None
    inst.policy = resolve_policy(version, body.policy, c.catalog)
    inst.updated_at = utcnow()
    await audit(session, action="policy.update", actor_type="user",
                actor_id=str(principal.user.id), target_type="installation",
                target_id=str(inst.id), tenant_id=principal.tenant_id)
    await session.commit()
    return await _policy_response(session, c, inst)


@router.get("/installations/{installation_id}/spend-today", response_model=pub.SpendToday)
async def spend_today(installation_id: uuid.UUID, principal: Principal = Depends(buyer),
                      session: AsyncSession = Depends(db)) -> pub.SpendToday:
    inst = await get_owned_installation(session, installation_id, principal.tenant_id)
    policy = Policy.model_validate(inst.policy or {})
    now = utcnow()
    start, end = day_bounds(policy, now)
    count, spent = (await session.execute(
        select(func.count(), func.coalesce(func.sum(m.ToolCall.amount_cents), 0))
        .where(m.ToolCall.installation_id == inst.id, m.ToolCall.side_effect.is_(True),
               m.ToolCall.status.in_(["ok", "reserved", "in_doubt"]),
               m.ToolCall.created_at >= start, m.ToolCall.created_at < end)
    )).one()
    from zoneinfo import ZoneInfo

    return pub.SpendToday(date=now.astimezone(ZoneInfo(policy.timezone)).date(),
                          timezone=policy.timezone, spent_cents=int(spent),
                          cap_cents=policy.spend_cap_cents_per_day,
                          side_effects_count=int(count),
                          max_side_effects=policy.max_side_effects_per_day)
