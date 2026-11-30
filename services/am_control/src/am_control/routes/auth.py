"""Auth, sessions, CSRF, API tokens (docs/plan/04 §2.1)."""

import secrets
import uuid
from datetime import timedelta

import email_validator
from am_common.errors import ApiError
from am_contracts import control_public as pub
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m
from am_control.deps import (
    API_TOKEN_PREFIX,
    CSRF_COOKIE,
    SESSION_COOKIE,
    AppContext,
    Principal,
    ctx,
    current_user,
    db,
    developer,
    hash_password,
    new_api_token,
    new_session_token,
    token_hash,
    verify_password,
)
from am_control.services.core import audit, utcnow
from am_control.services.views import user_view

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# The plan's demo and system accounts use `.local` (dev@demo.local, cert@system.local; 03 §4),
# which email-validator rejects as special-use. The library documents in-place edits of this list.
for _name in ("local", "test"):
    if _name in email_validator.SPECIAL_USE_DOMAIN_NAMES:
        email_validator.SPECIAL_USE_DOMAIN_NAMES.remove(_name)


def _normalize_email(email: str) -> str:
    try:
        return validate_email(email, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Invalid email",
            {"errors": [{"path": "/email", "message": str(exc)}]},
        ) from exc


def _rate_limit_check(c: AppContext, email: str) -> None:
    now = utcnow()
    window = timedelta(seconds=c.settings.login_window_s)
    recent = [t for t in c.login_failures.get(email.lower(), []) if now - t < window]
    c.login_failures[email.lower()] = recent
    if len(recent) >= c.settings.login_max_failures:
        raise ApiError(429, "RATE_LIMITED", "Too many failed sign-in attempts; try again later")


def _record_failure(c: AppContext, email: str) -> None:
    c.login_failures.setdefault(email.lower(), []).append(utcnow())


async def _authenticate(session: AsyncSession, c: AppContext, email: str, password: str) -> m.User:
    _rate_limit_check(c, email)
    user = (await session.execute(select(m.User).where(m.User.email == email))).scalar_one_or_none()
    if (
        user is None
        or user.disabled_at is not None
        or not verify_password(user.password_hash, password)
    ):
        _record_failure(c, email)
        raise ApiError(401, "INVALID_CREDENTIALS", "Email or password is incorrect")
    c.login_failures.pop(email.lower(), None)
    return user


async def _start_session(
    session: AsyncSession, c: AppContext, user: m.User, response: Response
) -> None:
    raw = new_session_token()
    csrf = secrets.token_urlsafe(32)
    ttl = c.settings.session_ttl_hours * 3600
    session.add(
        m.Session(
            token_hash=token_hash(raw),
            csrf_token=csrf,
            user_id=user.id,
            expires_at=utcnow() + timedelta(seconds=ttl),
        )
    )
    secure = c.settings.env == "staging"
    response.set_cookie(
        SESSION_COOKIE, raw, max_age=ttl, httponly=True, samesite="lax", path="/", secure=secure
    )
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=ttl, httponly=False, samesite="lax", path="/", secure=secure
    )


