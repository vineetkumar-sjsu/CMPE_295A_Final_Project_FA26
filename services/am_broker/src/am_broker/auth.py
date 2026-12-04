"""Run-token authentication and the run-status gate for `/sdk/v1` (05 §2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from am_common.errors import ApiError
from fastapi import Request

from am_broker.control import ControlClient
from am_broker.tokens import RunClaims, verify

ENDED = ("succeeded", "failed", "cancelled")
Gate = Literal["default", "allow_cancelling", "handshake"]


@dataclass(frozen=True)
class Principal:
    claims: RunClaims
    status: dict[str, Any]
    request_id: str | None

    @property
    def run_id(self) -> str:
        return self.claims.run_id

    @property
    def attempt(self) -> int:
        return self.claims.attempt

    def need(self, cap: str) -> None:
        if not self.claims.has(cap):
            raise ApiError(
                403, "CAPABILITY_DENIED", f"Capability {cap} is not granted", {"capability": cap}
            )


def bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer ") or not header[7:].strip():
        raise ApiError(401, "UNAUTHENTICATED", "Missing or invalid run token")
    return header[7:].strip()


def superseded(claims: RunClaims, status: dict[str, Any]) -> bool:
    return int(status["current_attempt"]) != claims.attempt


def cancelled(status: dict[str, Any]) -> bool:
    return (
        status["state"] in ENDED
        or status["state"] == "cancelling"
        or not status.get("installation_enabled", True)
    )


def check_gate(claims: RunClaims, status: dict[str, Any], gate: Gate) -> None:
    """05 §2 step 2: superseded attempt → 409 ATTEMPT_SUPERSEDED; ended/cancelling/paused →
    409 RUN_CANCELLED (events/result may still report while cancelling); the handshake only
    while preparing or running."""
    if superseded(claims, status):
        raise ApiError(409, "ATTEMPT_SUPERSEDED", "This attempt is no longer current")
    state = status["state"]
    if gate == "allow_cancelling" and state == "cancelling":
        return
    if cancelled(status):
        raise ApiError(409, "RUN_CANCELLED", "The run is cancelled or finished")
    if gate == "handshake" and state not in ("preparing", "running"):
        raise ApiError(409, "RUN_CANCELLED", f"The run is {state}")


async def authenticate(
    request: Request, *, key: str, control: ControlClient, gate: Gate | None = "default"
) -> Principal:
    """Verify the token and (unless `gate` is None) apply the run-status gate."""
    claims = verify(key, bearer(request))
    status = await control.run_status(claims.run_id)
    if gate is not None:
        check_gate(claims, status, gate)
    return Principal(claims, status, request.headers.get("x-request-id"))
