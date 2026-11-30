"""Developer publishing (docs/plan/04 §2.3, 01 §6.1)."""

import hashlib
import os
import uuid
from pathlib import Path

from am_common.errors import ApiError
from am_contracts import control_public as pub
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext, Principal, ctx, db, developer
from am_control.services.bundles import MAX_COMPRESSED, inspect_bundle
from am_control.services.clients import UpstreamError
from am_control.services.core import audit, enqueue
from am_control.services.listing import refresh_listing
from am_control.services.manifest import ManifestInvalid, parse_and_validate
from am_control.services.views import version_detail

router = APIRouter(prefix="/api/v1/developer", tags=["developer"])


async def _owned_agent(session: AsyncSession, principal: Principal, slug: str) -> m.Agent:
    agent = (
        await session.execute(select(m.Agent).where(m.Agent.slug == slug))
    ).scalar_one_or_none()
    if agent is None or (agent.publisher_user_id != principal.user.id and not principal.is_admin):
        raise ApiError(404, "NOT_FOUND", "Agent not found")
    return agent


async def _owned_version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID
) -> tuple[m.AgentVersion, m.Agent]:
    row = (
        await session.execute(
            select(m.AgentVersion, m.Agent)
            .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
            .where(m.AgentVersion.id == version_id)
        )
    ).first()
    if row is None or (row[1].publisher_user_id != principal.user.id and not principal.is_admin):
        raise ApiError(404, "NOT_FOUND", "Version not found")
    return row[0], row[1]


async def _report(
    session: AsyncSession, version_id: uuid.UUID
) -> tuple[m.CertificationReport | None, list[m.CertificationTrial]]:
    report = (
        await session.execute(
            select(m.CertificationReport).where(
                m.CertificationReport.agent_version_id == version_id
            )
        )
    ).scalar_one_or_none()
    trials: list[m.CertificationTrial] = []
    if report is not None:
        trials = list(
            (
                await session.execute(
                    select(m.CertificationTrial)
                    .where(m.CertificationTrial.report_id == report.id)
                    .order_by(m.CertificationTrial.scenario_name, m.CertificationTrial.trial)
                )
            )
            .scalars()
            .all()
        )
    return report, trials


