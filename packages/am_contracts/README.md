# am-contracts

Owner: **VK/SP/NG**. Shared Pydantic wire models and the tool-catalog loader (file-level ownership, see docs/plan/02 §3).

Spec: see `docs/plan/` (start with README.md).

## Implementation decisions

- VK modules: `common.py` (enums, `ErrorEnvelope`, `Page[T]`), `control_public.py` (every
  `/api/v1` body of 04 §1–§2 for P1 and P2), `control_internal.py` (04 §3), `policy.py` (05 §7.1).
- `InputRequest.schema` is declared as `schema_` with the alias `schema` (pydantic reserves the
  name); it is serialised as `schema`. `UsageSummary.from` is `from_` with the alias `from`.
- Agent event types are plain strings in `AgentEventIn`, so control-api can reject a bad event
  per item (`rejected[]`) instead of failing the whole batch.
