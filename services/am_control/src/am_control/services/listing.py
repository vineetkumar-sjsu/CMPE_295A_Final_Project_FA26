"""Publish/list logic (docs/plan/01 §6.1 step 4, 04 §4.1 build_version)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m


def semver_key(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(x) for x in version.split("."))
    return major, minor, patch


def installable(version: m.AgentVersion, phase: int) -> bool:
    """Listed-eligible: built, and from P2 certified (internal versions skip the gate)."""
    if version.build_state != "built" or version.published_at is None:
        return False
    if phase >= 2 and not version.internal:
        return version.cert_state == "passed"
    return True


async def refresh_listing(
    session: AsyncSession, agent: m.Agent, *, phase: int, force_list: bool = False
) -> bool:
    """Point latest_version_id at the highest installable SemVer; list unless internal-only.

    Returns True when an installable version exists.
    """
    versions = (
        (await session.execute(select(m.AgentVersion).where(m.AgentVersion.agent_id == agent.id)))
        .scalars()
        .all()
    )
    eligible = [v for v in versions if installable(v, phase)]
    if not eligible:
        return False
    best = max(eligible, key=lambda v: semver_key(v.version))
    agent.latest_version_id = best.id
    public = [v for v in eligible if not v.internal]
    if force_list and public:
        agent.listed = True
    elif not public:
        agent.listed = False
    await session.flush()
    return True