@router.post("/signup", status_code=201, response_model=pub.UserResponse)
async def signup(
    body: pub.SignupRequest,
    response: Response,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.UserResponse:
    invite = c.settings.signup_invite_code
    if invite and not secrets.compare_digest(body.invite_code or "", invite):
        raise ApiError(403, "INVITE_REQUIRED", "A valid invite code is required")
    email = _normalize_email(body.email)
    roles = sorted(set(body.roles))
    tenant = m.Tenant(id=uuid.uuid4(), name=body.display_name, kind="standard")
    session.add(tenant)
    user = m.User(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        email=email,
        password_hash=hash_password(body.password),
        display_name=body.display_name,
        roles=roles,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "EMAIL_TAKEN", "An account with this email already exists") from exc
    await audit(
        session,
        action="user.signup",
        actor_type="user",
        actor_id=str(user.id),
        target_type="user",
        target_id=str(user.id),
        tenant_id=tenant.id,
        details={"roles": roles},
    )
    await _start_session(session, c, user, response)
    await session.commit()
    await session.refresh(user)
    return pub.UserResponse(user=user_view(user))


@router.post("/login", response_model=pub.UserResponse)
async def login(
    body: pub.LoginRequest,
    response: Response,
    c: AppContext = Depends(ctx),
    session: AsyncSession = Depends(db),
) -> pub.UserResponse:
    user = await _authenticate(session, c, body.email.strip(), body.password)
    await _start_session(session, c, user, response)
    await audit(
        session,
        action="user.login",
        actor_type="user",
        actor_id=str(user.id),
        target_type="user",
        target_id=str(user.id),
        tenant_id=user.tenant_id,
    )
    await session.commit()
    return pub.UserResponse(user=user_view(user))


@router.post("/logout", status_code=204)
async def logout(
    response: Response,
    principal: Principal = Depends(current_user),
    session: AsyncSession = Depends(db),
) -> Response:
    if principal.session_id is not None:
        await session.execute(delete(m.Session).where(m.Session.id == principal.session_id))
    await audit(
        session,
        action="user.logout",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="user",
        target_id=str(principal.user.id),
        tenant_id=principal.tenant_id,
    )
    await session.commit()
    out = Response(status_code=204)
    out.delete_cookie(SESSION_COOKIE, path="/")
    out.delete_cookie(CSRF_COOKIE, path="/")
    return out


@router.get("/me", response_model=pub.UserResponse)
async def me(principal: Principal = Depends(current_user)) -> pub.UserResponse:
    return pub.UserResponse(user=user_view(principal.user))


def _token_view(t: m.ApiToken) -> pub.ApiToken:
    return pub.ApiToken(
        id=t.id,
        name=t.name,
        prefix=t.prefix,
        created_at=t.created_at,
        last_used_at=t.last_used_at,
        revoked_at=t.revoked_at,
    )


async def _create_token(session: AsyncSession, user: m.User, name: str) -> pub.ApiTokenCreated:
    raw = new_api_token()
    token = m.ApiToken(
        id=uuid.uuid4(),
        user_id=user.id,
        name=name,
        token_hash=token_hash(raw),
        prefix=raw[len(API_TOKEN_PREFIX) : len(API_TOKEN_PREFIX) + 8],
    )
    session.add(token)
    await session.flush()
    await audit(
        session,
        action="token.create",
        actor_type="user",
        actor_id=str(user.id),
        target_type="api_token",
        target_id=str(token.id),
        tenant_id=user.tenant_id,
    )
    await session.commit()
    await session.refresh(token)
    return pub.ApiTokenCreated(**_token_view(token).model_dump(), token=raw)


@router.post("/cli-token", status_code=201, response_model=pub.ApiTokenCreated)
async def cli_token(
    body: pub.CliTokenRequest, c: AppContext = Depends(ctx), session: AsyncSession = Depends(db)
) -> pub.ApiTokenCreated:
    user = await _authenticate(session, c, body.email.strip(), body.password)
    return await _create_token(session, user, body.token_name)


@router.get("/tokens", response_model=pub.ApiTokenList)
async def list_tokens(
    principal: Principal = Depends(developer), session: AsyncSession = Depends(db)
) -> pub.ApiTokenList:
    rows = (
        (
            await session.execute(
                select(m.ApiToken)
                .where(m.ApiToken.user_id == principal.user.id)
                .order_by(m.ApiToken.created_at.desc(), m.ApiToken.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return pub.ApiTokenList(items=[_token_view(t) for t in rows], next_cursor=None)


@router.post("/tokens", status_code=201, response_model=pub.ApiTokenCreated)
async def create_token(
    body: pub.ApiTokenCreateRequest,
    principal: Principal = Depends(developer),
    session: AsyncSession = Depends(db),
) -> pub.ApiTokenCreated:
    return await _create_token(session, principal.user, body.name)


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(
    token_id: uuid.UUID,
    principal: Principal = Depends(developer),
    session: AsyncSession = Depends(db),
) -> Response:
    res = await session.execute(
        update(m.ApiToken)
        .where(
            m.ApiToken.id == token_id,
            m.ApiToken.user_id == principal.user.id,
            m.ApiToken.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )
    if res.rowcount != 1:  # type: ignore[attr-defined]
        raise ApiError(404, "NOT_FOUND", "Token not found")
    await audit(
        session,
        action="token.revoke",
        actor_type="user",
        actor_id=str(principal.user.id),
        target_type="api_token",
        target_id=str(token_id),
        tenant_id=principal.tenant_id,
    )
    await session.commit()
    return Response(status_code=204)
