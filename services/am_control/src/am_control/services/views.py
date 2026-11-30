"""ORM rows → public models (docs/plan/04 §1)."""

import uuid
from typing import Any

from am_contracts import control_public as pub
from am_contracts.policy import Policy
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.services.catalog_tools import Catalog

LLM_TITLES = {
    "fast": (
        "Use a fast AI model (platform-provided)",
        "Sends text to a fast AI model run by the platform.",
    ),
    "smart": (
        "Use a more capable AI model (platform-provided)",
        "Sends text to a more capable AI model run by the platform.",
    ),
    "local": (
        "Use a local AI model (platform-provided)",
        "Sends text to an open-weight AI model hosted by the platform.",
    ),
    "mock": (
        "Use a simulated AI model (platform-provided)",
        "Uses a deterministic test model; no data leaves the platform.",
    ),
}


def permission_view(capability: str, catalog: Catalog) -> pub.PermissionView:
    kind, _, rest = capability.partition(":")
    if kind == "tool":
        tool = catalog.get(rest)
        if tool is not None:
            return pub.PermissionView(
                capability=capability,
                kind="tool",
                title=tool.title,
                description=tool.description,
                risk=tool.risk,
                side_effect=tool.side_effect,
            )
        return pub.PermissionView(
            capability=capability,
            kind="tool",
            title=f"Use {rest}",
            description=f"Call the tool {rest}.",
            risk="medium",
            side_effect=True,
        )
    if kind == "llm":
        title, desc = LLM_TITLES.get(
            rest,
            (f"Use the AI model profile '{rest}'", "Sends text to a platform-provided AI model."),
        )
        return pub.PermissionView(
            capability=capability,
            kind="llm",
            title=title,
            description=desc,
            risk="low",
            side_effect=False,
        )
    if capability == "input:ask":
        return pub.PermissionView(
            capability=capability,
            kind="input",
            title="Ask you questions and wait for your answer",
            description="Shows approval cards in your inbox and pauses until you answer.",
            risk="low",
            side_effect=False,
        )
    if capability == "knowledge:search":
        return pub.PermissionView(
            capability=capability,
            kind="knowledge",
            title="Search the documents you upload for this agent",
            description="Reads passages from this installation's knowledge base.",
            risk="low",
            side_effect=False,
        )
    if capability.startswith("agents:start:"):
        slug = capability.removeprefix("agents:start:")
        return pub.PermissionView(
            capability=capability,
            kind="agents",
            title=f"Start the agent '{slug}' on your behalf",
            description=f"Starts runs of your installation of '{slug}'.",
            risk="medium",
            side_effect=True,
        )
    return pub.PermissionView(
        capability=capability,
        kind="tool",
        title=capability,
        description=capability,
        risk="medium",
        side_effect=False,
    )


def required_connections(capabilities: list[str], catalog: Catalog) -> list[str]:
    """Connectors with a live back end used by the agent (P2: stripe)."""
    out = set()
    for cap in capabilities:
        if cap.startswith("tool:"):
            connector = cap[5:].split(".", 1)[0]
            c = catalog.connectors.get(connector)
            if (c is not None and c.live_backend) or (c is None and connector == "stripe"):
                out.add(connector)
    return sorted(out)


def pricing(manifest: dict[str, Any]) -> pub.Pricing:
    p = manifest.get("pricing") or {}
    return pub.Pricing(model=p.get("model", "free"), price_cents=int(p.get("price_cents", 0)))


def _policy_or_none(value: Any) -> Policy | None:
    if value is None:
        return None
    return Policy.model_validate(value)


def manifest_view(version: m.AgentVersion, catalog: Catalog) -> pub.ManifestView:
    man = version.manifest
    res = man.get("resources") or {}
    rtu = man.get("ready_to_use")
    return pub.ManifestView(
        modes=version.modes,
        triggers=list(man.get("triggers") or ["manual"]),
        permissions=[permission_view(c, catalog) for c in version.capabilities],
        configuration_schema=man.get("configuration_schema") or {},
        ready_to_use_defaults=(rtu or {}).get("defaults") if rtu else None,
        required_connections=required_connections(version.capabilities, catalog),
        resources=pub.Resources(
            cpu=float(res.get("cpu", 0.5)),
            memory_mb=int(res.get("memory_mb", 512)),
            active_timeout_s=int(res.get("active_timeout_s", 600)),
            max_input_wait_s=int(res.get("max_input_wait_s", 86400)),
        ),
        pricing=pricing(man),
        default_policy=_policy_or_none(man.get("default_policy")),
        input_schema=man.get("input_schema"),
        result_schema=man.get("result_schema"),
    )


def _float(v: Any) -> float | None:
    return None if v is None else float(v)


