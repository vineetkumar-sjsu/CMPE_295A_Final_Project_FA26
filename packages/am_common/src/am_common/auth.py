import hmac
from collections.abc import Awaitable, Callable

from fastapi import Header

from am_common.errors import ApiError


def internal_token_dependency(expected_token: str) -> Callable[..., Awaitable[None]]:
    """FastAPI dependency factory enforcing `Authorization: Bearer ${AM_INTERNAL_TOKEN}`."""

    async def require_internal_token(authorization: str | None = Header(default=None)) -> None:
        prefix = "Bearer "
        if (
            not authorization
            or not authorization.startswith(prefix)
            or not hmac.compare_digest(authorization[len(prefix) :], expected_token)
        ):
            raise ApiError(401, "UNAUTHENTICATED", "Missing or invalid internal token")

    return require_internal_token