@router.post("/versions", status_code=202, response_model=pub.VersionDetail)
async def publish(
    bundle: UploadFile = File(...),
    principal: Principal = Depends(developer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.VersionDetail:
    data = await bundle.read(MAX_COMPRESSED + 1)
    if len(data) > MAX_COMPRESSED:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "Bundle exceeds 10 MB")
    sha = hashlib.sha256(data).hexdigest()
    contents = inspect_bundle(data)
    try:
        manifest_text = contents.files["agent.yaml"].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ApiError(
            422, "BUNDLE_INVALID", "agent.yaml is not UTF-8", {"reason": "agent.yaml is not UTF-8"}
        ) from exc
    try:
        manifest, caps = parse_and_validate(
            manifest_text,
            c.catalog,
            bundle_files=contents.paths,
            platform_phase=c.settings.platform_phase,
            file_contents=contents.files,
        )
    except ManifestInvalid as exc:
        raise ApiError(
            422, "MANIFEST_INVALID", "Manifest failed validation", {"errors": exc.errors}
        ) from exc
    if manifest.get("internal") and not principal.is_admin:
        raise ApiError(
            422,
            "MANIFEST_INVALID",
            "Manifest failed validation",
            {
                "errors": [
                    {
                        "path": "/internal",
                        "code": "INTERNAL_NOT_ALLOWED",
                        "message": "internal: true is allowed only for platform admins",
                    }
                ]
            },
        )

    slug = manifest["slug"]
    agent = (
        await session.execute(select(m.Agent).where(m.Agent.slug == slug).with_for_update())
    ).scalar_one_or_none()
    if agent is None:
        agent = m.Agent(
            id=uuid.uuid4(),
            slug=slug,
            publisher_tenant_id=principal.tenant_id,
            publisher_user_id=principal.user.id,
            name=manifest["name"],
            summary=manifest["summary"],
            description=manifest["description"],
            category=manifest["category"],
            listed=False,
        )
        session.add(agent)
        await session.flush()
    else:
        if agent.publisher_user_id != principal.user.id:
            raise ApiError(403, "NOT_AGENT_OWNER", "This agent slug belongs to another developer")
        agent.name = manifest["name"]
        agent.summary = manifest["summary"]
        agent.description = manifest["description"]
        agent.category = manifest["category"]
    exists = (
        await session.execute(
            select(m.AgentVersion.id).where(
                m.AgentVersion.agent_id == agent.id, m.AgentVersion.version == manifest["version"]
            )
        )
    ).first()
    if exists:
        raise ApiError(409, "VERSION_EXISTS", f"{slug} {manifest['version']} already exists")

    version_id = uuid.uuid4()
    rel = f"bundles/{version_id}.tar.gz"
    path = Path(c.settings.data_dir) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    version = m.AgentVersion(
        id=version_id,
        agent_id=agent.id,
        version=manifest["version"],
        manifest=manifest,
        capabilities=caps,
        modes=list(manifest["modes"]),
        bundle_path=rel,
        bundle_sha256=sha,
        bundle_size_bytes=len(data),
        build_state="pending",
        cert_state="not_required",
        internal=bool(manifest.get("internal")),
    )
    session.add(version)
    await session.flush()
    await enqueue(
        session, "build_version", {"version_id": str(version_id)}, dedupe_key=f"build:{version_id}"
    )
    await audit(
        session,
        action="agent.version_published",
        actor_type=principal.actor()[0],
        actor_id=str(principal.user.id),
        target_type="agent_version",
        target_id=str(version_id),
        tenant_id=principal.tenant_id,
        details={"agent_id": str(agent.id), "version": manifest["version"]},
    )
    await session.commit()
    await session.refresh(version)
    return version_detail(version, slug)


def _developer_agent(agent: m.Agent, versions: list[m.AgentVersion]) -> pub.DeveloperAgent:
    latest = next((v for v in versions if v.id == agent.latest_version_id), None)
    return pub.DeveloperAgent(
        id=agent.id,
        slug=agent.slug,
        name=agent.name,
        listed=agent.listed,
        latest_version=pub.VersionRef(id=latest.id, version=latest.version) if latest else None,
        versions=[
            pub.DeveloperVersionItem(
                id=v.id,
                version=v.version,
                build_state=v.build_state,
                cert_state=v.cert_state,
                created_at=v.created_at,
            )
            for v in versions
        ],
    )


async def _versions(session: AsyncSession, agent_id: uuid.UUID) -> list[m.AgentVersion]:
    return list(
        (
            await session.execute(
                select(m.AgentVersion)
                .where(m.AgentVersion.agent_id == agent_id)
                .order_by(m.AgentVersion.created_at.desc(), m.AgentVersion.id.desc())
            )
        )
        .scalars()
        .all()
    )


@router.get("/agents", response_model=pub.DeveloperAgentList)
async def list_agents(
    principal: Principal = Depends(developer), session: AsyncSession = Depends(db)
) -> pub.DeveloperAgentList:
    agents = (
        (
            await session.execute(
                select(m.Agent)
                .where(m.Agent.publisher_user_id == principal.user.id)
                .order_by(m.Agent.created_at.desc(), m.Agent.id.desc())
            )
        )
        .scalars()
        .all()
    )
    items = [_developer_agent(a, await _versions(session, a.id)) for a in agents]
    return pub.DeveloperAgentList(items=items, next_cursor=None)


@router.get("/agents/{slug}", response_model=pub.DeveloperAgent)
async def get_agent(
    slug: str, principal: Principal = Depends(developer), session: AsyncSession = Depends(db)
) -> pub.DeveloperAgent:
    agent = await _owned_agent(session, principal, slug)
    return _developer_agent(agent, await _versions(session, agent.id))


@router.get("/versions/{version_id}", response_model=pub.VersionDetail)
async def get_version(
    version_id: uuid.UUID,
    principal: Principal = Depends(developer),
    session: AsyncSession = Depends(db),
) -> pub.VersionDetail:
    version, agent = await _owned_version(session, principal, version_id)
    report, trials = await _report(session, version.id)
    return version_detail(version, agent.slug, report, trials)


@router.get("/versions/{version_id}/build-log", response_class=PlainTextResponse)
async def build_log(
    version_id: uuid.UUID,
    principal: Principal = Depends(developer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> PlainTextResponse:
    version, _ = await _owned_version(session, principal, version_id)
    if not version.build_id:
        return PlainTextResponse(version.build_log_tail or "")
    try:
        text = await c.clients.runtime.get_build_log(version.build_id)
    except UpstreamError:
        text = version.build_log_tail or ""
    return PlainTextResponse(text[: 1024 * 1024])


@router.post("/agents/{slug}/listing", response_model=pub.ListingResponse)
async def set_listing(
    slug: str,
    body: pub.ListingRequest,
    principal: Principal = Depends(developer),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.ListingResponse:
    agent = await _owned_agent(session, principal, slug)
    if body.listed:
        ok = await refresh_listing(session, agent, phase=c.settings.platform_phase, force_list=True)
        if not ok or not agent.listed:  # internal-only agents are never listed
            raise ApiError(409, "VERSION_NOT_AVAILABLE", "No built (and certified) version to list")
        await audit(
            session,
            action="agent.listed",
            actor_type="user",
            actor_id=str(principal.user.id),
            target_type="agent",
            target_id=str(agent.id),
            tenant_id=principal.tenant_id,
        )
    else:
        agent.listed = False
        await audit(
            session,
            action="agent.delisted",
            actor_type="user",
            actor_id=str(principal.user.id),
            target_type="agent",
            target_id=str(agent.id),
            tenant_id=principal.tenant_id,
        )
    await session.commit()
    return pub.ListingResponse(listed=agent.listed)
