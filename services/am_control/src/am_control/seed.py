"""Startup seeding (docs/plan/03 §4): platform + certification tenants, admin and cert users."""

import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from am_control.db import models as m
from am_control.deps import hash_password
from am_control.settings import Settings

log = structlog.get_logger()
CERT_USER_EMAIL = "cert@system.local"


async def _tenant(session: AsyncSession, kind: str, name: str) -> m.Tenant:
    tenant = (
        await session.execute(
            select(m.Tenant).where(m.Tenant.kind == kind).order_by(m.Tenant.created_at).limit(1)
        )
    ).scalar_one_or_none()
    if tenant is None:
        tenant = m.Tenant(id=uuid.uuid4(), name=name, kind=kind)
        session.add(tenant)
        await session.flush()
    return tenant


async def seed(maker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    async with maker() as session:
        platform = await _tenant(session, "platform", "Platform")
        admin = (
            await session.execute(
                select(m.User).where(m.User.email == settings.bootstrap_admin_email)
            )
        ).scalar_one_or_none()
        if admin is None and settings.bootstrap_admin_email:
            session.add(
                m.User(
                    id=uuid.uuid4(),
                    tenant_id=platform.id,
                    email=settings.bootstrap_admin_email,
                    password_hash=hash_password(settings.bootstrap_admin_password),
                    display_name="Platform Admin",
                    roles=["admin", "developer"],
                )
            )
            log.info("seed.admin_created")
        cert = await _tenant(session, "certification", "Certification")
        cert_user = (
            await session.execute(select(m.User).where(m.User.email == CERT_USER_EMAIL))
        ).scalar_one_or_none()
        if cert_user is None:
            session.add(
                m.User(
                    id=uuid.uuid4(),
                    tenant_id=cert.id,
                    email=CERT_USER_EMAIL,
                    password_hash=None,
                    display_name="Certification",
                    roles=["buyer"],
                )
            )
        await session.commit()


async def certification_principal(session: AsyncSession) -> tuple[m.Tenant, m.User]:
    user = (
        await session.execute(select(m.User).where(m.User.email == CERT_USER_EMAIL))
    ).scalar_one()
    tenant = await session.get(m.Tenant, user.tenant_id)
    assert tenant is not None
    return tenant, user
