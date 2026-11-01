"""Run tokens: HS256 JWTs minted for the worker and verified on every `/sdk/v1` call (05 §2)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

import jwt
from am_common.errors import ApiError

ISSUER = "am-broker"
AUDIENCE = "am-sdk"
LEEWAY_S = 5
MAX_TTL_S = 7200
REFRESH_BELOW_S = 1800  # refresh through the heartbeat when < 30 min remain


@dataclass(frozen=True)
class RunClaims:
    run_id: str
    attempt: int
    tenant_id: str
    installation_id: str
    agent_version_id: str
    agent_slug: str
    mode: str
    caps: frozenset[str]
    exp: int
    llm_profile_override: str | None
    raw: dict[str, Any]

    def has(self, cap: str) -> bool:
        return cap in self.caps


def mint(
    key: str, claims: dict[str, Any], ttl_s: int, *, now: int | None = None
) -> tuple[str, int]:
    """Sign `claims` (without iss/aud/iat/exp/jti, which are set here). Returns (token, exp)."""
    iat = int(time.time()) if now is None else now
    exp = iat + min(ttl_s, MAX_TTL_S)
    payload = {
        **claims,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": iat,
        "exp": exp,
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, key, algorithm="HS256"), exp


def mint_for_run(
    key: str,
    *,
    run_id: str,
    attempt: int,
    tenant_id: str,
    installation_id: str,
    agent_version_id: str,
    agent_slug: str,
    mode: str,
    capabilities: list[str],
    ttl_s: int = MAX_TTL_S,
    llm_profile_override: str | None = None,
) -> tuple[str, int]:
    claims: dict[str, Any] = {
        "sub": run_id,
        "att": attempt,
        "tid": tenant_id,
        "iid": installation_id,
        "avid": agent_version_id,
        "agt": agent_slug,
        "mode": mode,
        "caps": list(capabilities),
    }
    if llm_profile_override:
        claims["llmo"] = llm_profile_override
    return mint(key, claims, ttl_s)


def verify(key: str, token: str) -> RunClaims:
    try:
        p = jwt.decode(
            token,
            key,
            algorithms=["HS256"],
            audience=AUDIENCE,
            issuer=ISSUER,
            leeway=LEEWAY_S,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
        return RunClaims(
            run_id=str(p["sub"]),
            attempt=int(p["att"]),
            tenant_id=str(p["tid"]),
            installation_id=str(p["iid"]),
            agent_version_id=str(p["avid"]),
            agent_slug=str(p["agt"]),
            mode=str(p["mode"]),
            caps=frozenset(str(c) for c in p.get("caps", [])),
            exp=int(p["exp"]),
            llm_profile_override=p.get("llmo"),
            raw=p,
        )
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise ApiError(401, "UNAUTHENTICATED", "Missing or invalid run token") from exc


def refresh_if_needed(key: str, claims: RunClaims, *, now: int | None = None) -> str | None:
    """A new token with identical claims when the presented one expires within 30 min."""
    now = int(time.time()) if now is None else now
    if claims.exp - now >= REFRESH_BELOW_S:
        return None
    keep = {k: v for k, v in claims.raw.items() if k not in ("iss", "aud", "iat", "exp", "jti")}
    token, _ = mint(key, keep, MAX_TTL_S, now=now)
    return token
