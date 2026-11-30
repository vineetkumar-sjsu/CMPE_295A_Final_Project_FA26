"""Application context and FastAPI dependencies: DB session, current user, roles, CSRF (04 §2.1)."""

import hashlib
import hmac
import secrets
import string
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from am_common.errors import ApiError
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from am_control.db import models as m
from am_control.services.catalog_tools import Catalog
from am_control.services.clients import Clients
from am_control.services.core import utcnow
from am_control.settings import Settings

SESSION_COOKIE = "am_session"
CSRF_COOKIE = "am_csrf"
CSRF_HEADER = "X-CSRF-Token"
API_TOKEN_PREFIX = "amp_"  # noqa: S105 (a prefix, not a secret)
_BASE62 = string.ascii_letters + string.digits
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


@dataclass
class AppContext:
    settings: Settings
    sessionmaker: async_sessionmaker[AsyncSession]
    clients: Clients
    catalog: Catalog
    login_failures: dict[str, list[datetime]] = field(default_factory=dict)


def ctx(request: Request) -> AppContext:
    context: AppContext = request.app.state.ctx
    return context


async def db(request: Request) -> AsyncIterator[AsyncSession]:
    async with ctx(request).sessionmaker() as session:
        yield session


# ---------------------------------------------------------------- secrets & hashing


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(hashed: str | None, password: str) -> bool:
    if not hashed:
        return False
    try:
        return _hasher.verify(hashed, password)
    except (VerificationError, InvalidHashError):
        return False


def token_hash(raw: str) -> bytes:
    return hashlib.sha256(raw.encode()).digest()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_token() -> str:
    return API_TOKEN_PREFIX + "".join(secrets.choice(_BASE62) for _ in range(40))


# ---------------------------------------------------------------- principal


@dataclass(frozen=True)
class Principal:
    user: m.User
    via: str  # "session" | "token"
    session_id: uuid.UUID | None = None

    @property
    def roles(self) -> set[str]:
        return set(self.user.roles)

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.user.tenant_id

    @property
    def is_admin(self) -> bool:
        return "admin" in self.user.roles

    def actor(self) -> tuple[str, str]:
        return ("admin" if self.is_admin else "user", str(self.user.id))


async def _from_bearer(session: AsyncSession, raw: str) -> Principal | None:
    now = utcnow()
    row = (
        await session.execute(
            select(m.ApiToken, m.User)
            .join(m.User, m.User.id == m.ApiToken.user_id)
            .where(m.ApiToken.token_hash == token_hash(raw), m.ApiToken.revoked_at.is_(None))
        )
    ).first()
    if row is None:
        return None
    token, user = row
    if user.disabled_at is not None:
        return None
    if token.last_used_at is None or now - token.last_used_at > timedelta(minutes=1):
        await session.execute(
            update(m.ApiToken).where(m.ApiToken.id == token.id).values(last_used_at=now)
        )
        await session.commit()
    return Principal(user=user, via="token")


async def _from_cookie(session: AsyncSession, raw: str, request: Request) -> Principal | None:
    now = utcnow()
    row = (
        await session.execute(
            select(m.Session, m.User)
            .join(m.User, m.User.id == m.Session.user_id)
            .where(m.Session.token_hash == token_hash(raw))
        )
    ).first()
    if row is None:
        return None
    sess, user = row
    if sess.expires_at <= now or user.disabled_at is not None:
        return None
    if request.method.upper() not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not hmac.compare_digest(sent, sess.csrf_token):
            raise ApiError(403, "CSRF_FAILED", "Missing or invalid CSRF token")
    if now - sess.last_seen_at > timedelta(minutes=1):
        await session.execute(
            update(m.Session).where(m.Session.id == sess.id).values(last_seen_at=now)
        )
        await session.commit()
    return Principal(user=user, via="session", session_id=sess.id)


async def optional_user(request: Request, session: AsyncSession = Depends(db)) -> Principal | None:
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        principal = await _from_bearer(session, auth[len("Bearer ") :].strip())
        if principal is None:
            raise ApiError(401, "UNAUTHENTICATED", "Invalid API token")
        return principal
    raw = request.cookies.get(SESSION_COOKIE)
    if raw:
        return await _from_cookie(session, raw, request)
    return None


async def current_user(principal: Principal | None = Depends(optional_user)) -> Principal:
    if principal is None:
        raise ApiError(401, "UNAUTHENTICATED", "Sign in required")
    return principal


def require_role(*roles: str) -> Callable[..., Coroutine[Any, Any, Principal]]:
    """Any of `roles` (admins pass every role check)."""

    async def dependency(principal: Principal = Depends(current_user)) -> Principal:
        if principal.is_admin or principal.roles.intersection(roles):
            return principal
        raise ApiError(403, "FORBIDDEN", f"Requires role: {' or '.join(roles)}")

    return dependency


buyer = require_role("buyer")
developer = require_role("developer")
admin_only = require_role("admin")
