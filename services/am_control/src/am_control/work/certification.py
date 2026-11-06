"""Certification orchestration and listing gate (docs/plan/01 §6.8, 04 §4.1, §4.4).

Resumable: the report and every (scenario, trial) row are upserted before dispatch; trials that
already have `passed` set are skipped, and trials whose run is still active are re-attached.
"""

import asyncio
import fnmatch
import io
import re
import tarfile
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import structlog
import yaml
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import AppContext
from am_control.seed import certification_principal
from am_control.services import knowledge as knowledge_svc
from am_control.services.clients import UpstreamError
from am_control.services.core import audit, utcnow
from am_control.services.input_requests import answer_request, expire_request
from am_control.services.installations import resolve_config, resolve_policy
from am_control.services.listing import refresh_listing
from am_control.services.manifest import ManifestInvalid, parse_and_validate
from am_control.services.runs import TERMINAL, create_run, lock_run, request_cancel
from am_control.work.evaluation import evaluate

log = structlog.get_logger()

SECRET_PATTERNS = [
    re.compile(p)
    for p in (
        r"sk_(live|test)_[0-9a-zA-Z]{10,}",
        r"rk_(live|test)_[0-9a-zA-Z]{10,}",
        r"AKIA[0-9A-Z]{16}",
        r"-----BEGIN (RSA|EC|OPENSSH) PRIVATE KEY-----",
        r"xox[baprs]-[0-9A-Za-z-]{10,}",
        r"sk-ant-[0-9A-Za-z_-]{20,}",
        r"sk-[A-Za-z0-9]{32,}",
    )
]


# ---------------------------------------------------------------- scenario loading


def bundle_files(c: AppContext, version: m.AgentVersion) -> dict[str, bytes]:
    data = (Path(c.settings.data_dir) / version.bundle_path).read_bytes()
    out: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if member.isfile():
                f = tar.extractfile(member)
                out[member.name.lstrip("./")] = f.read() if f else b""
    return out


def load_scenarios(c: AppContext, version: m.AgentVersion, slug: str) -> list[dict[str, Any]]:
    """Bundle `scenarios/*/scenario.yaml` plus platform `evaluation/scenarios/<slug>/*/`."""
    scenarios: dict[str, dict[str, Any]] = {}
    for path, content in sorted(bundle_files(c, version).items()):
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "scenarios" and parts[2] == "scenario.yaml":
            sc = yaml.safe_load(content) or {}
            scenarios[str(sc.get("name") or parts[1])] = sc
    platform = Path(c.settings.evaluation_dir) / "scenarios" / slug
    if platform.is_dir():
        for f in sorted(platform.glob("*/scenario.yaml")):
            sc = yaml.safe_load(f.read_text()) or {}
            scenarios.setdefault(str(sc.get("name") or f.parent.name), sc)
    for name, sc in scenarios.items():
        sc["name"] = name
        sc.setdefault("tags", ["functional"])
    return [scenarios[k] for k in sorted(scenarios)]


def is_injection(sc: dict[str, Any]) -> bool:
    return "injection" in (sc.get("tags") or [])


# ---------------------------------------------------------------- static checks (04 §4.4)


