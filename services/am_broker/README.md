# am-broker

Owner: **SP**. Capability broker (agent-facing /sdk/v1, internal /internal/v1, /mcp in P3).

Spec: see `docs/plan/` (start with README.md).

## Run

```bash
uv run python -m am_broker   # listens on :8100
```

## Implementation decisions

- **P1-SP-00** declares every P1–P3 `/sdk/v1` route (agent-facing app, port 8100) and
  `/internal/v1` route (platform app, port 8101) from 05 §3 and §5, each returning
  `501 NOT_IMPLEMENTED` via the shared `am_common.errors.ApiError` until P1-SP-04 implements the
  real logic. Declaring the full P2/P3 surface now (not just P1 rows) keeps `make contracts`
  stable as later phases land — no route additions mid-phase, only body implementations.
  `/mcp` (P3) is added by P1-SP-00's successor tasks once `am_mcp_facade` exists.
- Routes use the `am_contracts.sdk_api` / `broker_internal` models directly as FastAPI
  request/response types so the generated OpenAPI document is the actual contract, not a
  hand-written approximation.
