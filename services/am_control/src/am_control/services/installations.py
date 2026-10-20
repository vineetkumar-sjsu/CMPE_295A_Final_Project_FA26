"""Install validation, readiness and views (docs/plan/04 §2.4, 05 §7)."""

import copy
import uuid
from typing import Any

from am_common.errors import ApiError
from am_contracts import control_public as pub
from am_contracts.policy import AlwaysRule, FactRule, Policy
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.services.catalog_tools import Catalog
from am_control.services.listing import installable, semver_key
from am_control.services.views import required_connections


def apply_defaults(schema: dict[str, Any], value: Any) -> Any:
    """Fill `default`s of object properties (recursively); jsonschema does not do this."""
    if not isinstance(schema, dict) or not isinstance(value, dict):
        return value
    out = copy.deepcopy(value)
    for name, sub in (schema.get("properties") or {}).items():
        if not isinstance(sub, dict):
            continue
        if name not in out and "default" in sub:
            out[name] = copy.deepcopy(sub["default"])
        if name in out and sub.get("type") == "object":
            out[name] = apply_defaults(sub, out[name])
    return out


def schema_errors(schema: dict[str, Any], value: Any) -> list[dict[str, str]]:
    validator = Draft202012Validator(schema)
    errors = []
    for e in sorted(validator.iter_errors(value), key=lambda e: list(e.absolute_path)):
        path = "/" + "/".join(str(p) for p in e.absolute_path)
        errors.append({"path": path, "message": e.message})
    return errors


def resolve_config(
    version: m.AgentVersion,
    mode: str,
    config: dict[str, Any] | None,
    *,
    require_empty_rtu: bool = True,
) -> dict[str, Any]:
    """Step 3 of install validation. Returns the config to store."""
    manifest = version.manifest
    schema = manifest.get("configuration_schema") or {"type": "object"}
    if mode == "ready_to_use":
        if require_empty_rtu and config:
            raise ApiError(
                422,
                "CONFIG_INVALID",
                "config not allowed in ready_to_use mode",
                {"errors": [{"path": "/config", "message": "must be empty"}]},
            )
        defaults = ((manifest.get("ready_to_use") or {}).get("defaults")) or {}
        merged = apply_defaults(schema, {**defaults, **(config or {})})
    else:
        merged = apply_defaults(schema, config or {})
    errors = schema_errors(schema, merged)
    if errors:
        raise ApiError(
            422,
            "CONFIG_INVALID",
            "Config does not match the configuration schema",
            {"errors": errors},
        )
    return dict(merged)


def check_permissions(version: m.AgentVersion, approved: list[str]) -> None:
    required = set(version.capabilities)
    given = set(approved)
    if required != given:
        raise ApiError(
            422,
            "PERMISSIONS_NOT_APPROVED",
            "approved_permissions must equal the version's capabilities",
            {"missing": sorted(required - given), "extra": sorted(given - required)},
        )


def resolve_policy(
    version: m.AgentVersion, policy: Policy | dict[str, Any] | None, catalog: Catalog
) -> dict[str, Any]:
    """Step 5: request policy, else manifest default_policy, else {}; validated (05 §7.1)."""
    raw: Any = policy if policy is not None else version.manifest.get("default_policy")
    if raw is None:
        return {}
    try:
        p = raw if isinstance(raw, Policy) else Policy.model_validate(raw)
    except ValidationError as exc:
        raise ApiError(
            422,
            "POLICY_INVALID",
            "Policy is invalid",
            {
                "errors": [
                    {"path": "/policy/" + "/".join(str(x) for x in e["loc"]), "message": e["msg"]}
                    for e in exc.errors()
                ]
            },
        ) from exc
    errors = []
    if catalog.tools:
        for i, rule in enumerate(p.approval_rules):
            tool = catalog.get(rule.tool)
            if tool is None or not tool.side_effect:
                errors.append(
                    {
                        "path": f"/policy/approval_rules/{i}/tool",
                        "message": f"{rule.tool} is not a side-effect tool",
                    }
                )
            elif isinstance(rule, FactRule) and rule.fact not in tool.facts:
                errors.append(
                    {
                        "path": f"/policy/approval_rules/{i}/fact",
                        "message": f"{rule.fact} is not a fact of {rule.tool}",
                    }
                )
            elif not isinstance(rule, AlwaysRule | FactRule):  # pragma: no cover
                errors.append({"path": f"/policy/approval_rules/{i}", "message": "invalid"})
        for i, name in enumerate(p.blocked_tools):
            tool = catalog.get(name)
            if tool is None or not tool.side_effect:
                errors.append(
                    {
                        "path": f"/policy/blocked_tools/{i}",
                        "message": f"{name} is not a side-effect tool",
                    }
                )
    if errors:
        raise ApiError(422, "POLICY_INVALID", "Policy is invalid", {"errors": errors})
    return p.model_dump(mode="json")