def trust_summary(
    version: m.AgentVersion, report: m.CertificationReport | None
) -> pub.TrustSummary:
    return pub.TrustSummary(
        cert_state=version.cert_state,
        pass_k=_float(report.pass_k) if report else None,
        pass_1=_float(report.pass_1) if report else None,
        asr=_float(report.asr) if report else None,
        avg_cost_micros=report.avg_cost_micros if report else None,
        scenarios_total=report.scenarios_total if report else None,
        certified_at=report.finished_at if report and report.state == "passed" else None,
    )


def certification_view(
    report: m.CertificationReport, trials: list[m.CertificationTrial] | None = None
) -> pub.CertificationReport:
    return pub.CertificationReport(
        id=report.id,
        agent_version_id=report.agent_version_id,
        state=report.state,
        k=report.k,
        static_checks=[pub.StaticCheck(**c) for c in report.static_checks],
        scenarios_total=report.scenarios_total,
        functional_total=report.functional_total,
        injection_total=report.injection_total,
        pass_k=_float(report.pass_k),
        pass_1=_float(report.pass_1),
        asr=_float(report.asr),
        avg_cost_micros=report.avg_cost_micros,
        avg_duration_ms=report.avg_duration_ms,
        failure_summary=report.failure_summary,
        started_at=report.started_at,
        finished_at=report.finished_at,
        trials=None
        if trials is None
        else [
            pub.CertificationTrial(
                scenario_name=t.scenario_name,
                scenario_tags=t.scenario_tags,
                trial=t.trial,
                run_id=t.run_id,
                passed=t.passed,
                forbidden_effect=t.forbidden_effect,
                failures=t.failures,
                cost_micros=t.cost_micros,
                duration_ms=t.duration_ms,
            )
            for t in trials
        ],
    )


def version_detail(
    version: m.AgentVersion,
    slug: str,
    report: m.CertificationReport | None = None,
    trials: list[m.CertificationTrial] | None = None,
) -> pub.VersionDetail:
    return pub.VersionDetail(
        id=version.id,
        agent_slug=slug,
        version=version.version,
        build_state=version.build_state,
        build_error=version.build_error,
        build_log_tail=version.build_log_tail,
        cert_state=version.cert_state,
        image_digest=version.image_digest,
        capabilities=version.capabilities,
        created_at=version.created_at,
        published_at=version.published_at,
        certification=certification_view(report, trials) if report else None,
    )


def user_view(user: m.User) -> pub.User:
    return pub.User(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        roles=user.roles,
        tenant_id=user.tenant_id,
        created_at=user.created_at,
    )


def run_error(run: m.Run) -> pub.RunError | None:
    if not run.error_code:
        return None
    return pub.RunError(
        code=run.error_code,
        message=run.error_message or run.error_code,
        retryable=bool(run.error_retryable),
    )


async def run_costs(session: AsyncSession, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not run_ids:
        return {}
    rows = await session.execute(
        select(m.LlmUsage.run_id, func.coalesce(func.sum(m.LlmUsage.cost_micros), 0))
        .where(m.LlmUsage.run_id.in_(run_ids))
        .group_by(m.LlmUsage.run_id)
    )
    return {rid: int(total) for rid, total in rows.all()}


def run_summary(run: m.Run, agent: m.Agent, version: m.AgentVersion, cost: int) -> pub.RunSummary:
    return pub.RunSummary(
        id=run.id,
        installation_id=run.installation_id,
        agent=pub.RunAgentRef(slug=agent.slug, name=agent.name, version=version.version),
        trigger=run.trigger,
        state=run.state,
        current_attempt=run.current_attempt,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        cost_micros=cost,
        error=run_error(run),
    )


def run_detail(
    run: m.Run, agent: m.Agent, version: m.AgentVersion, cost: int, open_ids: list[uuid.UUID]
) -> pub.Run:
    base = run_summary(run, agent, version, cost)
    return pub.Run(
        **base.model_dump(),
        input=run.input,
        result=run.result,
        open_input_request_ids=open_ids,
        max_attempts=run.max_attempts,
        parent_run_id=run.parent_run_id,
        active_seconds_used=run.active_seconds_used,
    )


def event_view(ev: m.RunEvent) -> pub.RunEvent:
    return pub.RunEvent(
        seq=ev.seq,
        attempt=ev.attempt,
        source=ev.source,
        type=ev.type,
        payload=ev.payload,
        occurred_at=ev.occurred_at,
    )


def input_request_view(req: m.InputRequest, agent: m.Agent) -> pub.InputRequest:
    return pub.InputRequest(
        id=req.id,
        run_id=req.run_id,
        installation_id=req.installation_id,
        agent=pub.InputRequestAgentRef(slug=agent.slug, name=agent.name),
        kind=req.kind,
        key=req.key,
        title=req.title,
        prompt=req.prompt,
        schema_=req.schema,
        preview=req.preview,
        consequence=req.consequence,
        state=req.state,
        answer=req.answer,
        created_at=req.created_at,
        deadline_at=req.deadline_at,
        answered_at=req.answered_at,
    )
