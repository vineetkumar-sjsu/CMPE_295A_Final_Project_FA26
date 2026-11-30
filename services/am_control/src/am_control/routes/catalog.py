"""Catalog and tools (docs/plan/04 §2.2; P1 keyword search, P2 hybrid semantic search)."""

import base64
import json
import uuid
from dataclasses import dataclass
from typing import Any, Literal

import structlog
from am_common.errors import ApiError
from am_contracts import control_public as pub
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext, Principal, ctx, current_user, db
from am_control.services.clients import UpstreamError
from am_control.services.listing import installable
from am_control.services.views import (
    certification_view,
    manifest_view,
    pricing,
    trust_summary,
)

log = structlog.get_logger()
router = APIRouter(prefix="/api/v1", tags=["catalog"])

CATEGORY_TITLES = {
    "support": "Customer support",
    "pricing": "Pricing",
    "finance": "Finance & invoicing",
    "marketing": "Marketing",
    "analytics": "Analytics",
    "operations": "Operations",
    "other": "Other",
}


@dataclass
class _Row:
    agent: m.Agent
    version: m.AgentVersion
    publisher: str
    report: m.CertificationReport | None
    rank: float
    similarity: float
    score: float = 0.0


def _encode(key: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(key).encode()).decode().rstrip("=")


def _decode(cursor: str) -> list[Any]:
    try:
        value = json.loads(base64.urlsafe_b64decode((cursor + "=" * (-len(cursor) % 4)).encode()))
        if not isinstance(value, list):
            raise ValueError
        return value
    except ValueError as exc:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Invalid cursor",
            {"errors": [{"path": "/cursor", "message": "invalid cursor"}]},
        ) from exc


async def _installed_agent_ids(session: AsyncSession, tenant_id: uuid.UUID) -> set[uuid.UUID]:
    rows = await session.execute(
        select(m.Installation.agent_id).where(
            m.Installation.tenant_id == tenant_id,
            m.Installation.deleted_at.is_(None),
            m.Installation.purpose == "standard",
        )
    )
    return {r[0] for r in rows.all()}


def _summary(row: _Row, installed: set[uuid.UUID]) -> pub.AgentSummary:
    v = row.version
    return pub.AgentSummary(
        id=row.agent.id,
        slug=row.agent.slug,
        name=row.agent.name,
        summary=row.agent.summary,
        category=row.agent.category,
        publisher_name=row.publisher,
        latest_version=pub.LatestVersionSummary(
            id=v.id,
            version=v.version,
            modes=v.modes,
            pricing=pricing(v.manifest),
            published_at=v.published_at or v.created_at,
        ),
        trust=trust_summary(v, row.report),
        rating_avg=None,
        rating_count=0,
        installed=row.agent.id in installed,
    )