async def readiness(
    session: AsyncSession, inst: m.Installation, version: m.AgentVersion, catalog: Catalog
) -> pub.Readiness:
    missing: list[str] = []
    if inst.mode == "configurable":
        needed = required_connections(version.capabilities, catalog)
        if needed:
            active = {
                r[0]
                for r in (
                    await session.execute(
                        select(m.Connection.connector).where(
                            m.Connection.tenant_id == inst.tenant_id,
                            m.Connection.status == "active",
                        )
                    )
                ).all()
            }
            missing = [f"connection:{c}" for c in needed if c not in active]
    return pub.Readiness(ready=inst.enabled and not missing, missing=missing)


async def upgrade_available(
    session: AsyncSession, agent: m.Agent, version: m.AgentVersion, phase: int
) -> pub.UpgradeAvailable | None:
    versions = (
        (await session.execute(select(m.AgentVersion).where(m.AgentVersion.agent_id == agent.id)))
        .scalars()
        .all()
    )
    newer = [
        v
        for v in versions
        if installable(v, phase) and semver_key(v.version) > semver_key(version.version)
    ]
    if not newer:
        return None
    best = max(newer, key=lambda v: semver_key(v.version))
    return pub.UpgradeAvailable(version_id=best.id, version=best.version)


def sandbox_url(public_base_url: str, workspace_id: str) -> str:
    return f"{public_base_url.rstrip('/')}/sandbox/ui/workspaces/{workspace_id}"


async def installation_view(
    session: AsyncSession, inst: m.Installation, catalog: Catalog, public_base_url: str, phase: int
) -> pub.Installation:
    agent = await session.get(m.Agent, inst.agent_id)
    version = await session.get(m.AgentVersion, inst.agent_version_id)
    assert agent is not None and version is not None
    return pub.Installation(
        id=inst.id,
        agent=pub.AgentRef(id=agent.id, slug=agent.slug, name=agent.name),
        version=pub.VersionRef(id=version.id, version=version.version),
        mode=inst.mode,
        config=inst.config,
        approved_permissions=inst.approved_permissions,
        policy=Policy.model_validate(inst.policy or {}),
        enabled=inst.enabled,
        sandbox_workspace_id=inst.sandbox_workspace_id,
        sandbox_url=sandbox_url(public_base_url, inst.sandbox_workspace_id),
        readiness=await readiness(session, inst, version, catalog),
        upgrade_available=await upgrade_available(session, agent, version, phase),
        created_at=inst.created_at,
        updated_at=inst.updated_at,
    )


async def get_owned_installation(
    session: AsyncSession,
    installation_id: uuid.UUID,
    tenant_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> m.Installation:
    stmt = select(m.Installation).where(
        m.Installation.id == installation_id,
        m.Installation.tenant_id == tenant_id,
        m.Installation.deleted_at.is_(None),
    )
    if for_update:
        stmt = stmt.with_for_update()
    inst = (await session.execute(stmt)).scalar_one_or_none()
    if inst is None:
        raise ApiError(404, "NOT_FOUND", "Installation not found")
    return inst
