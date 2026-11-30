"""Small shared helpers: time, audit, events, jobs, pagination, canonical JSON."""

import base64
import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from am_control.db import models as m

Clock = Any  # callable returning an aware datetime


def utcnow() -> datetime:
    return datetime.now(UTC)


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode() if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- audit (03 §1.1)


async def audit(
    session: AsyncSession,
    *,
    action: str,
    actor_type: str,
    actor_id: str,
    target_type: str,
    target_id: str,
    tenant_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    outcome: str = "ok",
    details: dict[str, Any] | None = None,
) -> None:
    """Append-only audit row. `details` carries IDs and field names only, never values."""
    session.add(
        m.AuditEvent(
            tenant_id=tenant_id,
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            run_id=run_id,
            outcome=outcome,
            details=details or {},
        )
    )


# ---------------------------------------------------------------- run events (07 §4)


async def add_events(
    session: AsyncSession,
    run_id: uuid.UUID,
    events: Sequence[dict[str, Any]],
) -> list[int]:
    """Insert events with atomically assigned seq numbers (03 §1: runs.event_seq counter).

    Each event dict: source, type, payload, and optionally attempt, client_event_id, occurred_at.
    """
    if not events:
        return []
    n = len(events)
    result = await session.execute(
        update(m.Run)
        .where(m.Run.id == run_id)
        .values(event_seq=m.Run.event_seq + n)
        .returning(m.Run.event_seq)
    )
    last = result.scalar_one()
    first = last - n + 1
    now = utcnow()
    seqs = []
    for offset, ev in enumerate(events):
        seq = first + offset
        seqs.append(seq)
        session.add(
            m.RunEvent(
                run_id=run_id,
                seq=seq,
                attempt=ev.get("attempt"),
                source=ev["source"],
                type=ev["type"],
                client_event_id=ev.get("client_event_id"),
                payload=ev["payload"],
                occurred_at=ev.get("occurred_at") or now,
            )
        )
    await session.flush()
    return seqs


async def platform_event(
    session: AsyncSession,
    run_id: uuid.UUID,
    type_: str,
    payload: dict[str, Any],
    attempt: int | None = None,
) -> int:
    seqs = await add_events(
        session,
        run_id,
        [{"source": "platform", "type": type_, "payload": payload, "attempt": attempt}],
    )
    return seqs[0]


# ---------------------------------------------------------------- jobs (04 §4)


async def enqueue(
    session: AsyncSession,
    type_: str,
    payload: dict[str, Any],
    *,
    run_at: datetime | None = None,
    dedupe_key: str | None = None,
    max_attempts: int = 5,
    priority: int = 0,
) -> None:
    """Insert a job; a duplicate `dedupe_key` is silently ignored."""
    values: dict[str, Any] = {
        "type": type_,
        "payload": payload,
        "priority": priority,
        "max_attempts": max_attempts,
        "dedupe_key": dedupe_key,
    }
    if run_at is not None:
        values["run_at"] = run_at
    stmt = insert(m.Job).values(**values)
    if dedupe_key is not None:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"])
    await session.execute(stmt)


async def advisory_xact_lock(session: AsyncSession, key: str) -> None:
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key})


# ---------------------------------------------------------------- pagination (02 §5 item 6)


def encode_cursor(created_at: datetime, id_: Any) -> str:
    raw = json.dumps([created_at.isoformat(), str(id_)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    from am_common.errors import ApiError

    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        created, id_ = json.loads(base64.urlsafe_b64decode(padded.encode()))
        return datetime.fromisoformat(created), str(id_)
    except (ValueError, TypeError) as exc:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Invalid cursor",
            {"errors": [{"path": "/cursor", "message": "invalid cursor"}]},
        ) from exc