@router.get("/catalog/agents", response_model=pub.AgentSummaryPage)
async def list_agents(
    q: str | None = None,
    category: str | None = None,
    pricing_model: Literal["free", "per_run", "monthly"] | None = None,
    mode: Literal["ready_to_use", "configurable"] | None = None,
    sort: Literal["relevance", "reliability", "newest", "rating"] = "relevance",
    include_unlisted: bool = False,
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    principal: Principal = Depends(current_user),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.AgentSummaryPage:
    query_text = (q or "").strip() or None
    tsq = func.websearch_to_tsquery("english", query_text) if query_text else None
    rank_col = func.ts_rank(m.Agent.search_tsv, tsq) if tsq is not None else literal(0.0)
    qvec: list[float] | None = None
    if query_text and c.settings.platform_phase >= 2:
        try:
            qvec = (await c.clients.llm.embed([query_text]))[0]
        except (UpstreamError, IndexError, KeyError):
            log.warning("catalog.embed_failed")  # degrade to keyword search
    sim_col: Any = (
        (1 - m.AgentVersion.search_embedding.cosine_distance(qvec))
        if qvec is not None
        else literal(0.0)
    )
    stmt = (
        select(
            m.Agent,
            m.AgentVersion,
            m.User.display_name,
            m.CertificationReport,
            rank_col.label("rank"),
            sim_col.label("sim"),
        )
        .join(m.AgentVersion, m.AgentVersion.id == m.Agent.latest_version_id)
        .join(m.User, m.User.id == m.Agent.publisher_user_id)
        .outerjoin(
            m.CertificationReport, m.CertificationReport.agent_version_id == m.AgentVersion.id
        )
    )
    if not (include_unlisted and principal.is_admin):
        stmt = stmt.where(m.Agent.listed.is_(True))
    if category:
        stmt = stmt.where(m.Agent.category == category)
    if pricing_model:
        stmt = stmt.where(m.AgentVersion.manifest["pricing"]["model"].astext == pricing_model)
    if mode:
        stmt = stmt.where(m.AgentVersion.modes.contains([mode]))
    if tsq is not None and qvec is None:
        stmt = stmt.where(m.Agent.search_tsv.op("@@")(tsq))
    rows = [
        _Row(
            agent=a,
            version=v,
            publisher=name,
            report=r,
            rank=float(rank or 0),
            similarity=float(sim or 0),
        )
        for a, v, name, r, rank, sim in (await session.execute(stmt)).all()
    ]
    if qvec is not None:
        # Hybrid (04 §2.2 P2): top 200 by either signal, then blend.
        by_sim = sorted(rows, key=lambda r: -r.similarity)[:200]
        by_rank = sorted([r for r in rows if r.rank > 0], key=lambda r: -r.rank)[:200]
        pool = {r.agent.id: r for r in by_sim + by_rank}
        rows = list(pool.values())
        max_rank = max((r.rank for r in rows), default=0.0) or 1.0
        for r in rows:
            search = 0.6 * r.similarity + 0.4 * (r.rank / max_rank)
            reliability = (
                float(r.report.pass_k) if r.report and r.report.pass_k is not None else 0.0
            )
            r.score = 0.8 * search + 0.2 * reliability
    else:
        for r in rows:
            r.score = r.rank

    def newest_key(r: _Row) -> list[Any]:
        published = (r.version.published_at or r.version.created_at).timestamp()
        return [-published, str(r.agent.id)]

    def key(r: _Row) -> list[Any]:
        if sort == "reliability":
            pk = float(r.report.pass_k) if r.report and r.report.pass_k is not None else None
            asr = float(r.report.asr) if r.report and r.report.asr is not None else 1.0
            return [1 if pk is None else 0, -(pk or 0.0), asr, *newest_key(r)]
        if sort == "relevance" and query_text:
            return [-round(r.score, 9), *newest_key(r)]
        return newest_key(r)  # newest; rating (P3) falls back to newest

    rows.sort(key=key)
    if cursor:
        last = _decode(cursor)
        rows = [r for r in rows if key(r) > last]
    page = rows[:limit]
    next_cursor = _encode(key(page[-1])) if len(rows) > limit and page else None
    installed = await _installed_agent_ids(session, principal.tenant_id)
    return pub.AgentSummaryPage(
        items=[_summary(r, installed) for r in page], next_cursor=next_cursor
    )


async def _agent_row(session: AsyncSession, slug: str, principal: Principal) -> _Row:
    row = (
        await session.execute(
            select(m.Agent, m.AgentVersion, m.User.display_name, m.CertificationReport)
            .join(m.AgentVersion, m.AgentVersion.id == m.Agent.latest_version_id)
            .join(m.User, m.User.id == m.Agent.publisher_user_id)
            .outerjoin(
                m.CertificationReport, m.CertificationReport.agent_version_id == m.AgentVersion.id
            )
            .where(m.Agent.slug == slug)
        )
    ).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Agent not found")
    agent = row[0]
    owner = agent.publisher_user_id == principal.user.id
    if not agent.listed and not (principal.is_admin or owner):
        raise ApiError(404, "NOT_FOUND", "Agent not found")
    return _Row(agent=agent, version=row[1], publisher=row[2], report=row[3], rank=0, similarity=0)


@router.get("/catalog/agents/{slug}", response_model=pub.AgentDetail)
async def get_agent(
    slug: str,
    principal: Principal = Depends(current_user),
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.AgentDetail:
    row = await _agent_row(session, slug, principal)
    versions = (
        (
            await session.execute(
                select(m.AgentVersion)
                .where(m.AgentVersion.agent_id == row.agent.id)
                .order_by(m.AgentVersion.created_at.desc(), m.AgentVersion.id.desc())
            )
        )
        .scalars()
        .all()
    )
    privileged = principal.is_admin or row.agent.publisher_user_id == principal.user.id
    visible = [v for v in versions if privileged or installable(v, c.settings.platform_phase)]
    installed = await _installed_agent_ids(session, principal.tenant_id)
    summary = _summary(row, installed)
    return pub.AgentDetail(
        **summary.model_dump(),
        description=row.agent.description,
        versions=[
            pub.AgentVersionListItem(
                id=v.id,
                version=v.version,
                published_at=v.published_at,
                build_state=v.build_state,
                cert_state=v.cert_state,
            )
            for v in visible
        ],
        manifest=manifest_view(row.version, c.catalog),
    )


@router.get(
    "/catalog/agents/{slug}/versions/{version}/certification",
    response_model=pub.CertificationReport,
)
async def get_certification(
    slug: str,
    version: str,
    principal: Principal = Depends(current_user),
    session: AsyncSession = Depends(db),
) -> pub.CertificationReport:
    row = (
        await session.execute(
            select(m.Agent, m.AgentVersion, m.CertificationReport)
            .join(m.AgentVersion, m.AgentVersion.agent_id == m.Agent.id)
            .join(
                m.CertificationReport, m.CertificationReport.agent_version_id == m.AgentVersion.id
            )
            .where(m.Agent.slug == slug, m.AgentVersion.version == version)
        )
    ).first()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Certification report not found")
    agent, _, report = row
    owner = principal.is_admin or agent.publisher_user_id == principal.user.id
    if not agent.listed and not owner:
        raise ApiError(404, "NOT_FOUND", "Certification report not found")
    trials = None
    if owner:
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
    return certification_view(report, trials)


@router.get("/catalog/categories", response_model=pub.CategoryList)
async def categories(
    principal: Principal = Depends(current_user), session: AsyncSession = Depends(db)
) -> pub.CategoryList:
    counts = dict(
        (
            await session.execute(
                select(m.Agent.category, func.count())
                .where(m.Agent.listed.is_(True), m.Agent.latest_version_id.is_not(None))
                .group_by(m.Agent.category)
            )
        ).all()
    )
    return pub.CategoryList(
        items=[
            pub.Category(id=k, title=t, agent_count=int(counts.get(k, 0)))
            for k, t in CATEGORY_TITLES.items()
        ]
    )


@router.get("/tools", response_model=pub.ToolDescriptorViewList)
async def tools(
    principal: Principal = Depends(current_user), c: AppContext = Depends(ctx)
) -> pub.ToolDescriptorViewList:
    items = [
        pub.ToolDescriptorView(
            name=t.name,
            title=t.title,
            description=t.description,
            risk=t.risk,
            side_effect=t.side_effect,
            connector=t.connector,
        )
        for t in sorted(c.catalog.tools.values(), key=lambda t: t.name)
    ]
    return pub.ToolDescriptorViewList(items=items)