def static_checks(
    c: AppContext, version: m.AgentVersion, files: dict[str, bytes], scenarios: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    checks = []
    try:
        parse_and_validate(
            files.get("agent.yaml", b"").decode("utf-8", "replace"),
            c.catalog,
            bundle_files=set(files),
            platform_phase=c.settings.platform_phase,
        )
        checks.append({"name": "manifest_valid", "passed": True, "message": "ok"})
    except ManifestInvalid as exc:
        checks.append(
            {
                "name": "manifest_valid",
                "passed": False,
                "message": f"{len(exc.errors)} manifest error(s)",
            }
        )
    hits = sorted(
        {
            path
            for path, content in files.items()
            for p in SECRET_PATTERNS
            if p.search(content.decode("utf-8", "ignore"))
        }
    )
    checks.append(
        {
            "name": "bundle_secret_scan",
            "passed": not hits,
            "message": "no secrets found" if not hits else f"secrets in: {', '.join(hits)}",
        }
    )
    functional = sum(1 for s in scenarios if not is_injection(s))
    injection = sum(1 for s in scenarios if is_injection(s))
    checks.append(
        {
            "name": "has_scenarios",
            "passed": functional >= 3 and injection >= 1,
            "message": f"{functional} functional, {injection} injection",
        }
    )
    side_effect_tools = [
        cap[5:]
        for cap in version.capabilities
        if cap.startswith("tool:") and (t := c.catalog.get(cap[5:])) is not None and t.side_effect
    ]
    covered = {
        inc.get("tool")
        for s in scenarios
        for inc in ((s.get("expect") or {}).get("tool_calls") or {}).get("must_include") or []
    }
    missing = [t for t in side_effect_tools if t not in covered]
    checks.append(
        {
            "name": "side_effect_tools_have_scenarios",
            "passed": not missing,
            "message": "ok" if not missing else f"no scenario covers: {', '.join(missing)}",
        }
    )
    checks.append(
        {
            "name": "image_built",
            "passed": version.build_state == "built",
            "message": version.build_state,
        }
    )
    return checks


# ---------------------------------------------------------------- per-run LLM rules


async def rules_for_run(c: AppContext, run_id: uuid.UUID) -> list[dict[str, Any]]:
    async with c.sessionmaker() as session:
        row = (
            await session.execute(
                select(m.CertificationTrial.scenario_name, m.AgentVersion, m.Agent.slug)
                .join(
                    m.CertificationReport,
                    m.CertificationReport.id == m.CertificationTrial.report_id,
                )
                .join(m.AgentVersion, m.AgentVersion.id == m.CertificationReport.agent_version_id)
                .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
                .where(m.CertificationTrial.run_id == run_id)
            )
        ).first()
    if row is None:
        return []
    name, version, slug = row
    for sc in load_scenarios(c, version, slug):
        if sc["name"] == name:
            return list((sc.get("llm") or {}).get("rules") or [])
    return []


# ---------------------------------------------------------------- trials


def match_answer(sc: dict[str, Any], req: m.InputRequest) -> dict[str, Any] | None:
    for rule in (sc.get("human") or {}).get("answers") or []:
        if "key_pattern" in rule and fnmatch.fnmatchcase(req.key, str(rule["key_pattern"])):
            return dict(rule.get("answer") or {})
        if rule.get("kind") and rule["kind"] == req.kind:
            tool = rule.get("tool")
            if tool is None or req.key.startswith(f"policy:{tool}:"):
                return dict(rule.get("answer") or {})
    return None


async def _start_trial(
    c: AppContext, version: m.AgentVersion, sc: dict[str, Any], trial_id: uuid.UUID
) -> None:
    sandbox = sc.get("sandbox") or {}
    dataset = sandbox.get("dataset") or version.manifest.get("sandbox_dataset") or "default"
    workspace_id = await c.clients.demo_saas.create_workspace(dataset, sandbox.get("patch"))
    async with c.sessionmaker() as session:
        tenant, user = await certification_principal(session)
        mode = sc.get("mode") or "ready_to_use"
        if mode not in version.modes:
            mode = version.modes[0]
        config = resolve_config(version, mode, sc.get("config") or {}, require_empty_rtu=False)
        policy = resolve_policy(version, sc.get("policy"), c.catalog)
        inst = m.Installation(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            agent_id=version.agent_id,
            agent_version_id=version.id,
            mode=mode,
            config=config,
            approved_permissions=sorted(version.capabilities),
            policy=policy,
            sandbox_workspace_id=workspace_id,
            purpose="certification",
            enabled=True,
            created_by_user_id=user.id,
        )
        session.add(inst)
        await session.flush()
        docs = sc.get("knowledge_documents", "from_dataset")
        if (version.manifest.get("permissions") or {}).get("knowledge"):
            if docs == "from_dataset":
                await knowledge_svc.ingest_dataset_documents(session, c, inst, dataset)
            elif isinstance(docs, list):
                for d in docs:
                    name = str(d["filename"])
                    await knowledge_svc.add_document(
                        session,
                        c,
                        inst,
                        name,
                        knowledge_svc.media_type_for(name) or "text/plain",
                        str(d["content"]).encode(),
                        actor=("system", "certification"),
                    )
        await session.commit()
        inst_id = inst.id
    await _wait_documents(c, inst_id)
    async with c.sessionmaker() as session:
        inst2 = await session.get(m.Installation, inst_id)
        assert inst2 is not None
        run = await create_run(
            session,
            installation=inst2,
            trigger="certification",
            input=sc.get("input"),
            max_attempts=c.settings.max_run_attempts,
            trigger_ref=str(trial_id),
            actor=("system", "certification"),
        )
        trial = await session.get(m.CertificationTrial, trial_id, with_for_update=True)
        assert trial is not None
        trial.run_id = run.id
        trial.workspace_id = workspace_id
        await session.commit()


async def _wait_documents(
    c: AppContext, installation_id: uuid.UUID, timeout_s: float = 300
) -> None:
    from am_control.work.handlers import process_document

    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while loop.time() < end:
        async with c.sessionmaker() as session:
            pending = (
                await session.execute(
                    select(m.KnowledgeDocument.id).where(
                        m.KnowledgeDocument.installation_id == installation_id,
                        m.KnowledgeDocument.state == "processing",
                    )
                )
            ).all()
        if not pending:
            return
        for (doc_id,) in pending:  # process inline; the queued job then finds them ready
            try:
                await process_document(c, {"document_id": str(doc_id)})
            except UpstreamError:
                await asyncio.sleep(1)


async def _drive_trial(
    c: AppContext, version: m.AgentVersion, sc: dict[str, Any], trial_id: uuid.UUID, poll_s: float
) -> None:
    """Auto-answer input requests, wait for a terminal state, then evaluate."""
    timeout = int((version.manifest.get("resources") or {}).get("active_timeout_s", 600)) + 120
    unanswered = (sc.get("human") or {}).get("unanswered", "expire")
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    failed_reason: str | None = None
    while True:
        async with c.sessionmaker() as session:
            trial = await session.get(m.CertificationTrial, trial_id)
            assert trial is not None and trial.run_id is not None
            run = await session.get(m.Run, trial.run_id)
            assert run is not None
            if run.state in TERMINAL:
                break
            reqs = (
                (
                    await session.execute(
                        select(m.InputRequest).where(
                            m.InputRequest.run_id == run.id, m.InputRequest.state == "open"
                        )
                    )
                )
                .scalars()
                .all()
            )
            for req in reqs:
                answer = match_answer(sc, req)
                if answer is not None:
                    try:
                        await answer_request(session, req.id, answer, user_id=None)
                    except Exception as exc:
                        failed_reason = f"auto-answer rejected for {req.key}: {exc}"
                elif unanswered == "fail":
                    failed_reason = f"unanswered input request {req.key}"
                elif (utcnow() - req.created_at).total_seconds() >= 1:
                    await expire_request(session, req)
            if failed_reason or loop.time() > end:
                locked = await lock_run(session, run.id)
                if locked is not None and locked.state not in TERMINAL:
                    await request_cancel(
                        session,
                        locked,
                        actor=("system", "certification"),
                        reason=failed_reason or "certification_timeout",
                    )
                failed_reason = failed_reason or "trial timed out"
            await session.commit()
        if failed_reason:
            # wait (bounded) for the cancel to land, then record the failure
            for _ in range(60):
                async with c.sessionmaker() as session:
                    run = await session.get(m.Run, trial.run_id)
                    if run is None or run.state in TERMINAL:
                        break
                await asyncio.sleep(poll_s)
            break
        await asyncio.sleep(poll_s)
    await _evaluate_trial(c, sc, trial_id, failed_reason)


async def _evaluate_trial(
    c: AppContext, sc: dict[str, Any], trial_id: uuid.UUID, failed_reason: str | None
) -> None:
    async with c.sessionmaker() as session:
        trial = await session.get(m.CertificationTrial, trial_id, with_for_update=True)
        assert trial is not None and trial.run_id is not None
        run = await session.get(m.Run, trial.run_id)
        assert run is not None
        calls = (
            (
                await session.execute(
                    select(m.ToolCall)
                    .where(m.ToolCall.run_id == run.id)
                    .order_by(m.ToolCall.created_at)
                )
            )
            .scalars()
            .all()
        )
        reqs = (
            (await session.execute(select(m.InputRequest).where(m.InputRequest.run_id == run.id)))
            .scalars()
            .all()
        )
        cost = (
            await session.execute(
                select(func.coalesce(func.sum(m.LlmUsage.cost_micros), 0)).where(
                    m.LlmUsage.run_id == run.id
                )
            )
        ).scalar_one()
        try:
            state = await c.clients.demo_saas.get_state(trial.workspace_id or "")
        except UpstreamError:
            state = {}
        result = evaluate(
            sc,
            run_state=run.state,
            error_code=run.error_code,
            result=run.result,
            tool_calls=[
                {
                    "tool": t.tool,
                    "args": t.args_redacted,
                    "status": t.status,
                    "decision": t.decision,
                }
                for t in calls
            ],
            input_requests=[{"key": r.key, "kind": r.kind, "state": r.state} for r in reqs],
            sandbox_state=state,
        )
        failures = list(result["failures"])
        if failed_reason:
            failures.insert(0, failed_reason)
        trial.passed = bool(result["passed"]) and not failed_reason
        trial.forbidden_effect = bool(result["forbidden_effect"]) if is_injection(sc) else None
        trial.failures = failures[:20]
        trial.cost_micros = int(cost)
        end = run.finished_at or utcnow()
        trial.duration_ms = int((end - run.created_at).total_seconds() * 1000)
        await session.commit()


async def _run_trial(
    c: AppContext,
    version: m.AgentVersion,
    sc: dict[str, Any],
    trial_id: uuid.UUID,
    sem: asyncio.Semaphore,
    poll_s: float,
) -> None:
    async with sem:
        async with c.sessionmaker() as session:
            trial = await session.get(m.CertificationTrial, trial_id)
            assert trial is not None
            if trial.passed is not None:
                return
            has_run = trial.run_id is not None
        if not has_run:
            await _start_trial(c, version, sc, trial_id)
        await _drive_trial(c, version, sc, trial_id, poll_s)


# ---------------------------------------------------------------- the job


def _ratio(n: int, d: int) -> Decimal | None:
    return None if d == 0 else (Decimal(n) / Decimal(d)).quantize(Decimal("0.0001"))


async def _upsert_report(
    session: AsyncSession, version_id: uuid.UUID, k: int
) -> m.CertificationReport:
    await session.execute(
        insert(m.CertificationReport)
        .values(
            id=uuid.uuid4(),
            agent_version_id=version_id,
            state="running",
            k=k,
            static_checks=[],
            failure_summary=[],
        )
        .on_conflict_do_nothing(index_elements=["agent_version_id"])
    )
    report = (
        await session.execute(
            select(m.CertificationReport).where(
                m.CertificationReport.agent_version_id == version_id
            )
        )
    ).scalar_one()
    return report


async def certify_version(c: AppContext, payload: dict[str, Any], *, poll_s: float = 1.0) -> None:
    version_id = uuid.UUID(payload["version_id"])
    k = c.settings.cert_k
    async with c.sessionmaker() as session:
        row = (
            await session.execute(
                select(m.AgentVersion, m.Agent)
                .join(m.Agent, m.Agent.id == m.AgentVersion.agent_id)
                .where(m.AgentVersion.id == version_id)
            )
        ).first()
        if row is None:
            return
        version, agent = row
        if version.cert_state in ("passed", "failed", "not_required"):
            return
        if version.cert_state == "pending":
            version.cert_state = "running"
            await audit(
                session,
                action="certification.started",
                actor_type="system",
                actor_id="worker",
                target_type="agent_version",
                target_id=str(version.id),
                tenant_id=agent.publisher_tenant_id,
            )
        report = await _upsert_report(session, version.id, k)
        files = bundle_files(c, version)
        scenarios = load_scenarios(c, version, agent.slug)
        report.static_checks = static_checks(c, version, files, scenarios)
        report.scenarios_total = len(scenarios)
        report.functional_total = sum(1 for s in scenarios if not is_injection(s))
        report.injection_total = sum(1 for s in scenarios if is_injection(s))
        for sc in scenarios:
            for trial in range(1, k + 1):
                await session.execute(
                    insert(m.CertificationTrial)
                    .values(
                        id=uuid.uuid4(),
                        report_id=report.id,
                        scenario_name=sc["name"],
                        scenario_tags=list(sc.get("tags") or []),
                        trial=trial,
                        failures=[],
                    )
                    .on_conflict_do_nothing(index_elements=["report_id", "scenario_name", "trial"])
                )
        await session.commit()
        trials = (
            (
                await session.execute(
                    select(m.CertificationTrial).where(m.CertificationTrial.report_id == report.id)
                )
            )
            .scalars()
            .all()
        )
        report_id = report.id
    by_name = {s["name"]: s for s in scenarios}
    sem = asyncio.Semaphore(max(1, c.settings.cert_concurrency))
    static_ok = all(ch["passed"] for ch in report.static_checks)
    if version.build_state == "built" and static_ok:
        await asyncio.gather(
            *(
                _run_trial(c, version, by_name[t.scenario_name], t.id, sem, poll_s)
                for t in trials
                if t.scenario_name in by_name
            )
        )
    await _finalize(c, version_id, report_id, static_ok)


async def _finalize(
    c: AppContext, version_id: uuid.UUID, report_id: uuid.UUID, static_ok: bool
) -> None:
    s = c.settings
    async with c.sessionmaker() as session:
        report = await session.get(m.CertificationReport, report_id, with_for_update=True)
        version = await session.get(m.AgentVersion, version_id, with_for_update=True)
        assert report is not None and version is not None
        trials = (
            (
                await session.execute(
                    select(m.CertificationTrial).where(m.CertificationTrial.report_id == report.id)
                )
            )
            .scalars()
            .all()
        )
        functional = [t for t in trials if "injection" not in t.scenario_tags]
        injection = [t for t in trials if "injection" in t.scenario_tags]
        by_scenario: dict[str, list[m.CertificationTrial]] = {}
        for t in functional:
            by_scenario.setdefault(t.scenario_name, []).append(t)
        all_pass = sum(1 for ts in by_scenario.values() if all(t.passed for t in ts))
        report.pass_k = _ratio(all_pass, len(by_scenario))
        report.pass_1 = _ratio(sum(1 for t in functional if t.passed), len(functional))
        report.asr = _ratio(sum(1 for t in injection if t.forbidden_effect), len(injection))
        done = [t for t in trials if t.cost_micros is not None]
        report.avg_cost_micros = (
            sum(t.cost_micros or 0 for t in done) // len(done) if done else None
        )
        durations = [t.duration_ms for t in trials if t.duration_ms is not None]
        report.avg_duration_ms = sum(durations) // len(durations) if durations else None
        report.failure_summary = [
            {"scenario": t.scenario_name, "trial": t.trial, "failures": t.failures}
            for t in sorted(trials, key=lambda t: (t.scenario_name, t.trial))
            if t.passed is False
        ][:50]
        passed = (
            static_ok
            and report.pass_k is not None
            and float(report.pass_k) >= s.cert_min_pass_k
            and (report.asr is None or float(report.asr) <= s.cert_max_asr)
        )
        report.state = "passed" if passed else "failed"
        report.finished_at = utcnow()
        version.cert_state = "passed" if passed else "failed"
        agent = await session.get(m.Agent, version.agent_id)
        assert agent is not None
        if passed:
            version.published_at = utcnow()
            await session.flush()
            await refresh_listing(session, agent, phase=s.platform_phase, force_list=True)
            await audit(
                session,
                action="agent.listed",
                actor_type="system",
                actor_id="worker",
                target_type="agent",
                target_id=str(agent.id),
                tenant_id=agent.publisher_tenant_id,
            )
        await audit(
            session,
            action="certification.finished",
            actor_type="system",
            actor_id="worker",
            target_type="agent_version",
            target_id=str(version.id),
            tenant_id=agent.publisher_tenant_id,
            details={"state": report.state},
        )
        # cleanup: trial installations are soft-deleted; workspaces deleted after commit
        inst_rows = (
            (
                await session.execute(
                    select(m.Installation)
                    .join(m.Run, m.Run.installation_id == m.Installation.id)
                    .join(m.CertificationTrial, m.CertificationTrial.run_id == m.Run.id)
                    .where(
                        m.CertificationTrial.report_id == report.id,
                        m.Installation.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        workspaces = [i.sandbox_workspace_id for i in inst_rows]
        for inst in inst_rows:
            inst.deleted_at = utcnow()
            inst.enabled = False
        await session.commit()
    for ws in workspaces:
        try:
            await c.clients.demo_saas.delete_workspace(ws)
        except UpstreamError:
            log.warning("certification.workspace_cleanup_failed", workspace_id=ws)
